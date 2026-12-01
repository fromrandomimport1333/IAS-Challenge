"""Messages from the broker are turned into the right stored data."""

import json

from conftest import send


def latest(services):
    return {r["quantity"]: r for r in services.db.query("SELECT * FROM latest")}


def test_telemetry_readings_states_and_time(services, clock):
    send(services, "telemetry", {"seq": 1, "ts": clock() - 5, "uptime_s": 60, "temp_c": 21.5,
                                 "humidity": 55, "valves": {"water": False, "oxygen": True},
                                 "ph_tc": True, "fault": None, "note": "text is ignored"})
    rows = latest(services)
    assert set(rows) == {"temp_c", "humidity"}           # seq, ts, uptime_s are not readings
    assert rows["temp_c"]["value"] == 21.5
    assert rows["temp_c"]["ts"] == clock() - 5            # the node's real clock time is kept
    states = json.loads(services.db.kv_get("actuators")[0])
    assert states == {"water": False, "oxygen": True}     # ph_tc is a flag, not an actuator
    assert services.db.kv_get("node_last_seen")[1] == clock()


def test_top_level_actuator_state(services):
    send(services, "telemetry", {"temp_c": 21, "heater": True})  # e.g. a servo standing in for the heater
    assert json.loads(services.db.kv_get("actuators")[0]) == {"heater": True}


def test_states_are_replaced_and_mode_is_kept(services):
    send(services, "telemetry", {"valves": {"water": True, "oxygen": False}})     # old firmware
    send(services, "telemetry", {"valves": {"heater": True}, "mode": " Manual "})
    assert json.loads(services.db.kv_get("actuators")[0]) == {"heater": True}
    assert services.db.kv_get("tank_mode")[0] == "manual"


def test_meal_and_vision_topics_reach_feeding(services):
    seen = []
    services.feeding.on_meal_event = lambda msg: seen.append(("meal", msg))
    services.feeding.on_vision = lambda msg: seen.append(("vision", msg))
    send(services, "meal", {"meal_id": 1, "event": "pulse"})
    send(services, "vision", {"meal_id": 1, "pulse": 1})
    send(services, "meal", {"meal_id": 1, "event": "pulse"}, retained=True)   # old copy: ignored
    assert seen == [("meal", {"meal_id": 1, "event": "pulse"}), ("vision", {"meal_id": 1, "pulse": 1})]
    assert latest(services) == {}


def test_uptime_or_future_ts_is_replaced_by_receive_time(services, clock):
    send(services, "telemetry", {"ts": 1234, "temp_c": 20})             # uptime counter
    assert latest(services)["temp_c"]["ts"] == clock()
    send(services, "telemetry", {"ts": clock() + 3600, "temp_c": 21})   # clock far ahead
    assert latest(services)["temp_c"]["ts"] == clock()


def test_single_reading_topics(services, clock):
    send(services, "humidity", "55.2")
    send(services, "ph", {"value": 8.02, "ts": clock() - 10})
    rows = latest(services)
    assert rows["humidity"]["value"] == 55.2
    assert rows["ph"]["value"] == 8.02 and rows["ph"]["ts"] == clock() - 10


def test_bad_messages_are_ignored(services):
    send(services, "telemetry", "not json")
    send(services, "telemetry", "[1, 2]")
    send(services, "humidity", "high")
    send(services, "temp_c", "true")
    send(services, "vision/meal", "1")          # deeper topics are not readings
    send(services, "cmd", {"id": "c-000001"})   # our own commands coming back
    assert latest(services) == {}


def test_retained_telemetry_does_not_count_as_alive(services):
    send(services, "telemetry", {"temp_c": 20}, retained=True)
    assert latest(services) == {}
    assert services.db.kv_get("node_last_seen") is None


def test_status_online_and_offline(services):
    send(services, "status", "online", retained=True)
    assert services.db.kv_get("node_status")[0] == "online"
    assert services.db.kv_get("node_last_seen") is None   # retained copy: not proof of life
    send(services, "status", {"status": "offline"})
    assert services.db.kv_get("node_status")[0] == "offline"
    alerts = services.alerts.list(active=True)
    assert [a["kind"] for a in alerts] == ["node_offline"]


def test_info_is_kept(services):
    send(services, "info", {"fw": "1.0.0", "ip": "192.168.1.23"}, retained=True)
    assert json.loads(services.db.kv_get("node_info")[0])["fw"] == "1.0.0"


def test_old_reading_does_not_replace_newer_latest(services, clock):
    send(services, "telemetry", {"ts": clock(), "temp_c": 22})
    send(services, "telemetry", {"ts": clock() - 600, "temp_c": 19})   # replayed after an outage
    assert latest(services)["temp_c"]["value"] == 22
    assert services.db.query_one("SELECT COUNT(*) AS n FROM readings")["n"] == 2   # both kept for curves
