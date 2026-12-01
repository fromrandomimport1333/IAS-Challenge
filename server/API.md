# API for the mobile app (server version 2)

Base address:

- same Wi-Fi as the laptop: `http://<laptop-ip>:8000`
- from anywhere, through Tailscale Funnel: `https://<laptop-name>.<your-tailnet>.ts.net`

An interactive version of this page is at `/docs` on the server. The JSON examples below come from runs with the simulated node, shortened.

## Basics

- JSON in, JSON out, in UTF-8 ("°C"). In Dart, decode `response.bodyBytes` with `utf8.decode`: `response.body` would read it as Latin-1, because the server does not name the charset.
- Log in once with `POST /api/login`, keep the token, and send it on every other call:
  `Authorization: Bearer <token>`. A token lasts 12 h. A `401` answer means: log in again.
- Times are Unix timestamps in seconds (UTC). Dart: `DateTime.fromMillisecondsSinceEpoch((ts * 1000).round())`.
- Errors come as `{"detail": "a message you can show"}` with these statuses:

| Status | Meaning |
|---|---|
| 400 | the request breaks a rule (unknown actuator, duration too long, cap too big...) |
| 401 | not logged in, or the session expired |
| 403 | the role does not allow it (a viewer sending a command) |
| 404 | no such alert, command or forecast |
| 409 | wrong state (already confirmed, time to confirm passed, feeding suspended, a meal already running...) |
| 422 | a field is missing or has the wrong type (`detail` is then a list; show its first `msg`) |

- Roles: a **viewer** reads and acknowledges alerts. An **operator** can also send commands, start, stop or skip meals, and record the real cause of an alert.

## Keeping the screen up to date

The app asks; the server never pushes. The app does this:

| What | Call | How often |
|---|---|---|
| bell, red banner, Live tab | `GET /api/tank` | every 5 s, on every tab |
| Live tab overrides | `GET /api/controls` | every 5 s while the Live tab is shown |
| Feeding tab | `GET /api/feeding` (and `GET /api/meals` when a meal starts or ends) | every 3 s while shown |
| Forecast tab | `GET /api/forecast` | every 60 s while shown (the server recomputes once a minute) |
| Alerts screen | `GET /api/alerts` | every 5 s while open |

## Session

### `GET /api/health` (no login)

```json
{"ok": true, "mqtt_connected": true, "server_time": 1795634962.4}
```

`mqtt_connected: false` means the server cannot reach the broker on Pi B: data is not coming in and commands will fail.

### `POST /api/login`

```json
{"email": "op@example.com", "password": "********"}
```

```json
{
  "token": "MPVpRQCqEpeqvk3ShvbrvG9yDuAs9DGBL93hu3pGAwU",
  "expires_at": 1795677662.3,
  "user": {"id": 1, "email": "op@example.com", "name": "Operator One", "role": "operator"}
}
```

Wrong email or password: `401 {"detail": "Wrong email or password."}`

### `POST /api/logout`

Ends the session. Answers `204` with no body.

### `GET /api/me`

```json
{"id": 1, "email": "op@example.com", "name": "Operator One", "role": "operator"}
```

## The tank

### `GET /api/tank`

Everything the Live tab, the bell and the banner need, in one call.

```json
{
  "tank": {"id": "n1", "name": "Nursery tank N1"},
  "node": {"online": true, "state": "online", "status": "online", "last_seen": 1795634962.4,
           "info": {"fw": "fake-node 2.0", "actuators": ["o2_valve", "o2_emergency", "air_boost", "heater", "feeder"]}},
  "broker": {"connected": true, "since": 1795634410.2},
  "mode": "manual",
  "readings": {
    "do_pct": {"value": 60.6, "unit": "%", "ts": 1795634962.0, "level": "warning",
               "thresholds": {"low_warning": 80.0, "high_warning": null, "low_critical": 60.0, "high_critical": null},
               "change_10min": -14.2},
    "ph": {"value": 7.99, "unit": "", "ts": 1795634962.0, "level": "ok", "thresholds": null, "change_10min": 0.01},
    "temp_c": {"value": 22.07, "unit": "°C", "ts": 1795634962.0, "level": "ok",
               "thresholds": {"low_warning": 15.0, "high_warning": 28.0, "low_critical": 12.0, "high_critical": 32.0},
               "change_10min": 0.6}
  },
  "actuators": {"o2_valve": true, "o2_emergency": false, "air_boost": true, "heater": true, "feeder": false},
  "labels": {"o2_valve": "O2 valve", "o2_emergency": "O2 emergency valve", "air_boost": "Air boost", "heater": "Heater", "feeder": "Feeder"},
  "active_alerts": 2,
  "active_critical": 0,
  "critical_alerts": [],
  "server_time": 1795634962.4
}
```

- `node.state` is what the server can say about the node now (`node.online` is `true` only for `online`):

  | `state` | Meaning |
  |---|---|
  | `online` | heard in the last 3 min (`silence_after_s`) |
  | `waiting` | the server just started, or just got the broker back, and has not heard the node yet; after 3 min without data it becomes `silent` |
  | `silent` | no data for more than 3 min (a `node_offline` alert opens) |
  | `offline` | the node said so, or the broker passed on its Last Will (a `node_offline` alert opens) |
  | `no_broker` | the server has no link to the broker, so it cannot know; after 3 min a `broker_offline` alert opens |

- `node.status` is the node's last status message (`online`, `offline` or `unknown`), kept for reference. It goes stale when the broker is away: use `state`.
- `broker.connected` is the server's own link to the broker; `broker.since` is when it last went up or down. A stopped Mosquitto shows at once; a pulled cable or a powered-off Pi B within about 30 s.
- `mode` is what the node reports (`auto`, `manual`, `maintenance`, `safe`...), or `null`.
- `level` is `ok`, `warning` or `critical`: colour each value with it.
- `change_10min` is how much the value moved in about 10 minutes (`null` until there is a reading from then).
- `critical_alerts`: up to 3 active critical alerts, newest first, in the same form as `GET /api/alerts`. Show the first one in the red banner.

### `GET /api/readings?quantity=do_pct&minutes=360&max_points=300`

```json
{"quantity": "do_pct", "unit": "%", "points": [[1795634456.0, 87.9], [1795634461.0, 87.9]]}
```

- `points` are `[time, value]`, oldest first.
- `minutes` goes from 1 to 10080 (7 days). Over long periods, the points are averaged so there are at most `max_points` (10 to 5000, default 500).

### `GET /api/forecast?quantity=do_pct`

For the quantities listed in `[forecast] quantities` (`404` otherwise).

```json
{
  "quantity": "do_pct", "unit": "%", "generated_at": 1795634939.0, "model": "trend",
  "horizon_h": 6, "step_min": 10,
  "thresholds": {"low_warning": 80.0, "high_warning": null, "low_critical": 60.0, "high_critical": null},
  "now": {"value": 72.0, "ts": 1795634937.0, "level": "warning"},
  "history": [[1795634456.0, 87.9], [1795634937.0, 72.0]],
  "forecast": [[1795635539.0, 62.0, 60.1, 63.9], [1795636139.0, 52.0, 49.6, 54.4]],
  "crossing": {"level": "critical", "side": "below", "limit": 60.0, "at": 1795635659.0, "in_min": 12.0},
  "note": null
}
```

- `history`: the measured values of the last `horizon_h` hours. `forecast`: `[time, mean, low, high]` every `step_min` minutes up to `horizon_h` hours ahead; `low` and `high` bound the likely values (95 %).
- `crossing`: the first limit the forecast goes past, critical limits first; `in_min` is the time left (the report's severity). `null` when no limit is reached within the horizon. A limit already passed now is not counted: the threshold alert covers it.
- `note`: why there is no forecast ("No recent reading", "Not enough recent data: ...", a model error), or `null`. The forecast needs readings over at least 5 minutes.

## Alerts

### `GET /api/alerts?active=true&limit=50`

`active=true`: active alerts only. `active=false`: cleared alerts only. Leave it out for all. Newest first.

```json
[
  {
    "id": 2, "kind": "forecast", "quantity": "do_pct", "level": "warning",
    "message": "do_pct forecast: the critical limit of 60 % in about 12 min (now 72 %).",
    "value": null, "active": true,
    "opened_at": 1795634698.9, "raised_at": null,
    "acknowledged_at": null, "acknowledged_by": null,
    "escalated_at": null, "in_range_since": null, "cleared_at": null,
    "cause": null, "cause_by": null, "cause_at": null
  }
]
```

| Field | Meaning |
|---|---|
| `kind` | `threshold` (a value out of range), `forecast` (a critical limit forecast within 30 min), `node_offline`, `broker_offline` (the server has had no link to the broker for 3 min), `sensor_fault`, `actuator_fault` (the node refused a command or did not answer), `appetite` (a meal well below the recent average) |
| `quantity` | the reading or actuator concerned, or `null` |
| `level` | `warning` or `critical`; it can rise while the alert is active, never fall |
| `raised_at` | when a warning became critical: it then needs a new acknowledgment |
| `escalated_at` | set when a critical alert was not acknowledged within 3 min (warnings do not escalate) |
| `in_range_since` | the good news started then; the alert clears after 10 min (thresholds and forecasts) |
| `cleared_at` | when the alert ended; `active` is then `false` |

An `actuator_fault` clears when the node next carries out a command on that actuator; an `appetite` alert clears after a normal meal.

### `POST /api/alerts/{id}/acknowledge` (any user)

No body. Records who acknowledged and when, and stops the escalation. Returns the alert.

### `POST /api/alerts/{id}/cause` (operator)

```json
{"cause": "sensor_fault"}
```

`cause` is one of `real`, `false`, `sensor_fault`, `actuator_fault`. Returns the alert.

## Overrides (Live tab)

### `GET /api/controls`

The actuators staff can switch, their state and the override running, if any.

```json
{
  "actuators": [
    {"name": "o2_valve", "label": "O2 valve", "on": true, "override_until": null, "last_command": null},
    {"name": "heater", "label": "Heater", "on": true, "override_until": 1795635082.3,
     "last_command": {"id": "c-000002", "summary": "Heater ON for 10 min on Nursery tank N1", "status": "executed", "...": "..."}}
  ],
  "max_duration_s": 3600, "confirm_window_s": 60, "mode": "manual", "server_time": 1795634962.4
}
```

- `on`: as the node last reported it (`null` before its first report).
- `override_until`: end of the manual override; `null` means the node regulates by itself.

### Commands in two steps

#### 1. `POST /api/commands` (operator): prepare

```json
{"actuator": "heater", "action": "on", "duration_s": 1800, "reason": "water too cold"}
```

- `action` is `on` or `off` (`open` and `close` work too).
- `duration_s` is required for `on` (1 to `max_duration_s`): the node switches it off by itself after that time. Leave it out for `off`.
- `reason` is optional (up to 200 characters).

The server checks the request but sends nothing yet:

```json
{
  "id": "c-000002", "actuator": "heater", "label": "Heater", "action": "open", "duration_s": 1800, "params": null,
  "reason": "water too cold", "summary": "Heater ON for 30 min on Nursery tank N1",
  "status": "pending_confirmation", "result": null, "user": "Operator One",
  "created_at": 1795634482.3, "confirm_before": 1795634542.3,
  "sent_at": null, "answered_at": null, "closed_at": null
}
```

Show `summary` in the confirmation dialog: it is exactly what will be sent.

#### 2. `POST /api/commands/{id}/confirm` (same operator, before `confirm_before`)

No body. The server sends the command to the node and waits for its answer, up to 10 s, then returns the command with its new `status`. Or cancel instead with `POST /api/commands/{id}/cancel`.

| Status | Meaning | `result` |
|---|---|---|
| `pending_confirmation` | prepared, waiting for step 2 | |
| `cancelled` | cancelled before confirming | |
| `expired` | not confirmed in time | |
| `executed` | the node carried it out | the node's result: `opened`, `extended`, `closed`, `already_closed`, `started`, `stopped`... |
| `refused` | the node refused it | the node's reason: `interlock`, `stale`, `duration_above_cap`, `busy`... |
| `no_ack` | no answer within 10 s (node offline?); becomes `executed` or `refused` if a late answer arrives | |
| `failed` | not sent | `broker_unreachable` |

`closed_at` is set when the node later switches the actuator off by itself.

### `GET /api/commands?limit=50`

The command log, newest first (any user), meals and stops included.

## Feeding

### `GET /api/feeding`

```json
{
  "camera_stop": "shadow",
  "plan": ["08:00", "11:00", "14:00", "17:00"],
  "gate": {"decision": "suspend", "reasons": ["do_pct is 60.6 %, below 70 %.", "The do_pct forecast reaches the critical limit in less than 1 min."],
           "cap_g": 0.0, "max_cap_g": 0.0, "pulse_g": 2.0, "checked_at": 1795634962.4},
  "slots": [
    {"slot": "08:00", "at": 1795590000.0, "state": "missed", "decision": null, "reasons": [], "cap_g": null, "meal_id": null},
    {"slot": "17:00", "at": 1795622400.0, "state": "fed", "decision": null, "reasons": [], "cap_g": null, "meal_id": 1}
  ],
  "meal": {
    "id": 1, "status": "done", "command_id": "c-000001", "command_result": "started", "user": "Operator One",
    "created_at": 1795634482.3, "gate": "allow", "reasons": [], "cap_g": 30.0, "pulse_g": 2.0, "camera": "shadow",
    "started_at": 1795634482.3, "ended_at": 1795634489.8, "pulses": 15, "delivered_g": 30.0,
    "end_reason": "cap_reached", "camera_state": "ok", "stop_pulse": 10, "stop_g": 20.0, "appetite_g": 20.0,
    "vision": [{"pulse": 0, "activity": 0.19, "baseline": 0.19, "pellets": 0, "stop": 0, "ts": 1795634482.3},
               {"pulse": 10, "activity": 0.22, "baseline": 0.19, "pellets": 5, "stop": 1, "ts": 1795634487.3}]
  },
  "today": ["... the meals of today, newest first, like meal without vision ..."],
  "appetite": {"last_g": 20.0, "last_meal_id": 1, "by_camera": true, "average_g": null, "meals": 0, "change_pct": null},
  "server_time": 1795634962.4
}
```

- `gate.decision`: `allow`, `reduce` (the cap is `reduce_factor` of the usual) or `suspend` (no meal). The reasons: the node is not `online` (offline, silent, not heard yet, or no link to the broker), a critical alert, DO below `suspend_below` or `reduce_below`, a DO forecast reaching the critical limit within 30 min. `max_cap_g` is the highest cap an operator may set now.
- `camera_stop`: `shadow` (the PoC: the camera's stop is only recorded) or `active` (it stops the feeder).
- `slots[].state`: `next`, `planned`, `due` (its time has come, no meal yet), `fed` (a meal started between this time and the next), `skipped`, `suspended` (the gate said no when the time came), `missed`. When a planned time comes, the server records the gate's decision and cap (`decision`, `cap_g`) and tells the staff by Telegram.
- `meal`: the latest meal (in progress or finished, cancelled ones left out), with the camera's score of each pulse in `vision` (`stop` is 1 or 0).
- `meal.status`: `confirming`, `sending`, `feeding`, `done`, `unfinished` (no end report after 30 min), `no_answer`, `refused`, `failed`, `cancelled`.
- `meal.appetite_g`: the grams delivered when the camera first said stop; with no stop, the cap when it was reached (the fish wanted at least that); `null` when the camera was down or staff stopped the meal.

### `POST /api/feeding/start` (operator)

```json
{"cap_g": 40}
```

`cap_g` is optional (default: the gate's cap) and must be at most `gate.max_cap_g`. Returns a prepared command (`action: "meal"`, `params: {"meal_id", "cap_g", "pulse_g", "camera"}`, summary "Meal of up to 40 g on Nursery tank N1"): confirm it with `POST /api/commands/{id}/confirm` like any other. `409` when feeding is suspended (the reasons are in `detail`) or a meal is already in progress.

### `POST /api/feeding/stop` (operator)

No body. Stops the meal in progress. Stopping is the safe direction, so it is sent at once, without a second step (the app asks "Stop the meal?" first). Returns the command with the node's answer. `409` if no meal is in progress.

### `POST /api/feeding/skip` (operator)

No body. Skips the next planned meal (today's next one, or tomorrow's first):

```json
{"day": "2026-11-26", "slot": "08:00", "at": 1795676400.0, "state": "skipped"}
```

`409` if it is already skipped.

### `GET /api/meals?days=7`

The meals of the last days (1 to 90), newest first, cancelled ones left out, in the same form as `meal` above without `vision`. For the appetite chart.
