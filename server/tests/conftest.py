"""Shared test helpers: a fake clock, a fake MQTT link and ready-made users."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # import aquaserver and tools without installing them

from aquaserver.api import create_app  # noqa: E402
from aquaserver.config import Config, Threshold  # noqa: E402
from aquaserver.services import build_services  # noqa: E402

PREFIX = "hatchery/n1"


class FakeClock:
    """A clock the tests move by hand, so 10 minutes pass instantly."""

    def __init__(self, t: float = 1_795_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakeLink:
    """Stands in for the MQTT link. It records what the server publishes and,
    if a responder is set, answers in another thread like the real node."""

    def __init__(self) -> None:
        self.connected = True
        self.since = 0.0  # when the link last went up or down; tests set it with connected
        self.published: list[tuple[str, dict]] = []
        self.on_message = None
        self.responder = None

    def state(self) -> tuple[bool, float]:
        return self.connected, self.since

    def publish(self, topic: str, payload: str, qos: int = 1) -> bool:
        if not self.connected:
            return False
        message = json.loads(payload)
        self.published.append((topic, message))
        if self.responder is not None:
            threading.Thread(target=self.responder, args=(message,), daemon=True).start()
        return True

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


class CaptureNotifier:
    def __init__(self) -> None:
        self.messages: list[tuple[str, bool]] = []

    def notify(self, text: str, escalation: bool = False) -> None:
        self.messages.append((text, escalation))


def make_config(tmp_path: Path) -> Config:
    cfg = Config()
    cfg.server.database = str(tmp_path / "test.db")
    cfg.mqtt.prefix = PREFIX
    cfg.thresholds["temp_c"] = Threshold(low_warning=15, high_warning=28, low_critical=12, high_critical=32)
    cfg.thresholds["do_pct"] = Threshold(low_warning=80, low_critical=60)
    cfg.units = {"temp_c": "°C", "humidity": "%", "do_pct": "%"}
    cfg.commands.ack_timeout_s = 2
    return cfg


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def services(tmp_path, clock):
    s = build_services(make_config(tmp_path), link=FakeLink(), notifier=CaptureNotifier(), now=clock)
    yield s
    s.db.close()


@pytest.fixture
def client(services):
    from fastapi.testclient import TestClient
    return TestClient(create_app(services))


def _login(client, email: str, password: str) -> dict[str, str]:
    r = client.post("/api/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def operator(services, client) -> dict[str, str]:
    services.users.add("op@example.com", "Operator One", "operator", "password-op")
    return _login(client, "op@example.com", "password-op")


@pytest.fixture
def operator2(services, client) -> dict[str, str]:
    services.users.add("op2@example.com", "Operator Two", "operator", "password-op2")
    return _login(client, "op2@example.com", "password-op2")


@pytest.fixture
def viewer(services, client) -> dict[str, str]:
    services.users.add("viewer@example.com", "Viewer", "viewer", "password-viewer")
    return _login(client, "viewer@example.com", "password-viewer")


def send(services, sub: str, payload, retained: bool = False) -> None:
    """Simulate a message arriving from the broker."""
    if not isinstance(payload, (bytes, str)):
        payload = json.dumps(payload)
    if isinstance(payload, str):
        payload = payload.encode()
    services.ingest.handle(f"{PREFIX}/{sub}", payload, retained)
