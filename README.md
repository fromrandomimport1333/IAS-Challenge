# Connected Nursery Tank

A connected juvenile nursery tank for sea bream and sea bass, built for the TSYP14 IAS Technical Challenge, with tank N1 of Aquaculture Tunisienne as the use case.

## What it does

Today the water of a nursery tank is read by hand every 2 hours, and fish are fed on a fixed plan. An oxygen drop can stay unseen for up to 2 hours, and a few such hours can kill a whole batch.

This system:

- **Watches the water every 60 s**: dissolved oxygen (DO), temperature and pH, from a sensor node on the tank.
- **Warns early**: alerts with the time left before the critical limit, escalation if nobody reacts, and a forecast of DO.
- **Stays safe without software**: the node keeps its own fail-safe limits if the network or the server goes down.
- **Feeds by appetite**: a camera scores feeding activity after each feeder pulse and says stop when the fish stop eating.
- **Keeps one history per batch** that the staff see in a phone app.

## Architecture

```
 Tank N1                Gateway                 Server (laptop)            Staff
 ESP32-S3 node  --MQTT-->  Mosquitto broker  -->  FastAPI + SQLite   --HTTP-->  Flutter app
 DO, temp, pH,             (Raspberry Pi)         alerts, forecast,            live values,
 valves, feeder                                   feeding gate, commands       alerts, meals
                    Pi 5 vision unit --MQTT--^
                    camera: feeding intensity, uneaten pellets
```

Commands go back down the same path, and the node only accepts them within its own limits.

## Repository

| Folder | Part | State |
|---|---|---|
| `server/` | Server v2: ingest, limits and alerts with escalation, node and broker supervision, 6 h DO projection, feeding gate in shadow mode, two-step commands, HTTP API, Telegram | Running; 73 tests pass |
| `app/` | Flutter staff app: Live, Feeding and Forecast tabs, alerts with acknowledgment, viewer and operator roles | Runs on a phone with the server |
| `firmware/` | ESP32-S3 node firmware v1: 60 s cycle, value checks, valve time cap, watchdog, relays off at boot | Builds clean; bench prototype |
| `server/tools/fake_node.py` | Simulated node and camera unit, with scenarios (oxygen drop, heat, low appetite, refused commands) | Running |
| `vision/clips/` | Feeding-intensity classifier on video clips, exported to ONNX for the Pi 5 | 78.3 % test accuracy; stop recall 96.6 % |
| `vision/pellets/` | Uneaten pellet detector, YOLO26s | Test mAP50 0.61; below the 8 out of 10 target |
| `forecast/` | DO forecast, gradient boosting per horizon | 10.5 % and 8.1 % better than persistence at 30 min and 1 h; no gain at 3 h and 6 h yet |
| `docs/` | Phase 2 report (PDF and its HTML source), UML and network diagrams | |

Each folder has its own README with the details.

## Quick start: the demo on one laptop

You need Python 3.11+ and Mosquitto. The commands below use two terminals.

**Windows (PowerShell)**
```
cd server
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
copy config.example.toml config.toml        # then set [mqtt] host = "localhost"
python -m aquaserver.manage add-user --email tech@example.com --name "Technician" --role operator
python -m aquaserver
```
In a second terminal, in `server`, with the venv active:
```
python tools/fake_node.py --host localhost
```

**Linux**
```
cd server
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp config.example.toml config.toml          # then set [mqtt] host = "localhost"
python -m aquaserver.manage add-user --email tech@example.com --name "Technician" --role operator
python -m aquaserver
```
Second terminal: `python tools/fake_node.py --host localhost`

Then run the app (see `app/README.md`) and log in with the server address, for example `http://localhost:8000` in Chrome.

Run the server tests: `python -m pip install -r requirements-dev.txt` then `python -m pytest`.

## Not in this repository

| What | Why | Where to get it |
|---|---|---|
| AV-FFIA feeding clips | Large, owned by their authors | Cui et al., arXiv:2309.05058, Zenodo record 11059975 |
| Pellet images | Large | The team's Roboflow export (YOLO format) |
| Fish pond sensor data | Owned by their authors | Kaggle, "Sensor Based Aquaponics Fish Pond Datasets" (Udanor et al., 2022) |
| Trained weights (`model.onnx`, `best.pt`, `forecast_*.joblib`) | Binary files | GitHub Releases of this repository |
| Flutter platform folders | Generated | `flutter create --project-name aqua_app .` in `app/` |
| Secrets (`config.toml`, `firmware/include/secrets.h`) | Private | Copy the example files and fill them in |

## Next steps

1. Connect the clip model on the Pi 5 to the server over MQTT, in place of the simulated camera.
2. Plug the forecast models into the server, with the unit conversion from % saturation to mg/L.
3. Install the real probes and actuators on the fishless test tank, then run in shadow mode on N1.

## License

MIT. See `LICENSE`.
