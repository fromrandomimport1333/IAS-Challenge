"""Watch aqua.db live: prints new readings, node status, alerts and commands
as soon as the server writes them.

Run it in a second terminal, in the aqua-server folder, while the server runs:
    python tools/watch_db.py
    python tools/watch_db.py --every 1      (check every second)
Stop it with Ctrl+C.

It opens the database read-only, so it can never change the data.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ALERTS = ("SELECT id, kind, level, message, acknowledged_at, escalated_at, cleared_at, cause "
          "FROM alerts ORDER BY id DESC LIMIT 50")
COMMANDS = ("SELECT c.id, u.name AS user, c.actuator, c.action, c.duration_s, c.status, c.result, "
            "c.closed_at FROM commands c JOIN users u ON u.id = c.user_id ORDER BY c.id DESC LIMIT 50")
MEALS = ("SELECT id, cap_g, camera, pulses, delivered_g, end_reason, stop_pulse, stop_g, started_at, ended_at "
         "FROM meals ORDER BY id DESC LIMIT 20")


def clock(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time()).strftime("%H:%M:%S")


def describe_alert(a: sqlite3.Row) -> str:
    state = ("cleared" if a["cleared_at"] else "escalated" if a["escalated_at"] and not a["acknowledged_at"]
             else "acknowledged" if a["acknowledged_at"] else "open")
    cause = f", cause: {a['cause']}" if a["cause"] else ""
    return f"alert {a['id']} {a['level']} [{state}{cause}] {a['message']}"


def describe_command(c: sqlite3.Row) -> str:
    what = f"{c['action']} {c['actuator']}" + (f" for {c['duration_s']} s" if c["duration_s"] else "")
    result = f" ({c['result']})" if c["result"] else ""
    closed = ", closed by the node" if c["closed_at"] else ""
    return f"command c-{c['id']:06d} by {c['user']}: {what} -> {c['status']}{result}{closed}"


def describe_meal(m: sqlite3.Row) -> str:
    state = (f"ended ({m['end_reason']})" if m["ended_at"] else "feeding" if m["started_at"] else "prepared")
    camera = f", camera stop at pulse {m['stop_pulse']} ({m['stop_g']:g} g)" if m["stop_pulse"] is not None else ""
    return (f"meal {m['id']} cap {m['cap_g']:g} g [{m['camera']}] {state}: "
            f"{m['delivered_g'] or 0:g} g in {m['pulses'] or 0} pulses{camera}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Print what the server writes to aqua.db, live.")
    parser.add_argument("--db", default="aqua.db", help="database file (default: aqua.db)")
    parser.add_argument("--every", type=float, default=2.0, help="seconds between checks (default: 2)")
    args = parser.parse_args()

    path = Path(args.db).resolve()
    if not path.is_file():
        print(f"{path} not found. Run this in the aqua-server folder, after starting the server once.")
        return 1
    # mode=ro: read-only. timeout: wait a moment if the server is writing at that instant.
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)
    db.row_factory = sqlite3.Row

    def latest_ids() -> int:
        return db.execute("SELECT COALESCE(MAX(id), 0) FROM readings").fetchone()[0]

    last_reading = latest_ids()
    alerts = {a["id"]: tuple(a) for a in db.execute(ALERTS)}
    commands = {c["id"]: tuple(c) for c in db.execute(COMMANDS)}
    meals = {m["id"]: tuple(m) for m in db.execute(MEALS)}
    status_row = db.execute("SELECT value FROM kv WHERE key = 'node_status'").fetchone()
    node_status = status_row[0] if status_row else None

    print(f"Watching {path.name} every {args.every:g} s (Ctrl+C to stop).")
    print(f"Already stored: {last_reading} readings, {len(alerts)} recent alerts, "
          f"{len(commands)} recent commands, node {node_status or 'never heard'}.")
    for row in db.execute("SELECT quantity, value, ts FROM latest ORDER BY quantity"):
        print(f"  latest {row['quantity']} = {row['value']:g} at {clock(row['ts'])}")

    try:
        while True:
            time.sleep(args.every)

            # New readings: one line per message (the readings of one message share a time).
            rows = db.execute("SELECT id, ts, quantity, value FROM readings WHERE id > ? ORDER BY id",
                              (last_reading,)).fetchall()
            line_ts, parts = None, []
            for r in rows:
                if r["ts"] != line_ts and parts:
                    print(f"{clock(line_ts)}  reading   " + "  ".join(parts))
                    parts = []
                line_ts = r["ts"]
                parts.append(f"{r['quantity']}={r['value']:g}")
                last_reading = r["id"]
            if parts:
                print(f"{clock(line_ts)}  reading   " + "  ".join(parts))

            # Node online or offline.
            status_row = db.execute("SELECT value FROM kv WHERE key = 'node_status'").fetchone()
            status = status_row[0] if status_row else None
            if status != node_status:
                print(f"{clock()}  node      {status}")
                node_status = status

            # Alerts, commands and meals: new ones, and changes to existing ones.
            for table, query, describe, seen in (("alert", ALERTS, describe_alert, alerts),
                                                 ("command", COMMANDS, describe_command, commands),
                                                 ("meal", MEALS, describe_meal, meals)):
                for row in reversed(db.execute(query).fetchall()):
                    values = tuple(row)
                    if seen.get(row["id"]) != values:
                        label = "new" if row["id"] not in seen else "update"
                        print(f"{clock()}  {table:<8}  {label}: {describe(row)}")
                        seen[row["id"]] = values
            sys.stdout.flush()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
