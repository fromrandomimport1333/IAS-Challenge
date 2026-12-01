"""The HTTP API, with the fake MQTT link answering like the node."""

from conftest import PREFIX, send


def node_answers(services, ok=True, result="opened", error=None):
    """Make the fake link answer every command the way the node would."""
    def responder(cmd):
        body = {"id": cmd["id"], "ok": ok, "valve": cmd["valve"], "action": cmd["action"]}
        body.update({"result": result} if ok else {"error": error})
        send(services, "ack", body)
    services.link.responder = responder


# Session

def test_health_needs_no_login(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_login_me_logout(client, operator):
    me = client.get("/api/me", headers=operator).json()
    assert me["role"] == "operator" and me["email"] == "op@example.com"
    assert client.post("/api/logout", headers=operator).status_code == 204
    assert client.get("/api/me", headers=operator).status_code == 401


def test_wrong_password_and_missing_token(client, operator):
    r = client.post("/api/login", json={"email": "op@example.com", "password": "nope-nope"})
    assert r.status_code == 401 and r.json()["detail"] == "Wrong email or password."
    assert client.post("/api/login", json={"email": "who@example.com", "password": "x"}).status_code == 401
    assert client.get("/api/tank").status_code == 401


def test_token_expires(client, operator, clock):
    clock.advance(12 * 3600 + 1)
    assert client.get("/api/me", headers=operator).status_code == 401


# Data

def test_tank_summary_and_readings(client, services, viewer, clock):
    send(services, "status", "online")
    for i, t in enumerate([21.0, 21.5, 29.0]):
        send(services, "telemetry", {"ts": clock() - 120 + i * 60, "temp_c": t, "humidity": 50 + i,
                                     "valves": {"heater": False}, "mode": "Auto"})
    tank = client.get("/api/tank", headers=viewer).json()
    assert tank["node"]["online"] is True and tank["node"]["status"] == "online"
    assert tank["node"]["state"] == "online"
    assert tank["broker"] == {"connected": True, "since": 0.0}
    assert tank["readings"]["temp_c"] == {
        "value": 29.0, "unit": "°C", "ts": clock(), "level": "warning",
        "thresholds": {"low_warning": 15, "high_warning": 28, "low_critical": 12, "high_critical": 32},
        "change_10min": None}                             # no reading from 10 min ago yet
    assert tank["readings"]["humidity"]["level"] == "ok"
    assert tank["actuators"] == {"heater": False}
    assert tank["labels"]["heater"] == "Heater"
    assert tank["mode"] == "auto"
    assert tank["active_alerts"] == 1 and tank["active_critical"] == 0 and tank["critical_alerts"] == []

    series = client.get("/api/readings", params={"quantity": "temp_c", "minutes": 10},
                        headers=viewer).json()
    assert series["unit"] == "°C"
    assert [p[1] for p in series["points"]] == [21.0, 21.5, 29.0]


def test_tank_summary_without_the_broker(client, services, viewer, clock):
    send(services, "status", "online")
    send(services, "telemetry", {"temp_c": 22.0})
    services.link.connected, services.link.since = False, clock()
    tank = client.get("/api/tank", headers=viewer).json()
    assert tank["node"]["online"] is False and tank["node"]["state"] == "no_broker"
    assert tank["node"]["status"] == "online"             # the last message, kept for reference
    assert tank["broker"] == {"connected": False, "since": clock()}


def test_ten_minute_change_and_critical_banner(client, services, viewer, clock):
    send(services, "telemetry", {"ts": clock() - 600, "do_pct": 90.0})
    send(services, "telemetry", {"ts": clock(), "do_pct": 55.0})
    tank = client.get("/api/tank", headers=viewer).json()
    assert tank["readings"]["do_pct"]["change_10min"] == -35.0
    assert tank["active_critical"] == 1
    [banner] = tank["critical_alerts"]
    assert banner["message"] == "do_pct is 55 %, below the critical limit of 60 %."


def test_long_periods_are_averaged(client, services, viewer, clock):
    for i in range(100):
        send(services, "telemetry", {"ts": clock() - 6000 + i * 60, "temp_c": 20 + (i % 2)})
    series = client.get("/api/readings", params={"quantity": "temp_c", "minutes": 120, "max_points": 10},
                        headers=viewer).json()
    assert len(series["points"]) <= 11
    assert all(20 <= p[1] <= 21 for p in series["points"])


# Alerts

def test_acknowledge_and_record_cause(client, services, operator, viewer):
    send(services, "telemetry", {"temp_c": 29})
    [alert] = client.get("/api/alerts", params={"active": True}, headers=viewer).json()
    r = client.post(f"/api/alerts/{alert['id']}/acknowledge", headers=viewer)
    assert r.status_code == 200 and r.json()["acknowledged_by"] == "Viewer"
    # Recording the cause is for operators only.
    assert client.post(f"/api/alerts/{alert['id']}/cause", json={"cause": "real"},
                       headers=viewer).status_code == 403
    r = client.post(f"/api/alerts/{alert['id']}/cause", json={"cause": "sensor_fault"}, headers=operator)
    assert r.status_code == 200 and r.json()["cause"] == "sensor_fault" and r.json()["cause_by"] == "Operator One"
    assert client.post(f"/api/alerts/{alert['id']}/cause", json={"cause": "maybe"},
                       headers=operator).status_code == 400
    assert client.post("/api/alerts/999/acknowledge", headers=viewer).status_code == 404


# Commands and controls

def test_viewer_cannot_send_commands(client, viewer):
    r = client.post("/api/commands", json={"actuator": "heater", "action": "on", "duration_s": 60},
                    headers=viewer)
    assert r.status_code == 403


def test_two_step_command_executed(client, services, operator, clock):
    node_answers(services, ok=True, result="opened")
    r = client.post("/api/commands", json={"actuator": "heater", "action": "on", "duration_s": 1800,
                                           "reason": "test"}, headers=operator)
    assert r.status_code == 200
    cmd = r.json()
    assert cmd["status"] == "pending_confirmation" and cmd["action"] == "open"
    assert cmd["summary"] == "Heater ON for 30 min on Nursery tank N1"
    assert cmd["confirm_before"] == clock() + 60
    assert services.link.published == []                  # nothing sent before confirmation

    r = client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator)
    done = r.json()
    assert r.status_code == 200 and done["status"] == "executed" and done["result"] == "opened"
    topic, payload = services.link.published[0]
    assert topic == f"{PREFIX}/cmd"
    assert payload == {"id": cmd["id"], "ts": int(clock()), "valve": "heater", "action": "open",
                       "duration_s": 1800, "origin": "operator"}
    assert client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator).status_code == 409

    # The node switches it off by itself later.
    send(services, "ack", {"id": cmd["id"], "ok": True, "valve": "heater", "result": "auto_closed",
                           "reason": "timer"})
    [logged] = client.get("/api/commands", headers=operator).json()
    assert logged["closed_at"] == clock() and logged["status"] == "executed"
    assert logged["user"] == "Operator One"


def test_controls_show_states_and_running_overrides(client, services, operator, viewer, clock):
    send(services, "telemetry", {"temp_c": 20, "valves": {"o2_valve": False, "air_boost": False,
                                                          "heater": True, "feeder": False}})
    node_answers(services, ok=True, result="opened")
    cmd = client.post("/api/commands", json={"actuator": "heater", "action": "on", "duration_s": 600},
                      headers=operator).json()
    client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator)

    controls = client.get("/api/controls", headers=viewer).json()
    assert [a["name"] for a in controls["actuators"]] == ["o2_valve", "air_boost", "heater"]
    heater = controls["actuators"][2]
    assert heater["label"] == "Heater" and heater["on"] is True
    assert heater["override_until"] == clock() + 600
    assert heater["last_command"]["id"] == cmd["id"]
    assert controls["actuators"][0]["override_until"] is None
    assert controls["max_duration_s"] == 3600

    clock.advance(601)                                    # the time is up
    assert client.get("/api/controls", headers=viewer).json()["actuators"][2]["override_until"] is None


def test_off_ends_the_override(client, services, operator, viewer):
    node_answers(services, ok=True, result="opened")
    for body in ({"actuator": "air_boost", "action": "on", "duration_s": 300},
                 {"actuator": "air_boost", "action": "off"}):
        cmd = client.post("/api/commands", json=body, headers=operator).json()
        client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator)
    assert cmd["summary"] == "Air boost OFF on Nursery tank N1"
    air = client.get("/api/controls", headers=viewer).json()["actuators"][1]
    assert air["override_until"] is None and air["last_command"]["action"] == "close"


def test_command_refused_by_the_node_opens_an_actuator_fault(client, services, operator):
    node_answers(services, ok=False, error="interlock")
    cmd = client.post("/api/commands", json={"actuator": "o2_valve", "action": "on", "duration_s": 30},
                      headers=operator).json()
    done = client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator).json()
    assert done["status"] == "refused" and done["result"] == "interlock"
    [alert] = services.alerts.list(active=True)
    assert alert["kind"] == "actuator_fault" and alert["quantity"] == "o2_valve"
    assert "interlock" in alert["message"]

    node_answers(services, ok=True, result="opened")      # the next command works: fault cleared
    cmd = client.post("/api/commands", json={"actuator": "o2_valve", "action": "on", "duration_s": 30},
                      headers=operator).json()
    client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator)
    assert services.alerts.list(active=True) == []


def test_no_ack_then_late_ack(client, services, operator):
    services.cfg.commands.ack_timeout_s = 0.2
    cmd = client.post("/api/commands", json={"actuator": "air_boost", "action": "off"},
                      headers=operator).json()
    assert cmd["duration_s"] is None
    done = client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator).json()
    assert done["status"] == "no_ack"
    assert services.alerts.list(active=True)[0]["kind"] == "actuator_fault"
    send(services, "ack", {"id": cmd["id"], "ok": True, "valve": "air_boost", "action": "close",
                           "result": "already_closed"})
    assert services.commands.get(int(cmd["id"][2:]))["status"] == "executed"
    assert services.alerts.list(active=True) == []


def test_server_side_checks(client, operator):
    def post(body):
        return client.post("/api/commands", json=body, headers=operator)
    assert post({"actuator": "water", "action": "on", "duration_s": 10}).status_code == 400
    assert post({"actuator": "feeder", "action": "on", "duration_s": 10}).status_code == 400
    assert post({"actuator": "heater", "action": "toggle"}).status_code == 400
    assert post({"actuator": "heater", "action": "on"}).status_code == 400
    r = post({"actuator": "heater", "action": "on", "duration_s": 3601})
    assert r.status_code == 400 and "between 1 and 3600" in r.json()["detail"]
    assert post({"actuator": "heater", "action": "on", "duration_s": 0}).status_code == 400


def test_confirm_rules(client, services, operator, operator2, clock):
    def prepare():
        return client.post("/api/commands", json={"actuator": "heater", "action": "on", "duration_s": 5},
                           headers=operator).json()
    cmd = prepare()
    assert client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator2).status_code == 403
    clock.advance(61)
    r = client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator)
    assert r.status_code == 409 and "Prepare the command again" in r.json()["detail"]

    cmd = prepare()
    r = client.post(f"/api/commands/{cmd['id']}/cancel", headers=operator)
    assert r.json()["status"] == "cancelled"
    assert client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator).status_code == 409
    assert client.post("/api/commands/c-999999/confirm", headers=operator).status_code == 404
    assert services.link.published == []


def test_broker_unreachable(client, services, operator):
    services.link.connected = False
    cmd = client.post("/api/commands", json={"actuator": "heater", "action": "on", "duration_s": 5},
                      headers=operator).json()
    done = client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator).json()
    assert done["status"] == "failed" and done["result"] == "broker_unreachable"
    assert client.get("/api/health").json()["mqtt_connected"] is False


def test_pending_commands_expire(services, client, operator, clock):
    cmd = client.post("/api/commands", json={"actuator": "heater", "action": "off"}, headers=operator).json()
    clock.advance(61)
    services.commands.expire_pending()
    assert client.get("/api/commands", headers=operator).json()[0]["status"] == "expired"
    assert cmd["status"] == "pending_confirmation"
