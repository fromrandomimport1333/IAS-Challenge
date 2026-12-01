// Every loop(): feed the watchdog, enforce valve deadlines, run the network,
// enforce valve deadlines again, sense, publish.

#include <Arduino.h>
#include <esp_idf_version.h>
#include <esp_task_wdt.h>

#include "config.h"
#include "mqtt_client.h"
#include "sensors.h"
#include "valves.h"

namespace {

uint32_t readingSeq = 0;     // sensing cycles since boot; a gap in telemetry = unsent cycles
bool readingUnsent = false;  // the latest reading has not reached the broker yet

void startWatchdog() {
#if ESP_IDF_VERSION_MAJOR >= 5
  // Arduino core 3.x: the watchdog is already running, so change its settings.
  esp_task_wdt_config_t config = {};
  config.timeout_ms = WDT_TIMEOUT_S * 1000;
  config.idle_core_mask = 0;
#if CONFIG_ESP_TASK_WDT_CHECK_IDLE_TASK_CPU0
  config.idle_core_mask |= 1 << 0;
#endif
#if CONFIG_ESP_TASK_WDT_CHECK_IDLE_TASK_CPU1
  config.idle_core_mask |= 1 << 1;
#endif
  config.trigger_panic = true;
  if (esp_task_wdt_reconfigure(&config) != ESP_OK) esp_task_wdt_init(&config);
#else
  // Arduino core 2.x: calling init again reconfigures the running watchdog.
  esp_task_wdt_init(WDT_TIMEOUT_S, true);
#endif
  esp_task_wdt_add(nullptr);  // supervise the task that runs setup() and loop()
}

void logReading(const sensors::Reading& r) {
  Serial.printf("[sense] #%lu temp %s%.2f C, pH %s%.2f (%.0f mV, MAD %.1f mV, compensated %d), faults 0x%02x\n",
                static_cast<unsigned long>(readingSeq), r.tempValid ? "" : "INVALID ", r.tempC,
                r.phValid ? "" : "INVALID ", r.ph, r.phMv, r.phMadMv, r.phCompensated, r.faults);
}

void publishAutoCloses(uint32_t nowMs) {
  valves::Id id;
  valves::CloseReason reason;
  const char* cmdId;
  uint32_t closedAtMs;
  while (valves::peekAutoClose(id, reason, cmdId, closedAtMs)) {
    if (!net::publishAutoClose(id, reason, cmdId, (nowMs - closedAtMs) / 1000)) return;
    valves::clearAutoClose(id);
  }
}

}  // namespace

void setup() {
  valves::beginSafe();  // first, before anything that could stall or crash
  Serial.begin(115200);
  Serial.printf("\n[boot] aqua node firmware %s\n", FW_VERSION);
  startWatchdog();
  sensors::begin();
  net::begin();
}

void loop() {
  esp_task_wdt_reset();

  uint32_t nowMs = millis();
  valves::update(nowMs, net::mqttConnected(), net::offlineForMs(nowMs));

  net::update(nowMs);  // the only step that can block (one MQTT connect attempt)

  nowMs = millis();
  valves::update(nowMs, net::mqttConnected(), net::offlineForMs(nowMs));

  if (sensors::update(nowMs)) {
    ++readingSeq;
    readingUnsent = true;
    logReading(sensors::latest());
  }

  if (net::mqttConnected()) {
    if (readingUnsent && net::publishTelemetry(sensors::latest(), readingSeq)) readingUnsent = false;
    publishAutoCloses(nowMs);
  }
}
