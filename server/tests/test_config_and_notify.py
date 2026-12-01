"""The settings file and the Telegram messages."""

import logging

import pytest
from conftest import ROOT

from aquaserver.config import ConfigError, TelegramConfig, config_from_dict, load_config
from aquaserver.notify import Notifier


def test_example_config_loads():
    cfg = load_config(ROOT / "config.example.toml")
    assert cfg.mqtt.prefix == "hatchery/n1"
    assert cfg.thresholds["temp_c"].high_warning == 28.0
    assert cfg.units["temp_c"] == "°C"
    assert cfg.commands.actuators == ["o2_valve", "air_boost", "heater"]
    assert cfg.commands.labels["o2_emergency"] == "O2 emergency valve"
    assert cfg.thresholds["do_pct"].low_critical == 60.0
    assert cfg.feeding.plan == ["08:00", "11:00", "14:00", "17:00"]
    assert cfg.forecast.quantities == ["do_pct", "temp_c"]


def test_labels_add_to_the_defaults_and_plan_is_checked():
    cfg = config_from_dict({"commands": {"labels": {"heater": "Heater 1"}},
                            "feeding": {"plan": ["17:00", "8:30"]}})
    assert cfg.commands.labels["heater"] == "Heater 1" and cfg.commands.labels["o2_valve"] == "O2 valve"
    assert cfg.feeding.plan == ["08:30", "17:00"]
    with pytest.raises(ConfigError, match="not a time"):
        config_from_dict({"feeding": {"plan": ["25:00"]}})
    with pytest.raises(ConfigError, match="shadow"):
        config_from_dict({"feeding": {"camera_stop": "maybe"}})
    with pytest.raises(ConfigError, match="feeder"):
        config_from_dict({"commands": {"actuators": ["heater", "feeder"]}})
    with pytest.raises(ConfigError, match="must be a table"):
        config_from_dict({"commands": {"labels": "Heater"}})


def test_typos_and_bad_values_are_reported():
    with pytest.raises(ConfigError, match="Unknown setting 'hots'"):
        config_from_dict({"mqtt": {"hots": "x"}})
    with pytest.raises(ConfigError, match="whole number"):
        config_from_dict({"server": {"port": "8000"}})
    with pytest.raises(ConfigError, match="low_critical <= low_warning"):
        config_from_dict({"thresholds": {"temp_c": {"low_warning": 15, "low_critical": 18}}})
    with pytest.raises(ConfigError, match="plain topic"):
        config_from_dict({"mqtt": {"prefix": "hatchery/#"}})
    with pytest.raises(ConfigError, match="Unknown section"):
        config_from_dict({"mqttt": {}})


def test_missing_file_explains_what_to_do(tmp_path):
    with pytest.raises(ConfigError, match="Copy config.example.toml"):
        load_config(tmp_path / "config.toml")


def test_telegram_chats():
    sent = []
    cfg = TelegramConfig(bot_token="token", chat_ids=["1"], escalation_chat_ids=["2", "1"])
    n = Notifier(cfg, send=lambda chat, text: sent.append(chat), background=False)
    n.notify("normal")
    n.notify("escalated", escalation=True)
    assert sent == ["1", "1", "2"]                     # each chat once per message


def test_no_token_means_no_telegram():
    sent = []
    n = Notifier(TelegramConfig(chat_ids=["1"]), send=lambda chat, text: sent.append(chat), background=False)
    n.notify("hello")
    assert sent == []


def test_telegram_failure_is_only_logged(caplog):
    def broken(chat, text):
        raise OSError("network down")
    n = Notifier(TelegramConfig(bot_token="token", chat_ids=["1"]), send=broken, background=False)
    with caplog.at_level(logging.ERROR):
        n.notify("hello")                             # must not raise
    assert "Telegram message to chat 1 failed: network down" in caplog.text
