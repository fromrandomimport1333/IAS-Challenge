"""The connection to the MQTT broker on Pi B.

The laptop opens this connection to Pi B (inside the farm network), subscribes
to <prefix>/#, and hands every message to Ingest.handle(). paho-mqtt runs the
connection in its own background thread and reconnects by itself if the
broker restarts or the Wi-Fi drops, so the server keeps running meanwhile.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import paho.mqtt.client as mqtt

from .config import MqttConfig

log = logging.getLogger("aquaserver.mqtt")

FAIL_LOG_EVERY_S = 30  # how often to repeat "cannot reach the broker" while it lasts
QUIET_WARNING_S = 60   # connected but no live message for this long: say so


class MqttLink:
    def __init__(self, cfg: MqttConfig, on_message: Callable[[str, bytes, bool], None] | None = None,
                 now: Callable[[], float] = time.time):
        self.cfg = cfg
        self.on_message = on_message
        self.now = now
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cfg.client_id)
        if cfg.username:
            self.client.username_pw_set(cfg.username, cfg.password or None)
        self.client.on_connect = self._on_connect
        self.client.on_connect_fail = self._on_connect_fail
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._stopping = False
        self._last_fail_log = -float("inf")
        self._got_live = False
        self._quiet_timer: threading.Timer | None = None
        # Up or down, and since when. Kept from the callbacks rather than read from
        # is_connected(): a failed retry must not restart the "down since" clock,
        # or the "no link to the broker" alert would never come.
        self._state_lock = threading.Lock()
        self._up = False
        self._since = now()  # before the first connection: the server start

    def state(self) -> tuple[bool, float]:
        """(up, since): is the link up, and since when has it been up or down."""
        with self._state_lock:
            return self._up, self._since

    def _set_up(self, up: bool) -> None:
        with self._state_lock:
            if up != self._up:  # only a real change moves the clock
                self._up = up
                self._since = self.now()

    def start(self) -> None:
        log.info("Connecting to the broker at %s:%s", self.cfg.host, self.cfg.port)
        # connect_async + loop_start: keep trying in the background, even if
        # the broker is not reachable yet when the server starts.
        # keepalive 15: when nothing arrives for 15 s, paho pings the broker and
        # drops the link if no answer comes in the next 15 s. A stopped Mosquitto
        # shows at once; a pulled cable or a powered-off Pi B within about 30 s.
        self.client.connect_async(self.cfg.host, self.cfg.port, keepalive=15)
        self.client.loop_start()

    def stop(self) -> None:
        self._stopping = True
        self._cancel_quiet_timer()
        self.client.disconnect()
        self.client.loop_stop()

    @property
    def connected(self) -> bool:
        return self.client.is_connected()

    def publish(self, topic: str, payload: str, qos: int = 1) -> bool:
        """Publish without the retain flag: a retained command would run again at every reconnect."""
        if not self.client.is_connected():
            return False
        info = self.client.publish(topic, payload, qos=qos, retain=False)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            log.error("The broker refused the connection: %s (check mqtt.username and mqtt.password)",
                      reason_code)
            return
        log.info("Connected to the broker at %s:%s; subscribing to %s/#",
                 self.cfg.host, self.cfg.port, self.cfg.prefix)
        self._set_up(True)
        # Subscribing here, not once at start, renews the subscription after every reconnect.
        client.subscribe(f"{self.cfg.prefix}/#", qos=1)
        self._got_live = False
        self._cancel_quiet_timer()
        self._quiet_timer = threading.Timer(QUIET_WARNING_S, self._warn_if_quiet)
        self._quiet_timer.daemon = True
        self._quiet_timer.start()

    def _on_connect_fail(self, client, userdata) -> None:
        # paho keeps retrying by itself. Say why no data arrives, but not every second.
        now = time.monotonic()
        if now - self._last_fail_log >= FAIL_LOG_EVERY_S:
            self._last_fail_log = now
            log.warning("Cannot reach the broker at %s:%s. Check [mqtt] host and port in config.toml, "
                        "and that Mosquitto runs there and accepts network connections. Still trying.",
                        self.cfg.host, self.cfg.port)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        self._cancel_quiet_timer()
        self._set_up(False)
        if self._stopping:
            log.info("Disconnected from the broker")
        else:
            log.warning("Disconnected from the broker (%s); reconnecting", reason_code)

    def _on_message(self, client, userdata, msg) -> None:
        # Say once when live data starts. Retained messages are old copies kept by
        # the broker: they prove the subscription, not that the node is sending now.
        if not msg.retain and not self._got_live:
            self._got_live = True
            log.info("Live data is coming in (first message on %s)", msg.topic)
        # An exception escaping here would stop paho's thread, and with it all
        # incoming data. Log it and keep going.
        try:
            if self.on_message is not None:
                self.on_message(msg.topic, msg.payload, bool(msg.retain))
        except Exception:  # noqa: BLE001
            log.exception("Error while handling a message on %s", msg.topic)

    def _warn_if_quiet(self) -> None:
        if not self._got_live and self.client.is_connected() and not self._stopping:
            log.warning("Connected to the broker at %s:%s, but no live message on %s/# for %s s. "
                        "Is the node (or tools/fake_node.py) running, connected to this same broker "
                        "address, with the same prefix?", self.cfg.host, self.cfg.port,
                        self.cfg.prefix, QUIET_WARNING_S)

    def _cancel_quiet_timer(self) -> None:
        if self._quiet_timer is not None:
            self._quiet_timer.cancel()
            self._quiet_timer = None
