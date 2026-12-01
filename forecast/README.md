# Oxygen forecast

`train_forecast.py` trains one gradient boosting model per horizon (30 min, 1 h, 3 h, 6 h) that predicts the dissolved oxygen (DO) of a tank from its recent past, and compares it with three simple baselines.

## Data

The open IoT fish pond dataset (Udanor et al., 2022, *Data in Brief*), on Kaggle as "Sensor Based Aquaponics Fish Pond Datasets": DO, temperature and pH every few seconds in catfish ponds. Put the `IoTPond*.csv` files in this folder. They are not stored in the repository.

## Run

```
python -m pip install pandas scikit-learn matplotlib joblib
python train_forecast.py
```

On Windows with Smart App Control, if a pandas file is blocked, install an older pandas: `python -m pip install "pandas<3" --force-reinstall`.

Outputs in `forecast_out/`: `forecast_results.csv` (the table below), one `.joblib` model per horizon, and `forecast_1h.png`.

## Results (last 25 % of each pond, never seen in training)

| Horizon | Persistence MAE | Linear trend MAE | Model MAE | Gain vs persistence | Low DO (< 5 mg/L) recall / precision |
|---|---|---|---|---|---|
| 30 min | 0.94 mg/L | 1.16 | **0.84** | **10.5 %** | 94 % / 93 % |
| 1 h | 1.08 | 1.60 | **0.99** | **8.1 %** | 92 % / 92 % |
| 3 h | 1.34 | 2.91 | 1.34 | 0 % | 87 % / 91 % |
| 6 h | 1.62 | 4.24 | 1.63 | 0 % | 82 % / 88 % |

The model is worth using up to 1 h. Beyond that it is no better than "DO stays the same" on these noisy freshwater ponds; the tank's own logs are needed for longer horizons.

## Use it in the server

`server/models/do_gbm.py` runs these models as a server plug-in. It converts the server's DO from % saturation to mg/L (oxygen solubility of seawater from temperature and salinity, Benson and Krause), puts the last 25 h on the same 5 min grid, builds the features with this script's `make_features()`, and converts the forecast back.

1. Copy the four `forecast_*.joblib` files from `forecast_out/` to `server/models/weights/`.
2. `python -m pip install -r server/requirements-model.txt`
3. In the server's `config.toml`: `model = "models.do_gbm:forecast"` under `[forecast]`, then restart.

With less than 1 h of DO it answers with the trend model. Settings: `AQUA_SALINITY_PSU` (default 37), `AQUA_TZ` (default Africa/Tunis), `AQUA_FORECAST_MODELS` (weights folder). Tests: `server/tests/test_do_gbm.py`.

Still to do: train on N1's own logs. These models learned freshwater catfish ponds.
