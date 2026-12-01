"""Feeding: the gate, the meal plan, meals with a cap, and the camera's judgment.

A meal goes like this (report, Figure 8):
  1. The gate checks the water and sets the cap: allow, reduce or suspend.
  2. The server sends "meal, cap" to the node on <prefix>/cmd. It is a command
     like the others: prepared, confirmed by the operator, logged.
  3. The node tells the camera unit and feeds pulse after pulse. It reports on
     <prefix>/meal; the camera scores each pulse on <prefix>/vision (fish
     activity against the baseline taken before the meal, pellets left).
  4. The camera says "stop" when the fish stop eating or pellets are left.
     camera_stop = "active": the node stops the feeder at once.
     camera_stop = "shadow" (the PoC): the node goes on to the cap, and the
     server records where the camera would have stopped.
     If the camera is down, the node follows the plan up to the cap.
  5. The node reports the grams delivered; the server logs the meal.

The plan: when a planned time comes, the server records the gate's decision
and the cap it would send (the PoC's shadow mode: computed and logged), and
staff start the meal from the app. Starting planned meals by itself is for
the MVP, after the biologist's approval.

Appetite: the grams delivered when the camera first said "stop". A meal that
reaches its cap without a "stop" only tells that the fish wanted at least that.

Messages:
  <prefix>/meal    from the node
      {"meal_id": 12, "event": "started" | "pulse" | "ended", "pulses": 3,
       "delivered_g": 6.0, "reason": "fish_stopped" | "cap_reached" | "stopped",
       "camera": "ok" | "down"}
  <prefix>/vision  from the camera unit
      {"meal_id": 12, "pulse": 3, "activity": 0.62, "baseline": 0.21,
       "pellets": 4, "stop": false}
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from typing import Any, Callable

from .alerts import AlertEngine, duration_text, with_unit
from .commands import CommandError, CommandService, parse_id, public_id
from .config import Config, parse_hhmm
from .db import Database
from .forecast import ForecastService, minutes_text

log = logging.getLogger("aquaserver.feeding")

SLOT_GRACE_S = 300  # a planned time is logged if the server sees it within 5 min
BUSY = ("confirming", "sending", "feeding")                    # a new meal must wait
STOPPABLE = ("sending", "feeding", "no_answer", "unfinished")  # worth sending a stop
FED = ("done", "feeding", "unfinished", "sending", "no_answer")  # went to the node

_SELECT = ("SELECT m.*, c.status AS command_status, c.result AS command_result, c.confirm_before, "
           "c.answered_at, u.name AS user_name FROM meals m "
           "LEFT JOIN commands c ON c.id = m.command_id "
           "LEFT JOIN users u ON u.id = m.user_id ")


def day_start(ts: float) -> float:
    """Local midnight of the day of ts."""
    t = time.localtime(ts)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def day_name(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def slot_time(ts: float, hhmm: str) -> float:
    """The time of a planned meal ("11:00") on the day of ts, in local time."""
    h, m = parse_hhmm(hhmm)
    t = time.localtime(ts)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, h, m, 0, 0, 0, -1))


def appetite_of(meal: dict[str, Any]) -> float | None:
    """Grams the fish wanted at this meal, as far as we know."""
    if meal["stop_pulse"] is not None:
        return meal["stop_g"]       # the camera said "stop" there
    if meal["camera_state"] == "down":
        return None                 # nobody judged the meal
    if meal["end_reason"] == "cap_reached":
        return meal["delivered_g"]  # still eating at the cap: at least this much
    return None                     # stopped by staff, or not finished


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


class FeedingService:
    def __init__(self, db: Database, cfg: Config, alerts: AlertEngine, commands: CommandService,
                 forecast: ForecastService, notifier: Any, now: Callable[[], float] = time.time):
        self.db = db
        self.cfg = cfg
        self.alerts = alerts
        self.commands = commands
        self.forecast = forecast
        self.notifier = notifier
        self.now = now
        self._lock = threading.RLock()

    # The gate

    def gate(self) -> dict[str, Any]:
        """Allow, reduce or suspend the next meal, and why."""
        f = self.cfg.feeding
        now = self.now()
        suspend: list[str] = []
        reduce: list[str] = []
        state = self.alerts.node_state()
        if state != "online":
            # A meal is a command to the node: no meal unless the node is heard.
            suspend.append({
                "no_broker": "The server has no link to the broker, so it cannot reach the node.",
                "waiting": "Waiting for the first data from the tank node.",
                "silent": f"No data from the tank node for over {duration_text(self.cfg.alerts.silence_after_s)}.",
            }.get(state, "The tank node is offline."))
        for alert in self.alerts.critical(limit=5):
            if alert["kind"] not in ("node_offline", "broker_offline"):  # already said just above
                suspend.append(f"Critical alert: {alert['message']}")
                break
        if f.do_quantity:
            q = f.do_quantity
            unit = self.cfg.units.get(q, "")
            row = self.db.query_one("SELECT value, ts FROM latest WHERE quantity = ?", (q,))
            if row is None or now - row["ts"] > self.cfg.alerts.silence_after_s:
                suspend.append(f"No recent {q} reading, so oxygen cannot be checked.")
            elif row["value"] < f.suspend_below:
                suspend.append(f"{q} is {with_unit(row['value'], unit)}, below "
                               f"{with_unit(f.suspend_below, unit)}.")
            elif row["value"] < f.reduce_below:
                reduce.append(f"{q} is {with_unit(row['value'], unit)}, below "
                              f"{with_unit(f.reduce_below, unit)}.")
            if q in self.cfg.forecast.quantities:
                # Report: when DO keeps falling, the server suspends the next meal.
                crossing = self.forecast.get(q)["crossing"]
                if (crossing and crossing["level"] == "critical"
                        and crossing["in_min"] <= self.cfg.forecast.alert_within_min):
                    suspend.append(f"The {q} forecast reaches the critical limit "
                                   f"{minutes_text(crossing['in_min'])}.")
        if suspend:
            decision, factor = "suspend", 0.0
        elif reduce:
            decision, factor = "reduce", f.reduce_factor
        else:
            decision, factor = "allow", 1.0
        return {
            "decision": decision,
            "reasons": suspend + reduce,
            "cap_g": round(f.cap_g * factor, 1),
            "max_cap_g": round(f.max_cap_g * factor, 1),
            "pulse_g": f.pulse_g,
            "checked_at": now,
        }

    # Actions from the app

    def start(self, user: dict[str, Any], cap_g: float | None, reason: str | None) -> dict[str, Any]:
        """Prepare a meal. It is sent when the operator confirms the command it returns."""
        f = self.cfg.feeding
        with self._lock:  # two operators pressing Start together must not make two meals
            busy = self._latest(BUSY)
            if busy is not None:
                raise CommandError(409, f"Meal {busy['id']} is still {busy['status']}. "
                                        "Wait for it to end, or stop it.")
            gate = self.gate()
            if gate["decision"] == "suspend":
                raise CommandError(409, "Feeding is suspended. " + " ".join(gate["reasons"]))
            cap = gate["cap_g"] if cap_g is None else round(float(cap_g), 1)
            if not 0 < cap <= gate["max_cap_g"]:
                reduced = " (reduced by the gate)" if gate["decision"] == "reduce" else ""
                raise CommandError(400, f"cap_g must be more than 0 and at most {gate['max_cap_g']:g} g{reduced}.")
            meal_id = self.db.execute(
                "INSERT INTO meals (user_id, created_at, gate, reasons, cap_g, pulse_g, camera) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user["id"], self.now(), gate["decision"], json.dumps(gate["reasons"]), cap,
                 f.pulse_g, f.camera_stop),
            ).lastrowid
            command = self.commands.prepare(
                user, "feeder", "meal", reason=reason,
                params={"meal_id": meal_id, "cap_g": cap, "pulse_g": f.pulse_g, "camera": f.camera_stop},
            )
            self.db.execute("UPDATE meals SET command_id = ? WHERE id = ?", (parse_id(command["id"]), meal_id))
        return command

    def stop(self, user: dict[str, Any]) -> dict[str, Any]:
        """Stop the meal in progress. Stopping is the safe direction, so the command is
        sent at once, without a second step (the app asks "Stop the meal?" first)."""
        with self._lock:
            meal = self._latest(STOPPABLE)
            if meal is None:
                raise CommandError(409, "No meal in progress.")
            command = self.commands.prepare(user, "feeder", "stop", reason="Stopped from the app",
                                            params={"meal_id": meal["id"]})
        # Outside the lock: the node's reports must get through while we wait for the ack.
        return self.commands.confirm(user, command["id"])

    def skip(self, user: dict[str, Any]) -> dict[str, Any]:
        """Skip the next planned meal."""
        with self._lock:
            now = self.now()
            upcoming = self._next_slot(now)
            if upcoming is None:
                raise CommandError(409, "There is no planned meal to skip.")
            day, slot, at = upcoming
            row = self.db.query_one("SELECT state FROM plan_log WHERE day = ? AND slot = ?", (day, slot))
            if row is not None:
                raise CommandError(409, f"The {slot} meal is already {row['state']}.")
            self.db.execute("INSERT INTO plan_log (day, slot, state, user_id, logged_at) "
                            "VALUES (?, ?, 'skipped', ?, ?)", (day, slot, user["id"], now))
        log.info("%s skipped the %s meal of %s", user["name"], slot, day)
        return {"day": day, "slot": slot, "at": at, "state": "skipped"}

    # The plan (monitor thread)

    def tick(self) -> None:
        """When a planned time comes, log the gate's decision and tell the staff."""
        now = self.now()
        day = day_name(now)
        for slot in self.cfg.feeding.plan:
            at = slot_time(now, slot)
            if not at <= now < at + SLOT_GRACE_S:
                continue
            with self._lock:
                if self.db.query_one("SELECT 1 FROM plan_log WHERE day = ? AND slot = ?", (day, slot)):
                    continue  # already logged, or skipped
                gate = self.gate()
                state = "suspended" if gate["decision"] == "suspend" else "due"
                self.db.execute(
                    "INSERT INTO plan_log (day, slot, state, decision, reasons, cap_g, logged_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (day, slot, state, gate["decision"], json.dumps(gate["reasons"]), gate["cap_g"], now),
                )
            log.info("Planned meal %s: gate %s, cap %s g", slot, gate["decision"], gate["cap_g"])
            reasons = " ".join(gate["reasons"])
            if gate["decision"] == "suspend":
                self._send(f"{slot} meal suspended. {reasons}")
            elif gate["decision"] == "reduce":
                self._send(f"{slot} meal reduced to {gate['cap_g']:g} g. {reasons}")
            else:
                self._send(f"{slot} meal due: up to {gate['cap_g']:g} g. Start it from the app.")

    # Reports from the node and the camera (MQTT thread)

    def on_meal_event(self, msg: dict[str, Any]) -> None:
        meal_id = _int(msg.get("meal_id"))
        with self._lock:
            meal = self._row(meal_id)
            if meal is None:
                self.db.log_event(self.now(), "unknown_meal", json.dumps(msg))
                log.warning("Report for an unknown meal: %s", msg)
                return
            values: dict[str, Any] = {}
            if meal["started_at"] is None:
                values["started_at"] = self.now()
            pulses = _int(msg.get("pulses"))
            if pulses is not None:
                values["pulses"] = pulses
            delivered = _num(msg.get("delivered_g"))
            if delivered is not None:
                values["delivered_g"] = delivered
            if msg.get("camera") in ("ok", "down"):
                values["camera_state"] = msg["camera"]
            ended = msg.get("event") == "ended" and meal["ended_at"] is None
            if ended:
                values["ended_at"] = self.now()
                values["end_reason"] = str(msg.get("reason") or "unknown")[:32]
            self._set(meal_id, values)
            if ended:
                log.info("Meal %s ended (%s): %s g in %s pulses", meal_id, values["end_reason"],
                         values.get("delivered_g"), values.get("pulses"))
                self._check_appetite(meal_id)

    def on_vision(self, msg: dict[str, Any]) -> None:
        meal_id = _int(msg.get("meal_id"))
        with self._lock:
            meal = self._row(meal_id)
            if meal is None:
                self.db.log_event(self.now(), "unknown_vision", json.dumps(msg))
                return
            pulse = _int(msg.get("pulse"))
            stop = msg.get("stop") is True
            self.db.execute(
                "INSERT INTO vision (ts, meal_id, pulse, activity, baseline, pellets, stop) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.now(), meal_id, pulse, _num(msg.get("activity")), _num(msg.get("baseline")),
                 _int(msg.get("pellets")), 1 if stop else 0),
            )
            if stop and meal["stop_pulse"] is None and pulse is not None:
                # The camera's first "stop" measures the appetite: what was delivered by then.
                self._set(meal_id, {"stop_pulse": pulse,
                                    "stop_g": round(min(pulse * meal["pulse_g"], meal["cap_g"]), 2)})

    # Reading

    def status(self) -> dict[str, Any]:
        """Everything the Feeding tab shows."""
        now = self.now()
        f = self.cfg.feeding
        today = [m for m in self._views("WHERE m.created_at >= ? ORDER BY m.id DESC", (day_start(now),))
                 if m["status"] != "cancelled"]
        recent = [m for m in self._views("ORDER BY m.id DESC LIMIT 10") if m["status"] != "cancelled"]
        meal = recent[0] if recent else None
        if meal is not None:
            meal["vision"] = self._vision(meal["id"])
        return {
            "camera_stop": f.camera_stop,
            "plan": f.plan,
            "gate": self.gate(),
            "slots": self._slots_today(now, today),
            "meal": meal,
            "today": today,
            "appetite": self._appetite_summary(),
            "server_time": now,
        }

    def meals(self, days: int) -> list[dict[str, Any]]:
        """Meals of the last days, newest first (cancelled ones left out)."""
        since = self.now() - days * 86400
        return [m for m in self._views("WHERE m.created_at >= ? ORDER BY m.id DESC", (since,))
                if m["status"] != "cancelled"]

    # Helpers

    def _check_appetite(self, meal_id: int) -> None:
        """After a meal judged by the camera, compare it with the previous meals."""
        f = self.cfg.feeding
        rows = self.db.query("SELECT * FROM meals WHERE ended_at IS NOT NULL AND id <= ? "
                             "ORDER BY id DESC LIMIT 50", (meal_id,))
        if not rows or rows[0]["id"] != meal_id or rows[0]["stop_pulse"] is None:
            return  # only a camera "stop" says how much they wanted
        eaten = rows[0]["stop_g"]
        previous = [a for a in (appetite_of(r) for r in rows[1:]) if a is not None][:f.appetite_meals]
        if len(previous) < f.appetite_meals:
            return  # not enough meals yet to know what is usual
        average = sum(previous) / len(previous)
        if average <= 0:
            return
        drop = (average - eaten) / average * 100
        if drop >= f.appetite_drop_pct:
            self.alerts.report("appetite", None, "warning",
                               f"Appetite dropped: the fish ate {eaten:g} g at meal {meal_id}, {drop:.0f} % "
                               f"below the average of the last {len(previous)} meals ({average:.0f} g).")
        else:
            self.alerts.resolve("appetite", None, f"appetite is back to normal ({eaten:g} g at meal "
                                                  f"{meal_id}, average {average:.0f} g).")

    def _appetite_summary(self) -> dict[str, Any]:
        f = self.cfg.feeding
        known = []
        for row in self.db.query("SELECT * FROM meals WHERE ended_at IS NOT NULL ORDER BY id DESC LIMIT 50"):
            grams = appetite_of(row)
            if grams is not None:
                known.append((row, grams))
        if not known:
            return {"last_g": None, "last_meal_id": None, "by_camera": None,
                    "average_g": None, "meals": 0, "change_pct": None}
        last_row, last = known[0]
        previous = [g for _, g in known[1:1 + f.appetite_meals]]
        average = sum(previous) / len(previous) if previous else None
        change = (last - average) / average * 100 if average else None
        return {
            "last_g": last,
            "last_meal_id": last_row["id"],
            "by_camera": last_row["stop_pulse"] is not None,
            "average_g": round(average, 1) if average is not None else None,
            "meals": len(previous),
            "change_pct": round(change) if change is not None else None,
        }

    def _slots_today(self, now: float, today: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Each planned time of today with its state. A meal started between a planned
        time and the next one counts for that planned time."""
        logs = {r["slot"]: r for r in self.db.query("SELECT * FROM plan_log WHERE day = ?", (day_name(now),))}
        times = [(slot, slot_time(now, slot)) for slot in self.cfg.feeding.plan]
        fed = sorted((m for m in today if m["status"] in FED), key=lambda m: m["created_at"])
        result, used, next_found = [], set(), False
        for i, (slot, at) in enumerate(times):
            end = times[i + 1][1] if i + 1 < len(times) else day_start(now) + 86400
            meal = next((m for m in fed if at <= m["created_at"] < end and m["id"] not in used), None)
            if meal is not None:
                used.add(meal["id"])
            logged = logs.get(slot)
            if at > now:
                if logged is not None:
                    state = logged["state"]  # skipped in advance
                elif not next_found:
                    state, next_found = "next", True
                else:
                    state = "planned"
            elif meal is not None:
                state = "fed"
            elif logged is not None and logged["state"] in ("suspended", "skipped"):
                state = logged["state"]
            elif now < end:
                state = "due"
            else:
                state = "missed"
            result.append({
                "slot": slot,
                "at": at,
                "state": state,
                "decision": logged["decision"] if logged else None,
                "reasons": json.loads(logged["reasons"]) if logged and logged["reasons"] else [],
                "cap_g": logged["cap_g"] if logged else None,
                "meal_id": meal["id"] if meal else None,
            })
        return result

    def _next_slot(self, now: float) -> tuple[str, str, float] | None:
        """(day, slot, time) of the next planned meal, today or tomorrow."""
        tomorrow = day_start(now) + 86400 + 3600  # 1 am tomorrow: safe across a clock change
        for ref in (now, tomorrow):
            for slot in self.cfg.feeding.plan:
                at = slot_time(ref, slot)
                if at > now:
                    return day_name(at), slot, at
        return None

    def _latest(self, statuses: tuple[str, ...]) -> dict[str, Any] | None:
        """The most recent meal in one of these statuses (meals run one at a time)."""
        for meal in self._views("ORDER BY m.id DESC LIMIT 5"):
            if meal["status"] in statuses:
                return meal
        return None

    def _status(self, row: dict[str, Any], now: float) -> str:
        """Where a meal is, from its own reports and from its command."""
        if row["ended_at"] is not None:
            return "done"
        started = row["started_at"]
        if started is None and row["command_status"] == "executed":
            started = row["answered_at"]  # the node accepted it; its reports may follow
        if started is not None:
            in_time = now - started < self.cfg.feeding.meal_timeout_min * 60
            return "feeding" if in_time else "unfinished"
        status = row["command_status"]
        if status == "pending_confirmation":
            return "confirming" if now <= row["confirm_before"] else "cancelled"
        return {"sent": "sending", "no_ack": "no_answer", "refused": "refused",
                "failed": "failed"}.get(status, "cancelled")  # cancelled or expired

    def _views(self, where: str, params: tuple = ()) -> list[dict[str, Any]]:
        now = self.now()
        return [self._view(r, now) for r in self.db.query(_SELECT + where, params)]

    def _view(self, row: dict[str, Any], now: float) -> dict[str, Any]:
        """The meal as the app sees it."""
        return {
            "id": row["id"],
            "status": self._status(row, now),
            "command_id": public_id(row["command_id"]) if row["command_id"] else None,
            "command_result": row["command_result"],
            "user": row["user_name"],
            "created_at": row["created_at"],
            "gate": row["gate"],
            "reasons": json.loads(row["reasons"]) if row["reasons"] else [],
            "cap_g": row["cap_g"],
            "pulse_g": row["pulse_g"],
            "camera": row["camera"],
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
            "pulses": row["pulses"] or 0,
            "delivered_g": row["delivered_g"] or 0.0,
            "end_reason": row["end_reason"],
            "camera_state": row["camera_state"],
            "stop_pulse": row["stop_pulse"],
            "stop_g": row["stop_g"],
            "appetite_g": appetite_of(row),
        }

    def _vision(self, meal_id: int) -> list[dict[str, Any]]:
        return self.db.query("SELECT pulse, activity, baseline, pellets, stop, ts FROM vision "
                             "WHERE meal_id = ? ORDER BY id", (meal_id,))

    def _row(self, meal_id: int | None) -> dict[str, Any] | None:
        if meal_id is None:
            return None
        return self.db.query_one("SELECT * FROM meals WHERE id = ?", (meal_id,))

    def _set(self, meal_id: int, values: dict[str, Any]) -> None:
        if values:
            columns = ", ".join(f"{name} = ?" for name in values)
            self.db.execute(f"UPDATE meals SET {columns} WHERE id = ?", (*values.values(), meal_id))

    def _send(self, text: str) -> None:
        self.notifier.notify(f"[{self.cfg.tank.id.upper()}] {text}")
