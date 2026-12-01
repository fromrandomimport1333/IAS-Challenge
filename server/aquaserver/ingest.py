"""Turns MQTT messages from the broker into stored data.

handle() is called in the MQTT thread for every message under <prefix>/.
It routes by the first topic level after the prefix:

  telemetry      -> readings, actuator states, tank mode and sensor faults
  status         -> node online or offline
  info           -> latest information about the node
  ack            -> command results (see commands.py)
  meal           -> the node's reports on a meal (see feeding.py)
  vision         -> the camera unit's score of each feeder pulse (see feeding.py)
  cmd            -> ignored: these are our own commands coming back
  anything else  -> one reading named after the topic, for example
                    hatchery/n1/humidity with payload 55.2

A retained message is an old copy the broker keeps for new subscribers. It
is used for status and info, but it never counts as "the node is alive now".
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from typing import Any, Callable

from .alerts import AlertEngine
from .commands import CommandService
from .config import Config
from .db import Database

log = logging.getLogger("aquaserver.ingest")

SKIP_FIELDS = {"seq", "ts", "uptime_s"}   # counters and time, not measurements
TS_MIN = 1_577_836_800                     # 2020-01-01: below that, "ts" is an uptime counter
TS_MAX_AHEAD = 300                         # accept a node clock up to 5 min ahead
_QUANTITY_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _number(value: Any) -> float | None:
    """A real number, or None. True and False are not numbers here."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


class Ingest:
    def __init__(self, db: Database, cfg: Config, alerts: AlertEngine,
                 commands: CommandService, feeding: Any, now: Callable[[], float] = time.time):
        self.db = db
        self.cfg = cfg
        self.alerts = alerts
        self.commands = commands
        self.feeding = feeding
        self.now = now
        self.prefix = cfg.mqtt.prefix

    def handle(self, topic: str, payload: bytes, retained: bool = False) -> None:
        if not topic.startswith(self.prefix + "/"):
            return
        sub = topic[len(self.prefix) + 1:]
        text = payload.decode("utf-8", errors="replace").strip()
        if not text:
            return  # an empty message only deletes a retained copy

        if sub == "telemetry":
            if not retained:
                self._telemetry(text)
        elif sub == "status":
            self._status(text, retained)
        elif sub == "info":
            self._info(text)
        elif sub in ("ack", "meal", "vision"):
            if not retained:  # an old copy of an event must never be replayed
                self._event(sub, text)
        elif sub == "cmd":
            pass
        elif "/" not in sub and _QUANTITY_NAME.match(sub):
            if not retained:
                self._single_reading(sub, text)
        else:
            log.debug("Ignored topic %s", topic)

    # One JSON object per reading cycle

    def _telemetry(self, text: str) -> None:
        obj = self._json(text, "telemetry")
        if not isinstance(obj, dict):
            log.warning("Telemetry is not a JSON object: %s", text[:200])
            return
        ts = self._pick_ts(obj.get("ts"))
        actuators = set(self.cfg.commands.actuators)
        states: dict[str, bool] = {}
        for key, value in obj.items():
            if key in SKIP_FIELDS or key == "fault":
                continue
            if key == "mode":
                # The node's mode: auto, manual (an override runs), maintenance, safe...
                if isinstance(value, str) and value.strip():
                    self.db.kv_set("tank_mode", value.strip().lower()[:32], self.now())
            elif isinstance(value, bool):
                # A top-level true/false is an actuator state only if it is named
                # like an actuator ("heater": true). Other flags, such as the old
                # firmware's "ph_tc", are not actuators.
                if key in actuators:
                    states[key] = value
            elif isinstance(value, dict):
                # e.g. "valves": {"o2_valve": false, "heater": true}
                states.update({k: v for k, v in value.items() if isinstance(v, bool)})
            else:
                number = _number(value)
                if number is not None and _QUANTITY_NAME.match(key):
                    self._store(key, number, ts)
                # null (sensor fault) and text values are skipped
        if states:
            # The node sends all its states each time, so they replace the old ones
            # (an actuator that is no longer reported disappears from the app).
            self.db.kv_set("actuators", json.dumps(states), self.now())
        self.alerts.on_faults(self._faults(obj.get("fault")))
        self._seen()

    # One reading on its own topic

    def _single_reading(self, quantity: str, text: str) -> None:
        value: float | None
        ts_field: Any = None
        try:
            value = _number(float(text))
        except ValueError:
            obj = self._json(text, quantity)
            if isinstance(obj, dict):
                value, ts_field = _number(obj.get("value")), obj.get("ts")
            else:
                value = _number(obj)
        if value is None:
            log.warning("Ignored %s/%s: not a number: %s", self.prefix, quantity, text[:100])
            return
        self._store(quantity, value, self._pick_ts(ts_field))
        self._seen()

    # Node status, info, and events (acks, meals, camera scores)

    def _status(self, text: str, retained: bool) -> None:
        obj = self._json(text, "status", quiet=True)
        status = str(obj.get("status", "")) if isinstance(obj, dict) else text
        status = status.strip().strip('"').lower()
        if status not in ("online", "offline"):
            log.warning("Unknown status: %s", text[:100])
            return
        self.db.kv_set("node_status", status, self.now())
        if status == "offline":
            log.warning("The tank node is offline")
            self.alerts.on_node_offline("The tank node went offline (its Last Will was received).")
        elif not retained:
            log.info("The tank node is online")
            self._seen()

    def _info(self, text: str) -> None:
        obj = self._json(text, "info")
        if isinstance(obj, dict):
            self.db.kv_set("node_info", json.dumps(obj), self.now())

    def _event(self, kind: str, text: str) -> None:
        obj = self._json(text, kind)
        if not isinstance(obj, dict):
            return
        if kind == "ack":
            self.commands.on_ack(obj)
            self._seen()
        elif kind == "meal":
            self.feeding.on_meal_event(obj)
            self._seen()
        else:
            self.feeding.on_vision(obj)  # from the camera unit, not a sign of life of the node

    # Helpers

    def _store(self, quantity: str, value: float, ts: float) -> None:
        self.db.execute("INSERT INTO readings (ts, quantity, value) VALUES (?, ?, ?)", (ts, quantity, value))
        # Only a newer reading replaces the latest one (old data replayed after an outage must not).
        self.db.execute(
            "INSERT INTO latest (quantity, value, ts) VALUES (?, ?, ?) "
            "ON CONFLICT (quantity) DO UPDATE SET value = excluded.value, ts = excluded.ts "
            "WHERE excluded.ts >= latest.ts",
            (quantity, value, ts),
        )
        self.alerts.on_reading(quantity, value)

    def _seen(self) -> None:
        now = self.now()
        self.db.kv_set("node_last_seen", str(now), now)
        self.alerts.on_node_data()

    def _pick_ts(self, ts: Any) -> float:
        """Use the node's time only if it is a real clock time; otherwise the receive time."""
        now = self.now()
        number = _number(ts)
        if number is not None and TS_MIN <= number <= now + TS_MAX_AHEAD:
            return number
        return now

    @staticmethod
    def _faults(value: Any) -> list[str]:
        if value is None or value is False or value == "":
            return []
        if isinstance(value, list):
            return [str(v) for v in value if v not in (None, "")]
        return [str(value)]

    @staticmethod
    def _json(text: str, what: str, quiet: bool = False) -> Any:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            if not quiet:
                log.warning("Ignored %s: not valid JSON: %s", what, text[:200])
            return None
