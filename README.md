<p align="center"><img src="docs/assets/banner.png" alt="Connected Nursery Tank: forecast oxygen, stay safe without software, stop each meal when the fish stop eating" width="760"></p>

<p align="center"><b>IEEE IAS TSYP14 Technical Challenge</b> · Focus areas <b>Resilient · Efficient &amp; Sustainable · Digitalised</b></p>

Tank N1 in the Aquaculture Tunisienne nursery holds 200 to 500 kg of juvenile sea bream and sea bass. Staff read the water by hand every 2 hours, so if the oxygen supply fails at 10:05, nobody sees it before the 12:00 round. In July 2024, one such failure killed about 200,000 juvenile fish on a Norwegian farm. Meals also follow a fixed plan, whether or not the fish are hungry. The Connected Nursery Tank watches the water every minute, warns before the oxygen limit is reached, and stops each meal when the fish stop eating.

**Software can only add safety.** The tank node regulates oxygen and heat on its own, behind wired fail-safes such as a normally open emergency O₂ valve. The server and the camera add forecasts and smarter meals, but if any of them fails, the fish stay protected.

<p align="center"><img src="docs/assets/architecture.png" alt="Architecture: the ESP32-S3 node and the Pi 5 camera talk MQTT to a Mosquitto broker; the server stores, forecasts and alerts; the Flutter app and Telegram reach the staff" width="760"></p>

## What it does
It covers one nursery tank at the juvenile stage. Larvae, broodstock and sea cages are out of scope.

| | Feature | Example |
|---|---|---|
| **F1** | Water read every 60 s (DO, temperature, pH), with value checks | 1,440 readings a day instead of at most 12 |
| **F2** | Alerts that give the time left, with escalation | "DO 89 %, falling 1 %/min: critical limit in about 29 min". Unacknowledged after 3 min, it escalates on Telegram |
| **F3** | DO forecast up to 6 h ahead | Gradient boosting beats "DO stays the same" by 10.5 % at 30 min |
| **F4** | Feeding gate before each meal | DO low or a critical alert active: the meal is reduced or suspended |
| **F5** | Camera stops the meal | The Pi 5 model scores each feeder pulse. "Stop" comes when activity falls to none or weak |
| **F6** | Two-step commands from the app | An operator prepares "O₂ valve on 10 min", reads the summary and confirms. The node may refuse it |
| **F7** | Self-supervision | A stopped broker shows "No link to the broker" in under 1 s. A pulled cable is detected in 30.4 s |

## How it works
<p align="center"><img src="docs/assets/app-screens.jpg" alt="The staff app on a phone: Live tab with DO 88.3 % and node online; Feeding tab with a meal where the camera stopped at pulse 17 (34 g) in shadow mode; Forecast tab warning that DO reaches 80 % in about 4 h 28 min; Alerts screen with a critical Node offline alert to acknowledge" width="760"></p>
<p align="center"><sub>The staff app on a phone, with the simulated tank: Live, a meal judged by the camera, the DO forecast with the time left, and a critical alert.</sub></p>

<p align="center"><img src="docs/diagrams/poc_network.png" alt="Farm network: the ESP32-S3 node and Pi A publish to the Pi B broker; the phone reaches Pi A's API through a Tailscale HTTPS address; alerts go out through Telegram; nothing on the Internet can open a connection into the farm" width="760"></p>

The network plan above puts the server and camera on a Raspberry Pi (Pi A), reached from anywhere through Tailscale. For the bench demo, the server runs on a laptop instead.

- **Tank node** (`firmware/`, C++ on ESP32-S3, PlatformIO): reads the probes every 60 s, regulates air, then O₂, then heat, drives the feeder pulse by pulse, and refuses unsafe or stale commands. A watchdog runs and the relays are off at boot.
- **Broker** (Mosquitto on a Raspberry Pi, "Pi B"): every message goes through it, under `hatchery/n1/`. Its Last Will reports a silent node.
- **Server** (`server/`, Python, FastAPI + SQLite + paho-mqtt): keeps one history per batch and runs limits, alerts with escalation, the forecast, the feeding gate, meals and two-step commands. It serves the HTTP API and sends Telegram alerts. `server/API.md` lists every endpoint.
- **Simulated tank** (`server/tools/fake_node.py`): plays the node and the camera, with scenarios, until the real probes are installed.
- **Staff app** (`app/`, Flutter): Live, Feeding and Forecast tabs, plus alerts with acknowledgment. It has viewer and operator roles.
- **Vision** (`vision/`, PyTorch → ONNX Runtime on a Raspberry Pi 5): a feeding-intensity classifier on 2 s clips, plus an uneaten-pellet detector (YOLO26s, in progress).
- **Forecast** (`forecast/`, scikit-learn): one gradient boosting model per horizon (30 min, 1 h, 3 h, 6 h). The server runs it through `server/models/do_gbm.py` (`model = "models.do_gbm:forecast"`, weights in `server/models/weights/`); the 15-min trend stays the default and the fallback.

| Rule | When | Result |
|---|---|---|
| Escalation | A critical alert is not acknowledged within 3 min | Escalates once, including to the Telegram escalation chats |
| All clear | The value has been back in range for 10 min | The alert clears |
| Node silent | No message from the node for 3 min | "Node offline" alert, or "No link to the broker" if that is the cause |
| Feeding gate | DO below the reduce or suspend limit, or a critical alert is active | The meal is reduced or suspended |
| Command window | The operator doesn't confirm within 60 s | The command expires |
| Node answer | No acknowledgment within 10 s | The command ends as `no_ack` |
| Shadow mode (PoC) | The camera says stop | Recorded, not applied: the feeder goes on to the cap |

## Run it
Needs Python 3.11+, [Mosquitto](https://mosquitto.org/) 2.x and [Flutter](https://flutter.dev/) 3.29+. Firmware needs [PlatformIO](https://platformio.org/). The demo runs on one laptop.

```bash
git clone https://github.com/fromrandomimport1333/IAS-Challenge && cd IAS-Challenge/server
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
cp config.example.toml config.toml        # set [mqtt] host = "localhost"; Telegram stays off while bot_token is empty
python -m aquaserver.manage add-user --email tech@example.com --name "Technician" --role operator
python -m aquaserver                      # API :8000 (docs at /docs) · Mosquitto :1883
```

In a second terminal, in `server/` with the venv active:

```bash
python tools/fake_node.py --host localhost --speed 10 --do-drop-from 300 --do-drop-until 900
```

Then start the app. In `app/`, run `flutter create --project-name aqua_app .`, then `git checkout -- lib test`, then `flutter pub add http shared_preferences fl_chart`, then `flutter run`. Log in at `http://localhost:8000` (Chrome), `http://10.0.2.2:8000` (Android emulator) or `http://<laptop-ip>:8000` (a phone on the same Wi-Fi). On Windows, use `py -m venv .venv` and `.venv\Scripts\Activate.ps1`.

**Telegram alerts:** set `bot_token` and `chat_ids` in `[telegram]` of `config.toml`.

**Try it:** with the command above, the simulated tank loses oxygen 5 minutes after start, at 10× speed. You should see four things in order:
1. On the Forecast tab, the alert shows "Critical limit in about … min".
2. On the Feeding tab, the gate switches to *suspended*.
3. The DO alerts open, and escalate if you don't acknowledge them.
4. After the drop ends (15 min), DO recovers and the alerts clear.

All data comes from the simulator. No real farm data is in the repository.

## Tests and evaluation
```bash
cd server && python -m pip install -r requirements-dev.txt && python -m pytest   # 79 tests: alert, feeding, forecast, API rules + end-to-end with a real Mosquitto
cd app && flutter test                                                          # 2 widget tests against a fake server
sh firmware/extras/host_tests/run_tests.sh                                      # firmware logic on a PC against mocks (boot, commands, hard cap, broker loss, ...)
cd vision/clips && python train_clips.py --cache cache --arch frames            # trains, then tests on held-out sessions
cd forecast && python train_forecast.py                                         # trains, then tests on the last 25 % of each pond
```
- Vision is tested on 718 clips from **sessions never seen in training** (split by session, not by clip). Forecasts are tested on the **last 25 % of each pond in time**, so the models never see the future.

| Model | Test result |
|---|---|
| Feeding intensity, MobileNetV3 (kept) | 78.3 % accuracy (chance 25 %); stop precision 81.5 %, stop recall 96.6 % |
| Feeding intensity, R(2+1)D-18 | 73.0 %; stop precision 76.7 %, recall 92.0 % |
| Uneaten pellets, YOLO26s | precision 0.62, recall 0.61, mAP50 0.61 (target: 8 pellets out of 10, not reached yet) |
| DO forecast, 30 min / 1 h | MAE 0.84 / 0.99 mg/L, 10.5 % / 8.1 % better than persistence; low-DO recall 94 % / 92 % |
| DO forecast, 3 h / 6 h | No gain over persistence yet; needs N1's own logs |
| Server trend, sudden O₂ failure (simulated tank, real speed) | Forecast alert 10.3 min before DO < 60 % with the 15-min window; none with a 60-min window (`server/tests/test_forecast.py`) |

Full method and results are in the [Phase 2 report](docs/TSYP14_Phase2_Report_Connected_Nursery_Tank.pdf), Sections VI and VII. Not validated yet: the real probes and actuators, alert delivery time, the Pi 5 time per clip (team estimate: 0.1 to 0.2 s), and anything with live fish.

## Repository
| Folder | What it is |
|---|---|
| [`server/`](server/README.md) | Server v2, simulated tank (`tools/fake_node.py`), tests |
| [`app/`](app/README.md) | Flutter staff app (only `lib/` and `test/`; Flutter generates the rest) |
| [`firmware/`](firmware/WALKTHROUGH.md) | ESP32-S3 node firmware v1 and its PC tests |
| [`vision/`](vision/README.md) | Feeding-intensity clips (`clips/`) and uneaten pellets (`pellets/`) |
| [`forecast/`](forecast/README.md) | DO forecast training and evaluation |
| [`docs/`](docs/) | Phase 2 report (PDF; IEEE LaTeX source in `docs/report/`, `make -C docs/report`), UML and network diagrams, README images and phone screenshots (`docs/assets/`, `docs/assets/app/`) |
| [`PROJECT.md`](PROJECT.md) | Start guide and project briefing |

Not stored here: the datasets (see Disclosures), trained weights (`model.onnx`, `best.pt`, `forecast_*.joblib`, for GitHub Releases), Flutter platform folders, and secrets (`server/config.toml`, `firmware/include/secrets.h`; copy the example files).

## Our contribution
**Built by us:**
- AS-IS mapping with the farm, and the design: bottlenecks, Pugh comparison, fail-safe architecture.
- The node firmware and its PC test harness.
- The whole server: alert, escalation, forecast, feeding-gate and command logic, and the API.
- The simulated tank, the Flutter app, the vision and forecast training pipelines, and the report.

**Reused:**
- Pretrained network weights (ImageNet, Kinetics-400, COCO).
- Two public datasets.
- Mosquitto, and the libraries listed below.

## Disclosures
| Type | Name | Link | How we use it |
|---|---|---|---|
| Model | MobileNetV3-Large, ImageNet weights (torchvision, BSD-3-Clause) | [pytorch.org/vision](https://pytorch.org/vision/stable/models.html) | Starting point of the kept feeding-intensity model |
| Model | R(2+1)D-18, Kinetics-400 weights (torchvision, BSD-3-Clause) | [pytorch.org/vision](https://pytorch.org/vision/stable/models.html) | Compared 3D feeding-intensity model |
| Model | YOLO26s, COCO weights (Ultralytics, AGPL-3.0) | [ultralytics.com](https://docs.ultralytics.com/) | Starting point of the pellet detector |
| Dataset | AV-FFIA, video part (license: see the Zenodo record) | [Zenodo 11059975](https://zenodo.org/records/11059975), [arXiv:2309.05058](https://arxiv.org/abs/2309.05058) | Training and testing the feeding-intensity model |
| Dataset | IoT fish pond dataset, Udanor et al. 2022 (license: see the Kaggle page) | Kaggle, "Sensor Based Aquaponics Fish Pond Datasets" | Training and testing the DO forecast |
| Dataset | Uneaten pellet images (team's Roboflow export) | not public | Training the pellet detector |
| API | Telegram Bot API | [core.telegram.org/bots/api](https://core.telegram.org/bots/api) | Alerts and escalation to staff |
| Broker | Eclipse Mosquitto (EPL-2.0 / EDL-1.0) | [mosquitto.org](https://mosquitto.org/) | MQTT broker on Pi B and in the end-to-end tests |
| Library | FastAPI (MIT), Uvicorn (BSD-3-Clause), paho-mqtt (EPL-2.0 / EDL-1.0), pytest, httpx | `server/requirements*.txt` | Server, MQTT client, tests |
| Library | PyTorch, torchvision (BSD-3-Clause), ONNX Runtime (MIT), OpenCV (Apache-2.0), Ultralytics (AGPL-3.0) | `vision/README.md` | Vision training and inference on the Pi 5 |
| Library | pandas, scikit-learn (BSD-3-Clause), matplotlib, joblib | `forecast/README.md` | Forecast training |
| Library | Flutter (BSD-3-Clause), http, shared_preferences, fl_chart | `app/README.md` | Staff app |
| Library | Arduino-ESP32, PubSubClient, OneWire, DallasTemperature, ArduinoJson | `firmware/platformio.ini` | Node firmware |

YOLO26 and Ultralytics are AGPL-3.0, which is stricter than this repository's MIT license. The pellet scripts only call them; check the AGPL terms before you distribute a product that bundles them.

## License
Built for the IEEE IAS TSYP14 Technical Challenge, with the industrial partner Aquaculture Tunisienne. MIT (see [`LICENSE`](LICENSE)).
