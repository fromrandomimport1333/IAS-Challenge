"""A simulated tank node (and camera unit), so the server and the app can be
built and tested without the hardware.

It behaves like the real node on MQTT:
- publishes telemetry on <prefix>/telemetry every --interval seconds: DO in %
  saturation, temperature, pH, the actuator states and the mode;
- publishes "online" on <prefix>/status, with "offline" as its Last Will
  (the broker publishes it for the node if the node disappears);
- regulates on its own, as in the report: DO with the air boost first, then
  the O2 valve; temperature with the heater; both with hysteresis;
- answers commands from <prefix>/cmd on <prefix>/ack, with the same checks as
  the firmware. "open" (on) for duration_s is an override: when the time is
  up, the node reports "auto_closed" and goes back to its own regulation.
  "close" (off) ends the override; the regulation may switch it on again if
  the water needs it;
- runs meals ("meal" with a cap), pulse after pulse, reported on <prefix>/meal;
- plays the camera unit: scores each pulse on <prefix>/vision and says "stop"
  when the fish have had enough. With camera "active" the node stops there;
  with "shadow" it goes on to the cap.

The setpoints and rates below are simulation values, not the farm's.

Examples:
    python tools/fake_node.py --host localhost
    python tools/fake_node.py --host localhost --speed 10 --do-drop-from 60   # an oxygen problem
    python tools/fake_node.py --host localhost --speed 10 --hot-from 30       # a temperature alert
    python tools/fake_node.py --host localhost --appetite-g 12                # fish that eat little
    python tools/fake_node.py --host localhost --refuse heater                # see a refusal
Stop it with Ctrl+C.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time

import paho.mqtt.client as mqtt

ACTUATORS = ("o2_valve", "o2_emergency", "air_boost", "heater", "feeder")
SWITCHABLE = ("o2_valve", "air_boost", "heater")   # what an override may switch
STALE_AFTER_S = 30                                  # a command older than this is refused
MAX_CAP_G = 500.0                                   # the node's own limit for one meal

# Simulation values (per simulated minute).
DO_EQUILIBRIUM = 88.0     # % saturation the tank settles at without help
DO_EXCHANGE = 0.05        # how fast DO moves back toward it
AIR_GAIN = 1.5            # % per min with the air boost on
O2_GAIN = 3.0             # % per min with the O2 valve on
EMERGENCY_GAIN = 5.0      # % per min with the emergency O2 valve open
DO_PROBLEM = 7.0          # % per min lost during --do-drop: more than air and O2 can make up
AMBIENT_C = 19.0          # room temperature the water drifts to
HOT_C = 31.0              # what it drifts to during --hot
TEMP_EXCHANGE = 0.05
HEATER_GAIN = 0.2         # °C per min with the heater on
AIR_ON, AIR_OFF = 85.0, 90.0     # node setpoints: air boost below 85 %, off above 90 %
O2_ON, O2_OFF = 80.0, 88.0       # O2 valve below 80 %, off above 88 %
HEAT_ON, HEAT_OFF = 20.5, 21.5   # heater below 20.5 °C, off above 21.5 °C


class FakeNode:
    def __init__(self, host: str, port: int = 1883, prefix: str = "hatchery/n1",
                 interval: float = 5.0, speed: float = 1.0, username: str = "", password: str = "",
                 hot_from: float | None = None, hot_until: float | None = None,
                 do_drop_from: float | None = None, do_drop_until: float | None = None,
                 refuse: tuple[str, ...] = (), check_ts: bool = True, max_duration_s: int = 3600,
                 appetite_g: float = 30.0, pulse_every: float = 2.0, camera_down: bool = False,
                 client_id: str = "fake-node", verbose: bool = True, seed: int | None = None) -> None:
        self.host, self.port, self.prefix = host, port, prefix.strip("/")
        self.interval, self.speed = interval, speed
        self.hot = (hot_from, hot_until)
        self.do_drop = (do_drop_from, do_drop_until)
        self.refuse = set(refuse)
        self.check_ts = check_ts
        self.max_duration_s = max_duration_s
        self.appetite_g = appetite_g
        self.pulse_every = pulse_every
        self.camera_down = camera_down
        self.verbose = verbose
        self.rng = random.Random(seed)

        self.do_pct, self.temp_c, self.ph = DO_EQUILIBRIUM, 21.0, 8.0
        self.on = {name: False for name in ACTUATORS}
        self.overrides: dict[str, tuple[float, str | None]] = {}  # actuator -> (until, command id)
        self.meal_stop: threading.Event | None = None             # set while a meal runs
        self.seq = 0
        self.started = time.time()
        self.lock = threading.Lock()
        self.stop_event = threading.Event()

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        if username:
            self.client.username_pw_set(username, password or None)
        self.client.will_set(f"{self.prefix}/status", "offline", qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_connect_fail = self._on_connect_fail
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=10)
        self._last_fail_note = -float("inf")

    # Running

    def start(self) -> None:
        self._say(f"connecting to the broker at {self.host}:{self.port} ...")
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()
        threading.Thread(target=self._loop, name="fake-node", daemon=True).start()

    def stop(self) -> None:
        self.stop_event.set()
        with self.lock:
            if self.meal_stop is not None:
                self.meal_stop.set()
        # A clean disconnect does not fire the Last Will, so say "offline" ourselves.
        if self.client.is_connected():
            self.client.publish(f"{self.prefix}/status", "offline", qos=1, retain=True).wait_for_publish(2)
        self.client.disconnect()
        self.client.loop_stop()

    def _say(self, text: str) -> None:
        if self.verbose:
            print(f"[fake-node] {text}", flush=True)

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            self._say(f"broker refused the connection: {reason_code}")
            return
        self._say(f"connected to {self.host}:{self.port}; publishing on {self.prefix}/telemetry "
                  f"every {self.interval:g} s")
        client.publish(f"{self.prefix}/status", "online", qos=1, retain=True)
        client.publish(f"{self.prefix}/info", json.dumps(
            {"fw": "fake-node 2.0", "actuators": list(ACTUATORS)}), qos=1, retain=True)
        client.subscribe(f"{self.prefix}/cmd", qos=1)

    def _on_connect_fail(self, client, userdata) -> None:
        # paho keeps retrying by itself; say why nothing is sent, every 10 s at most.
        now = time.monotonic()
        if now - self._last_fail_note >= 10:
            self._last_fail_note = now
            self._say(f"cannot reach the broker at {self.host}:{self.port}. Use --host with the same "
                      f"address as [mqtt] host in the server's config.toml, and check that Mosquitto "
                      f"runs there. Still trying...")

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        if not self.stop_event.is_set():
            self._say(f"lost the broker ({reason_code}); reconnecting...")

    def _publish(self, sub: str, body: dict) -> None:
        self.client.publish(f"{self.prefix}/{sub}", json.dumps(body), qos=0)

    # The water and the regulation

    def _loop(self) -> None:
        last = time.time()
        next_telemetry = last
        while not self.stop_event.wait(0.25):
            now = time.time()
            self._step((now - last) * self.speed / 60.0, now)
            last = now
            if now >= next_telemetry and self.client.is_connected():
                next_telemetry = now + self.interval
                self._publish_telemetry()

    def trigger(self, word: str) -> str:
        """Start or end a scenario now, for live demos: drop, fix, hot, cool."""
        elapsed = time.time() - self.started
        with self.lock:
            if word == "drop":
                self.do_drop = (elapsed, None)
            elif word == "fix":
                self.do_drop = (self.do_drop[0] if self.do_drop[0] is not None else elapsed, elapsed)
            elif word == "hot":
                self.hot = (elapsed, None)
            elif word == "cool":
                self.hot = (self.hot[0] if self.hot[0] is not None else elapsed, elapsed)
            else:
                return f"unknown command {word!r}: use drop, fix, hot or cool"
            state = f"DO {self.do_pct:.1f} %, {self.temp_c:.2f} °C"
        return f"{word} at {elapsed:.0f} s ({state})"

    def read_commands(self, stream) -> None:
        """One word per line on the stream (stdin): drop, fix, hot, cool."""
        for line in stream:
            word = line.strip().lower()
            if word:
                self._say(self.trigger(word))

    def _active(self, window: tuple[float | None, float | None], now: float) -> bool:
        start, end = window
        elapsed = now - self.started
        return start is not None and elapsed >= start and (end is None or elapsed < end)

    def _step(self, minutes: float, now: float) -> None:
        ended = []
        with self.lock:
            # 1. Overrides whose time is up: back to the node's own regulation.
            for name, (until, cmd_id) in list(self.overrides.items()):
                if now >= until:
                    del self.overrides[name]
                    ended.append((name, cmd_id))
            # 2. Regulation with hysteresis, for what no override holds (air first, then O2).
            rules = {"air_boost": (self.do_pct < AIR_ON, self.do_pct > AIR_OFF),
                     "o2_valve": (self.do_pct < O2_ON, self.do_pct > O2_OFF),
                     "heater": (self.temp_c < HEAT_ON, self.temp_c > HEAT_OFF)}
            for name, (turn_on, turn_off) in rules.items():
                if name in self.overrides:
                    self.on[name] = True
                elif turn_on:
                    self.on[name] = True
                elif turn_off:
                    self.on[name] = False
            # 3. The water.
            problem = DO_PROBLEM if self._active(self.do_drop, now) else 0.0
            change = (DO_EXCHANGE * (DO_EQUILIBRIUM - self.do_pct) + AIR_GAIN * self.on["air_boost"]
                      + O2_GAIN * self.on["o2_valve"] + EMERGENCY_GAIN * self.on["o2_emergency"] - problem)
            self.do_pct = min(150.0, max(0.0, self.do_pct + change * minutes))
            target = HOT_C if self._active(self.hot, now) else AMBIENT_C
            self.temp_c += (TEMP_EXCHANGE * (target - self.temp_c) + HEATER_GAIN * self.on["heater"]) * minutes
            self.ph += 0.1 * (8.0 - self.ph) * minutes
        for name, cmd_id in ended:
            body = {"ok": True, "valve": name, "result": "auto_closed", "reason": "timer"}
            self._ack({"id": cmd_id, **body} if cmd_id else body)

    def _publish_telemetry(self) -> None:
        with self.lock:
            self.seq += 1
            message = {
                "seq": self.seq,
                "ts": int(time.time()),
                # A little noise on each reading, like a real probe.
                "do_pct": round(self.do_pct + self.rng.gauss(0, 0.3), 1),
                "temp_c": round(self.temp_c + self.rng.gauss(0, 0.05), 2),
                "ph": round(self.ph + self.rng.gauss(0, 0.01), 2),
                "mode": "manual" if self.overrides else "auto",
                "actuators": dict(self.on),
                "fault": None,
            }
        self._publish("telemetry", message)
        switched_on = [name for name, value in message["actuators"].items() if value]
        self._say(f"DO {message['do_pct']} %  temp {message['temp_c']} C  pH {message['ph']}  "
                  f"{message['mode']}  on: {', '.join(switched_on) or 'nothing'}")

    # Commands

    def _ack(self, body: dict) -> None:
        self._publish("ack", body)
        self._say(f"ack {body}")

    def _on_message(self, client, userdata, msg) -> None:
        if msg.retain:
            return  # a retained command is an old copy: never run it again
        try:
            cmd = json.loads(msg.payload)
        except json.JSONDecodeError:
            cmd = None
        if not isinstance(cmd, dict):
            self._ack({"ok": False, "error": "bad_json"})
            return
        self._say(f"command {cmd}")
        cmd_id = cmd.get("id")
        if cmd_id is not None and (not isinstance(cmd_id, str) or len(cmd_id) > 32):
            self._ack({"ok": False, "error": "bad_id"})
            return
        ack: dict = {"id": cmd_id} if cmd_id else {}

        ts = cmd.get("ts")
        if self.check_ts and ts is not None:
            if not isinstance(ts, (int, float)) or abs(time.time() - ts) > STALE_AFTER_S:
                self._ack({**ack, "ok": False, "error": "stale"})
                return

        valve = cmd.get("valve")
        action = cmd.get("action")
        if valve not in SWITCHABLE and valve != "feeder":
            self._ack({**ack, "ok": False, "error": "bad_valve"})
            return
        ack.update({"valve": valve, "action": action})
        if valve in self.refuse:
            self._ack({**ack, "ok": False, "error": "interlock"})
            return
        if valve == "feeder":
            self._feeder_command(cmd, ack)
        else:
            self._override_command(cmd, ack, valve, action)

    def _override_command(self, cmd: dict, ack: dict, valve: str, action: str) -> None:
        if action == "close":
            with self.lock:
                held = self.overrides.pop(valve, None)
                was_on = self.on[valve]
                self.on[valve] = False
            self._ack({**ack, "ok": True, "result": "closed" if (held or was_on) else "already_closed"})
            return
        if action != "open":
            self._ack({**ack, "ok": False, "error": "bad_action"})
            return
        duration = cmd.get("duration_s")
        if isinstance(duration, bool) or not isinstance(duration, int) or duration < 1:
            self._ack({**ack, "ok": False, "error": "bad_duration"})
            return
        if duration > self.max_duration_s:
            self._ack({**ack, "ok": False, "error": "duration_above_cap"})
            return
        with self.lock:
            extended = valve in self.overrides
            self.overrides[valve] = (time.time() + duration, cmd.get("id"))
            self.on[valve] = True
        self._ack({**ack, "ok": True, "result": "extended" if extended else "opened", "duration_s": duration})

    # Meals

    def _feeder_command(self, cmd: dict, ack: dict) -> None:
        action = cmd.get("action")
        if action == "stop":
            with self.lock:
                running = self.meal_stop
            if running is not None:
                running.set()
            self._ack({**ack, "ok": True, "result": "stopped" if running else "no_meal"})
            return
        if action != "meal":
            self._ack({**ack, "ok": False, "error": "bad_action"})
            return
        cap, pulse, meal_id = cmd.get("cap_g"), cmd.get("pulse_g"), cmd.get("meal_id")
        number = (int, float)
        if isinstance(cap, bool) or not isinstance(cap, number) or not 0 < cap <= MAX_CAP_G:
            self._ack({**ack, "ok": False, "error": "bad_cap"})
            return
        if isinstance(pulse, bool) or not isinstance(pulse, number) or pulse <= 0:
            self._ack({**ack, "ok": False, "error": "bad_pulse"})
            return
        if isinstance(meal_id, bool) or not isinstance(meal_id, int):
            self._ack({**ack, "ok": False, "error": "bad_meal_id"})
            return
        with self.lock:
            if self.meal_stop is not None:
                self._ack({**ack, "ok": False, "error": "busy"})
                return
            self.meal_stop = threading.Event()
            stop = self.meal_stop
        self._ack({**ack, "ok": True, "result": "started"})
        camera_obeyed = cmd.get("camera") == "active"
        threading.Thread(target=self._run_meal, args=(meal_id, float(cap), float(pulse), camera_obeyed, stop),
                         name="fake-meal", daemon=True).start()

    def _run_meal(self, meal_id: int, cap: float, pulse_g: float, camera_obeyed: bool,
                  stop: threading.Event) -> None:
        camera = "down" if self.camera_down else "ok"
        hunger = self.appetite_g * self.rng.uniform(0.85, 1.15)  # what the fish want this time
        baseline = round(self.rng.uniform(0.15, 0.25), 2)
        pulses, delivered, reason = 0, 0.0, "cap_reached"
        with self.lock:
            self.on["feeder"] = True
        self._publish("meal", {"meal_id": meal_id, "event": "started", "pulses": 0,
                               "delivered_g": 0, "camera": camera})
        if camera == "ok":  # the camera's look before the first pulse: the baseline
            self._publish("vision", {"meal_id": meal_id, "pulse": 0, "activity": baseline,
                                     "baseline": baseline, "pellets": 0, "stop": False})
        while delivered + pulse_g <= cap + 1e-9:
            if stop.wait(self.pulse_every):
                reason = "stopped"
                break
            pulses += 1
            delivered = round(delivered + pulse_g, 2)
            self._publish("meal", {"meal_id": meal_id, "event": "pulse", "pulses": pulses,
                                   "delivered_g": delivered, "camera": camera})
            if camera == "ok" and self._judge(meal_id, pulses, delivered / hunger, baseline) and camera_obeyed:
                reason = "fish_stopped"
                break
        with self.lock:
            self.on["feeder"] = False
            self.meal_stop = None
        self._publish("meal", {"meal_id": meal_id, "event": "ended", "pulses": pulses,
                               "delivered_g": delivered, "reason": reason, "camera": camera})
        self._say(f"meal {meal_id} ended: {delivered} g in {pulses} pulses ({reason})")

    def _judge(self, meal_id: int, pulse: int, fed_ratio: float, baseline: float) -> bool:
        """The camera's score of one pulse: lively fish and no pellets left while they are
        hungry; calm fish and pellets piling up once they have had enough."""
        if fed_ratio < 0.8:
            activity, pellets = self.rng.uniform(0.6, 0.9), self.rng.randint(0, 1)
        elif fed_ratio < 1.0:
            activity, pellets = self.rng.uniform(0.35, 0.5), self.rng.randint(1, 3)
        else:
            activity, pellets = baseline * self.rng.uniform(1.0, 1.2), self.rng.randint(4, 8)
        stop = pellets >= 4 or activity < baseline * 1.3
        self._publish("vision", {"meal_id": meal_id, "pulse": pulse, "activity": round(activity, 2),
                                 "baseline": baseline, "pellets": pellets, "stop": stop})
        return stop


def main() -> None:
    p = argparse.ArgumentParser(description="Simulated tank node and camera unit, for testing the "
                                            "server and the app.")
    p.add_argument("--host", default="localhost", help="broker address (Pi B, or localhost)")
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--prefix", default="hatchery/n1")
    p.add_argument("--interval", type=float, default=5.0, help="seconds between readings (the real node: 60)")
    p.add_argument("--speed", type=float, default=1.0,
                   help="simulated minutes per real minute (10 makes the water change 10 times faster)")
    p.add_argument("--username", default="")
    p.add_argument("--password", default="")
    p.add_argument("--hot-from", type=float, help="seconds after start when the room heats the water up")
    p.add_argument("--hot-until", type=float, help="seconds after start when that stops")
    p.add_argument("--do-drop-from", type=float, help="seconds after start when an oxygen problem starts")
    p.add_argument("--do-drop-until", type=float, help="seconds after start when it is fixed")
    p.add_argument("--refuse", nargs="*", default=[], help="actuators whose commands are refused (interlock)")
    p.add_argument("--no-ts-check", action="store_true", help="accept commands whatever their ts")
    p.add_argument("--max-duration", type=int, default=3600, help="longest override the node accepts, in s")
    p.add_argument("--appetite-g", type=float, default=30.0, help="grams the fish want per meal")
    p.add_argument("--pulse-every", type=float, default=2.0, help="seconds between feeder pulses")
    p.add_argument("--camera-down", action="store_true", help="simulate a camera unit that does not answer")
    p.add_argument("--seed", type=int, help="random seed, to repeat the same run")
    p.add_argument("--commands", action="store_true",
                   help="read live commands on stdin, one per line: drop, fix (oxygen problem), hot, cool")
    a = p.parse_args()

    node = FakeNode(a.host, a.port, a.prefix, a.interval, a.speed, a.username, a.password,
                    a.hot_from, a.hot_until, a.do_drop_from, a.do_drop_until, tuple(a.refuse),
                    not a.no_ts_check, a.max_duration, a.appetite_g, a.pulse_every, a.camera_down,
                    seed=a.seed)
    node.start()
    if a.commands:
        node._say("live commands on: type drop, fix, hot or cool, then Enter")
        threading.Thread(target=node.read_commands, args=(sys.stdin,), name="commands", daemon=True).start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        node.stop()


if __name__ == "__main__":
    main()
