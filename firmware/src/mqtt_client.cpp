#include "mqtt_client.h"

#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <esp_sntp.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <math.h>
#include <string.h>
#include <time.h>

#include "config.h"

namespace net {
namespace {

// ------------------------------------------------------------------ identity and topics
char devId[16];  // "node-a1b2c3"
char macText[18];
char topicTelemetry[48];
char topicCmd[48];
char topicAck[48];
char topicStatus[48];
char topicInfo[48];

WiFiClient tcp;
PubSubClient mqtt(tcp);
IPAddress brokerIp;
bool brokerIpValid = false;

// ------------------------------------------------------------------ WiFi state machine
enum class WifiState : uint8_t { Connecting, Up, Backoff };
WifiState wifiState = WifiState::Backoff;
uint32_t wifiSinceMs = 0;  // when the current state was entered
uint32_t wifiWaitMs = 0;   // wait chosen for the current Backoff period
uint32_t wifiBackoffMs = WIFI_BACKOFF_MIN_MS;

// ------------------------------------------------------------------ MQTT state machine
enum class MqttState : uint8_t { Down, Waiting, Up };
MqttState mqttState = MqttState::Down;
uint32_t mqttSinceMs = 0;
uint32_t mqttWaitMs = 0;
uint32_t mqttBackoffMs = MQTT_BACKOFF_MIN_MS;
uint32_t mqttUpAtMs = 0;
uint32_t mqttDownAtMs = 0;  // start of the current offline period

// ------------------------------------------------------------------ time
bool ntpStarted = false;
volatile bool ntpSynced = false;  // written by the SNTP task, read by the loop

// ------------------------------------------------------------------ commands
struct Ack {
  char id[CMD_ID_MAX_LEN + 1] = "";
  int8_t valve = -1;   // valves::Id, or -1 when unknown
  int8_t action = -1;  // 1 open, 0 close, -1 unknown
  bool ok = false;
  const char* result = "";  // static strings only
  const char* error = "";
  uint32_t durationS = 0;
  bool capped = false;
};
Ack recent[CMD_ID_CACHE_SIZE];  // executed commands, for duplicate detection
uint8_t recentNext = 0;

// ------------------------------------------------------------------ helpers
uint32_t doubled(uint32_t valueMs, uint32_t capMs) { return valueMs >= capMs / 2 ? capMs : valueMs * 2; }

uint32_t jittered(uint32_t baseMs) {
  const uint32_t spreadMs = baseMs * BACKOFF_JITTER_PCT / 100;
  return baseMs - spreadMs + static_cast<uint32_t>(random(0, static_cast<long>(2 * spreadMs + 1)));
}

void onTimeSync(struct timeval*) { ntpSynced = true; }

bool clockValid() { return ntpSynced && time(nullptr) >= MIN_VALID_EPOCH; }

uint32_t uptimeS() { return static_cast<uint32_t>(esp_timer_get_time() / 1000000LL); }

// Adds ts and ts_src for something that happened ageS seconds ago.
void addTimestamp(JsonDocument& doc, uint32_t ageS) {
  if (clockValid()) {
    doc["ts"] = static_cast<uint32_t>(time(nullptr)) - ageS;
    doc["ts_src"] = "ntp";
  } else {
    const uint32_t up = uptimeS();
    doc["ts"] = up > ageS ? up - ageS : 0;
    doc["ts_src"] = "uptime";
  }
}

double round2(float value) { return round(static_cast<double>(value) * 100.0) / 100.0; }

bool publishJson(const char* topic, const JsonDocument& doc, bool retained) {
  char payload[MQTT_BUFFER_SIZE];
  const size_t length = measureJson(doc);
  if (length >= sizeof(payload)) return false;
  serializeJson(doc, payload, sizeof(payload));
  return mqtt.publish(topic, reinterpret_cast<const uint8_t*>(payload), length, retained);
}

const char* resetReasonName(esp_reset_reason_t reason) {
  switch (reason) {
    case ESP_RST_POWERON:
      return "power_on";
    case ESP_RST_EXT:
      return "external_pin";
    case ESP_RST_SW:
      return "software";
    case ESP_RST_PANIC:
      return "panic";
    case ESP_RST_INT_WDT:
      return "interrupt_wdt";
    case ESP_RST_TASK_WDT:
      return "task_wdt";
    case ESP_RST_WDT:
      return "other_wdt";
    case ESP_RST_DEEPSLEEP:
      return "deep_sleep";
    case ESP_RST_BROWNOUT:
      return "brownout";
    default:
      return "unknown";
  }
}

void publishInfo() {
  JsonDocument doc;
  doc["fw"] = FW_VERSION;
  doc["mac"] = macText;
  doc["ip"] = WiFi.localIP().toString();
  doc["reset_reason"] = resetReasonName(esp_reset_reason());
  publishJson(topicInfo, doc, true);
}

// ------------------------------------------------------------------ commands
void publishAck(const Ack& ack, bool duplicate) {
  JsonDocument doc;
  if (ack.id[0] != '\0') doc["id"] = ack.id;
  doc["ok"] = ack.ok;
  if (ack.valve >= 0) doc["valve"] = valves::name(static_cast<valves::Id>(ack.valve));
  if (ack.action >= 0) doc["action"] = ack.action == 1 ? "open" : "close";
  if (ack.ok) {
    doc["result"] = ack.result;
    if (ack.action == 1) {
      doc["duration_s"] = ack.durationS;
      doc["capped"] = ack.capped;
    }
  } else {
    doc["error"] = ack.error;
  }
  if (duplicate) doc["duplicate"] = true;
  addTimestamp(doc, 0);
  publishJson(topicAck, doc, false);
  Serial.printf("[cmd] id '%s': %s%s\n", ack.id, ack.ok ? ack.result : ack.error, duplicate ? " (duplicate)" : "");
}

const Ack* findRecent(const char* id) {
  for (const Ack& a : recent) {
    if (a.id[0] != '\0' && strcmp(a.id, id) == 0) return &a;
  }
  return nullptr;
}

void remember(const Ack& ack) {
  recent[recentNext] = ack;
  recentNext = (recentNext + 1) % CMD_ID_CACHE_SIZE;
}

// Validates one command and runs it if it is valid. When the id was already
// executed, sets duplicate and returns the stored result instead.
Ack runCommand(const char* data, size_t length, bool& duplicate) {
  Ack ack;
  duplicate = false;
  if (length > CMD_MAX_PAYLOAD) {
    ack.error = "too_large";
    return ack;
  }
  JsonDocument doc;
  if (deserializeJson(doc, data, length) || !doc.is<JsonObject>()) {
    ack.error = "bad_json";
    return ack;
  }

  JsonVariantConst id = doc["id"];
  if (!id.isNull()) {
    const char* text = id.is<const char*>() ? id.as<const char*>() : nullptr;
    const size_t n = text != nullptr ? strlen(text) : 0;
    if (n == 0 || n > CMD_ID_MAX_LEN) {
      ack.error = "bad_id";
      return ack;
    }
    memcpy(ack.id, text, n + 1);
    const Ack* seen = findRecent(ack.id);
    if (seen != nullptr) {
      duplicate = true;
      return *seen;
    }
  }

  JsonVariantConst ts = doc["ts"];
  if (!ts.isNull()) {
    if (!ts.is<uint32_t>()) {
      ack.error = "bad_ts";
      return ack;
    }
    if (!clockValid()) {
      ack.error = "no_clock";
      return ack;
    }
    const int64_t ageS = static_cast<int64_t>(time(nullptr)) - static_cast<int64_t>(ts.as<uint32_t>());
    if (ageS > static_cast<int64_t>(CMD_MAX_AGE_S) || ageS < -static_cast<int64_t>(CMD_MAX_AGE_S)) {
      ack.error = "stale";
      return ack;
    }
  }

  JsonVariantConst valveField = doc["valve"];
  valves::Id valve = valves::WATER;
  if (!valveField.is<const char*>() || !valves::fromName(valveField.as<const char*>(), valve)) {
    ack.error = "bad_valve";
    return ack;
  }
  ack.valve = static_cast<int8_t>(valve);

  JsonVariantConst actionField = doc["action"];
  const char* action = actionField.is<const char*>() ? actionField.as<const char*>() : "";
  if (strcmp(action, "open") == 0) {
    ack.action = 1;
  } else if (strcmp(action, "close") == 0) {
    ack.action = 0;
  } else {
    ack.error = "bad_action";
    return ack;
  }

  if (ack.action == 0) {
    ack.ok = true;
    ack.result = valves::close(valve) ? "closed" : "already_closed";
    return ack;
  }

  JsonVariantConst durationField = doc["duration_s"];
  if (!durationField.is<uint32_t>() || durationField.as<uint32_t>() == 0) {
    ack.error = "bad_duration";
    return ack;
  }
  const uint32_t durationS = durationField.as<uint32_t>();
  if (durationS > VALVE_HARD_MAX_OPEN_S) {
    ack.error = "duration_above_cap";
    return ack;
  }

  const valves::OpenResult opened = valves::open(valve, durationS, ack.id, millis());
  switch (opened.status) {
    case valves::OpenStatus::Opened:
      ack.result = "opened";
      break;
    case valves::OpenStatus::Extended:
      ack.result = "extended";
      break;
    case valves::OpenStatus::RejectedInterlock:
      ack.error = "interlock";
      return ack;
    case valves::OpenStatus::RejectedDuration:
      ack.error = "bad_duration";
      return ack;
  }
  ack.ok = true;
  ack.durationS = opened.effectiveS;
  ack.capped = opened.capped;
  return ack;
}

void onMessage(char* topic, byte* payload, unsigned int length) {
  // An empty message is how a retained message is deleted, not a command.
  if (strcmp(topic, topicCmd) != 0 || length == 0) return;
  // payload points into PubSubClient's buffer, which the ack publish reuses:
  // runCommand() copies everything it needs before publishAck() runs.
  bool duplicate = false;
  const Ack ack = runCommand(reinterpret_cast<const char*>(payload), length, duplicate);
  if (ack.ok && ack.id[0] != '\0' && !duplicate) remember(ack);
  publishAck(ack, duplicate);
}

// ------------------------------------------------------------------ WiFi
void wifiStartAttempt(uint32_t nowMs) {
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);  // returns at once
  wifiState = WifiState::Connecting;
  wifiSinceMs = nowMs;
}

void wifiEnterBackoff(uint32_t nowMs) {
  WiFi.disconnect();  // stop the driver's own attempt before the next begin()
  wifiWaitMs = jittered(wifiBackoffMs);
  wifiBackoffMs = doubled(wifiBackoffMs, WIFI_BACKOFF_MAX_MS);
  wifiState = WifiState::Backoff;
  wifiSinceMs = nowMs;
}

void wifiUpdate(uint32_t nowMs) {
  const bool linked = WiFi.status() == WL_CONNECTED;
  switch (wifiState) {
    case WifiState::Connecting:
      if (linked) {
        wifiState = WifiState::Up;
        wifiBackoffMs = WIFI_BACKOFF_MIN_MS;
        Serial.printf("[wifi] up, ip %s, rssi %d dBm\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
        if (!ntpStarted) {
          configTime(0, 0, NTP_SERVER_1, NTP_SERVER_2);  // UTC; SNTP runs in its own task
          ntpStarted = true;
        }
      } else if (nowMs - wifiSinceMs >= WIFI_CONNECT_TIMEOUT_MS) {
        Serial.println("[wifi] attempt timed out");
        wifiEnterBackoff(nowMs);
      }
      break;
    case WifiState::Up:
      if (!linked) {
        Serial.println("[wifi] link lost");
        wifiEnterBackoff(nowMs);
      }
      break;
    case WifiState::Backoff:
      if (nowMs - wifiSinceMs >= wifiWaitMs) wifiStartAttempt(nowMs);
      break;
  }
}

// ------------------------------------------------------------------ MQTT
void mqttWait(uint32_t nowMs, uint32_t waitMs) {
  mqttState = MqttState::Waiting;
  mqttSinceMs = nowMs;
  mqttWaitMs = waitMs;
}

void mqttRetryLater(uint32_t nowMs) {
  mqttWait(nowMs, jittered(mqttBackoffMs));
  mqttBackoffMs = doubled(mqttBackoffMs, MQTT_BACKOFF_MAX_MS);
}

void mqttLost(uint32_t nowMs, const char* why) {
  Serial.printf("[mqtt] lost (%s, state %d)\n", why, mqtt.state());
  tcp.stop();  // no DISCONNECT packet, so the broker publishes our Last Will
  mqttDownAtMs = nowMs;
  if (nowMs - mqttUpAtMs >= MQTT_STABLE_MS) mqttBackoffMs = MQTT_BACKOFF_MIN_MS;
  if (wifiState == WifiState::Up) {
    mqttRetryLater(nowMs);
  } else {
    mqttState = MqttState::Down;
  }
}

bool mqttConnect() {
  if (!brokerIpValid) return false;
  // PubSubClient::connect() reuses an already open socket, and its own TCP
  // connect takes no timeout, so the socket is opened here with one.
  if (!tcp.connect(brokerIp, MQTT_PORT, MQTT_TCP_TIMEOUT_MS)) return false;
  const bool auth = MQTT_USERNAME[0] != '\0';
  if (!mqtt.connect(devId, auth ? MQTT_USERNAME : nullptr, auth ? MQTT_PASSWORD : nullptr, topicStatus, 1, true,
                    "offline", true)) {
    tcp.stop();
    return false;
  }
  // Delete any retained command before subscribing, so an old one is never delivered.
  mqtt.publish(topicCmd, reinterpret_cast<const uint8_t*>(""), 0, true);
  mqtt.publish(topicStatus, "online", true);
  publishInfo();
  if (!mqtt.subscribe(topicCmd, 1)) {
    tcp.stop();
    return false;
  }
  return true;
}

void mqttUpdate(uint32_t nowMs) {
  if (mqttState == MqttState::Up) {
    if (wifiState != WifiState::Up) {
      mqttLost(nowMs, "wifi down");
    } else if (!mqtt.loop()) {  // false once the connection is gone
      mqttLost(nowMs, "connection closed");
    }
    return;
  }
  if (wifiState != WifiState::Up) {
    mqttState = MqttState::Down;
    return;
  }
  if (mqttState == MqttState::Down) mqttWait(nowMs, 0);  // WiFi just came up: try at once
  if (nowMs - mqttSinceMs < mqttWaitMs) return;

  if (mqttConnect()) {
    mqttState = MqttState::Up;
    mqttUpAtMs = millis();
    Serial.printf("[mqtt] connected as %s\n", devId);
  } else {
    Serial.printf("[mqtt] connect failed (state %d)\n", mqtt.state());
    mqttRetryLater(millis());
  }
}

}  // namespace

// ------------------------------------------------------------------ public functions
void begin() {
  const uint64_t efuseMac = ESP.getEfuseMac();  // base MAC, used by the WiFi station
  uint8_t mac[6];
  for (uint8_t i = 0; i < 6; ++i) mac[i] = static_cast<uint8_t>(efuseMac >> (8 * i));
  snprintf(macText, sizeof(macText), "%02X:%02X:%02X:%02X:%02X:%02X", mac[0], mac[1], mac[2], mac[3], mac[4],
           mac[5]);
  snprintf(devId, sizeof(devId), "%s%02x%02x%02x", DEVICE_ID_PREFIX, mac[3], mac[4], mac[5]);
  snprintf(topicTelemetry, sizeof(topicTelemetry), "%s/%s/telemetry", TOPIC_ROOT, devId);
  snprintf(topicCmd, sizeof(topicCmd), "%s/%s/cmd", TOPIC_ROOT, devId);
  snprintf(topicAck, sizeof(topicAck), "%s/%s/ack", TOPIC_ROOT, devId);
  snprintf(topicStatus, sizeof(topicStatus), "%s/%s/status", TOPIC_ROOT, devId);
  snprintf(topicInfo, sizeof(topicInfo), "%s/%s/info", TOPIC_ROOT, devId);

  brokerIpValid = brokerIp.fromString(GATEWAY_IP);
  if (!brokerIpValid) Serial.printf("[mqtt] GATEWAY_IP \"%s\" is not an IPv4 address: MQTT disabled\n", GATEWAY_IP);
  mqtt.setServer(brokerIp, MQTT_PORT);
  mqtt.setKeepAlive(MQTT_KEEPALIVE_S);
  mqtt.setSocketTimeout(MQTT_SOCKET_TIMEOUT_S);
  if (!mqtt.setBufferSize(MQTT_BUFFER_SIZE)) Serial.println("[mqtt] could not allocate the MQTT buffer");
  mqtt.setCallback(onMessage);

  sntp_set_time_sync_notification_cb(onTimeSync);

  WiFi.persistent(false);        // do not rewrite the credentials to flash on every begin()
  WiFi.setAutoReconnect(false);  // reconnecting is wifiUpdate()'s job, not the driver's
  WiFi.setHostname(devId);
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);  // modem sleep would delay incoming commands
  const uint32_t nowMs = millis();
  mqttDownAtMs = nowMs;
  wifiStartAttempt(nowMs);
  Serial.printf("[net] device %s, mac %s\n", devId, macText);
}

void update(uint32_t nowMs) {
  wifiUpdate(nowMs);
  mqttUpdate(nowMs);
}

bool mqttConnected() { return mqttState == MqttState::Up; }

uint32_t offlineForMs(uint32_t nowMs) { return mqttState == MqttState::Up ? 0 : nowMs - mqttDownAtMs; }

const char* deviceId() { return devId; }

bool publishTelemetry(const sensors::Reading& reading, uint32_t seq) {
  if (mqttState != MqttState::Up) return false;
  JsonDocument doc;
  doc["seq"] = seq;
  addTimestamp(doc, (millis() - reading.takenAtMs) / 1000);
  doc["uptime_s"] = uptimeS();
  if (reading.tempValid) {
    doc["temp_c"] = round2(reading.tempC);
  } else {
    doc["temp_c"] = nullptr;
  }
  if (reading.phValid) {
    doc["ph"] = round2(reading.ph);
  } else {
    doc["ph"] = nullptr;
  }
  doc["ph_tc"] = reading.phValid && reading.phCompensated;
  doc["ph_mv"] = static_cast<int32_t>(lroundf(reading.phMv));
  JsonObject valveStates = doc["valves"].to<JsonObject>();
  valveStates["water"] = valves::isOpen(valves::WATER);
  valveStates["oxygen"] = valves::isOpen(valves::OXYGEN);
  const char* faults[6];
  const uint8_t faultCount = sensors::faultNames(reading.faults, faults, 6);
  if (faultCount == 0) {
    doc["fault"] = nullptr;
  } else {
    JsonArray list = doc["fault"].to<JsonArray>();
    for (uint8_t i = 0; i < faultCount; ++i) list.add(faults[i]);
  }
  doc["rssi"] = WiFi.RSSI();
  return publishJson(topicTelemetry, doc, false);
}

bool publishAutoClose(valves::Id id, valves::CloseReason reason, const char* cmdId, uint32_t ageS) {
  if (mqttState != MqttState::Up) return false;
  JsonDocument doc;
  if (cmdId != nullptr && cmdId[0] != '\0') doc["id"] = cmdId;
  doc["ok"] = true;
  doc["valve"] = valves::name(id);
  doc["result"] = "auto_closed";
  doc["reason"] = valves::reasonName(reason);
  addTimestamp(doc, ageS);
  return publishJson(topicAck, doc, false);
}

}  // namespace net
