"""Builds every part of the server, wires them together, and runs the monitor.

    broker --MqttLink--> Ingest --> Database <-- API <-- mobile app
                           |                      |
                           +--> AlertEngine <-----+
                           +--> CommandService <--+--> MqttLink --> broker
                           +--> FeedingService <--+    (meals are commands too)
                                ForecastService <-+

The monitor is a small background thread that runs the time-based rules every
few seconds: all clear, escalation, silent node, expired confirmations,
forecasts and their alerts, planned meal times.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .alerts import AlertEngine
from .auth import Users
from .commands import CommandService
from .config import Config
from .db import Database
from .feeding import FeedingService
from .forecast import ForecastService
from .ingest import Ingest
from .notify import Notifier

log = logging.getLogger("aquaserver")


class Monitor(threading.Thread):
    def __init__(self, jobs: list[Callable[[], None]], interval: float = 5.0):
        super().__init__(name="monitor", daemon=True)
        self.jobs = jobs
        self.interval = interval
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.wait(self.interval):
            for job in self.jobs:
                try:
                    job()
                except Exception:  # noqa: BLE001 (one failing rule must not stop the others)
                    log.exception("Monitor error in %s", getattr(job, "__qualname__", job))

    def stop(self) -> None:
        self._stop_event.set()


@dataclass
class Services:
    cfg: Config
    db: Database
    users: Users
    notifier: Any
    alerts: AlertEngine
    commands: CommandService
    forecast: ForecastService
    feeding: FeedingService
    ingest: Ingest
    link: Any
    monitor: Monitor
    now: Callable[[], float]

    def start(self) -> None:
        self.link.start()
        self.monitor.start()

    def stop(self) -> None:
        self.monitor.stop()
        self.link.stop()
        self.db.close()


def build_services(cfg: Config, link: Any = None, notifier: Any = None,
                   now: Callable[[], float] = time.time, monitor_interval: float = 5.0) -> Services:
    """Create everything. Tests pass a fake link, notifier and clock."""
    db = Database(cfg.server.database)
    users = Users(db, cfg.server.token_hours, now)
    notifier = notifier or Notifier(cfg.telegram)
    if link is None:
        from .mqtt_link import MqttLink  # imported here so tests can run without a broker
        link = MqttLink(cfg.mqtt, now=now)
    # The alert engine watches the link too: no link means "no link to the
    # broker", not "node offline".
    alerts = AlertEngine(db, cfg, notifier, now, link=link)
    commands = CommandService(db, cfg, link, alerts, now)
    forecast = ForecastService(db, cfg, alerts, now)
    feeding = FeedingService(db, cfg, alerts, commands, forecast, notifier, now)
    ingest = Ingest(db, cfg, alerts, commands, feeding, now)
    link.on_message = ingest.handle
    monitor = Monitor([alerts.tick, commands.expire_pending, forecast.tick, feeding.tick], monitor_interval)
    return Services(cfg=cfg, db=db, users=users, notifier=notifier, alerts=alerts, commands=commands,
                    forecast=forecast, feeding=feeding, ingest=ingest, link=link, monitor=monitor, now=now)
