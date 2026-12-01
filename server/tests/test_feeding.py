"""Feeding: the gate, meals with a cap, the camera's judgment, the plan, the appetite alert."""

from conftest import send

from aquaserver.feeding import slot_time


def good_water(services, do=95.0):
    send(services, "status", "online")
    send(services, "telemetry", {"do_pct": do, "temp_c": 22.0})


def node_accepts(services):
    """The fake link accepts every command, like the node."""
    def responder(cmd):
        result = {"meal": "started", "stop": "stopped"}.get(cmd["action"], "opened")
        send(services, "ack", {"id": cmd["id"], "ok": True, "valve": cmd["valve"],
                               "action": cmd["action"], "result": result})
    services.link.responder = responder


def start_meal(client, operator, cap_g=None):
    """Start a meal from the app and confirm it, like the two buttons."""
    r = client.post("/api/feeding/start", json={} if cap_g is None else {"cap_g": cap_g}, headers=operator)
    assert r.status_code == 200, r.text
    cmd = r.json()
    done = client.post(f"/api/commands/{cmd['id']}/confirm", headers=operator).json()
    return cmd, done


def run_meal(services, client, operator, stop_pulse, cap_g=40.0):
    """A whole meal in shadow mode: the camera says stop at stop_pulse, the node goes on to the cap."""
    start_meal(client, operator, cap_g)
    meal_id = services.link.published[-1][1]["meal_id"]
    pulses = int(cap_g // 2)
    for pulse in range(1, pulses + 1):
        send(services, "vision", {"meal_id": meal_id, "pulse": pulse, "stop": pulse >= stop_pulse})
    send(services, "meal", {"meal_id": meal_id, "event": "ended", "pulses": pulses,
                            "delivered_g": pulses * 2.0, "reason": "cap_reached", "camera": "ok"})
    return meal_id


def appetite_alerts(services):
    return [a for a in services.alerts.list(active=True) if a["kind"] == "appetite"]


def test_gate_allow_reduce_suspend(client, services, viewer):
    good_water(services, do=95)
    gate = client.get("/api/feeding", headers=viewer).json()["gate"]
    assert gate == {"decision": "allow", "reasons": [], "cap_g": 50.0, "max_cap_g": 200.0,
                    "pulse_g": 2.0, "checked_at": gate["checked_at"]}
    send(services, "telemetry", {"do_pct": 75.0})
    gate = services.feeding.gate()
    assert gate["decision"] == "reduce" and gate["cap_g"] == 25.0 and gate["max_cap_g"] == 100.0
    assert gate["reasons"] == ["do_pct is 75 %, below 80 %."]
    send(services, "telemetry", {"do_pct": 65.0})
    gate = services.feeding.gate()
    assert gate["decision"] == "suspend" and gate["cap_g"] == 0
    assert gate["reasons"] == ["do_pct is 65 %, below 70 %."]


def test_gate_suspends_when_the_node_is_not_heard(services, clock):
    gate = services.feeding.gate()
    assert gate["decision"] == "suspend"
    assert gate["reasons"] == ["Waiting for the first data from the tank node.",
                               "No recent do_pct reading, so oxygen cannot be checked."]
    clock.advance(181)
    assert services.feeding.gate()["reasons"][0] == "No data from the tank node for over 3 min."
    send(services, "status", "offline")
    assert services.feeding.gate()["reasons"][0] == "The tank node is offline."


def test_gate_suspends_without_the_broker(services, clock):
    good_water(services)
    services.link.connected, services.link.since = False, clock()
    gate = services.feeding.gate()
    assert gate["decision"] == "suspend"
    assert gate["reasons"] == ["The server has no link to the broker, so it cannot reach the node."]


def test_gate_suspends_when_do_is_forecast_critical(services, clock):
    send(services, "status", "online")
    for i in range(21):                                    # 72 % now, falling 1 %/min
        send(services, "telemetry", {"ts": clock() - (20 - i) * 60, "do_pct": 92.0 - i})
    gate = services.feeding.gate()
    assert gate["decision"] == "suspend"
    assert gate["reasons"] == ["The do_pct forecast reaches the critical limit in about 12 min.",
                               "do_pct is 72 %, below 80 %."]


def test_meal_in_shadow_mode(client, services, operator, viewer, clock):
    good_water(services)
    node_accepts(services)
    cmd, done = start_meal(client, operator, cap_g=20)
    assert cmd["summary"] == "Meal of up to 20 g on Nursery tank N1" and done["status"] == "executed"
    topic, payload = services.link.published[-1]
    meal_id = payload["meal_id"]
    assert payload == {"id": cmd["id"], "ts": int(clock()), "valve": "feeder", "action": "meal",
                       "meal_id": meal_id, "cap_g": 20.0, "pulse_g": 2.0, "camera": "shadow",
                       "origin": "operator"}
    assert client.post("/api/feeding/start", json={}, headers=operator).status_code == 409  # one at a time

    send(services, "meal", {"meal_id": meal_id, "event": "started", "pulses": 0, "delivered_g": 0, "camera": "ok"})
    for pulse in range(1, 11):
        send(services, "meal", {"meal_id": meal_id, "event": "pulse", "pulses": pulse, "delivered_g": pulse * 2.0})
        eating = pulse < 6
        send(services, "vision", {"meal_id": meal_id, "pulse": pulse, "activity": 0.8 if eating else 0.25,
                                  "baseline": 0.2, "pellets": 0 if eating else 5, "stop": not eating})
    assert services.feeding.status()["meal"]["status"] == "feeding"
    send(services, "meal", {"meal_id": meal_id, "event": "ended", "pulses": 10, "delivered_g": 20.0,
                            "reason": "cap_reached", "camera": "ok"})

    feeding = client.get("/api/feeding", headers=viewer).json()
    meal = feeding["meal"]
    assert meal["status"] == "done" and meal["end_reason"] == "cap_reached" and meal["delivered_g"] == 20.0
    # Shadow mode: the node went on to the cap; the camera would have stopped at pulse 6 (12 g).
    assert meal["stop_pulse"] == 6 and meal["stop_g"] == 12.0 and meal["appetite_g"] == 12.0
    assert len(meal["vision"]) == 10 and meal["vision"][5]["stop"] == 1
    assert feeding["appetite"]["last_g"] == 12.0 and feeding["appetite"]["by_camera"] is True
    assert feeding["camera_stop"] == "shadow"
    assert [m["id"] for m in client.get("/api/meals", headers=viewer).json()] == [meal_id]


def test_stop_a_meal(client, services, operator):
    good_water(services)
    node_accepts(services)
    start_meal(client, operator)
    meal_id = services.link.published[-1][1]["meal_id"]
    send(services, "meal", {"meal_id": meal_id, "event": "pulse", "pulses": 3, "delivered_g": 6.0})
    r = client.post("/api/feeding/stop", headers=operator)
    assert r.status_code == 200 and r.json()["status"] == "executed"
    assert r.json()["summary"] == "Stop the meal on Nursery tank N1"
    assert services.link.published[-1][1]["action"] == "stop"
    assert services.link.published[-1][1]["meal_id"] == meal_id
    send(services, "meal", {"meal_id": meal_id, "event": "ended", "pulses": 3, "delivered_g": 6.0,
                            "reason": "stopped"})
    meal = services.feeding.status()["meal"]
    assert meal["status"] == "done" and meal["appetite_g"] is None   # stopped by staff: appetite unknown
    assert client.post("/api/feeding/stop", headers=operator).status_code == 409


def test_start_checks(client, services, operator, viewer):
    r = client.post("/api/feeding/start", json={}, headers=operator)
    assert r.status_code == 409 and r.json()["detail"].startswith("Feeding is suspended.")
    good_water(services, do=75)                            # reduced: the cap is halved
    r = client.post("/api/feeding/start", json={"cap_g": 150}, headers=operator)
    assert r.status_code == 400 and "at most 100 g (reduced by the gate)" in r.json()["detail"]
    assert client.post("/api/feeding/start", json={}, headers=viewer).status_code == 403
    cmd = client.post("/api/feeding/start", headers=operator).json()   # no body: the gate's cap
    assert cmd["params"]["cap_g"] == 25.0
    assert client.post("/api/feeding/start", headers=operator).status_code == 409   # waiting for confirmation
    client.post(f"/api/commands/{cmd['id']}/cancel", headers=operator)
    assert client.post("/api/feeding/start", headers=operator).status_code == 200   # cancelled: free again


def test_plan_logs_the_gate_and_skip(client, services, operator, viewer, clock):
    services.cfg.alerts.silence_after_s = 10**9            # the clock jumps without new data
    clock.t = slot_time(clock(), "08:00") + 10
    good_water(services)
    services.feeding.tick()
    feeding = client.get("/api/feeding", headers=viewer).json()
    assert {s["slot"]: s["state"] for s in feeding["slots"]} == {
        "08:00": "due", "11:00": "next", "14:00": "planned", "17:00": "planned"}
    assert feeding["slots"][0]["decision"] == "allow" and feeding["slots"][0]["cap_g"] == 50.0
    assert services.notifier.messages[-1][0] == "[N1] 08:00 meal due: up to 50 g. Start it from the app."

    r = client.post("/api/feeding/skip", headers=operator)
    assert r.json()["slot"] == "11:00" and r.json()["state"] == "skipped"
    assert client.post("/api/feeding/skip", headers=operator).status_code == 409   # already skipped
    node_accepts(services)
    start_meal(client, operator)                            # counts for 08:00
    states = {s["slot"]: s["state"] for s in services.feeding.status()["slots"]}
    assert states == {"08:00": "fed", "11:00": "skipped", "14:00": "next", "17:00": "planned"}

    # 14:00 comes with low oxygen: suspended, and the staff are told.
    clock.t = slot_time(clock(), "14:00") + 5
    send(services, "telemetry", {"do_pct": 65.0})
    services.feeding.tick()
    slot = next(s for s in services.feeding.status()["slots"] if s["slot"] == "14:00")
    assert slot["state"] == "suspended" and slot["reasons"] == ["do_pct is 65 %, below 70 %."]
    assert services.notifier.messages[-1][0] == "[N1] 14:00 meal suspended. do_pct is 65 %, below 70 %."
    states = {s["slot"]: s["state"] for s in services.feeding.status()["slots"]}
    assert states["11:00"] == "skipped" and states["17:00"] == "next"


def test_appetite_drop_alert(client, services, operator):
    good_water(services)
    node_accepts(services)
    for _ in range(5):
        run_meal(services, client, operator, stop_pulse=15)          # the camera says 30 g each time
    assert appetite_alerts(services) == []
    meal_id = run_meal(services, client, operator, stop_pulse=5)     # only 10 g
    [alert] = appetite_alerts(services)
    assert alert["message"] == (f"Appetite dropped: the fish ate 10 g at meal {meal_id}, 67 % below "
                                f"the average of the last 5 meals (30 g).")
    summary = services.feeding.status()["appetite"]
    assert summary["last_g"] == 10.0 and summary["average_g"] == 30.0 and summary["change_pct"] == -67
    run_meal(services, client, operator, stop_pulse=14)              # 28 g: back to normal
    assert appetite_alerts(services) == []


def test_reports_for_unknown_meals_are_kept_aside(services):
    send(services, "meal", {"meal_id": 99, "event": "ended"})
    send(services, "vision", {"meal_id": "x"})
    assert [e["type"] for e in services.db.query("SELECT type FROM events")] == ["unknown_meal", "unknown_vision"]
