"""Forecasts: the trend model, the time before a limit, the forecast alert, plug-in models."""

import random

import pytest
from conftest import CaptureNotifier, FakeLink, make_config, send

from aquaserver.config import Threshold
from aquaserver.forecast import NotEnoughData, first_crossing, trend_forecast
from aquaserver.services import build_services

NOW = 1_795_000_000.0
DO_LIMITS = Threshold(low_warning=80, low_critical=60)


def falling_do(services, clock, start=92.0, per_min=-1.0, minutes=20):
    """One DO reading a minute up to now: 92 % falling 1 %/min gives 72 % now."""
    for i in range(minutes + 1):
        send(services, "telemetry", {"ts": clock() - (minutes - i) * 60, "do_pct": start + per_min * i})


def test_trend_reproduces_a_straight_line():
    history = [(NOW - 600 + 60 * i, 80.0 - 0.5 * i) for i in range(11)]   # -0.5 %/min, 75 % now
    points = trend_forecast("do_pct", history, NOW, 3600, 600)
    assert [p[0] for p in points] == [NOW + 600 * k for k in range(1, 7)]
    _, mean, low, high = points[0]
    assert mean == pytest.approx(70.0) and low == pytest.approx(70.0) and high == pytest.approx(70.0)


def test_band_widens_further_ahead():
    rng = random.Random(1)
    history = [(NOW - 3600 + 60 * i, 22 + rng.uniform(-0.2, 0.2)) for i in range(61)]
    widths = [high - low for _, _, low, high in trend_forecast("temp_c", history, NOW, 6 * 3600, 600)]
    assert widths == sorted(widths) and widths[-1] > widths[0] > 0


def test_trend_never_goes_below_zero_for_a_positive_reading():
    history = [(NOW - 600 + 60 * i, 90.0 - 3 * i) for i in range(11)]   # -3 %/min, 60 % now
    points = trend_forecast("do_pct", history, NOW, 6 * 3600, 600)
    assert points[1][1] == pytest.approx(0.0)                          # 60 - 60 at +20 min
    assert all(low >= 0 and mean >= 0 for _, mean, low, _ in points)


def test_trend_needs_five_minutes_of_readings():
    with pytest.raises(NotEnoughData):
        trend_forecast("do_pct", [(NOW - 60 * i, 80.0) for i in range(4)], NOW, 3600, 600)


def test_time_before_the_limit():
    # The report's example: DO at 89 % falling 1 %/min, critical limit 60 %: about 29 min.
    forecast = [[NOW + 600 * k, 89.0 - 10 * k, 0, 0] for k in range(1, 7)]
    crossing = first_crossing(NOW, 89.0, forecast, DO_LIMITS, NOW)
    assert crossing == {"level": "critical", "side": "below", "limit": 60, "at": NOW + 29 * 60, "in_min": 29.0}
    # Only a warning limit ahead: it is reported, as a warning.
    crossing = first_crossing(NOW, 85.0, [[NOW + 600, 82.0, 0, 0], [NOW + 1200, 79.0, 0, 0]], DO_LIMITS, NOW)
    assert crossing["level"] == "warning" and crossing["in_min"] == pytest.approx(16.7)
    # A limit already passed now is not "ahead".
    assert first_crossing(NOW, 75.0, [[NOW + 600, 85.0, 0, 0]], DO_LIMITS, NOW) is None


def test_forecast_endpoint_and_alert(client, services, viewer, clock):
    falling_do(services, clock)
    r = client.get("/api/forecast", params={"quantity": "do_pct"}, headers=viewer).json()
    assert r["model"] == "trend" and r["unit"] == "%" and r["note"] is None
    assert r["now"] == {"value": 72.0, "ts": clock(), "level": "warning"}
    assert len(r["forecast"]) == 36 and len(r["history"]) == 21
    # The report's alert message: 72 % now, -1 %/min, about 12 min before the critical threshold.
    assert r["crossing"]["level"] == "critical" and r["crossing"]["in_min"] == pytest.approx(12.0)

    services.forecast.tick()
    [alert] = [a for a in services.alerts.list(active=True) if a["kind"] == "forecast"]
    assert alert["level"] == "warning"
    assert alert["message"] == "do_pct forecast: the critical limit of 60 % in about 12 min (now 72 %)."
    assert client.get("/api/forecast", params={"quantity": "ph"}, headers=viewer).status_code == 404


def test_forecast_alert_clears_after_10_quiet_minutes(services, clock):
    services.cfg.alerts.silence_after_s = 10**9   # the clock jumps without new data
    falling_do(services, clock)
    services.forecast.tick()
    assert [a for a in services.alerts.list(active=True) if a["kind"] == "forecast"]
    for _ in range(20):                            # DO recovers: flat at 85 % for 20 min
        clock.advance(60)
        send(services, "telemetry", {"do_pct": 85.0})
    services.forecast.tick()                       # no crossing now: countdown starts
    clock.advance(601)
    services.alerts.tick()
    assert not [a for a in services.alerts.list(active=True) if a["kind"] == "forecast"]


def test_no_forecast_without_recent_data(services, clock):
    r = services.forecast.get("do_pct")
    assert r["forecast"] == [] and r["note"] == "No recent reading, so no forecast."
    send(services, "telemetry", {"do_pct": 90.0})
    clock.advance(services.cfg.forecast.every_s)
    r = services.forecast.get("do_pct")
    assert r["forecast"] == [] and r["note"].startswith("Not enough recent data")


def plugin_flat(quantity, history, now, horizon_s, step_s):
    """A stand-in for the team's model: always 50, no band."""
    return [(now + step_s * k, 50.0, None, None) for k in range(1, int(horizon_s // step_s) + 1)]


def plugin_broken(quantity, history, now, horizon_s, step_s):
    raise RuntimeError("model file missing")


def with_model(tmp_path, clock, model):
    cfg = make_config(tmp_path)
    cfg.forecast.model = model
    return build_services(cfg, link=FakeLink(), notifier=CaptureNotifier(), now=clock)


def test_plug_in_model(tmp_path, clock):
    s = with_model(tmp_path, clock, "test_forecast:plugin_flat")
    send(s, "telemetry", {"do_pct": 70.0})
    r = s.forecast.get("do_pct")
    assert r["model"] == "test_forecast:plugin_flat"
    assert r["forecast"][0] == [clock() + 600, 50.0, 50.0, 50.0]
    assert r["crossing"]["in_min"] == pytest.approx(5.0)   # from 70 now to 50 at +10 min: 60 at +5 min
    s.db.close()


def test_broken_or_missing_plug_in(tmp_path, clock):
    s = with_model(tmp_path, clock, "test_forecast:plugin_broken")
    send(s, "telemetry", {"do_pct": 70.0})
    r = s.forecast.get("do_pct")
    assert r["forecast"] == [] and r["note"] == "The model test_forecast:plugin_broken failed: model file missing"
    s.db.close()

    s = with_model(tmp_path, clock, "nowhere:nothing")
    assert s.forecast.model_name == "trend" and "could not be loaded" in s.forecast.model_note
    s.db.close()


def _lead_time_min(history_min: int) -> float | None:
    """A sudden O2 failure on the simulated tank (real speed, one reading every 2 s): minutes between
    the trend's first forecast alert and DO actually going below 60 %, or None if no forecast alert
    came before DO went below 60 % (after that, the threshold alert takes over)."""
    from aquaserver.config import Config
    from tools.fake_node import FakeNode

    f = Config().forecast
    node = FakeNode("unused", 1, speed=1.0, verbose=False, seed=7)
    start = node.started = NOW
    node.do_drop = (3600.0, None)                      # one hour of healthy water, then the failure
    history, t, last, alert, critical = [], start, -1e9, None, None
    while t < start + 3 * 3600 and critical is None:
        node._step(2.0 / 60, t)
        history.append((t, node.do_pct))
        t += 2.0
        if t - start >= 3600 and t - last >= f.every_s:
            last = t
            recent = [p for p in history if p[0] >= t - history_min * 60]
            points = trend_forecast("do_pct", recent, t, f.horizon_h * 3600, f.step_min * 60)
            crossing = first_crossing(t, node.do_pct, points, DO_LIMITS, t)
            if alert is None and crossing and crossing["level"] == "critical" \
                    and crossing["in_min"] <= f.alert_within_min:
                alert = t
        if critical is None and node.do_pct < 60:
            critical = t
    assert critical, "the simulated failure never brought DO below 60 %"
    return None if alert is None else (critical - alert) / 60


def test_default_window_warns_before_a_sudden_oxygen_failure():
    from aquaserver.config import Config
    lead = _lead_time_min(Config().forecast.history_min)
    assert lead is not None and lead >= 5


def test_a_60_min_window_warns_too_late():
    """Why the default is not 60 min: the line lagged so far behind a sudden drop that no forecast
    alert came before DO crossed the limit."""
    assert _lead_time_min(60) is None
