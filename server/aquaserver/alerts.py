"""Alert rules: thresholds, forecasts, all clear, escalation, silent node, lost broker, faults.

The rules follow the report:
- a reading outside its range opens an alert (warning or critical);
- a critical alert nobody acknowledges within 3 min escalates once (siren and
  next person). Warnings do not escalate;
- after 10 min back in range, the alert clears ("all clear").

on_reading() runs for every reading (in the MQTT thread). tick() runs every
few seconds (in the monitor thread) and handles everything that depends on
time passing. Both change the same rows, so they share a lock.

At most one alert of each kind is active per quantity: a reading that stays
too high for an hour updates one alert, it does not open sixty.

Kinds of alert:
  threshold       a reading is outside its limits
  forecast        the forecast reaches a critical limit soon
  node_offline    the node announced it is offline, or went silent
  broker_offline  the server has no link to the broker, so nothing from the tank can arrive
  sensor_fault    the node reports a faulty probe
  actuator_fault  the node refused a command, or did not answer it
  appetite        the fish ate much less than usual
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from .config import Config
from .db import Database

log = logging.getLogger("aquaserver.alerts")

LEVEL_RANK = {"ok": 0, "warning": 1, "critical": 2}
CAUSES = ("real", "false", "sensor_fault", "actuator_fault")

_SELECT = (
    "SELECT a.*, ua.name AS acknowledged_by_name, uc.name AS cause_by_name "
    "FROM alerts a "
    "LEFT JOIN users ua ON ua.id = a.acknowledged_by "
    "LEFT JOIN users uc ON uc.id = a.cause_by "
)


class AlertEngine:
    def __init__(self, db: Database, cfg: Config, notifier: Any, now: Callable[[], float] = time.time,
                 link: Any = None):
        self.db = db
        self.cfg = cfg
        self.notifier = notifier
        self.now = now
        self.link = link  # the MQTT link, to tell a silent node from a lost broker
        self.started_at = now()
        self._lock = threading.RLock()

    # The link to the broker, and what the server can say about the node

    def link_state(self) -> tuple[bool, float]:
        """(up, since) of the server's link to the broker. Without a link object
        (some tests), the link counts as up since the server start."""
        if self.link is None:
            return True, self.started_at
        return self.link.state()

    def node_state(self) -> str:
        """What the server can honestly say about the node right now:

          online     heard within the last silence_after_s
          waiting    the server just started, or just got the broker back: the
                     node gets silence_after_s to speak before it counts as silent
          silent     nothing heard for longer than that
          offline    the node said so, or the broker passed on its Last Will
          no_broker  the server has no link to the broker, so it cannot know

        Without a link to the broker, the node's last message is no evidence
        either way: the Last Will that would say "offline" needs the broker to
        reach the server. That is why no_broker comes first.
        """
        now = self.now()
        up, since = self.link_state()
        if not up:
            return "no_broker"
        silence = self.cfg.alerts.silence_after_s
        status = self.db.kv_get("node_status")
        last = self.db.kv_get("node_last_seen")
        last_seen = last[1] if last else None
        # "offline" holds until the node is heard again after it.
        if status is not None and status[0] == "offline" and (last_seen is None or last_seen <= status[1]):
            return "offline"
        if last_seen is not None and now - last_seen <= silence:
            return "online"
        if now - max(self.started_at, since) <= silence:
            return "waiting"
        return "silent"

    # Levels

    def evaluate(self, quantity: str, value: float) -> tuple[str, str | None, float | None]:
        """Return (level, side, limit). level is ok, warning or critical."""
        t = self.cfg.thresholds.get(quantity)
        if t is None:
            return "ok", None, None
        if t.high_critical is not None and value > t.high_critical:
            return "critical", "above", t.high_critical
        if t.low_critical is not None and value < t.low_critical:
            return "critical", "below", t.low_critical
        if t.high_warning is not None and value > t.high_warning:
            return "warning", "above", t.high_warning
        if t.low_warning is not None and value < t.low_warning:
            return "warning", "below", t.low_warning
        return "ok", None, None

    # Events coming from the node, the forecast and the feeding

    def on_reading(self, quantity: str, value: float) -> None:
        level, side, limit = self.evaluate(quantity, value)
        with self._lock:
            active = self._active("threshold", quantity)
            if level == "ok":
                self._start_countdown(active)  # back in range; tick() gives the all clear
                return
            message = self._threshold_text(quantity, value, level, side, limit)
            if active is None:
                self._open("threshold", quantity, level, message, value)
            else:
                self._update(active, level, message, value, new_text=False)

    def on_forecast(self, quantity: str, message: str | None) -> None:
        """message is set while the forecast reaches a critical limit soon, None otherwise."""
        with self._lock:
            active = self._active("forecast", quantity)
            if message is None:
                self._start_countdown(active)
            elif active is None:
                self._open("forecast", quantity, "warning", message)
            else:
                # Same situation with newer numbers: new text, no new notification.
                self._update(active, "warning", message, None, new_text=True)

    def on_faults(self, faults: list[str]) -> None:
        if faults:
            self.report("sensor_fault", None, "warning",
                        "Sensor fault reported by the node: " + ", ".join(faults) + ".")
        else:
            self.resolve("sensor_fault", None, "the node no longer reports a sensor fault.")

    def on_node_offline(self, reason: str) -> None:
        with self._lock:
            if self._active("node_offline") is None:
                self._open("node_offline", None, "critical", reason)

    def on_node_data(self) -> None:
        """Called whenever the node is heard: ends a node_offline alert at once."""
        self.resolve("node_offline", None, "the tank node is sending data again.")

    def report(self, kind: str, quantity: str | None, level: str, message: str,
               value: float | None = None) -> None:
        """Open an alert of this kind, or refresh the one already open."""
        with self._lock:
            active = self._active(kind, quantity)
            if active is None:
                self._open(kind, quantity, level, message, value)
            else:
                self._update(active, level, message, value, new_text=True)

    def resolve(self, kind: str, quantity: str | None, text: str) -> None:
        """Clear the open alert of this kind, if there is one."""
        with self._lock:
            active = self._active(kind, quantity)
            if active is not None:
                self._clear(active, text)

    # Time-based rules

    def tick(self) -> None:
        now = self.now()
        a = self.cfg.alerts
        with self._lock:
            # 1. All clear after clear_after_s of good news.
            for alert in self.db.query(
                "SELECT * FROM alerts WHERE kind IN ('threshold', 'forecast') AND cleared_at IS NULL "
                "AND in_range_since IS NOT NULL AND in_range_since <= ?",
                (now - a.clear_after_s,),
            ):
                if alert["kind"] == "threshold":
                    text = (f"{alert['quantity']} has been back in range for "
                            f"{duration_text(a.clear_after_s)}.")
                else:
                    text = (f"the {alert['quantity']} forecast has stayed away from the critical "
                            f"limit for {duration_text(a.clear_after_s)}.")
                self._clear(alert, text)

            # 2. Escalate, once, a critical alert nobody acknowledged in time. The
            # countdown starts when the alert became critical.
            for alert in self.db.query(
                "SELECT * FROM alerts WHERE level = 'critical' AND cleared_at IS NULL "
                "AND acknowledged_at IS NULL AND escalated_at IS NULL "
                "AND COALESCE(raised_at, opened_at) <= ?",
                (now - a.escalate_after_s,),
            ):
                self.db.execute("UPDATE alerts SET escalated_at = ? WHERE id = ?", (now, alert["id"]))
                log.warning("Alert %s escalated: not acknowledged after %s s",
                            alert["id"], a.escalate_after_s)
                self._send(
                    f"ESCALATION, not acknowledged after {duration_text(a.escalate_after_s)}: "
                    f"{alert['message']}",
                    escalation=True,
                )

            # 3. No data from the tank. Without a link to the broker, the cause is
            # the link, not the node: one alert that says so, and no node_offline.
            up, since = self.link_state()
            broker_alert = self._active("broker_offline")
            if not up:
                if now - since > a.silence_after_s and broker_alert is None:
                    self._open("broker_offline", None, "critical",
                               f"No link to the broker for {duration_text(a.silence_after_s)}: no data from "
                               "the tank can arrive, and commands cannot be sent. Check Pi B, Mosquitto "
                               "and the network cable.")
            else:
                if broker_alert is not None:
                    self._clear(broker_alert, "the server is connected to the broker again.")
                # Silent node. Counting from the server start, or from when the
                # broker came back, gives the node time to speak first: no false
                # alarm after a restart or an outage.
                last = self.db.kv_get("node_last_seen")
                reference = max(last[1] if last else 0.0, self.started_at, since)
                if now - reference > a.silence_after_s and self._active("node_offline") is None:
                    self._open("node_offline", None, "critical",
                               f"No data from the tank node for {duration_text(a.silence_after_s)}.")

    # Actions from the app

    def acknowledge(self, alert_id: int, user: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            alert = self.get(alert_id)
            if alert is None:
                return None
            if alert["acknowledged_at"] is None:  # the first acknowledgment counts
                self.db.execute(
                    "UPDATE alerts SET acknowledged_at = ?, acknowledged_by = ? WHERE id = ?",
                    (self.now(), user["id"], alert_id),
                )
                log.info("Alert %s acknowledged by %s", alert_id, user["name"])
            return self.get(alert_id)

    def set_cause(self, alert_id: int, user: dict[str, Any], cause: str) -> dict[str, Any] | None:
        if cause not in CAUSES:
            raise ValueError(f"cause must be one of: {', '.join(CAUSES)}")
        with self._lock:
            if self.get(alert_id) is None:
                return None
            self.db.execute(
                "UPDATE alerts SET cause = ?, cause_by = ?, cause_at = ? WHERE id = ?",
                (cause, user["id"], self.now(), alert_id),
            )
            return self.get(alert_id)

    # Reading alerts

    def get(self, alert_id: int) -> dict[str, Any] | None:
        row = self.db.query_one(_SELECT + "WHERE a.id = ?", (alert_id,))
        return _view(row) if row else None

    def list(self, active: bool | None = None, limit: int = 50) -> list[dict[str, Any]]:
        where = ""
        if active is True:
            where = "WHERE a.cleared_at IS NULL "
        elif active is False:
            where = "WHERE a.cleared_at IS NOT NULL "
        rows = self.db.query(_SELECT + where + "ORDER BY a.id DESC LIMIT ?", (limit,))
        return [_view(r) for r in rows]

    def critical(self, limit: int = 3) -> list[dict[str, Any]]:
        """Active critical alerts, newest first (for the red banner of the app)."""
        rows = self.db.query(_SELECT + "WHERE a.cleared_at IS NULL AND a.level = 'critical' "
                                       "ORDER BY a.id DESC LIMIT ?", (limit,))
        return [_view(r) for r in rows]

    def active_count(self) -> int:
        return self.db.query_one("SELECT COUNT(*) AS n FROM alerts WHERE cleared_at IS NULL")["n"]

    def active_critical_count(self) -> int:
        return self.db.query_one(
            "SELECT COUNT(*) AS n FROM alerts WHERE cleared_at IS NULL AND level = 'critical'")["n"]

    # Helpers

    def _active(self, kind: str, quantity: str | None = None) -> dict[str, Any] | None:
        if quantity is None:
            return self.db.query_one(
                "SELECT * FROM alerts WHERE kind = ? AND quantity IS NULL AND cleared_at IS NULL "
                "ORDER BY id DESC LIMIT 1", (kind,))
        return self.db.query_one(
            "SELECT * FROM alerts WHERE kind = ? AND quantity = ? AND cleared_at IS NULL "
            "ORDER BY id DESC LIMIT 1", (kind, quantity))

    def _open(self, kind: str, quantity: str | None, level: str, message: str,
              value: float | None = None) -> int:
        alert_id = self.db.execute(
            "INSERT INTO alerts (kind, quantity, level, message, value, opened_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (kind, quantity, level, message, value, self.now()),
        ).lastrowid
        log.warning("Alert %s opened (%s): %s", alert_id, level, message)
        self._send(f"{level.upper()}: {message}")
        return alert_id

    def _update(self, active: dict[str, Any], level: str, message: str, value: float | None,
                new_text: bool) -> None:
        """The alert is still on (or on again): stop the all-clear countdown, keep the worst level.

        new_text=False keeps the text of the worst moment (thresholds);
        new_text=True replaces it with the latest one (faults, forecasts)."""
        if LEVEL_RANK[level] <= LEVEL_RANK[active["level"]]:
            text = message if new_text else active["message"]
            self.db.execute(
                "UPDATE alerts SET in_range_since = NULL, value = COALESCE(?, value), message = ? "
                "WHERE id = ?", (value, text, active["id"]))
            return
        # Worse: from warning to critical. A critical alert needs its own
        # acknowledgment, and its 3 min before escalation start now.
        self.db.execute(
            "UPDATE alerts SET in_range_since = NULL, value = COALESCE(?, value), level = ?, "
            "message = ?, raised_at = ?, acknowledged_at = NULL, acknowledged_by = NULL WHERE id = ?",
            (value, level, message, self.now(), active["id"]),
        )
        log.warning("Alert %s raised to %s: %s", active["id"], level, message)
        self._send(f"{level.upper()}: {message}")

    def _start_countdown(self, active: dict[str, Any] | None) -> None:
        if active is not None and active["in_range_since"] is None:
            self.db.execute("UPDATE alerts SET in_range_since = ? WHERE id = ?", (self.now(), active["id"]))

    def _clear(self, alert: dict[str, Any], text: str) -> None:
        self.db.execute("UPDATE alerts SET cleared_at = ? WHERE id = ?", (self.now(), alert["id"]))
        log.info("Alert %s cleared: %s", alert["id"], text)
        self._send(f"All clear: {text}")

    def _send(self, text: str, escalation: bool = False) -> None:
        self.notifier.notify(f"[{self.cfg.tank.id.upper()}] {text}", escalation=escalation)

    def _threshold_text(self, quantity: str, value: float, level: str,
                        side: str | None, limit: float | None) -> str:
        return (f"{quantity} is {with_unit(value, self.cfg.units.get(quantity, ''))}, {side} the "
                f"{level} limit of {with_unit(limit, self.cfg.units.get(quantity, ''))}.")


def duration_text(seconds: float) -> str:
    """7200 -> "2 h", 180 -> "3 min", 20 -> "20 s"."""
    if seconds >= 3600 and seconds % 3600 == 0:
        return f"{int(seconds // 3600)} h"
    if seconds >= 60 and seconds % 60 == 0:
        return f"{int(seconds // 60)} min"
    return f"{seconds:g} s"


def with_unit(value: float | None, unit: str) -> str:
    """29.456, "°C" -> "29.46 °C"; 8.1, "" -> "8.1"."""
    if value is None:
        return "?"
    text = f"{round(value, 2):g}"
    return f"{text} {unit}" if unit else text


def _view(row: dict[str, Any]) -> dict[str, Any]:
    """The alert as the app sees it."""
    return {
        "id": row["id"],
        "kind": row["kind"],
        "quantity": row["quantity"],
        "level": row["level"],
        "message": row["message"],
        "value": row["value"],
        "active": row["cleared_at"] is None,
        "opened_at": row["opened_at"],
        "raised_at": row["raised_at"],
        "acknowledged_at": row["acknowledged_at"],
        "acknowledged_by": row.get("acknowledged_by_name"),
        "escalated_at": row["escalated_at"],
        "in_range_since": row["in_range_since"],
        "cleared_at": row["cleared_at"],
        "cause": row["cause"],
        "cause_by": row.get("cause_by_name"),
        "cause_at": row["cause_at"],
    }
