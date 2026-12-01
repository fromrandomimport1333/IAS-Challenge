"""SQLite storage: one file, created on first start.

The MQTT thread writes readings while the web server reads them, so every
access goes through a single connection guarded by a lock. One tank produces
a few readings per minute, so this simple design is more than enough.

All times are Unix timestamps in seconds (UTC), like the ones the node sends.
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('viewer', 'operator')),
    password_hash TEXT NOT NULL,
    created_at    REAL NOT NULL
);

-- Login sessions. Only a hash of each token is stored, so a copy of the
-- database is not enough to log in as someone.
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    expires_at REAL NOT NULL
);

-- Every reading, for the curves.
CREATE TABLE IF NOT EXISTS readings (
    id       INTEGER PRIMARY KEY,
    ts       REAL NOT NULL,
    quantity TEXT NOT NULL,
    value    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS readings_by_quantity ON readings (quantity, ts);

-- The latest reading of each quantity, for the dashboard.
CREATE TABLE IF NOT EXISTS latest (
    quantity TEXT PRIMARY KEY,
    value    REAL NOT NULL,
    ts       REAL NOT NULL
);

-- Small facts that only need their latest value: node status, last time the
-- node was heard, node info, actuator states, tank mode.
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    ts    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    id              INTEGER PRIMARY KEY,
    kind            TEXT NOT NULL,     -- threshold, forecast, node_offline, broker_offline,
                                       -- sensor_fault, actuator_fault or appetite
    quantity        TEXT,              -- the reading or actuator concerned, if any
    level           TEXT NOT NULL,     -- warning or critical
    message         TEXT NOT NULL,
    value           REAL,
    opened_at       REAL NOT NULL,
    raised_at       REAL,              -- when a warning became critical
    acknowledged_at REAL,
    acknowledged_by INTEGER REFERENCES users(id),
    escalated_at    REAL,
    in_range_since  REAL,              -- start of the all-clear countdown
    cleared_at      REAL,              -- NULL while the alert is active
    cause           TEXT,              -- real, false, sensor_fault or actuator_fault
    cause_by        INTEGER REFERENCES users(id),
    cause_at        REAL
);

-- The command log: every manual command and what happened to it.
CREATE TABLE IF NOT EXISTS commands (
    id             INTEGER PRIMARY KEY,
    user_id        INTEGER NOT NULL REFERENCES users(id),
    actuator       TEXT NOT NULL,
    action         TEXT NOT NULL,
    duration_s     INTEGER,
    params         TEXT,              -- extra fields sent to the node, as JSON (a meal's cap...)
    reason         TEXT,
    status         TEXT NOT NULL,
    created_at     REAL NOT NULL,
    confirm_before REAL NOT NULL,
    sent_at        REAL,
    answered_at    REAL,
    result         TEXT,              -- the node's result, or its reason for refusing
    closed_at      REAL               -- when the node closed the actuator by itself
);

-- Every meal sent (or about to be sent) to the node, and how it went.
CREATE TABLE IF NOT EXISTS meals (
    id           INTEGER PRIMARY KEY,
    command_id   INTEGER REFERENCES commands(id),
    user_id      INTEGER REFERENCES users(id),
    created_at   REAL NOT NULL,
    gate         TEXT NOT NULL,       -- the gate's decision then: allow or reduce
    reasons      TEXT,                -- JSON list of the gate's reasons
    cap_g        REAL NOT NULL,
    pulse_g      REAL NOT NULL,
    camera       TEXT NOT NULL,       -- shadow or active: does the camera's stop apply?
    started_at   REAL,
    ended_at     REAL,
    pulses       INTEGER,
    delivered_g  REAL,
    end_reason   TEXT,                -- fish_stopped, cap_reached, stopped...
    camera_state TEXT,                -- ok or down, as the node reports it
    stop_pulse   INTEGER,             -- first pulse where the camera said "stop"
    stop_g       REAL                 -- grams delivered at that pulse: the appetite
);

-- The camera's score of each feeder pulse.
CREATE TABLE IF NOT EXISTS vision (
    id       INTEGER PRIMARY KEY,
    ts       REAL NOT NULL,
    meal_id  INTEGER NOT NULL,
    pulse    INTEGER,
    activity REAL,                    -- fish activity index
    baseline REAL,                    -- activity before the meal
    pellets  INTEGER,                 -- pellets left on screen
    stop     INTEGER NOT NULL         -- 1 when the camera says the fish stopped eating
);
CREATE INDEX IF NOT EXISTS vision_by_meal ON vision (meal_id, pulse);

-- What the gate decided at each planned meal time, and the meals staff skipped.
CREATE TABLE IF NOT EXISTS plan_log (
    day       TEXT NOT NULL,          -- local date, like 2026-11-25
    slot      TEXT NOT NULL,          -- planned time, like 11:00
    state     TEXT NOT NULL,          -- due, suspended or skipped
    decision  TEXT,                   -- the gate: allow, reduce or suspend
    reasons   TEXT,                   -- JSON list of sentences
    cap_g     REAL,                   -- the cap the server would send
    user_id   INTEGER REFERENCES users(id),   -- who skipped it
    logged_at REAL NOT NULL,
    PRIMARY KEY (day, slot)
);

-- Anything else worth keeping for later checks (unknown acks, auto-closes...).
CREATE TABLE IF NOT EXISTS events (
    id     INTEGER PRIMARY KEY,
    ts     REAL NOT NULL,
    type   TEXT NOT NULL,
    detail TEXT NOT NULL
);
"""

# Columns added after version 1. CREATE TABLE IF NOT EXISTS never changes a
# table that already exists, so an aqua.db made by version 1 gets them here
# and keeps its users and data.
ADDED_COLUMNS = {
    "alerts": [("raised_at", "REAL")],
    "commands": [("params", "TEXT")],
}


class Database:
    def __init__(self, path: str) -> None:
        # check_same_thread=False: the MQTT thread and the web threads share it;
        # the lock below makes that safe.
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.executescript(SCHEMA)
            self._add_missing_columns()
            self._conn.commit()

    def _add_missing_columns(self) -> None:
        for table, columns in ADDED_COLUMNS.items():
            have = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
            for name, sql_type in columns:
                if name not in have:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        """Run one write statement and save it at once."""
        with self._lock:
            cursor = self._conn.execute(sql, params)
            self._conn.commit()
            return cursor

    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def kv_set(self, key: str, value: str, ts: float) -> None:
        self.execute(
            "INSERT INTO kv (key, value, ts) VALUES (?, ?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value, ts = excluded.ts",
            (key, value, ts),
        )

    def kv_get(self, key: str) -> tuple[str, float] | None:
        row = self.query_one("SELECT value, ts FROM kv WHERE key = ?", (key,))
        return (row["value"], row["ts"]) if row else None

    def log_event(self, ts: float, type_: str, detail: str) -> None:
        self.execute("INSERT INTO events (ts, type, detail) VALUES (?, ?, ?)", (ts, type_, detail))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
