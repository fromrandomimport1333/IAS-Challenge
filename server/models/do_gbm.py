"""The team's DO forecast (forecast/train_forecast.py) as a server plug-in.

Turn it on in config.toml:

    [forecast]
    model = "models.do_gbm:forecast"

and put the trained files forecast_30min.joblib, forecast_60min.joblib, forecast_180min.joblib and
forecast_360min.joblib (from forecast/forecast_out/, or the GitHub Release) in server/models/weights/,
or in the folder named by AQUA_FORECAST_MODELS. Needs: python -m pip install -r requirements-model.txt

What it does on each call, for do_pct only:
 1. reads the last 25 h of DO (% saturation), temperature and pH from the database;
 2. converts DO to mg/L with the oxygen solubility of seawater at that temperature and salinity
    (Benson and Krause, as in APHA 4500-O), because the models were trained in mg/L;
 3. puts the readings on the same 5-minute median grid as training and builds the same features
    with make_features() from forecast/train_forecast.py;
 4. predicts the change in DO at 30 min, 1 h, 3 h and 6 h, joins them with straight lines from the
    value now, and converts back to % saturation at the latest temperature;
 5. gives a band of +/- 2 test MAEs (report, Table VIII), a rough 95 % range, not a calibrated one.

With less than MIN_HISTORY_H of DO, or for another quantity, it falls back to the trend model, so the
server always has a forecast. Settings by environment: AQUA_FORECAST_MODELS (folder),
AQUA_SALINITY_PSU (default 37, Mediterranean seawater), AQUA_TZ (default Africa/Tunis: the hour of
day is a feature).
"""
from __future__ import annotations

import math
import os
import sys
import threading
from pathlib import Path

from aquaserver.forecast import trend_forecast

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
MODEL_DIR = Path(os.environ.get("AQUA_FORECAST_MODELS", HERE / "weights"))
SALINITY_PSU = float(os.environ.get("AQUA_SALINITY_PSU", "37"))
TIMEZONE = os.environ.get("AQUA_TZ", "Africa/Tunis")
HORIZON_MIN = (30, 60, 180, 360)
TEST_MAE = {30: 0.84, 60: 0.99, 180: 1.34, 360: 1.63}   # mg/L, report Table VIII
MIN_HISTORY_H = 1.0
PAST_H = 25                                              # 24 h for "same time yesterday", plus margin

_lock = threading.Lock()
_models: dict[int, dict] | None = None


def saturation_mg_l(temp_c: float, salinity_psu: float = SALINITY_PSU) -> float:
    """Oxygen solubility (mg/L) of water in air at 1 atm: Benson and Krause, APHA 4500-O."""
    t = temp_c + 273.15
    ln_c = (-139.34411 + 1.575701e5 / t - 6.642308e7 / t ** 2 + 1.243800e10 / t ** 3 - 8.621949e11 / t ** 4
            - salinity_psu * (1.7674e-2 - 1.0754e1 / t + 2.1407e3 / t ** 2))
    return math.exp(ln_c)


def pct_to_mg_l(pct: float, temp_c: float) -> float:
    return pct / 100.0 * saturation_mg_l(temp_c)


def mg_l_to_pct(mg_l: float, temp_c: float) -> float:
    return 100.0 * mg_l / saturation_mg_l(temp_c)


def _load_models() -> dict[int, dict]:
    global _models
    with _lock:
        if _models is None:
            import joblib
            found = {}
            for minutes in HORIZON_MIN:
                path = MODEL_DIR / f"forecast_{minutes}min.joblib"
                if not path.exists():
                    raise FileNotFoundError(f"{path.name} not found in {MODEL_DIR}")
                found[minutes] = joblib.load(path)
            _models = found
        return _models


def _make_features():
    """make_features() from the training script, so training and serving build the same features."""
    sys.path.insert(0, str(REPO / "forecast"))
    try:
        from train_forecast import make_features
    finally:
        sys.path.pop(0)
    return make_features


def forecast(quantity, history, now, horizon_s, step_s, readings=None):
    if quantity != "do_pct" or readings is None:
        return trend_forecast(quantity, history, now, horizon_s, step_s)
    since = now - PAST_H * 3600
    do = readings("do_pct", since)
    temp = readings("temp_c", since)
    if not do or not temp or do[-1][0] - do[0][0] < MIN_HISTORY_H * 3600:
        return trend_forecast(quantity, history, now, horizon_s, step_s)

    import numpy as np
    import pandas as pd

    def series(points):
        index = pd.to_datetime([t for t, _ in points], unit="s", utc=True).tz_convert(TIMEZONE).tz_localize(None)
        return pd.Series([v for _, v in points], index=index, dtype=float)

    temp_s = series(temp)
    ph_points = readings("ph", since)
    frame = pd.DataFrame({"do_pct": series(do)})
    # Each DO reading needs the temperature at that time: the nearest temperature reading.
    frame["temp"] = temp_s.reindex(frame.index, method="nearest")
    frame["do"] = [pct_to_mg_l(p, t) for p, t in zip(frame["do_pct"], frame["temp"])]
    frame["ph"] = series(ph_points).reindex(frame.index, method="nearest") if ph_points else np.nan
    grid = frame[["do", "temp", "ph"]].resample("5min").median().interpolate(limit=6, limit_area="inside")
    features = _make_features()(grid).iloc[[-1]]

    models = _load_models()
    do_now = float(grid["do"].iloc[-1])
    temp_now = float(temp[-1][1])
    knots = [(0.0, do_now, 0.0)]
    for minutes in HORIZON_MIN:
        m = models[minutes]
        change = float(m["model"].predict(features[m["features"]])[0])
        knots.append((minutes * 60.0, min(20.0, max(0.0, do_now + change)), 2 * TEST_MAE[minutes]))

    points = []
    for k in range(1, int(horizon_s // step_s) + 1):
        dt = k * step_s
        for (t0, v0, b0), (t1, v1, b1) in zip(knots, knots[1:]):
            if dt <= t1:
                w = (dt - t0) / (t1 - t0)
                mean, band = v0 + w * (v1 - v0), b0 + w * (b1 - b0)
                break
        else:
            mean, band = knots[-1][1], knots[-1][2]
        points.append((now + dt, mg_l_to_pct(mean, temp_now),
                       mg_l_to_pct(max(0.0, mean - band), temp_now), mg_l_to_pct(mean + band, temp_now)))
    return points
