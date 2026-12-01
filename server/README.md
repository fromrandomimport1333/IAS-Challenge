# Nursery tank server (laptop), version 2

This server runs on a laptop. It takes the tank's data from the MQTT broker on Pi B, stores it, and gives it to the staff mobile app through an HTTP API. It also sends the app's confirmed commands (overrides and meals) back to the tank node.

```
ESP32 node  --MQTT-->  Pi B (Mosquitto)  <--MQTT--  this server (laptop)  <--HTTP--  mobile app
camera unit --MQTT-->
```

What it does:

- Stores every reading the node sends, in a SQLite file (`aqua.db`), with its 10-minute trend.
- Raises alerts: thresholds (warning or critical), forecasts that reach a critical limit soon, node offline, no link to the broker, sensor faults, refused or unanswered commands, appetite drops. A critical alert not acknowledged within 3 min escalates once; an alert clears after 10 min of good news. Telegram messages are optional.
- Forecasts DO and temperature up to 6 h ahead, with the time left before the critical limit. The built-in model is a straight-line trend; the team's gradient boosting model runs in its place with `model = "models.do_gbm:forecast"` (section 9).
- Runs the feeding gate (allow, reduce or suspend each meal), meals with a cap, the camera's judgment of each pulse, the meal plan, and the appetite.
- Sends commands confirmed in two steps (timed overrides of the O2 valve, air boost and heater; meals), waits for the node's answer, and logs everything.
- Handles logins with two roles: viewer (reads, acknowledges alerts) and operator (also sends commands).

`API.md` describes every endpoint for the app.

## 1. Install (once)

You need Python 3.11 or newer (check with `python --version`).

Windows (PowerShell), in the `server` folder:

```
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

`python -m pip` instead of `pip`: Smart App Control can block `pip.exe` itself. If PowerShell refuses to run the activation script, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then try again.

macOS or Linux:

```
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

In every new terminal, activate the environment again (the second line) before the commands below.

## 2. Configure

Copy `config.example.toml` to `config.toml`, then edit it. Values marked `[TO CONFIRM]` are placeholders until the farm and the biologist give the real ones.

- `[mqtt] host`: the address of Pi B, or `"localhost"` if Mosquitto runs on the laptop.
- `[mqtt] prefix`: must match the start of your ESP32's topics (default `hatchery/n1`).
- `[commands] actuators`: the actuators staff can switch on from the app, named as your ESP32 accepts them in `"valve"`. `[commands.labels]` gives the names shown in the app.
- `[thresholds.<field>]`: one table per reading you want alerts on, named exactly like the JSON field.
- `[forecast]` and `[feeding]`: see the comments in the file.

### Coming from version 1

Your `aqua.db` keeps working: the new tables and columns are added at start-up, users and data stay. Your old `config.toml` keeps working too, but it lists the old actuators (`water`, `oxygen`). For the new app, copy the `[commands]`, `[commands.labels]`, `[forecast]`, `[feeding]` and `[thresholds.do_pct]` parts of `config.example.toml` into it, and add `do_pct = "%"` under `[units]`.

## 3. What the node and the camera send and receive

Everything is under the prefix (`hatchery/n1/...`).

**Readings**, on `telemetry`, one JSON object each time:

```json
{"ts": 1795634962, "do_pct": 88.2, "temp_c": 21.0, "ph": 8.01, "mode": "auto",
 "actuators": {"o2_valve": false, "o2_emergency": false, "air_boost": false, "heater": true, "feeder": false},
 "fault": null}
```

- Every number becomes a reading named after its field. `ts` is optional (Unix time in seconds); without it, or if the node has no real clock yet, the server uses the time it received the message.
- `true`/`false` values inside an object (`"actuators"` or `"valves"`), or at the top level with an actuator's name (`"heater": true`), are the actuator states. Each message replaces the previous states.
- `mode` is optional: `auto` (the node regulates), `manual` (an override runs), `maintenance`, `safe`... It is shown in the app as it is.
- `"fault": ["temp_disconnected"]` opens a sensor-fault alert.

**Commands**, received on `cmd`. An override switches an actuator on for a set time, then the node goes back to its own regulation:

```json
{"id": "c-000007", "ts": 1795634970, "valve": "heater", "action": "open", "duration_s": 1800, "origin": "operator"}
{"id": "c-000008", "ts": 1795634980, "valve": "heater", "action": "close", "origin": "operator"}
```

The app says "on" and "off"; on MQTT they stay `open` and `close`. A meal and a stop:

```json
{"id": "c-000009", "ts": 1795635000, "valve": "feeder", "action": "meal", "meal_id": 12, "cap_g": 50.0, "pulse_g": 2.0, "camera": "shadow", "origin": "operator"}
{"id": "c-000010", "ts": 1795635040, "valve": "feeder", "action": "stop", "meal_id": 12, "origin": "operator"}
```

**Answers**, published by the node on `ack` with the same `id`:

```json
{"id": "c-000007", "ok": true, "result": "opened"}
{"id": "c-000008", "ok": false, "error": "interlock"}
{"id": "c-000007", "ok": true, "valve": "heater", "result": "auto_closed", "reason": "timer"}
```

The last one is sent when the duration runs out. Without an answer, the command ends as `no_ack` after 10 s. If your ESP32 has no clock, set `send_ts = false`. The node's own cap on durations must allow `max_duration_s` (the first firmware capped at 600 s).

**A meal**, reported by the node on `meal`:

```json
{"meal_id": 12, "event": "started", "pulses": 0, "delivered_g": 0, "camera": "ok"}
{"meal_id": 12, "event": "pulse", "pulses": 3, "delivered_g": 6.0}
{"meal_id": 12, "event": "ended", "pulses": 25, "delivered_g": 50.0, "reason": "cap_reached", "camera": "ok"}
```

`reason` is `fish_stopped` (the camera stopped it), `cap_reached` or `stopped` (by staff). `camera` is `down` when the camera unit did not answer; the node then feeds up to the cap.

**The camera's score of each pulse**, published by the camera unit on `vision`:

```json
{"meal_id": 12, "pulse": 3, "activity": 0.62, "baseline": 0.21, "pellets": 4, "stop": false}
```

`baseline` is the activity before the meal; `stop` is `true` when the fish stopped eating or pellets are left. With `camera: "active"` in the meal command, the node stops the feeder at the first `stop`; with `"shadow"` (the PoC) it goes on to the cap and the server records where the camera would have stopped. The grams delivered by that pulse are the meal's appetite.

**Status** (recommended): after connecting, publish `online` (retained) on `status`, with `offline` as the Last Will.

## 4. Add the staff accounts

```
python -m aquaserver.manage add-user --email tech@example.com --name "Technician" --role operator
python -m aquaserver.manage add-user --email manager@example.com --name "Manager" --role viewer
python -m aquaserver.manage list-users
```

It asks for the password (at least 8 characters) without showing it. `set-password` and `set-role` change an existing account.

## 5. Run

```
python -m aquaserver
```

Open http://localhost:8000/docs: it lists every endpoint and lets you try them. Log in with `POST /api/login`, click "Authorize" and paste the token. Stop the server with Ctrl+C; the data stays in `aqua.db`.

## 6. Test without the ESP32 and the camera

In a second terminal, with the environment activated:

```
python tools/fake_node.py --host <Pi B address>
```

It plays the tank node and the camera unit: readings every 5 s (DO, temperature, pH), its own regulation (air boost then O2 valve for DO, heater for temperature), overrides, meals pulse after pulse, and the camera's score of each pulse. Scenarios:

| Option | What you see |
|---|---|
| `--speed 10` | the water changes 10 times faster (any scenario below goes faster) |
| `--do-drop-from 60` | an oxygen problem 60 s after start: DO falls despite air and O2, the forecast alert opens, the gate suspends meals, then the DO alerts open |
| `--do-drop-until 600` | the problem is fixed 600 s after start: DO recovers and the alerts clear |
| `--hot-from 30 --hot-until 300` | the room heats the water: a temperature alert opens, then clears |
| `--appetite-g 12` | the fish want about 12 g per meal: the camera says stop early |
| `--camera-down` | the camera unit does not answer: meals go to the cap |
| `--refuse heater` | commands for the heater are refused: an actuator-fault alert |
| `--pulse-every 2` | seconds between feeder pulses |

The forecast needs readings over 5 minutes before it shows anything. No Pi B at hand? Install Mosquitto on the laptop, set `host = "localhost"` in `config.toml`, and run the fake node with `--host localhost`.

### Watch the database live

In another terminal, in the `server` folder:

```
python tools/watch_db.py
```

It prints each new reading, the node going online or offline, and every new or changed alert, command and meal, as the server stores them. It only reads the database, so it is safe while the server runs.

### Nothing shows up in the app?

The server and the node (or the fake node) never talk to each other directly: both connect to the same broker. Check from the start of the chain:

1. **The fake node's window.** It must print `connected to <address>:1883` and then one `DO ... temp ... pH ...` line every 5 s. If it prints `cannot reach the broker`, its `--host` is wrong or Mosquitto is not running there. Without `--host`, it tries `localhost`, which only works if Mosquitto runs on the laptop.
2. **The server's window.** It must print `Connected to the broker at <address>:1883`, then `Live data is coming in`. `Cannot reach the broker` means `[mqtt] host` in `config.toml` is wrong or Mosquitto is not running there. `no live message ... for 60 s` means the server is connected but nothing arrives: the fake node uses another broker address, or another `--prefix`.
3. **Same broker on both sides.** The fake node's `--host` and `[mqtt] host` must be the same address, one the laptop can reach. Test it in PowerShell: `Test-NetConnection <address> -Port 1883` must answer `TcpTestSucceeded : True`. On Pi B, Mosquitto 2 only accepts connections from Pi B itself unless `listener 1883` and `allow_anonymous true` are in its configuration.
4. **The app.** The login works without the broker, because it only needs the server. `http://<laptop-ip>:8000/api/health` in a browser shows `"mqtt_connected": true` when the server reaches the broker.

What the node chip on the Live tab means:

| Chip | Meaning |
|---|---|
| Node online | the server heard the node in the last 3 min |
| Waiting for the node | the server just started, or just got the broker back, and has not heard the node yet (3 min grace) |
| No data from the node | the broker is fine, but nothing from the node for 3 min |
| Node offline | the node said so, or the broker passed on its Last Will |
| No link to the broker | the server cannot reach Mosquitto, so it cannot know how the node is; after 3 min a critical alert goes out (Telegram too). A stopped Mosquitto shows at once; a pulled cable or a powered-off Pi B within about 30 s |

## 7. Reach it from the phone

- **Same Wi-Fi as the laptop:** the app uses `http://<laptop-ip>:8000`. Find the address with `ipconfig` (Windows), `ipconfig getifaddr en0` (macOS) or `hostname -I` (Linux). On Windows, allow Python through the firewall on private networks when asked.
- **From anywhere:** install Tailscale on the laptop and run `tailscale funnel --bg 8000` (with `sudo` on Linux). The app then uses `https://<laptop-name>.<your-tailnet>.ts.net`. Only the API is published; the broker stays private.

The laptop must stay on, awake, and on the same network as Pi B. For the farm itself, the report's design moves this server to a cloud VPS.

## 8. Run the tests

```
python -m pip install -r requirements-dev.txt
python -m pytest
```

The end-to-end test starts a real Mosquitto, the simulated node and the server; it is skipped if the `mosquitto` program is not installed.

## 9. Plug in the team's forecast model

The built-in `trend` model draws a straight line through the last 15 min of readings (`history_min`; a 60 min window warned too late for a sudden oxygen failure, see `tests/test_forecast.py`): enough to build and test the app, not the report's forecasting model. To use your model, write a function in a file next to the `aquaserver` folder, for example `models/do_model.py`:

```python
def forecast(quantity, history, now, horizon_s, step_s):
    # history: [(time, value), ...], oldest first (the last history_min minutes)
    # return:  [(time, mean, low, high), ...] at now + step_s, now + 2 * step_s, ... up to now + horizon_s
    ...
```

Then set `model = "models.do_model:forecast"` in `[forecast]` and restart. If the function fails, the app shows the error in the forecast's note and nothing else stops. The time left before the critical limit, the forecast alert and the gate work the same with any model.

## How the code is organised

| File | Role |
|---|---|
| `aquaserver/config.py` | reads `config.toml` and checks it |
| `aquaserver/db.py` | the SQLite tables, and the upgrade of a version 1 database |
| `aquaserver/mqtt_link.py` | the connection to Pi B's broker |
| `aquaserver/ingest.py` | turns MQTT messages into readings, states, meals and camera scores |
| `aquaserver/alerts.py` | the alert rules |
| `aquaserver/commands.py` | two-step commands, overrides and the node's answers |
| `aquaserver/forecast.py` | forecasts, time to the limit, the plug-in model |
| `aquaserver/feeding.py` | the gate, meals, the plan, appetite |
| `aquaserver/auth.py` | accounts, passwords, login tokens |
| `aquaserver/notify.py` | optional Telegram messages |
| `aquaserver/queries.py` | the tank summary, the controls and the curves |
| `aquaserver/api.py` | the HTTP endpoints |
| `aquaserver/services.py` | builds and connects all of the above, and runs the time-based rules |
| `aquaserver/manage.py` | the account commands |
| `tools/fake_node.py` | the simulated node and camera unit |
| `tools/watch_db.py` | prints what the server stores, live |

## Not included

The team's forecast and anomaly models (the plug-in point is ready), the vision model itself (the camera unit's messages are defined above), starting planned meals automatically (MVP, after the biologist's approval), the batch register and age profiles, meal validation, push notifications inside the app (Telegram covers alerts for now), the siren and SMS.
