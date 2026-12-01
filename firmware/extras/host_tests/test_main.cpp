// Host tests: the real firmware sources (main.cpp, sensors, valves, mqtt_client)
// run against scripted mocks of the ESP32 core, WiFi, PubSubClient and the DS18B20.
// The expected numbers assume the default values in include/config.h.
#include <ArduinoJson.h>

#include "DallasTemperature.h"
#include "PubSubClient.h"
#include "WiFi.h"
#include "driver/gpio.h"
#include "esp_sntp.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "config.h"

// ------------------------------------------------------------------ mock state
uint32_t g_millis = 0;
int64_t g_uptimeUs = 0;
SerialMock Serial;
EspMock ESP;
WiFiClass WiFi;
bool g_apUp = true, g_brokerUp = true, g_brokerHostDown = false, g_linkUp = true;
uint32_t g_wifiAssocMs = 2500;
std::vector<uint32_t> g_tcpAttempts;
std::vector<Published> g_published;
std::vector<std::string> g_events;
PubSubClient* g_client = nullptr;
sntp_sync_time_cb_t g_sntpCb = nullptr;
uint32_t g_wdtTimeoutS = 0, g_wdtFeeds = 0;
bool g_wdtPanic = false, g_wdtAdded = false;
int g_level[64];
bool g_isOutput[64];
std::vector<std::string> g_gpioLog;
bool g_probePresent = true, g_probeConverts = true;
float g_probeTempC = 21.5f;
int g_dallasBegins = 0;
std::vector<uint32_t> g_tempReadDelays;
int g_phMv = 1460, g_phNoiseStep = 2;
std::vector<uint32_t> g_phReadTimes;
bool g_ntpConfigured = false;

int WiFiClient::connect(IPAddress, uint16_t, int32_t timeoutMs) {
  g_tcpAttempts.push_back(millis());
  if (g_brokerHostDown || !g_apUp) {  // no answer at all: the call waits for its timeout
    g_millis += static_cast<uint32_t>(timeoutMs);
    g_uptimeUs += static_cast<int64_t>(timeoutMs) * 1000;
    return 0;
  }
  if (!g_brokerUp) return 0;  // port closed: refused at once
  open_ = true;
  return 1;
}

long random(long lo, long hi) {
  static uint32_t s = 12345;
  s = s * 1103515245u + 12345u;
  return hi <= lo ? lo : lo + static_cast<long>((s >> 8) % static_cast<uint32_t>(hi - lo));
}

uint32_t analogReadMilliVolts(uint8_t) {
  static const int pattern[5] = {-2, -1, 0, 1, 2};
  static uint32_t n = 0;
  g_phReadTimes.push_back(millis());
  return static_cast<uint32_t>(g_phMv + pattern[n++ % 5] * g_phNoiseStep);
}

int SerialMock::printf(const char* fmt, ...) {
  if (!getenv("VERBOSE")) return 0;
  fprintf(stderr, "%10lu  ", static_cast<unsigned long>(g_millis));
  va_list ap;
  va_start(ap, fmt);
  int n = vfprintf(stderr, fmt, ap);
  va_end(ap);
  return n;
}
void SerialMock::println(const char* s) { printf("%s\n", s); }
void configTime(long, int, const char*, const char*, const char*) { g_ntpConfigured = true; }

void setup();
void loop();

// ------------------------------------------------------------------ helpers
int failures = 0;
#define CHECK(cond, ...)                              \
  do {                                                \
    if (cond) {                                       \
      printf("  ok    ");                             \
    } else {                                          \
      ++failures;                                     \
      printf("  FAIL  [line %d] ", __LINE__);         \
    }                                                 \
    printf(__VA_ARGS__);                              \
    printf("\n");                                     \
  } while (0)

const char* kId = "node-a1b2c3";
std::string topic(const char* name) { return std::string("aqua/") + kId + "/" + name; }

void step(uint32_t ms) {
  g_millis += ms;
  g_uptimeUs += static_cast<int64_t>(ms) * 1000;
}
void run(uint32_t ms) {
  for (uint32_t i = 0; i < ms; ++i) {
    loop();
    step(1);
  }
}
template <class F>
bool runUntil(F done, uint32_t maxMs) {
  for (uint32_t i = 0; i < maxMs; ++i) {
    loop();
    if (done()) return true;
    step(1);
  }
  return false;
}
std::vector<Published> on(const char* name, size_t from = 0) {
  std::vector<Published> out;
  for (size_t i = from; i < g_published.size(); ++i)
    if (g_published[i].topic == topic(name)) out.push_back(g_published[i]);
  return out;
}
JsonDocument json(const std::string& s) {
  JsonDocument d;
  deserializeJson(d, s);
  return d;
}
bool near(JsonVariantConst v, double x) { return !v.isNull() && fabs(v.as<double>() - x) < 1e-4; }
bool hasEvent(const std::string& e) {
  for (auto& x : g_events)
    if (x == e) return true;
  return false;
}
void boot(uint32_t atMs) {
  g_millis = atMs;
  g_uptimeUs = 300000;
  setup();
}
void bootAndConnect() {
  boot(300);
  runUntil([] { return g_client->connected(); }, 10000);
}
JsonDocument lastAck() { return json(on("ack").back().payload); }
void command(const std::string& payload) {
  g_client->inject(topic("cmd"), payload);
  run(1);
}

// ------------------------------------------------------------------ scenarios
void scenarioBoot() {
  puts("boot: relays, watchdog, connection, first telemetry");
  boot(300);
  CHECK(g_gpioLog.size() >= 6, "gpio log has %zu entries", g_gpioLog.size());
  CHECK(g_gpioLog[0] == "level 17=1 (latched)" && g_gpioLog[1] == "output enabled 17 at level 1",
        "water relay: OFF level latched before the output is enabled (%s | %s)", g_gpioLog[0].c_str(),
        g_gpioLog[1].c_str());
  CHECK(g_gpioLog[3] == "level 18=1 (latched)" && g_gpioLog[4] == "output enabled 18 at level 1",
        "oxygen relay: same order (%s | %s)", g_gpioLog[3].c_str(), g_gpioLog[4].c_str());
  bool everOn = false;
  for (auto& e : g_gpioLog) everOn |= e.find("=0") != std::string::npos;
  CHECK(!everOn, "no ON level written during boot");
  CHECK(g_wdtTimeoutS == 10 && g_wdtPanic && g_wdtAdded, "watchdog 10 s, panic on, loop task added");
  CHECK(!WiFi.autoReconnect && !WiFi.sleep && WiFi.hostname == kId,
        "driver auto-reconnect off, modem sleep off, hostname %s", WiFi.hostname.c_str());

  runUntil([] { return !on("telemetry").empty(); }, 10000);
  const uint32_t connectedAt = on("status")[0].at;
  CHECK(connectedAt == 2800, "MQTT connected at %u ms (WiFi up at 300 + 2500)", connectedAt);
  CHECK(g_tempReadDelays.size() == 1 && g_tempReadDelays[0] == 750, "DS18B20 read %u ms after the request",
        g_tempReadDelays.empty() ? 0 : g_tempReadDelays[0]);
  CHECK(g_phReadTimes.size() == 15 && g_phReadTimes[0] == 300 && g_phReadTimes[14] == 300 + 14 * PH_SAMPLE_SPACING_MS,
        "15 pH samples from %u to %u ms", g_phReadTimes.front(), g_phReadTimes.back());

  // connect sequence
  std::vector<std::string> seq;
  for (auto& e : g_events)
    if (e.rfind("connect", 0) == 0 || e.rfind("publish", 0) == 0 || e.rfind("subscribe", 0) == 0) seq.push_back(e);
  CHECK(seq.size() >= 6 && seq[0] == "connect tcp_open=1", "PubSubClient::connect() got an already open socket");
  CHECK(seq[1] == "publish " + topic("cmd") + " retained len=0", "then: empty retained message to cmd (%s)",
        seq[1].c_str());
  CHECK(seq[2] == "publish " + topic("status") + " retained len=6", "then: retained online (%s)", seq[2].c_str());
  CHECK(seq[3].rfind("publish " + topic("info") + " retained", 0) == 0, "then: retained info (%s)", seq[3].c_str());
  CHECK(seq[4] == "subscribe " + topic("cmd") + " qos1", "then: subscribe cmd QoS 1 (%s)", seq[4].c_str());
  CHECK(seq[5].rfind("publish " + topic("telemetry"), 0) == 0, "then: the reading held since %s",
        "1050 ms");
  CHECK(g_client->willTopic == topic("status") && g_client->willMessage == "offline" && g_client->willRetain &&
            g_client->willQos == 1 && g_client->cleanSession,
        "Last Will offline, retained, QoS 1 on status; clean session");
  const std::string expectedUser = MQTT_USERNAME[0] != '\0' ? MQTT_USERNAME : "(none)";
  CHECK(g_client->user == expectedUser && g_client->bufferSize == 512 && g_client->keepAlive == 15 &&
            g_client->socketTimeout == 2,
        "user from secrets, buffer 512, keepalive 15 s, socket timeout 2 s");
  JsonDocument info = json(on("info")[0].payload);
  CHECK(info["reset_reason"] == "task_wdt" && info["mac"] == "7C:DE:F0:A1:B2:C3" && info["fw"] == "1.0.0",
        "info: %s", on("info")[0].payload.c_str());

  JsonDocument t = json(on("telemetry")[0].payload);
  printf("        telemetry 1: %s\n", on("telemetry")[0].payload.c_str());
  CHECK(t["seq"] == 1 && t["ts_src"] == "uptime" && t["ts"] == 1, "seq 1, ts 1 (uptime s when the reading was taken)");
  CHECK(near(t["temp_c"], 21.5) && near(t["ph"], 7.23) && t["ph_tc"] == true && t["ph_mv"] == 1460,
        "temp 21.5, pH 7.23 compensated, 1460 mV");
  CHECK(t["fault"].isNull() && t["valves"]["water"] == false && t["rssi"] == -61, "no fault, valves closed");

  CHECK(g_ntpConfigured, "SNTP started once WiFi was up");
  g_sntpCb(nullptr);  // first NTP answer
  const size_t before = on("telemetry").size();
  runUntil([&] { return on("telemetry").size() > before; }, 70000);
  JsonDocument t2 = json(on("telemetry").back().payload);
  CHECK(on("telemetry").back().at == 300 + 60000 + 750, "telemetry 2 at %u ms", on("telemetry").back().at);
  CHECK(t2["seq"] == 2 && t2["ts_src"] == "ntp" && t2["ts"].as<uint32_t>() > 1700000000u,
        "after the sync: ts_src ntp, ts %u", t2["ts"].as<uint32_t>());
  CHECK(g_wdtFeeds > 60000, "watchdog fed every loop (%u feeds)", g_wdtFeeds);
}

void scenarioCommand() {
  puts("command: open water 30 s, duplicate, auto-close");
  bootAndConnect();
  const uint32_t t0 = g_millis;
  command(R"({"id":"c-17","valve":"water","action":"open","duration_s":30})");
  JsonDocument a = lastAck();
  printf("        ack: %s\n", on("ack").back().payload.c_str());
  CHECK(a["id"] == "c-17" && a["ok"] == true && a["result"] == "opened" && a["duration_s"] == 30 &&
            a["capped"] == false,
        "ack opened, 30 s");
  CHECK(g_level[17] == 0 && g_level[18] == 1, "water relay ON (LOW), oxygen OFF");
  size_t ackIdx = 0, pubackIdx = 0;
  for (size_t i = 0; i < g_events.size(); ++i) {
    if (g_events[i].rfind("publish " + topic("ack"), 0) == 0) ackIdx = i;
    if (g_events[i] == "puback") pubackIdx = i;
  }
  CHECK(ackIdx < pubackIdx, "the ack is published before PubSubClient sends PUBACK");

  run(10000 - 1);
  command(R"({"id":"c-17","valve":"water","action":"open","duration_s":30})");
  JsonDocument d = lastAck();
  CHECK(d["duplicate"] == true && d["result"] == "opened", "repeated id: stored result re-sent, duplicate true");

  runUntil([] { return g_level[17] == 1; }, 40000);
  CHECK(g_millis - t0 == 30000, "relay OFF %u ms after the open", g_millis - t0);
  run(1);
  JsonDocument c = lastAck();
  printf("        ack: %s\n", on("ack").back().payload.c_str());
  CHECK(c["id"] == "c-17" && c["result"] == "auto_closed" && c["reason"] == "timer", "auto_closed, reason timer");
  CHECK(!hasEvent("DISCONNECT sent"), "no DISCONNECT sent");
}

void scenarioValidation() {
  puts("validation: every malformed command is refused with a code");
  bootAndConnect();
  struct Case {
    const char* payload;
    const char* error;
  } cases[] = {
      {"{", "bad_json"},
      {"[1,2]", "bad_json"},
      {R"({"valve":"air","action":"open","duration_s":5})", "bad_valve"},
      {R"({"valve":"water","action":"toggle"})", "bad_action"},
      {R"({"valve":"water","action":"open"})", "bad_duration"},
      {R"({"valve":"water","action":"open","duration_s":0})", "bad_duration"},
      {R"({"valve":"water","action":"open","duration_s":2.5})", "bad_duration"},
      {R"({"valve":"water","action":"open","duration_s":"30"})", "bad_duration"},
      {R"({"valve":"water","action":"open","duration_s":-5})", "bad_duration"},
      {R"({"valve":"water","action":"open","duration_s":601})", "duration_above_cap"},
      {R"({"id":"123456789012345678901234567890123","valve":"water","action":"close"})", "bad_id"},
      {R"({"id":17,"valve":"water","action":"close"})", "bad_id"},
      {R"({"ts":"1762090000","valve":"water","action":"close"})", "bad_ts"},
      {R"({"ts":1762090000,"valve":"water","action":"close"})", "no_clock"},
  };
  for (auto& k : cases) {
    command(k.payload);
    JsonDocument a = lastAck();
    CHECK(a["ok"] == false && a["error"] == k.error, "%-74s -> %s", k.payload, a["error"].as<const char*>());
  }
  std::string big = R"({"valve":"water","action":"close","pad":")" + std::string(260, 'x') + "\"}";
  command(big);
  CHECK(lastAck()["error"] == "too_large", "%zu-byte payload -> too_large", big.size());
  const size_t acks = on("ack").size();
  command("");
  CHECK(on("ack").size() == acks, "empty payload (retained delete) -> ignored, no ack");
  command(R"({"valve":"water","action":"close"})");
  CHECK(lastAck()["ok"] == true && lastAck()["result"] == "already_closed", "close a closed valve -> already_closed");
  CHECK(g_level[17] == 1 && g_level[18] == 1, "no relay moved");

  g_sntpCb(nullptr);
  const long now = static_cast<long>(time(nullptr));
  char buf[128];
  snprintf(buf, sizeof(buf), R"({"ts":%ld,"valve":"water","action":"close"})", now - 60);
  command(buf);
  CHECK(lastAck()["error"] == "stale", "ts 60 s old -> stale");
  snprintf(buf, sizeof(buf), R"({"ts":%ld,"valve":"water","action":"close"})", now + 60);
  command(buf);
  CHECK(lastAck()["error"] == "stale", "ts 60 s ahead -> stale");
  snprintf(buf, sizeof(buf), R"({"ts":%ld,"valve":"water","action":"close"})", now - 10);
  command(buf);
  CHECK(lastAck()["ok"] == true, "ts 10 s old -> accepted");
  command(R"({"id":"c-20","valve":"water","action":"open","duration_s":900})");
  printf("        example: %s\n", on("ack").back().payload.c_str());
  command(R"({"id":"c-21","valve":"oxygen","action":"open","duration_s":20})");
  command(R"({"id":"c-21","valve":"oxygen","action":"open","duration_s":20})");
  printf("        example: %s\n", on("ack").back().payload.c_str());
  command(R"({"id":"c-22","valve":"oxygen","action":"close"})");
  printf("        example: %s\n", on("ack").back().payload.c_str());
}

void scenarioHardCap() {
  puts("hard cap: a re-open cannot push a valve past 600 s");
  bootAndConnect();
  const uint32_t t0 = g_millis;
  command(R"({"id":"a","valve":"water","action":"open","duration_s":600})");
  run(500000 - 1);
  command(R"({"id":"b","valve":"water","action":"open","duration_s":300})");
  JsonDocument a = lastAck();
  printf("        ack: %s\n", on("ack").back().payload.c_str());
  CHECK(a["result"] == "extended" && a["duration_s"] == 100 && a["capped"] == true, "extended, capped to 100 s");
  runUntil([] { return g_level[17] == 1; }, 200000);
  CHECK(g_millis - t0 == 600000, "closed %u ms after it first opened", g_millis - t0);
  run(1);
  CHECK(lastAck()["reason"] == "hard_cap" && lastAck()["id"] == "b", "auto_closed, reason hard_cap, id b");
}

void scenarioBrokerLoss() {
  puts("broker stops while the oxygen valve is open");
  bootAndConnect();
  command(R"({"id":"o-1","valve":"oxygen","action":"open","duration_s":300})");
  run(60000);  // the connection is more than MQTT_STABLE_MS old
  g_brokerUp = false;
  g_linkUp = false;  // Mosquitto stopped: the socket is closed
  const uint32_t lost = g_millis;
  const size_t attempts0 = g_tcpAttempts.size();
  runUntil([] { return g_level[18] == 1; }, 60000);
  CHECK(g_millis - lost == 30000, "oxygen relay OFF %u ms after the loss was detected", g_millis - lost);
  run(40000 - 30000);  // broker back 40 s after the loss
  g_brokerUp = true;
  runUntil([] { return g_client->connected(); }, 120000);
  std::vector<uint32_t> at(g_tcpAttempts.begin() + attempts0, g_tcpAttempts.end());
  printf("        TCP attempts after the loss (s): ");
  uint32_t prev = lost;
  for (uint32_t t : at) {
    printf("+%.2f ", (t - prev) / 1000.0);
    prev = t;
  }
  printf("\n");
  const double nominal[] = {1, 2, 4, 8, 16, 32};
  bool inBand = at.size() == 6;
  prev = lost;
  for (size_t i = 0; i < at.size() && i < 6; ++i) {
    const double gap = (at[i] - prev) / 1000.0;
    inBand &= gap >= nominal[i] * 0.8 - 0.01 && gap <= nominal[i] * 1.2 + 0.01;
    prev = at[i];
  }
  CHECK(inBand, "6 attempts, waits 1, 2, 4, 8, 16, 32 s each within +-20 %%");
  run(2);
  JsonDocument c = lastAck();
  printf("        ack: %s\n", on("ack").back().payload.c_str());
  CHECK(c["id"] == "o-1" && c["result"] == "auto_closed" && c["reason"] == "offline",
        "after reconnecting: auto_closed, reason offline");
  CHECK(!hasEvent("DISCONNECT sent"), "no DISCONNECT sent, so the broker would publish the Last Will");
}

void scenarioWifiLoss() {
  puts("WiFi drops for 60 s");
  bootAndConnect();
  command(R"({"id":"o-2","valve":"oxygen","action":"open","duration_s":300})");
  run(1000);
  g_apUp = false;
  const uint32_t lost = g_millis;
  const int begins0 = WiFi.begins;
  runUntil([] { return g_level[18] == 1; }, 60000);
  CHECK(g_millis - lost == 30000, "valve closed %u ms after the link loss", g_millis - lost);
  run(60000 - (g_millis - lost));
  g_apUp = true;
  runUntil([] { return g_client->connected(); }, 120000);
  printf("        WiFi.begin() calls during the outage: %d, reconnected after %.1f s\n", WiFi.begins - begins0,
         (g_millis - lost) / 1000.0);
  CHECK(WiFi.begins - begins0 >= 2, "WiFi retried with backoff");
  run(2);
  CHECK(lastAck()["reason"] == "offline" && !hasEvent("DISCONNECT sent"), "offline close reported after reconnecting");
}

void scenarioRollover() {
  puts("millis() wraps while a valve is open");
  boot(0xFFFFFFFFu - 20000u);
  runUntil([] { return g_client->connected(); }, 10000);
  const uint32_t t0 = g_millis;
  command(R"({"id":"r","valve":"water","action":"open","duration_s":30})");
  runUntil([] { return g_level[17] == 1; }, 40000);
  CHECK(g_millis < t0 && g_millis - t0 == 30000, "opened at %u, closed at %u: %u ms later", t0, g_millis,
        g_millis - t0);
  const size_t n = on("telemetry").size();
  runUntil([&] { return on("telemetry").size() > n; }, 70000);
  CHECK(true, "sensing continued across the wrap (telemetry seq %d)",
        json(on("telemetry").back().payload)["seq"].as<int>());
}

void scenarioFaults() {
  puts("faults: published as codes, never as values; cleared by the next good reading");
  g_probePresent = false;
  g_phMv = 1200;
  bootAndConnect();
  auto last = [] { return json(on("telemetry").back().payload); };
  auto nextReading = [] {
    const size_t n = on("telemetry").size();
    runUntil([&] { return on("telemetry").size() > n; }, 70000);
  };
  printf("        %s\n", on("telemetry").back().payload.c_str());
  CHECK(last()["temp_c"].isNull() && last()["fault"][0] == "temp_disconnected" && near(last()["ph"], 8.69) &&
            last()["ph_tc"] == false,
        "no probe: temp null, temp_disconnected, pH 8.69 uncompensated");
  g_probePresent = true;
  const int begins = g_dallasBegins;
  nextReading();
  CHECK(g_dallasBegins > begins && near(last()["temp_c"], 21.5) && last()["fault"].isNull() && near(last()["ph"], 8.71) &&
            last()["ph_tc"] == true,
        "probe plugged in: found again, fault cleared, pH 8.71 compensated");
  g_probeConverts = false;
  nextReading();
  CHECK(last()["temp_c"].isNull() && last()["fault"][0] == "temp_power_on_value", "85.0 degC -> temp_power_on_value");
  g_probeConverts = true;
  g_phMv = 50;
  nextReading();
  CHECK(last()["ph"].isNull() && last()["fault"][0] == "ph_no_signal" && last()["ph_mv"] == 50,
        "50 mV -> ph_no_signal, ph null, ph_mv still 50");
  g_phMv = 1460;
  g_phNoiseStep = 40;
  nextReading();
  CHECK(last()["fault"][0] == "ph_unstable", "samples +-80 mV (MAD 40) -> ph_unstable");
  g_phNoiseStep = 2;
  g_phMv = 2800;
  nextReading();
  CHECK(last()["fault"][0] == "ph_out_of_range", "2800 mV (pH below 0) -> ph_out_of_range");
  g_phMv = 1460;
  nextReading();
  CHECK(last()["fault"].isNull() && near(last()["ph"], 7.23), "good reading -> fault null again");
}

void scenarioInterlock() {
  puts("interlock (built with BAN_BOTH_VALVES_OPEN = true)");
  bootAndConnect();
  command(R"({"id":"w","valve":"water","action":"open","duration_s":60})");
  command(R"({"id":"o","valve":"oxygen","action":"open","duration_s":60})");
  CHECK(lastAck()["error"] == "interlock" && g_level[18] == 1, "second valve refused: interlock");
  command(R"({"id":"w2","valve":"water","action":"close"})");
  command(R"({"id":"o2","valve":"oxygen","action":"open","duration_s":60})");
  CHECK(lastAck()["result"] == "opened" && g_level[18] == 0, "after closing water, oxygen opens");
}

void scenarioCadence() {
  puts("sensing cadence with a 7 ms loop: no drift");
  boot(300);
  std::vector<uint32_t> starts;
  for (int i = 0; i < 6 * 60000 / 7; ++i) {
    const size_t n = g_phReadTimes.size();
    loop();
    if (g_phReadTimes.size() > n && (n % 15) == 0) starts.push_back(g_phReadTimes[n]);
    step(7);
  }
  bool ok = starts.size() >= 6;
  for (size_t k = 0; k < starts.size(); ++k) ok &= starts[k] - (300 + 60000 * k) < 7;
  printf("        cycle starts (ms): ");
  for (auto s : starts) printf("%u ", s);
  printf("\n");
  CHECK(ok, "cycle k starts within one loop step of 300 + k x 60000 ms");
}

int main(int argc, char** argv) {
  for (int i = 0; i < 64; ++i) g_level[i] = -1;
  const std::string s = argc > 1 ? argv[1] : "";
  if (s == "boot") scenarioBoot();
  else if (s == "command") scenarioCommand();
  else if (s == "validation") scenarioValidation();
  else if (s == "hardcap") scenarioHardCap();
  else if (s == "broker") scenarioBrokerLoss();
  else if (s == "wifi") scenarioWifiLoss();
  else if (s == "rollover") scenarioRollover();
  else if (s == "faults") scenarioFaults();
  else if (s == "interlock") scenarioInterlock();
  else if (s == "cadence") scenarioCadence();
  else {
    printf("unknown scenario '%s'\n", s.c_str());
    return 2;
  }
  printf("  -> %s\n", failures ? "FAILED" : "passed");
  return failures ? 1 : 0;
}
