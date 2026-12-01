"""Alert rules, with a clock the tests move by hand."""

from conftest import send


def active(services, kind=None):
    return [a for a in services.alerts.list(active=True) if kind is None or a["kind"] == kind]


def no_silence_alarm(services):
    """These tests move the clock without new data; switch the silent-node rule off."""
    services.cfg.alerts.silence_after_s = 10**9


def messages(services):
    return [text for text, _ in services.notifier.messages]


def test_warning_then_critical_then_all_clear_after_10_min(services, clock):
    no_silence_alarm(services)
    send(services, "telemetry", {"temp_c": 22})
    assert active(services) == []

    send(services, "telemetry", {"temp_c": 29})           # above 28: warning
    [alert] = active(services)
    assert alert["level"] == "warning" and alert["quantity"] == "temp_c"
    assert "above the warning limit of 28 °C" in alert["message"]

    send(services, "telemetry", {"temp_c": 30})           # still warning: same alert, no new message
    send(services, "telemetry", {"temp_c": 33})           # above 32: raised to critical
    [alert] = active(services)
    assert alert["level"] == "critical" and alert["value"] == 33
    assert len(messages(services)) == 2

    send(services, "telemetry", {"temp_c": 22})           # back in range: countdown starts
    clock.advance(599)
    services.alerts.tick()
    assert len(active(services)) == 1                     # not yet 10 min

    send(services, "telemetry", {"temp_c": 29})           # out again: countdown restarts
    send(services, "telemetry", {"temp_c": 22})
    clock.advance(599)
    services.alerts.tick()
    assert len(active(services)) == 1
    clock.advance(2)
    services.alerts.tick()
    assert active(services) == []
    assert messages(services)[-1] == "[N1] All clear: temp_c has been back in range for 10 min."


def test_escalation_after_3_min_without_acknowledgment(services, clock):
    no_silence_alarm(services)
    send(services, "telemetry", {"temp_c": 10})           # below 12: critical
    clock.advance(179)
    services.alerts.tick()
    assert active(services)[0]["escalated_at"] is None
    clock.advance(2)
    services.alerts.tick()
    assert active(services)[0]["escalated_at"] == clock()
    text, escalation = services.notifier.messages[-1]
    assert escalation and text.startswith("[N1] ESCALATION, not acknowledged after 3 min: temp_c is 10")
    clock.advance(600)
    services.alerts.tick()                                # escalates once only
    assert sum(1 for _, esc in services.notifier.messages if esc) == 1


def test_warnings_do_not_escalate(services, clock):
    no_silence_alarm(services)
    send(services, "telemetry", {"temp_c": 29})           # warning
    clock.advance(600)
    services.alerts.tick()
    assert active(services)[0]["escalated_at"] is None
    assert not any(esc for _, esc in services.notifier.messages)


def test_escalation_counts_from_the_moment_it_became_critical(services, clock):
    no_silence_alarm(services)
    user = services.users.add("t@example.com", "Tech", "operator", "password-123")
    send(services, "telemetry", {"temp_c": 29})           # warning, acknowledged
    services.alerts.acknowledge(active(services)[0]["id"], user)
    clock.advance(600)
    send(services, "telemetry", {"temp_c": 33})           # critical now: needs its own acknowledgment
    [alert] = active(services)
    assert alert["level"] == "critical" and alert["acknowledged_at"] is None
    assert alert["raised_at"] == clock()
    clock.advance(179)
    services.alerts.tick()
    assert active(services)[0]["escalated_at"] is None
    clock.advance(2)
    services.alerts.tick()
    assert active(services)[0]["escalated_at"] == clock()


def test_acknowledgment_stops_escalation(services, clock):
    no_silence_alarm(services)
    user = services.users.add("t@example.com", "Tech", "operator", "password-123")
    send(services, "telemetry", {"temp_c": 10})
    alert_id = active(services)[0]["id"]
    clock.advance(60)
    acked = services.alerts.acknowledge(alert_id, user)
    assert acked["acknowledged_by"] == "Tech" and acked["acknowledged_at"] == clock()
    clock.advance(600)
    services.alerts.tick()
    assert active(services)[0]["escalated_at"] is None


def test_silent_node_then_back(services, clock):
    send(services, "telemetry", {"temp_c": 22})
    clock.advance(181)
    services.alerts.tick()
    [alert] = active(services)
    assert alert["kind"] == "node_offline" and alert["level"] == "critical"
    services.alerts.tick()                                # no duplicate
    assert len(active(services)) == 1
    send(services, "telemetry", {"temp_c": 22})           # data again: cleared at once
    assert active(services) == []


def test_no_false_silence_alarm_right_after_a_restart(services, clock):
    # The node was last heard long ago (server was off); the server just started.
    services.db.kv_set("node_last_seen", str(clock() - 7200), clock() - 7200)
    services.alerts.started_at = clock()
    services.alerts.tick()
    assert active(services) == []


# The link to the broker

def lose_broker(services, clock):
    """The server's link to the broker drops now, as MqttLink reports it."""
    services.link.connected, services.link.since = False, clock()


def get_broker_back(services, clock):
    services.link.connected, services.link.since = True, clock()


def test_node_states(services, clock):
    assert services.alerts.node_state() == "waiting"      # just started, nothing heard yet
    clock.advance(181)
    assert services.alerts.node_state() == "silent"
    send(services, "telemetry", {"temp_c": 22})
    assert services.alerts.node_state() == "online"
    clock.advance(10)
    send(services, "status", "offline")                   # the Last Will, passed on by the broker
    assert services.alerts.node_state() == "offline"
    clock.advance(10)
    send(services, "telemetry", {"temp_c": 22})           # heard again after it: alive
    assert services.alerts.node_state() == "online"


def test_lost_broker_shows_at_once_and_alerts_after_3_min(services, clock):
    send(services, "telemetry", {"temp_c": 22})
    lose_broker(services, clock)
    # The node's last message is recent, but without the broker the server cannot know.
    assert services.alerts.node_state() == "no_broker"
    clock.advance(170)
    services.alerts.tick()
    assert active(services) == []                          # a short outage is no alarm
    clock.advance(20)
    services.alerts.tick()
    [alert] = active(services)
    assert alert["kind"] == "broker_offline" and alert["level"] == "critical"
    assert alert["message"].startswith("No link to the broker for 3 min")
    clock.advance(600)
    services.alerts.tick()                                 # the node is not blamed for it
    assert [a["kind"] for a in active(services)] == ["broker_offline"]


def test_broker_back_clears_the_alert_and_gives_the_node_time(services, clock):
    send(services, "telemetry", {"temp_c": 22})
    lose_broker(services, clock)
    clock.advance(600)
    services.alerts.tick()
    assert [a["kind"] for a in active(services)] == ["broker_offline"]

    get_broker_back(services, clock)
    services.alerts.tick()
    assert active(services) == []                          # cleared, and no node alarm yet
    assert messages(services)[-1].endswith("All clear: the server is connected to the broker again.")
    assert services.alerts.node_state() == "waiting"       # last heard 10 min ago, before the outage
    clock.advance(30)
    send(services, "telemetry", {"temp_c": 22})
    assert services.alerts.node_state() == "online"


def test_broker_back_but_node_silent(services, clock):
    send(services, "telemetry", {"temp_c": 22})
    lose_broker(services, clock)
    clock.advance(60)
    get_broker_back(services, clock)
    clock.advance(170)
    services.alerts.tick()
    assert active(services) == []                          # the node still has time to speak
    clock.advance(20)
    services.alerts.tick()
    [alert] = active(services)
    assert alert["kind"] == "node_offline"
    assert services.alerts.node_state() == "silent"


def test_server_started_without_the_broker(services, clock):
    lose_broker(services, clock)                           # never connected since the start
    assert services.alerts.node_state() == "no_broker"
    clock.advance(181)
    services.alerts.tick()
    assert [a["kind"] for a in active(services)] == ["broker_offline"]


def test_sensor_fault_opens_and_clears(services):
    send(services, "telemetry", {"temp_c": None, "fault": ["temp_disconnected"]})
    [alert] = active(services)
    assert alert["kind"] == "sensor_fault" and "temp_disconnected" in alert["message"]
    send(services, "telemetry", {"temp_c": 22, "fault": None})
    assert active(services) == []


def test_quantity_without_thresholds_never_alerts(services):
    send(services, "telemetry", {"humidity": 100})
    assert active(services) == []
