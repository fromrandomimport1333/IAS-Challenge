"""Train the dissolved oxygen (DO) forecast: one gradient boosting model per horizon.

Run from the folder that holds the IoTPond*.csv files:
    python train_forecast.py

What it does, in order:
 1. Reads every pond file and keeps time, DO, temperature and pH.
 2. Cleans the noisy sensors and puts every pond on a regular 5 minute grid.
 3. Builds features from the past only (recent DO values, trend, temperature, hour of day).
 4. For each horizon (30 min, 1 h, 3 h, 6 h) trains one model on the first 75 % of
    each pond's time and tests it on the last 25 % (the future it never saw).
 5. Compares it with three simple baselines. The model is only worth having if it beats them.
 6. Prints a table for the report and saves results, models and one plot.
"""
import glob
import os
import re

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

# ---- settings you may want to change -------------------------------------------
STEP = "5min"                 # grid size. 5 min smooths the 5 s noise but keeps fast drops.
STEPS_PER_HOUR = 12           # 60 / 5
HORIZONS = {"30 min": 6, "1 h": 12, "3 h": 36, "6 h": 72}   # name -> number of 5 min steps
TEST_SHARE = 0.25             # last quarter of each pond is the test period
LOW_DO = 5.0                  # mg/L. Alarm level used to check if the forecast warns in time.
MIN_DAYS = 2                  # skip ponds with less data than this: too short to learn from
OUT = "forecast_out"
# ---------------------------------------------------------------------------------


def find_col(df, word):
    """Column names differ a little between files, so we match on a key word."""
    for c in df.columns:
        if word.lower() in c.lower():
            return c
    return None


def load_pond(path):
    raw = pd.read_csv(path, low_memory=False)
    tcol, dcol = find_col(raw, "created"), find_col(raw, "oxygen")
    if tcol is None or dcol is None:
        print(f"  {path}: no time or oxygen column, skipped")
        return None
    df = pd.DataFrame()
    # The time looks like "2021-06-19 00:00:05 CET". We drop the zone letters:
    # all files use the same zone, so it does not change the order or the gaps.
    t = raw[tcol].astype(str).str.replace(r"\s+[A-Za-z]+$", "", regex=True)
    df["time"] = pd.to_datetime(t, errors="coerce")
    df["do"] = pd.to_numeric(raw[dcol], errors="coerce")
    tc, pc = find_col(raw, "temperature"), find_col(raw, "ph")
    df["temp"] = pd.to_numeric(raw[tc], errors="coerce") if tc else np.nan
    df["ph"] = pd.to_numeric(raw[pc], errors="coerce") if pc else np.nan
    df = df.dropna(subset=["time"]).sort_values("time")

    # Cleaning step 1: physically impossible values are sensor errors, not water events.
    # DO in water stays between 0 and about 20 mg/L; pond temperature between 5 and 40 C.
    df.loc[(df.do <= 0) | (df.do > 20), "do"] = np.nan
    df.loc[(df.temp < 5) | (df.temp > 40), "temp"] = np.nan
    df.loc[(df.ph < 3) | (df.ph > 11), "ph"] = np.nan

    # Cleaning step 2: put readings on a 5 minute grid using the MEDIAN.
    # The median ignores single spikes (like 15.8 between two 5.0 readings),
    # which a mean would let through.
    g = df.set_index("time")[["do", "temp", "ph"]].resample(STEP).median()

    # Cleaning step 3: fill short holes only (up to 30 min). Long holes stay empty,
    # because inventing hours of data would teach the model fake patterns.
    g = g.interpolate(limit=6, limit_area="inside")
    return g


def make_features(g):
    """Every feature uses the present and the past only. Using the future here would
    give great test scores that the real tank could never reproduce."""
    f = pd.DataFrame(index=g.index)
    do = g["do"]
    f["do"] = do
    for m in (1, 2, 3, 6, 12, 24, 36, 72):          # 5 min ... 6 h ago
        f[f"do_lag{m}"] = do.shift(m)
    for m in (1, 3, 6, 12):                          # how fast DO is moving
        f[f"do_diff{m}"] = do - do.shift(m)
    for w in (12, 72):                               # level and noise over 1 h and 6 h
        f[f"do_mean{w}"] = do.rolling(w, min_periods=w // 2).mean()
        f[f"do_std{w}"] = do.rolling(w, min_periods=w // 2).std()
    f["do_yday"] = do.shift(24 * STEPS_PER_HOUR)     # same time yesterday (daily cycle)
    f["temp"] = g["temp"]
    f["temp_diff12"] = g["temp"] - g["temp"].shift(12)
    f["ph"] = g["ph"]
    # Hour as a point on a circle, so 23:55 and 00:00 look close to the model.
    h = f.index.hour + f.index.minute / 60
    f["hour_sin"] = np.sin(2 * np.pi * h / 24)
    f["hour_cos"] = np.cos(2 * np.pi * h / 24)
    return f


def linear_trend(g, k):
    """Baseline: fit a straight line on the last hour and extend it k steps ahead."""
    do = g["do"]
    x = np.arange(12)
    xm = x - x.mean()
    # Slope of a least squares line over the last 12 points, done as one convolution
    # (much faster than looping over windows on hundreds of thousands of rows).
    kern = xm[::-1] / np.dot(xm, xm)
    slope = pd.Series(np.convolve(do.to_numpy(), kern, mode="full")[:len(do)], index=do.index)
    slope.iloc[:11] = np.nan
    return (do + slope * k).clip(0, 20)


def scores(y, p):
    ok = ~(np.isnan(y) | np.isnan(p))
    y, p = y[ok], p[ok]
    return mean_absolute_error(y, p), np.sqrt(mean_squared_error(y, p)), ok.sum()


def main():
    os.makedirs(OUT, exist_ok=True)
    files = sorted(glob.glob("*.csv"), key=lambda s: int(re.findall(r"\d+", s)[-1]))
    ponds = {}
    for path in files:
        g = load_pond(path)
        if g is None:
            continue
        span = (g.index[-1] - g.index[0]).total_seconds() / 86400
        valid = g["do"].notna().mean()
        print(f"  {path}: {span:.1f} days, {valid:.0%} of 5 min slots have DO")
        if span < MIN_DAYS:
            print("    too short, skipped")
            continue
        ponds[path] = g

    rows = []
    for name, k in HORIZONS.items():
        tr_X, tr_y, te = [], [], []
        for path, g in ponds.items():
            f = make_features(g)
            # We predict the CHANGE in DO, not the level. Trees cannot extrapolate
            # beyond levels seen in training; a change is easier to transfer between ponds.
            target = g["do"].shift(-k) - g["do"]
            cut = g.index[0] + (g.index[-1] - g.index[0]) * (1 - TEST_SHARE)
            # Gap of k steps between train and test so no training target peeks into test.
            train = (f.index < cut - pd.Timedelta(minutes=5 * k)) & target.notna() & f["do"].notna()
            test = (f.index >= cut) & target.notna() & f["do"].notna()
            tr_X.append(f[train]); tr_y.append(target[train])
            te.append(pd.DataFrame({
                "pond": path,
                "now": g["do"][test],
                "truth": g["do"].shift(-k)[test],
                "persistence": g["do"][test],
                "trend": linear_trend(g, k)[test],
                "yesterday": g["do"].shift(24 * STEPS_PER_HOUR - k)[test],
                **{c: f[c][test] for c in f.columns},
            }))
        X, y = pd.concat(tr_X), pd.concat(tr_y)
        T = pd.concat(te)
        print(f"\n[{name}] train rows {len(X):,}  test rows {len(T):,}")

        # HistGradientBoosting: fast on 100k+ rows and accepts missing values as they are.
        # The loss is absolute error so a few leftover sensor spikes do not dominate.
        model = HistGradientBoostingRegressor(
            loss="absolute_error", learning_rate=0.05, max_iter=600,
            max_leaf_nodes=31, min_samples_leaf=50, l2_regularization=1.0,
            early_stopping=True, validation_fraction=0.15, n_iter_no_change=30,
            random_state=0)
        model.fit(X, y)
        T["model"] = (T["now"] + model.predict(T[X.columns])).clip(0, 20)
        joblib.dump({"model": model, "features": list(X.columns), "steps": k},
                    os.path.join(OUT, f"forecast_{k*5}min.joblib"))

        truth = T["truth"].to_numpy()
        base_mae = scores(truth, T["persistence"].to_numpy())[0]
        for method in ("persistence", "yesterday", "trend", "model"):
            mae, rmse, n = scores(truth, T[method].to_numpy())
            # Early warning check: when DO really fell below LOW_DO at t+h,
            # did this method say so at time t? (recall), and how often was it a false alarm?
            ok = T[method].notna() & T["truth"].notna()
            real, said = T["truth"][ok] < LOW_DO, T[method][ok] < LOW_DO
            hit = (real & said).sum()
            rows.append({
                "horizon": name, "method": method, "MAE mg/L": round(mae, 3),
                "RMSE mg/L": round(rmse, 3),
                "gain vs persistence %": round(100 * (1 - mae / base_mae), 1),
                f"low DO recall": round(hit / max(real.sum(), 1), 3),
                f"low DO precision": round(hit / max(said.sum(), 1), 3),
                "test points": n})
        for r in rows[-4:]:
            print(f"  {r['method']:<12} MAE {r['MAE mg/L']:.3f}  RMSE {r['RMSE mg/L']:.3f}  "
                  f"gain {r['gain vs persistence %']:+.1f}%  low-DO recall {r['low DO recall']:.2f} "
                  f"precision {r['low DO precision']:.2f}")
        if name == "1 h":
            plot_df = T

    res = pd.DataFrame(rows)
    res.to_csv(os.path.join(OUT, "forecast_results.csv"), index=False)
    print("\n" + res.to_string(index=False))
    print(f"\nSaved: {OUT}/forecast_results.csv and one model per horizon in {OUT}/")

    # One picture for the report: 2 test days of one pond, truth vs 1 h forecast.
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        pond = plot_df["pond"].value_counts().index[0]
        d = plot_df[plot_df["pond"] == pond]
        d = d[d.index < d.index[0] + pd.Timedelta(days=2)]
        fig, ax = plt.subplots(figsize=(9, 3.2))
        ax.plot(d.index + pd.Timedelta(hours=1), d["truth"], color="#222", lw=1.2, label="measured DO")
        ax.plot(d.index + pd.Timedelta(hours=1), d["model"], color="#d1495b", lw=1.2, label="1 h forecast")
        ax.plot(d.index + pd.Timedelta(hours=1), d["persistence"], color="#999", lw=0.8, ls="--", label="persistence")
        ax.axhline(LOW_DO, color="#edae49", lw=0.8)
        ax.set_ylabel("DO (mg/L)"); ax.legend(frameon=False, fontsize=8); ax.set_title(f"{pond}, test period")
        fig.tight_layout(); fig.savefig(os.path.join(OUT, "forecast_1h.png"), dpi=200)
        print(f"Plot: {OUT}/forecast_1h.png")
    except ImportError:
        print("matplotlib not installed, no plot (pip install matplotlib if you want it)")


if __name__ == "__main__":
    main()
