"""The team's DO model as a plug-in (models/do_gbm.py), with small stand-in models trained here on a
synthetic daily DO cycle, saved in the same format as forecast/train_forecast.py. The real weights are
not in git; these tests check the plumbing: units, features, horizons, band, fallback."""

import math

import pytest
from conftest import CaptureNotifier, FakeLink, make_config, send

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
joblib = pytest.importorskip("joblib")
ensemble = pytest.importorskip("sklearn.ensemble")

from aquaserver.services import build_services  # noqa: E402
from models import do_gbm  # noqa: E402

NOW = 1_795_000_000.0


def test_oxygen_solubility_matches_the_tables():
    assert do_gbm.saturation_mg_l(20, 0) == pytest.approx(9.09, abs=0.01)    # fresh water, 20 C
    assert do_gbm.saturation_mg_l(20, 35) == pytest.approx(7.38, abs=0.03)   # seawater, 20 C
    assert do_gbm.mg_l_to_pct(do_gbm.pct_to_mg_l(88.0, 21.0), 21.0) == pytest.approx(88.0)


@pytest.fixture
def stand_in_models(tmp_path, monkeypatch):
    """One small model per horizon, trained like the real ones (change in DO, same features)."""
    make_features = do_gbm._make_features()
    index = pd.date_range("2026-01-01", periods=12 * 24 * 6, freq="5min")     # 6 days
    hours = index.hour + index.minute / 60
    rng = np.random.default_rng(0)
    grid = pd.DataFrame({"do": 7.0 + 0.8 * np.sin(2 * np.pi * (hours - 9) / 24) + rng.normal(0, 0.05, len(index)),
                         "temp": 21.0 + 0.5 * np.sin(2 * np.pi * (hours - 14) / 24), "ph": 8.0}, index=index)
    features = make_features(grid)
    for minutes in do_gbm.HORIZON_MIN:
        k = minutes // 5
        target = grid["do"].shift(-k) - grid["do"]
        ok = target.notna() & features["do"].notna()
        model = ensemble.HistGradientBoostingRegressor(max_iter=40, random_state=0)
        model.fit(features[ok], target[ok])
        joblib.dump({"model": model, "features": list(features.columns), "steps": k},
                    tmp_path / f"forecast_{minutes}min.joblib")
    monkeypatch.setattr(do_gbm, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(do_gbm, "_models", None)
    return tmp_path


def server_with_history(tmp_path, clock, hours, step_s=300):
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = make_config(tmp_path)
    cfg.forecast.model = "models.do_gbm:forecast"
    s = build_services(cfg, link=FakeLink(), notifier=CaptureNotifier(), now=clock)
    n = int(hours * 3600 / step_s)
    for i in range(n + 1):                                    # one reading every step_s up to now
        ts = clock() - (n - i) * step_s
        send(s, "telemetry", {"ts": ts, "do_pct": 88.0 - 0.004 * (i * step_s / 60), "temp_c": 21.0, "ph": 8.0})
    return s


def test_model_gives_a_six_hour_forecast_in_percent(tmp_path, clock, stand_in_models):
    s = server_with_history(tmp_path / "srv", clock, hours=26)
    r = s.forecast.get("do_pct")
    assert r["model"] == "models.do_gbm:forecast" and r["note"] is None
    assert len(r["forecast"]) == 36                                     # 6 h in 10-min steps
    assert [p[0] for p in r["forecast"]] == [clock() + 600 * k for k in range(1, 37)]
    for _, mean, low, high in r["forecast"]:
        assert low <= mean <= high and 40 < mean < 130                 # % saturation, not mg/L
    _, mean, low, high = r["forecast"][2]                               # 30 min: band = 2 x 0.84 mg/L
    assert (high - low) / 2 == pytest.approx(do_gbm.mg_l_to_pct(2 * 0.84, 21.0), rel=0.01)
    s.db.close()


def test_short_history_falls_back_to_the_trend(tmp_path, clock, stand_in_models):
    s = server_with_history(tmp_path / "srv", clock, hours=0.5, step_s=60)
    r = s.forecast.get("do_pct")
    assert r["note"] is None and len(r["forecast"]) == 36             # the trend answered
    now_value = 88.0 - 0.004 * 30
    assert r["forecast"][0][1] == pytest.approx(now_value - 0.04, abs=0.01)   # the line goes on falling
    s.db.close()


def test_missing_weights_say_so(tmp_path, clock, monkeypatch):
    monkeypatch.setattr(do_gbm, "MODEL_DIR", tmp_path / "empty")
    monkeypatch.setattr(do_gbm, "_models", None)
    s = server_with_history(tmp_path / "srv", clock, hours=2)
    r = s.forecast.get("do_pct")
    assert r["forecast"] == [] and "forecast_30min.joblib not found" in r["note"]
    s.db.close()
