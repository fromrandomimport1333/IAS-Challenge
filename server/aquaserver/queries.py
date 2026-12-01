"""Read-only views for the app: the tank summary, the controls and the curves."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from .db import Database

TREND_MINUTES = 10  # the Live tab shows how much each reading moved in the last 10 min


def tank_summary(s: Any) -> dict[str, Any]:
    """Everything the Live tab needs in one call (s is the Services object)."""
    now = s.now()
    state = s.alerts.node_state()  # online, waiting, silent, offline or no_broker
    broker_up, broker_since = s.alerts.link_state()
    status = s.db.kv_get("node_status")
    last = s.db.kv_get("node_last_seen")
    info = s.db.kv_get("node_info")
    actuators = s.db.kv_get("actuators")
    mode = s.db.kv_get("tank_mode")

    readings = {}
    for row in s.db.query("SELECT quantity, value, ts FROM latest ORDER BY quantity"):
        quantity = row["quantity"]
        level, _, _ = s.alerts.evaluate(quantity, row["value"])
        threshold = s.cfg.thresholds.get(quantity)
        readings[quantity] = {
            "value": row["value"],
            "unit": s.cfg.units.get(quantity, ""),
            "ts": row["ts"],
            "level": level,
            "thresholds": asdict(threshold) if threshold else None,
            "change_10min": _change(s.db, quantity, row["value"], row["ts"]),
        }

    return {
        "tank": {"id": s.cfg.tank.id, "name": s.cfg.tank.name},
        "node": {
            "online": state == "online",
            "state": state,
            "status": status[0] if status else "unknown",  # the node's last status message
            "last_seen": last[1] if last else None,
            "info": json.loads(info[0]) if info else None,
        },
        # The server's own link to the broker. "since" is when it last went up or down.
        "broker": {"connected": broker_up, "since": broker_since},
        "mode": mode[0] if mode else None,
        "readings": readings,
        "actuators": json.loads(actuators[0]) if actuators else {},
        "labels": s.cfg.commands.labels,
        "active_alerts": s.alerts.active_count(),
        "active_critical": s.alerts.active_critical_count(),
        "critical_alerts": s.alerts.critical(limit=3),
        "server_time": now,
    }


def controls_view(s: Any) -> dict[str, Any]:
    """The actuators staff can switch from the app, their state and their override."""
    states = s.db.kv_get("actuators")
    states = json.loads(states[0]) if states else {}
    overrides = s.commands.overrides()
    c = s.cfg.commands
    return {
        "actuators": [
            {
                "name": name,
                "label": s.commands.label(name),
                "on": states.get(name),          # None until the node reports it
                "override_until": overrides[name]["until"],
                "last_command": overrides[name]["command"],
            }
            for name in c.actuators
        ],
        "max_duration_s": c.max_duration_s,
        "confirm_window_s": c.confirm_window_s,
        "mode": (s.db.kv_get("tank_mode") or (None,))[0],
        "server_time": s.now(),
    }


def readings_series(db: Database, quantity: str, since: float, until: float,
                    max_points: int) -> list[list[float]]:
    """Points [time, value] for a curve. Long periods are averaged into at most
    max_points buckets, so a week of data stays light for the phone."""
    count = db.query_one(
        "SELECT COUNT(*) AS n FROM readings WHERE quantity = ? AND ts >= ?", (quantity, since)
    )["n"]
    if count <= max_points:
        rows = db.query(
            "SELECT ts, value FROM readings WHERE quantity = ? AND ts >= ? ORDER BY ts",
            (quantity, since),
        )
        return [[r["ts"], r["value"]] for r in rows]
    width = (until - since) / max_points
    rows = db.query(
        "SELECT AVG(ts) AS ts, AVG(value) AS value FROM readings "
        "WHERE quantity = ? AND ts >= ? GROUP BY CAST((ts - ?) / ? AS INTEGER) ORDER BY 1",
        (quantity, since, since, width),
    )
    return [[round(r["ts"], 1), round(r["value"], 3)] for r in rows]


def _change(db: Database, quantity: str, value: float, ts: float) -> float | None:
    """How much the reading moved since about TREND_MINUTES ago (None if no reading then)."""
    window = TREND_MINUTES * 60
    row = db.query_one(
        "SELECT value, ts FROM readings WHERE quantity = ? AND ts <= ? ORDER BY ts DESC LIMIT 1",
        (quantity, ts - window),
    )
    # A reading from much longer ago would make a misleading 10-minute change.
    if row is None or ts - row["ts"] > window * 1.5:
        return None
    return round(value - row["value"], 3)
