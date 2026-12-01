"""Settings, read from a TOML file (config.toml by default).

Every setting has a default here, so config.toml only needs the values you
change. Sections and names match config.example.toml one to one. A typo in a
setting name stops the server at start-up with a clear message, instead of
being silently ignored.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any


class ConfigError(Exception):
    """config.toml is missing, has a typo, or has a value of the wrong type."""


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"  # 0.0.0.0 = reachable from other devices on the network
    port: int = 8000
    database: str = "aqua.db"
    token_hours: float = 12.0
    cors_origins: list[str] = field(default_factory=lambda: ["*"])
    access_log: bool = True


@dataclass
class MqttConfig:
    host: str = "192.168.1.10"  # Pi B, the broker
    port: int = 1883
    username: str = ""
    password: str = ""
    client_id: str = "aqua-server"
    prefix: str = "hatchery/n1"


@dataclass
class TankConfig:
    id: str = "n1"
    name: str = "Nursery tank N1"


# The five actuators of the report. Only some of them can be switched from the
# app (CommandsConfig.actuators); the others are only shown.
DEFAULT_LABELS = {
    "o2_valve": "O2 valve",
    "o2_emergency": "O2 emergency valve",
    "air_boost": "Air boost",
    "heater": "Heater",
    "feeder": "Feeder",
}


@dataclass
class CommandsConfig:
    # Actuators staff can switch on for a set time from the app. These are the
    # names the node accepts in the "valve" field of a command.
    actuators: list[str] = field(default_factory=lambda: ["o2_valve", "air_boost", "heater"])
    # Names shown in the app, for these actuators and the others the node reports.
    labels: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LABELS))
    max_duration_s: int = 3600
    confirm_window_s: int = 60
    ack_timeout_s: float = 10.0
    send_ts: bool = True


@dataclass
class AlertsConfig:
    escalate_after_s: int = 180
    clear_after_s: int = 600
    silence_after_s: int = 180


@dataclass
class ForecastConfig:
    quantities: list[str] = field(default_factory=lambda: ["do_pct", "temp_c"])
    horizon_h: int = 6           # how far ahead the forecast goes
    step_min: int = 10           # one forecast point every 10 min
    history_min: int = 15        # the built-in trend model looks at the last 15 min (60 min warned too late, see tests)
    every_s: int = 60            # recompute every minute
    alert_within_min: int = 30   # alert when a critical limit is forecast sooner than this
    model: str = "trend"         # or "package.module:function" for the team's model


@dataclass
class FeedingConfig:
    camera_stop: str = "shadow"  # shadow: the camera's stop is only recorded; active: it stops the feeder
    plan: list[str] = field(default_factory=lambda: ["08:00", "11:00", "14:00", "17:00"])
    cap_g: float = 50.0          # usual cap of one meal
    max_cap_g: float = 200.0     # highest cap an operator can set
    pulse_g: float = 2.0         # grams per feeder pulse
    do_quantity: str = "do_pct"  # the oxygen reading the gate checks ("" = no oxygen check)
    suspend_below: float = 70.0
    reduce_below: float = 80.0
    reduce_factor: float = 0.5
    appetite_drop_pct: float = 40.0  # alert when a meal is this much below the recent average
    appetite_meals: int = 5          # how many previous meals make the average
    meal_timeout_min: int = 30       # a meal with no end report after this is "unfinished"


@dataclass
class Threshold:
    low_warning: float | None = None
    high_warning: float | None = None
    low_critical: float | None = None
    high_critical: float | None = None


@dataclass
class TelegramConfig:
    bot_token: str = ""
    chat_ids: list[str] = field(default_factory=list)
    escalation_chat_ids: list[str] = field(default_factory=list)


@dataclass
class Config:
    server: ServerConfig = field(default_factory=ServerConfig)
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    tank: TankConfig = field(default_factory=TankConfig)
    commands: CommandsConfig = field(default_factory=CommandsConfig)
    alerts: AlertsConfig = field(default_factory=AlertsConfig)
    forecast: ForecastConfig = field(default_factory=ForecastConfig)
    feeding: FeedingConfig = field(default_factory=FeedingConfig)
    thresholds: dict[str, Threshold] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)


_SECTIONS = ("server", "mqtt", "tank", "commands", "alerts", "forecast", "feeding", "telegram")


def load_config(path: str | Path) -> Config:
    """Read and check the TOML file. Raises ConfigError with a readable message."""
    path = Path(path)
    if not path.is_file():
        raise ConfigError(
            f"{path} not found. Copy config.example.toml to {path.name} and edit it."
        )
    try:
        with path.open("rb") as fh:  # tomllib wants the file in binary mode
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc
    return config_from_dict(data)


def config_from_dict(data: dict[str, Any]) -> Config:
    """Build a Config from already-parsed TOML (also used by the tests)."""
    cfg = Config()
    for name, value in data.items():
        if name in _SECTIONS:
            _expect_table(value, name)
            _fill(getattr(cfg, name), value, name)
        elif name == "thresholds":
            _expect_table(value, name)
            for quantity, limits in value.items():
                _expect_table(limits, f"thresholds.{quantity}")
                threshold = Threshold()
                _fill(threshold, limits, f"thresholds.{quantity}")
                cfg.thresholds[quantity] = threshold
        elif name == "units":
            _expect_table(value, name)
            cfg.units = {str(k): str(v) for k, v in value.items()}
        else:
            raise ConfigError(f"Unknown section [{name}].")
    _check(cfg)
    return cfg


def parse_hhmm(text: str) -> tuple[int, int] | None:
    """ "08:00" -> (8, 0); None if it is not a time of day."""
    hours, _, minutes = text.strip().partition(":")
    if not (hours.isdigit() and minutes.isdigit() and len(minutes) == 2):
        return None
    h, m = int(hours), int(minutes)
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


def _expect_table(value: Any, where: str) -> None:
    if not isinstance(value, dict):
        raise ConfigError(f"[{where}] must be a table of settings.")


def _fill(target: Any, values: dict[str, Any], where: str) -> None:
    """Copy values into a settings object, checking names and types."""
    known = {f.name for f in fields(target)}
    for key, value in values.items():
        if key not in known:
            raise ConfigError(
                f"Unknown setting '{key}' in [{where}]. Known settings: {', '.join(sorted(known))}."
            )
        current = getattr(target, key)
        setattr(target, key, _coerce(value, current, f"{where}.{key}"))


def _coerce(value: Any, current: Any, name: str) -> Any:
    """Convert a TOML value to the type of the default value it replaces."""
    # bool is checked first because, in Python, True is also an int.
    if isinstance(current, bool):
        if not isinstance(value, bool):
            raise ConfigError(f"{name} must be true or false.")
        return value
    if isinstance(current, int):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
            raise ConfigError(f"{name} must be a whole number.")
        return int(value)
    if isinstance(current, float) or current is None:  # None: optional threshold
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{name} must be a number.")
        return float(value)
    if isinstance(current, str):
        if not isinstance(value, str):
            raise ConfigError(f'{name} must be text in quotes, like "abc".')
        return value
    if isinstance(current, list):
        if not isinstance(value, list):
            raise ConfigError(f'{name} must be a list, like ["a", "b"].')
        return [str(item) for item in value]  # chat ids may be written as numbers
    if isinstance(current, dict):
        if not isinstance(value, dict):
            raise ConfigError(f'{name} must be a table, like {{ heater = "Heater" }}.')
        # Added to the defaults, so you only write the names you want to change.
        return {**current, **{str(k): str(v) for k, v in value.items()}}
    raise ConfigError(f"{name} has an unsupported type.")


def _check(cfg: Config) -> None:
    """Catch settings that are valid TOML but would break the server."""
    prefix = cfg.mqtt.prefix.strip().strip("/")
    if not prefix or "+" in prefix or "#" in prefix:
        raise ConfigError('mqtt.prefix must be a plain topic like "hatchery/n1".')
    cfg.mqtt.prefix = prefix

    c = cfg.commands
    if not c.actuators:
        raise ConfigError("commands.actuators must list at least one actuator.")
    if "feeder" in c.actuators:
        raise ConfigError('commands.actuators must not list "feeder": meals go through [feeding].')
    if c.max_duration_s < 1:
        raise ConfigError("commands.max_duration_s must be at least 1.")
    if c.confirm_window_s < 5:
        raise ConfigError("commands.confirm_window_s must be at least 5 seconds.")
    if c.ack_timeout_s <= 0:
        raise ConfigError("commands.ack_timeout_s must be more than 0.")

    f = cfg.forecast
    if f.horizon_h < 1 or f.step_min < 1 or f.history_min < 5 or f.every_s < 5:
        raise ConfigError("forecast: horizon_h >= 1, step_min >= 1, history_min >= 5 and every_s >= 5.")
    if f.alert_within_min < 1:
        raise ConfigError("forecast.alert_within_min must be at least 1.")
    if f.model != "trend" and ":" not in f.model:
        raise ConfigError('forecast.model must be "trend" or "package.module:function".')

    fd = cfg.feeding
    if fd.camera_stop not in ("shadow", "active"):
        raise ConfigError('feeding.camera_stop must be "shadow" or "active".')
    times = []
    for text in fd.plan:
        hm = parse_hhmm(text)
        if hm is None:
            raise ConfigError(f'feeding.plan: "{text}" is not a time like "08:00".')
        times.append(f"{hm[0]:02d}:{hm[1]:02d}")
    if len(set(times)) != len(times):
        raise ConfigError("feeding.plan lists the same time twice.")
    fd.plan = sorted(times)
    if not 0 < fd.cap_g <= fd.max_cap_g:
        raise ConfigError("feeding: cap_g must be more than 0 and at most max_cap_g.")
    if fd.pulse_g <= 0:
        raise ConfigError("feeding.pulse_g must be more than 0.")
    if not 0 < fd.reduce_factor <= 1:
        raise ConfigError("feeding.reduce_factor must be more than 0 and at most 1.")
    if fd.suspend_below > fd.reduce_below:
        raise ConfigError("feeding: suspend_below must not be above reduce_below.")
    if fd.appetite_meals < 1 or fd.meal_timeout_min < 1:
        raise ConfigError("feeding: appetite_meals and meal_timeout_min must be at least 1.")
    if not 0 < fd.appetite_drop_pct <= 100:
        raise ConfigError("feeding.appetite_drop_pct must be more than 0 and at most 100.")

    for quantity, t in cfg.thresholds.items():
        ordered = [t.low_critical, t.low_warning, t.high_warning, t.high_critical]
        present = [v for v in ordered if v is not None]
        if present != sorted(present):
            raise ConfigError(
                f"thresholds.{quantity}: limits must go low_critical <= low_warning "
                f"<= high_warning <= high_critical."
            )
