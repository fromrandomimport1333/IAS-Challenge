"""The whole chain with a real Mosquitto broker:
simulated node -> Mosquitto -> server -> API, and commands back down.

Skipped if Mosquitto is not installed on this computer.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from aquaserver.api import create_app
from aquaserver.config import Config, Threshold
from aquaserver.services import build_services
from tools.fake_node import FakeNode

pytestmark = pytest.mark.skipif(shutil.which("mosquitto") is None, reason="Mosquitto is not installed")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(check, timeout=15.0, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(step)
    raise AssertionError("timed out waiting")


@pytest.fixture
def broker_port(tmp_path):
    port = free_port()
    conf = tmp_path / "mosquitto.conf"
    conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\n")
    proc = subprocess.Popen(["mosquitto", "-c", str(conf)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    yield port
    proc.terminate()
    proc.wait(5)


def test_full_chain(tmp_path, broker_port):
    cfg = Config()
    cfg.server.database = str(tmp_path / "e2e.db")
    cfg.mqtt.host, cfg.mqtt.port, cfg.mqtt.client_id = "127.0.0.1", broker_port, "test-server"
    cfg.thresholds["temp_c"] = Threshold(low_warning=15, high_warning=28, low_critical=12, high_critical=32)
    cfg.thresholds["do_pct"] = Threshold(low_warning=80, low_critical=60)
    cfg.units = {"temp_c": "°C", "do_pct": "%"}
    cfg.alerts.clear_after_s = 2          # shortened so the test runs in seconds
    cfg.commands.ack_timeout_s = 5

    # The broker may still be starting: the link keeps retrying by itself.
    services = build_services(cfg, monitor_interval=0.3)
    services.start()
    # speed 600: one real second is ten simulated minutes, so the water warms up in seconds.
    node = FakeNode("127.0.0.1", broker_port, interval=0.4, speed=600, hot_from=1.0, hot_until=6.0,
                    refuse=("o2_valve",), appetite_g=10, pulse_every=0.1, verbose=False, seed=1)
    node.start()
    client = TestClient(create_app(services))
    try:
        services.users.add("op@example.com", "Operator", "operator", "password-op")
        services.users.add("view@example.com", "Viewer", "viewer", "password-view")
        op = {"Authorization": "Bearer " + client.post(
            "/api/login", json={"email": "op@example.com", "password": "password-op"}).json()["token"]}
        viewer = {"Authorization": "Bearer " + client.post(
            "/api/login", json={"email": "view@example.com", "password": "password-view"}).json()["token"]}

        wait_for(lambda: client.get("/api/health").json()["mqtt_connected"])

        # 1. Readings arrive, the node is online and in automatic mode.
        tank = wait_for(lambda: (t := client.get("/api/tank", headers=viewer).json())["readings"].get("do_pct") and t)
        assert tank["node"]["online"] is True and tank["mode"] == "auto"
        assert tank["node"]["info"]["fw"] == "fake-node 2.0"
        assert set(tank["actuators"]) == {"o2_valve", "o2_emergency", "air_boost", "heater", "feeder"}
        assert {"temp_c", "do_pct", "ph"} <= set(tank["readings"])

        # 2. The water warms up: an alert opens, is acknowledged, then clears.
        alert = wait_for(lambda: next((a for a in client.get("/api/alerts", params={"active": True},
                                                             headers=viewer).json()
                                       if a["kind"] == "threshold"), None))
        assert alert["quantity"] == "temp_c" and alert["level"] == "warning"
        acked = client.post(f"/api/alerts/{alert['id']}/acknowledge", headers=viewer).json()
        assert acked["acknowledged_by"] == "Viewer"
        wait_for(lambda: any(a["kind"] == "threshold" for a in client.get(
            "/api/alerts", params={"active": False}, headers=viewer).json()), timeout=25)

        # 3. An override is carried out, shows on the controls, then ends by itself.
        cmd = client.post("/api/commands", json={"actuator": "air_boost", "action": "on", "duration_s": 2},
                          headers=op).json()
        done = client.post(f"/api/commands/{cmd['id']}/confirm", headers=op).json()
        assert done["status"] == "executed" and done["result"] == "opened"
        air = client.get("/api/controls", headers=viewer).json()["actuators"][1]
        assert air["name"] == "air_boost" and air["override_until"] is not None
        wait_for(lambda: client.get("/api/tank", headers=viewer).json()["mode"] == "manual")
        wait_for(lambda: client.get("/api/commands", headers=op).json()[0]["closed_at"])

        # 4. A refused command comes back with the node's reason, and opens an actuator fault.
        cmd = client.post("/api/commands", json={"actuator": "o2_valve", "action": "on", "duration_s": 5},
                          headers=op).json()
        done = client.post(f"/api/commands/{cmd['id']}/confirm", headers=op).json()
        assert done["status"] == "refused" and done["result"] == "interlock"
        assert any(a["kind"] == "actuator_fault" for a in
                   client.get("/api/alerts", params={"active": True}, headers=viewer).json())

        # 5. A viewer cannot send commands.
        r = client.post("/api/commands", json={"actuator": "heater", "action": "off"}, headers=viewer)
        assert r.status_code == 403

        # 6. Curves have points; the forecast needs 5 minutes of readings first.
        series = client.get("/api/readings", params={"quantity": "do_pct", "minutes": 5}, headers=viewer).json()
        assert len(series["points"]) >= 5
        forecast = client.get("/api/forecast", params={"quantity": "do_pct"}, headers=viewer).json()
        assert forecast["now"] is not None and forecast["note"].startswith("Not enough recent data")

        # 7. A meal in shadow mode: the camera says stop near 10 g, the node goes on to the 20 g cap.
        gate = client.get("/api/feeding", headers=viewer).json()["gate"]
        assert gate["decision"] == "allow", gate
        cmd = client.post("/api/feeding/start", json={"cap_g": 20}, headers=op).json()
        done = client.post(f"/api/commands/{cmd['id']}/confirm", headers=op).json()
        assert done["status"] == "executed" and done["result"] == "started"
        meal = wait_for(lambda: (m := client.get("/api/feeding", headers=viewer).json()["meal"])["status"] == "done"
                        and m)
        assert meal["end_reason"] == "cap_reached" and meal["delivered_g"] == 20.0 and meal["pulses"] == 10
        assert meal["stop_pulse"] is not None and 0 < meal["appetite_g"] < 20
        assert len(meal["vision"]) == 11            # the baseline, then one score per pulse

        # 8. When the node stops, the server sees it offline.
        node.stop()
        wait_for(lambda: any(a["kind"] == "node_offline" for a in
                             client.get("/api/alerts", params={"active": True}, headers=viewer).json()))
        assert client.get("/api/tank", headers=viewer).json()["node"]["state"] == "offline"
    finally:
        node.stop()
        services.stop()


def test_broker_lost_and_back(tmp_path):
    """The broker goes away under a running server: the app must not show the node online.

    First Mosquitto freezes (SIGSTOP): the connection stays open but nothing
    answers, like a pulled cable or a powered-off Pi B. Then it stops for real
    (SIGTERM), like `sudo systemctl stop mosquitto`. Each time it comes back.
    """
    import signal

    port = free_port()
    conf = tmp_path / "mosquitto.conf"
    conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\n")

    def start_broker():
        return subprocess.Popen(["mosquitto", "-c", str(conf)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    broker = start_broker()
    cfg = Config()
    cfg.server.database = str(tmp_path / "e2e-broker.db")
    cfg.mqtt.host, cfg.mqtt.port, cfg.mqtt.client_id = "127.0.0.1", port, "test-server-broker"
    services = build_services(cfg, monitor_interval=0.3)
    services.start()
    node = FakeNode("127.0.0.1", port, interval=0.5, verbose=False, seed=2)
    node.start()
    client = TestClient(create_app(services))
    try:
        services.users.add("view@example.com", "Viewer", "viewer", "password-view")
        viewer = {"Authorization": "Bearer " + client.post(
            "/api/login", json={"email": "view@example.com", "password": "password-view"}).json()["token"]}

        def tank():
            return client.get("/api/tank", headers=viewer).json()

        wait_for(lambda: tank()["node"]["state"] == "online")

        # 1. Frozen broker: found by the keepalive (15 s), so within about 30 s.
        broker.send_signal(signal.SIGSTOP)
        t0 = time.time()
        wait_for(lambda: tank()["node"]["state"] == "no_broker", timeout=45, step=0.5)
        frozen_s = time.time() - t0
        t = tank()
        assert t["node"]["online"] is False and t["broker"]["connected"] is False
        broker.send_signal(signal.SIGCONT)
        wait_for(lambda: tank()["node"]["state"] == "online", timeout=45, step=0.5)
        assert tank()["broker"]["connected"] is True

        # 2. Stopped broker: the connection closes, so the server knows at once.
        broker.terminate()
        broker.wait(5)
        t0 = time.time()
        wait_for(lambda: tank()["node"]["state"] == "no_broker", timeout=10)
        stopped_s = time.time() - t0
        broker = start_broker()
        wait_for(lambda: tank()["node"]["state"] == "online", timeout=45, step=0.5)
        print(f"\nno_broker shown after {frozen_s:.1f} s (frozen) and {stopped_s:.1f} s (stopped)")
        assert stopped_s < 3
    finally:
        node.stop()
        services.stop()
        broker.send_signal(signal.SIGCONT)
        broker.terminate()
        broker.wait(5)
