"""Forecasts of DO and temperature, up to 6 h ahead, and the time left before a limit.

The model is a plug-in. The built-in "trend" model fits a straight line to the
readings of the last history_min minutes and extends it: a baseline to build
and test the app with, until the team's model is ready. To use that model,
write a function like this one and set model = "package.module:function" in
[forecast] (the package folder goes next to aquaserver/):

    def forecast(quantity, history, now, horizon_s, step_s):
        # history: [(time, value), ...], oldest first: the last history_min minutes
        # return:  [(time, mean, low, high), ...] at now + step_s, now + 2 * step_s,
        #          ... up to now + horizon_s; low and high bound the likely values
        ...

A model that needs more than that (a longer past, or other quantities such as the
temperature) adds a keyword parameter readings: readings(quantity, since) returns
[(time, value), ...] from the database, oldest first. models/do_gbm.py does this.

The severity, as in the report, is the time left before the critical limit:
DO at 89 % falling 1 %/min, with a critical limit of 60 %, leaves about 29 min.
"""

from __future__ import annotations

import importlib
import inspect
import logging
import math
import threading
import time
from dataclasses import asdict
from typing import Any, Callable

from .alerts import AlertEngine, with_unit
from .config import Config, Threshold
from .db import Database
from .queries import readings_series

log = logging.getLogger("aquaserver.forecast")

MIN_MINUTES = 5       # the trend needs readings in at least 5 different minutes
HISTORY_POINTS = 240  # points of measured curve sent with each forecast


class NotEnoughData(Exception):
    """Too few recent readings to forecast."""


def trend_forecast(quantity: str, history: list[tuple[float, float]], now: float,
                   horizon_s: float, step_s: float) -> list[tuple[float, float, float, float]]:
    """Straight line through the recent readings, with a 95 % band.

    The readings are first averaged per minute, so a node that sends every 5 s
    and one that sends every 60 s give the same line. The band is the usual
    prediction interval of a straight-line fit: it widens further ahead,
    because a small error on the slope grows with time."""
    by_minute: dict[int, list[tuple[float, float]]] = {}
    for ts, value in history:
        by_minute.setdefault(int(ts // 60), []).append((ts, value))
    points = [(sum(t for t, _ in group) / len(group), sum(v for _, v in group) / len(group))
              for _, group in sorted(by_minute.items())]
    n = len(points)
    if n < MIN_MINUTES:
        raise NotEnoughData(f"the trend needs readings over at least {MIN_MINUTES} minutes")

    # x in minutes from now keeps the numbers small, and the slope is per minute.
    xs = [(t - now) / 60 for t, _ in points]
    ys = [v for _, v in points]
    x_mean = sum(xs) / n
    y_mean = sum(ys) / n
    sxx = sum((x - x_mean) ** 2 for x in xs)
    slope = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys)) / sxx
    intercept = y_mean - slope * x_mean
    sigma = math.sqrt(sum((y - intercept - slope * x) ** 2 for x, y in zip(xs, ys)) / (n - 2))

    # A straight line falls below zero if it goes on long enough. A reading that
    # was never negative (DO, temperature of the tank, pH) cannot become so.
    floor = 0.0 if min(ys) >= 0 else -math.inf
    result = []
    for k in range(1, int(horizon_s // step_s) + 1):
        x = k * step_s / 60
        mean = intercept + slope * x
        half = 1.96 * sigma * math.sqrt(1 + 1 / n + (x - x_mean) ** 2 / sxx)
        result.append((now + k * step_s, max(mean, floor), max(mean - half, floor), max(mean + half, floor)))
    return result


def minutes_text(minutes: float) -> str:
    """12.4 -> "in about 12 min", 0.3 -> "in less than 1 min"."""
    return "in less than 1 min" if minutes < 1 else f"in about {minutes:.0f} min"


def first_crossing(start_ts: float, start_value: float, forecast: list[list[float]],
                   threshold: Threshold | None, now: float) -> dict[str, Any] | None:
    """The first limit the forecast goes past: a critical limit if any, otherwise a
    warning one. A limit already passed now is skipped: the threshold alert covers it."""
    if threshold is None or not forecast:
        return None
    limits = [("critical", "below", threshold.low_critical), ("critical", "above", threshold.high_critical),
              ("warning", "below", threshold.low_warning), ("warning", "above", threshold.high_warning)]
    found: dict[str, dict[str, Any]] = {}
    for level, side, limit in limits:
        if limit is None:
            continue
        if (side == "below" and start_value < limit) or (side == "above" and start_value > limit):
            continue
        at = _crossing_time(start_ts, start_value, forecast, limit, side)
        if at is not None and (level not in found or at < found[level]["at"]):
            found[level] = {"level": level, "side": side, "limit": limit, "at": round(at, 1),
                            "in_min": round(max(0.0, (at - now) / 60), 1)}
    return found.get("critical") or found.get("warning")


def _crossing_time(t0: float, v0: float, forecast: list[list[float]], limit: float,
                   side: str) -> float | None:
    """When the mean goes past the limit, by linear interpolation between two points."""
    prev_t, prev_v = t0, v0
    for t, mean, _, _ in forecast:
        if (mean < limit) if side == "below" else (mean > limit):
            return prev_t + (t - prev_t) * (prev_v - limit) / (prev_v - mean)
        prev_t, prev_v = t, mean
    return None


class ForecastService:
    def __init__(self, db: Database, cfg: Config, alerts: AlertEngine,
                 now: Callable[[], float] = time.time):
        self.db = db
        self.cfg = cfg
        self.alerts = alerts
        self.now = now
        self._cache: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self.model, self.model_name, self.model_note = self._load(cfg.forecast.model)
        try:
            self._wants_readings = "readings" in inspect.signature(self.model).parameters
        except (TypeError, ValueError):
            self._wants_readings = False

    def _readings(self, quantity: str, since: float) -> list[tuple[float, float]]:
        """Stored readings of any quantity since a time, oldest first (for plug-in models)."""
        return [(r["ts"], r["value"]) for r in self.db.query(
            "SELECT ts, value FROM readings WHERE quantity = ? AND ts >= ? ORDER BY ts", (quantity, since))]

    def get(self, quantity: str) -> dict[str, Any]:
        """The forecast of a quantity, recomputed when older than every_s."""
        with self._lock:
            cached = self._cache.get(quantity)
        if cached and self.now() - cached["generated_at"] < self.cfg.forecast.every_s:
            return cached
        result = self._compute(quantity)
        with self._lock:
            self._cache[quantity] = result
        return result

    def tick(self) -> None:
        """Monitor thread: keep each forecast fresh and its alert up to date."""
        for quantity in self.cfg.forecast.quantities:
            self.alerts.on_forecast(quantity, self._alert_text(self.get(quantity)))

    # Helpers

    def _compute(self, quantity: str) -> dict[str, Any]:
        f = self.cfg.forecast
        now = self.now()
        threshold = self.cfg.thresholds.get(quantity)
        result: dict[str, Any] = {
            "quantity": quantity,
            "unit": self.cfg.units.get(quantity, ""),
            "generated_at": now,
            "model": self.model_name,
            "horizon_h": f.horizon_h,
            "step_min": f.step_min,
            "thresholds": asdict(threshold) if threshold else None,
            "now": None,
            "history": readings_series(self.db, quantity, now - f.horizon_h * 3600, now, HISTORY_POINTS),
            "forecast": [],
            "crossing": None,
            "note": self.model_note,
        }
        latest = self.db.query_one("SELECT value, ts FROM latest WHERE quantity = ?", (quantity,))
        if latest is None or now - latest["ts"] > self.cfg.alerts.silence_after_s:
            result["note"] = "No recent reading, so no forecast."
            return result
        level, _, _ = self.alerts.evaluate(quantity, latest["value"])
        result["now"] = {"value": latest["value"], "ts": latest["ts"], "level": level}

        history = [(r["ts"], r["value"]) for r in self.db.query(
            "SELECT ts, value FROM readings WHERE quantity = ? AND ts >= ? ORDER BY ts",
            (quantity, now - f.history_min * 60))]
        try:
            extra = {"readings": self._readings} if self._wants_readings else {}
            points = self.model(quantity, history, now, f.horizon_h * 3600, f.step_min * 60, **extra)
            forecast = [[round(t, 1), round(mean, 3),
                         round(mean if low is None else low, 3), round(mean if high is None else high, 3)]
                        for t, mean, low, high in points]
        except NotEnoughData as exc:
            result["note"] = f"Not enough recent data: {exc}."
            return result
        except Exception as exc:  # noqa: BLE001 (a bug in a plug-in model must not stop the server)
            log.exception("Forecast model %s failed", self.model_name)
            result["note"] = f"The model {self.model_name} failed: {exc}"
            return result
        result["forecast"] = forecast
        result["crossing"] = first_crossing(latest["ts"], latest["value"], forecast, threshold, now)
        return result

    def _alert_text(self, result: dict[str, Any]) -> str | None:
        """The forecast alert's text, or None when no critical limit is near."""
        crossing = result["crossing"]
        if (crossing is None or crossing["level"] != "critical"
                or crossing["in_min"] > self.cfg.forecast.alert_within_min):
            return None
        unit = result["unit"]
        return (f"{result['quantity']} forecast: the critical limit of {with_unit(crossing['limit'], unit)} "
                f"{minutes_text(crossing['in_min'])} (now {with_unit(result['now']['value'], unit)}).")

    @staticmethod
    def _load(spec: str) -> tuple[Callable[..., Any], str, str | None]:
        """(function, name, note). A model that cannot be loaded falls back to the trend."""
        if spec == "trend":
            return trend_forecast, "trend", None
        module_name, _, function_name = spec.partition(":")
        try:
            function = getattr(importlib.import_module(module_name), function_name)
        except (ImportError, AttributeError) as exc:
            log.error("Forecast model %s cannot be loaded (%s); using the trend model", spec, exc)
            return trend_forecast, "trend", f"The model {spec} could not be loaded, so this is the trend model."
        log.info("Forecast model: %s", spec)
        return function, spec, None
