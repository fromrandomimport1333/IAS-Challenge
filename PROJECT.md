# Connected Nursery Tank: project guide

## How to start

### Prerequisites

| Part | Needs |
|---|---|
| Server (`server/`) | Python 3.11+, Mosquitto 2.x (`sudo apt install mosquitto` on Linux) |
| Staff app (`app/`) | Flutter 3.29+ |
| Node firmware (`firmware/`) | PlatformIO, an ESP32-S3 DevKitC-1 |
| Vision (`vision/`) | Python 3.11+, PyTorch + CUDA GPU for training; the Pi 5 needs only `numpy`, `opencv-python-headless`, `onnxruntime` |
| Forecast (`forecast/`) | Python 3.11+, `pandas scikit-learn matplotlib joblib` |
| Report (`docs/report/`) | TeX Live (`pdflatex`, `tikz`, `tabularx`, `booktabs`, `cite`); `IEEEtran.cls` v1.8b ships in the folder |

### Config (names only, never commit the values)

- `server/config.toml`: copy from `server/config.example.toml`. Key fields: `[mqtt] host` (Pi B address, or `"localhost"`), `[mqtt] prefix` (`hatchery/n1`), `[telegram] bot_token`, `chat_ids`.
- `firmware/include/secrets.h`: copy from `secrets_example.h` (Wi-Fi SSID and password, broker address).
- Datasets and trained weights are not in git (see `README.md`, "Not in this repository").

### Run the demo on one laptop (Linux)

```bash
cd server
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
cp config.example.toml config.toml        # set [mqtt] host = "localhost"
python -m aquaserver.manage add-user --email tech@example.com --name "Technician" --role operator
python -m aquaserver                      # API on http://localhost:8000 (docs at /docs)
```

Second terminal, in `server/` with the venv active:

```bash
python tools/fake_node.py --host localhost --speed 10 --do-drop-from 300 --do-drop-until 900
```

App: in `app/`, `flutter create --project-name aqua_app .`, then `git checkout -- lib test`, then `flutter pub add http shared_preferences fl_chart`, then `flutter run`. Log in with `http://localhost:8000` (Chrome), `http://10.0.2.2:8000` (Android emulator) or `http://<laptop-ip>:8000` (phone on the same Wi-Fi).

### Ports and URLs

| What | Default |
|---|---|
| Server HTTP API | `0.0.0.0:8000`, Swagger at `/docs`, health at `/api/health` |
| MQTT broker | `1883`, topics under `hatchery/n1/` |

### Test

```bash
cd server && python -m pip install -r requirements-dev.txt && python -m pytest   # 79 tests; end-to-end ones need mosquitto
cd app && flutter test
cd firmware && pio run                                                          # build for the ESP32-S3
```

### Build the report

```bash
make -C docs/report        # writes docs/TSYP14_Phase2_Report_Connected_Nursery_Tank.pdf
```

### Common problems

- **Nothing in the app:** the fake node and the server must use the same broker. Check `http://<laptop-ip>:8000/api/health` shows `"mqtt_connected": true`. More in `server/README.md`, section 6.
- **Mosquitto refuses remote connections:** Mosquitto 2 needs `listener 1883` and `allow_anonymous true` in its config.
- **Android blocks `http://`:** add `INTERNET` permission and `usesCleartextTraffic="true"` (see `app/README.md`).
- **End-to-end tests fail with "Cannot reach the broker" in a sandboxed shell:** Mosquitto may be blocked from reading its config in `/tmp`. Run the tests in a normal terminal.

## Briefing

**Pitch:** A connected nursery tank that forecasts oxygen drops, stays safe without software, and stops each meal when the fish stop eating.

**Problem, solution, who it's for:** In tank N1 at Aquaculture Tunisienne, juvenile sea bream and sea bass live at up to 20 kg/m³. Water is read by hand every 2 h and meals follow a fixed plan. That means an oxygen failure can go unnoticed for up to 2 h, and overfeeding is never checked. We built an ESP32-S3 node that measures every 60 s and regulates behind wired fail-safes, plus an MQTT broker. A server stores the history per batch, forecasts DO, escalates alerts and gates each meal. A Raspberry Pi 5 camera model scores feeding intensity, and the staff use a Flutter app. It's for hatchery and nursery operators and their biologists.

**My role and what I built:** _To fill._

**Tech stack:** ESP32-S3 (Arduino, PlatformIO), Mosquitto MQTT, Python (FastAPI, SQLite, paho-mqtt), Telegram bot, Flutter, PyTorch → ONNX Runtime on Raspberry Pi 5, scikit-learn gradient boosting, LaTeX.

**Key features and results:**
- 79 automated server tests, including end-to-end tests against a real Mosquitto broker.
- Broker loss is detected in under 1 s (stopped) and in 30.4 s (frozen link).
- The feeding-intensity model scores 78.3 % accuracy on unseen sessions and catches 96.6 % of stops (MobileNetV3, about 0.1 to 0.2 s per clip on a Pi 5, estimated).
- The DO forecast is 10.5 % better than persistence at 30 min and 8.1 % better at 1 h, with 94 % low-DO recall.
- Water readings go from at most 12 a day to 1,440.
- Priced parts cost about 1,680 USD, against 13,000 to 50,000 EUR of juveniles in one tank.

**Context:** IEEE IAS TSYP14 Technical Challenge. Phase 1 poster selected. Phase 2 report and pitch, 5–6 Dec 2026, Hammamet. Industrial partner: Aquaculture Tunisienne.

**Links:** Repo: _to add_ · Report: `docs/TSYP14_Phase2_Report_Connected_Nursery_Tank.pdf` · Slides: _to add_

**Resume bullets:**
- Designed an IoT monitoring and control system for an aquaculture nursery tank (ESP32-S3, MQTT, FastAPI, Flutter), raising water readings from 12 to 1,440 a day with fail-safe local regulation.
- Trained and deployed a video feeding-intensity classifier on a Raspberry Pi 5 via ONNX, reaching 96.6 % recall on meal-stop decisions for unseen sessions.
- Built a dissolved-oxygen forecaster with per-horizon gradient boosting, improving on persistence by 10.5 % at 30 min with 94 % low-oxygen recall.
