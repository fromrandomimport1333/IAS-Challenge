"""Manual commands, confirmed in two steps and logged (sequence diagram 3).

1. create(): an operator prepares a command. The server checks it and stores
   it as "pending_confirmation", with a deadline to confirm it.
2. confirm(): the same operator confirms before the deadline. The server
   publishes it on <prefix>/cmd and waits for the node's ack with the same id.
3. on_ack(): runs in the MQTT thread when the ack arrives. It records the
   result and wakes up the confirm() that is waiting for it.

Statuses:
  pending_confirmation -> cancelled | expired | sent | failed
  sent -> executed | refused | no_ack   (a late ack still turns no_ack into
                                         executed or refused)

An override switches an actuator on for a set time ("Heater ON for 30 min").
The node switches it off by itself when the time is up and goes back to its
automatic regulation. The app says "on" and "off"; on MQTT they stay "open"
and "close", the words the firmware already understands.

The feeder is driven by feeding.py, which prepares its "meal" and "stop"
commands here, so they are confirmed and logged like any other command.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable

from .alerts import AlertEngine, duration_text
from .config import Config
from .db import Database

log = logging.getLogger("aquaserver.commands")

# What the app may send, and the word used on MQTT.
ACTIONS = {"on": "open", "open": "open", "off": "close", "close": "close"}

_SELECT = "SELECT c.*, u.name AS user_name FROM commands c JOIN users u ON u.id = c.user_id "


class CommandError(Exception):
    """A request the server refuses, with the HTTP status to answer."""

    def __init__(self, http_status: int, message: str) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.message = message


def public_id(number: int) -> str:
    """The id the node and the app see, like "c-000007" (the node accepts up to 32 characters)."""
    return f"c-{number:06d}"


def parse_id(text: str) -> int | None:
    text = text.strip()
    if text.startswith("c-"):
        text = text[2:]
    return int(text) if text.isdigit() else None


class CommandService:
    def __init__(self, db: Database, cfg: Config, link: Any, alerts: AlertEngine,
                 now: Callable[[], float] = time.time):
        self.db = db
        self.cfg = cfg
        self.link = link
        self.alerts = alerts
        self.now = now
        self._waiting: dict[int, threading.Event] = {}
        self._lock = threading.Lock()

    def label(self, actuator: str) -> str:
        """ "heater" -> "Heater", as written in [commands] labels."""
        return self.cfg.commands.labels.get(actuator, actuator)

    # Step 1: prepare

    def create(self, user: dict[str, Any], actuator: str, action: str,
               duration_s: int | None, reason: str | None) -> dict[str, Any]:
        """An override from the app: on for duration_s seconds, or off now."""
        c = self.cfg.commands
        actuator = actuator.strip()
        mqtt_action = ACTIONS.get(action.strip().lower())
        if actuator not in c.actuators:
            raise CommandError(400, f"Unknown actuator '{actuator}'. Allowed: {', '.join(c.actuators)}.")
        if mqtt_action is None:
            raise CommandError(400, "action must be 'on' or 'off' ('open' and 'close' work too).")
        if mqtt_action == "open":
            if duration_s is None:
                raise CommandError(400, "duration_s is required to switch on: the node switches "
                                        "it off by itself after that time.")
            if not 1 <= duration_s <= c.max_duration_s:
                raise CommandError(400, f"duration_s must be between 1 and {c.max_duration_s}.")
        else:
            duration_s = None  # switching off has no duration
        return self.prepare(user, actuator, mqtt_action, duration_s=duration_s, reason=reason)

    def prepare(self, user: dict[str, Any], actuator: str, action: str, duration_s: int | None = None,
                reason: str | None = None, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Store an already checked command, waiting for confirmation. feeding.py calls
        this for meals; params are extra fields for the node, such as the meal's cap."""
        now = self.now()
        number = self.db.execute(
            "INSERT INTO commands (user_id, actuator, action, duration_s, params, reason, status, "
            "created_at, confirm_before) VALUES (?, ?, ?, ?, ?, ?, 'pending_confirmation', ?, ?)",
            (user["id"], actuator, action, duration_s, json.dumps(params) if params else None,
             (reason or "").strip() or None, now, now + self.cfg.commands.confirm_window_s),
        ).lastrowid
        command = self.get(number)
        log.info("Command %s prepared by %s: %s", command["id"], user["name"], command["summary"])
        return command

    # Step 2: confirm, publish, wait for the ack

    def confirm(self, user: dict[str, Any], text_id: str) -> dict[str, Any]:
        number = self._existing(text_id)
        row = self._row(number)
        if row["user_id"] != user["id"]:
            raise CommandError(403, "Only the person who prepared this command can confirm it.")
        if row["status"] != "pending_confirmation":
            raise CommandError(409, f"This command is already {row['status']}.")
        now = self.now()
        if now > row["confirm_before"]:
            self._set(number, status="expired")
            raise CommandError(409, "The time to confirm has passed. Prepare the command again.")

        payload: dict[str, Any] = {"id": public_id(number)}
        if self.cfg.commands.send_ts:
            payload["ts"] = int(now)  # lets the node refuse a command that arrives too late
        payload["valve"] = row["actuator"]
        payload["action"] = row["action"]
        if row["action"] == "open":
            payload["duration_s"] = row["duration_s"]
        if row["params"]:
            payload.update(json.loads(row["params"]))  # e.g. cap_g, pulse_g, meal_id for a meal
        payload["origin"] = "operator"

        event = threading.Event()
        with self._lock:
            self._waiting[number] = event  # registered before publishing, so a fast ack is not missed
        try:
            if not self.link.connected:
                self._set(number, status="failed", result="broker_unreachable", answered_at=now)
                log.error("Command %s not sent: broker unreachable", public_id(number))
                return self.get(number)
            # "sent" is written before publishing, so an ack can never find it still pending.
            self._set(number, status="sent", sent_at=now)
            topic = f"{self.cfg.mqtt.prefix}/cmd"
            if not self.link.publish(topic, json.dumps(payload), qos=1):
                self._set(number, status="failed", result="broker_unreachable", answered_at=now)
                log.error("Command %s not sent: publish failed", public_id(number))
                return self.get(number)
            log.info("Command %s published on %s: %s", public_id(number), topic, payload)
            event.wait(self.cfg.commands.ack_timeout_s)
        finally:
            with self._lock:
                self._waiting.pop(number, None)

        # No ack in time: the node may be offline, or the ack was lost.
        self.db.execute("UPDATE commands SET status = 'no_ack' WHERE id = ? AND status = 'sent'", (number,))
        command = self.get(number)
        if command["status"] == "no_ack":
            log.warning("Command %s: no ack after %s s", command["id"], self.cfg.commands.ack_timeout_s)
            self.alerts.report("actuator_fault", row["actuator"], "warning",
                               f"No answer from the node to '{command['summary']}' ({command['id']}).")
        return command

    def cancel(self, user: dict[str, Any], text_id: str) -> dict[str, Any]:
        number = self._existing(text_id)
        row = self._row(number)
        if row["user_id"] != user["id"]:
            raise CommandError(403, "Only the person who prepared this command can cancel it.")
        if row["status"] != "pending_confirmation":
            raise CommandError(409, f"This command is already {row['status']}.")
        self._set(number, status="cancelled")
        return self.get(number)

    # Step 3: the node answers (MQTT thread)

    def on_ack(self, msg: dict[str, Any]) -> None:
        number = parse_id(str(msg.get("id", "")))
        row = self._row(number) if number is not None else None
        if row is None:
            self.db.log_event(self.now(), "unknown_ack", json.dumps(msg))
            log.warning("Ack for an unknown command: %s", msg)
            return

        if msg.get("result") == "auto_closed":
            # The node switched the actuator off by itself when duration_s ran out.
            self._set(number, closed_at=self.now())
            self.db.log_event(self.now(), "auto_closed", json.dumps(msg))
            log.info("Command %s: %s switched off by the node (%s)", public_id(number),
                     msg.get("valve"), msg.get("reason", "timer"))
            return

        if row["status"] not in ("sent", "no_ack"):
            log.warning("Ack for command %s ignored: it is %s", public_id(number), row["status"])
            return
        ok = msg.get("ok") is True
        result = msg.get("result") if ok else (msg.get("error") or msg.get("reason") or "refused")
        self._set(number, status="executed" if ok else "refused",
                  result=str(result) if result is not None else None, answered_at=self.now())
        log.info("Command %s %s by the node: %s", public_id(number),
                 "executed" if ok else "refused", result)

        # One actuator_fault alert per actuator: a refusal opens it, the next
        # command the node carries out on that actuator clears it.
        label = self.label(row["actuator"])
        if ok:
            self.alerts.resolve("actuator_fault", row["actuator"], f"{label} answered a command normally.")
        else:
            summary = self._summary(row["actuator"], row["action"], row["duration_s"], row["params"])
            self.alerts.report("actuator_fault", row["actuator"], "warning",
                               f"The node refused '{summary}' ({public_id(number)}): {result}.")
        with self._lock:
            event = self._waiting.get(number)
        if event is not None:
            event.set()

    # Housekeeping (monitor thread)

    def expire_pending(self) -> None:
        self.db.execute(
            "UPDATE commands SET status = 'expired' WHERE status = 'pending_confirmation' "
            "AND confirm_before < ?", (self.now(),))

    # Reading the log

    def get(self, number: int) -> dict[str, Any] | None:
        row = self.db.query_one(_SELECT + "WHERE c.id = ?", (number,))
        return self._view(row) if row else None

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return [self._view(r) for r in self.db.query(_SELECT + "ORDER BY c.id DESC LIMIT ?", (limit,))]

    def overrides(self) -> dict[str, dict[str, Any]]:
        """For each actuator of the app, its latest carried-out command, and until when
        an "on" holds (None when no override is running)."""
        now = self.now()
        result = {}
        for actuator in self.cfg.commands.actuators:
            row = self.db.query_one(_SELECT + "WHERE c.actuator = ? AND c.status = 'executed' "
                                              "ORDER BY c.id DESC LIMIT 1", (actuator,))
            until = None
            if row and row["action"] == "open" and row["closed_at"] is None:
                # The node starts its timer when the command arrives, right after sent_at.
                end = (row["sent_at"] or row["created_at"]) + row["duration_s"]
                until = end if end > now else None
            result[actuator] = {"until": until, "command": self._view(row) if row else None}
        return result

    # Helpers

    def _existing(self, text_id: str) -> int:
        number = parse_id(text_id)
        if number is None or self._row(number) is None:
            raise CommandError(404, f"No command {text_id}.")
        return number

    def _row(self, number: int) -> dict[str, Any] | None:
        return self.db.query_one("SELECT * FROM commands WHERE id = ?", (number,))

    def _set(self, number: int, **values: Any) -> None:
        columns = ", ".join(f"{name} = ?" for name in values)
        self.db.execute(f"UPDATE commands SET {columns} WHERE id = ?", (*values.values(), number))

    def _summary(self, actuator: str, action: str, duration_s: int | None, params: str | None) -> str:
        """One line for the app's confirmation dialog and the log."""
        tank = self.cfg.tank.name
        extra = json.loads(params) if params else {}
        if action == "open":
            return f"{self.label(actuator)} ON for {duration_text(duration_s)} on {tank}"
        if action == "close":
            return f"{self.label(actuator)} OFF on {tank}"
        if action == "meal":
            return f"Meal of up to {extra.get('cap_g', 0):g} g on {tank}"
        if action == "stop":
            return f"Stop the meal on {tank}"
        return f"{self.label(actuator)}: {action} on {tank}"

    def _view(self, row: dict[str, Any]) -> dict[str, Any]:
        """The command as the app sees it."""
        return {
            "id": public_id(row["id"]),
            "actuator": row["actuator"],
            "label": self.label(row["actuator"]),
            "action": row["action"],
            "duration_s": row["duration_s"],
            "params": json.loads(row["params"]) if row["params"] else None,
            "reason": row["reason"],
            "summary": self._summary(row["actuator"], row["action"], row["duration_s"], row["params"]),
            "status": row["status"],
            "result": row["result"],
            "user": row["user_name"],
            "created_at": row["created_at"],
            "confirm_before": row["confirm_before"],
            "sent_at": row["sent_at"],
            "answered_at": row["answered_at"],
            "closed_at": row["closed_at"],
        }
