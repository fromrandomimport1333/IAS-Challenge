# ESP32-S3 node firmware: code and walkthrough

Connected nursery tank, proof of concept. One ESP32-S3 node reads water temperature (DS18B20) and pH every 60 s, publishes them over MQTT to the Raspberry Pi 5 gateway, and opens or closes a water valve and an oxygen valve on command, with timers that close them on their own.

**Build and test status.** The project was compiled and linked for the ESP32-S3 with no warning in the firmware files (`-Wall -Wextra`), against two Arduino cores:

- Arduino-ESP32 2.0.17 (ESP-IDF 4.4, GCC 8.4), the core used by `platform = espressif32 @ ^6.9.0`: 744,485 bytes of flash (56 %), 46,320 bytes of RAM (14 %).
- Arduino-ESP32 3.3.12 (ESP-IDF 5.5, GCC 14.2), which builds the ESP-IDF 5 branch of `startWatchdog()`.

The build used arduino-cli with the same library versions as `platformio.ini`, because the PlatformIO registry was not reachable from my build machine; run `pio run` once to confirm. The logic was then run on a PC against mocks of the ESP32, WiFi, PubSubClient and DS18B20 APIs, in 10 scenarios (`extras/host_tests`); all pass. Nothing has run on real hardware yet.

## 1. Project tree

```text
aqua-node/
├── platformio.ini              build settings, pinned library versions
├── .gitignore                  keeps include/secrets.h and build output out of git
├── include/
│   ├── config.h                every tunable value, plus compile-time checks
│   └── secrets_example.h       template: copy to include/secrets.h (WiFi + MQTT credentials)
├── src/
│   ├── main.cpp                setup(), watchdog, order of work in loop()
│   ├── sensors.h / .cpp        DS18B20 + pH state machine, fault rules
│   ├── valves.h / .cpp         relay pins, valve timers, hard cap, offline policy
│   └── mqtt_client.h / .cpp    WiFi, MQTT, NTP, JSON messages, command handling
├── extras/host_tests/          PC tests of the firmware logic (run_tests.sh)
└── WALKTHROUGH.md              this document
```

## 2. Architecture overview

- `main.cpp` decides the order of work; the modules do not call each other, except `mqtt_client`, which calls `valves` (commands, valve states) and `sensors::faultNames()` (telemetry).
- `valves.cpp` is the only file that touches the relay pins (GPIO 17 and 18).
- Every `loop()` pass:
  1. `esp_task_wdt_reset()`
  2. `valves::update()`
  3. `net::update()`, the only step that can block, for at most 3.5 s during an MQTT connect attempt
  4. `valves::update()` again
  5. `sensors::update()`
  6. if MQTT is up: publish the latest reading and any automatic valve closes
- State machines:
  - WiFi: `Connecting`, `Up`, `Backoff`
  - MQTT: `Down`, `Waiting`, `Up`
  - Sensing: `Idle`, `Sampling`
  - Each valve: closed, or open with a deadline
- Nothing waits with `delay()`: every timer is a start time plus a duration, compared with `millis()`.

Connectivity (`wifiUpdate()` and `mqttUpdate()` in `mqtt_client.cpp`):

```text
WiFi                                         MQTT (only runs while WiFi is Up)

         WiFi.begin()                         WiFi not Up (from any state)
              |                                        |
              v                                        v
   +---> [Connecting] --WL_CONNECTED--> [Up]        [Down] --WiFi Up--> [Waiting] --wait over--> mqttConnect()
   |          |                          |                               ^    ^                    |       |
   |   no link after 15 s           link lost                            |    |  failed:           |       | ok
   |          v                          |                               |    +- wait 1,2,4..60 s -+       v
   +--wait-[Backoff] <-------------------+                               |       (+-20 %)                [Up]
      over  waits 1, 2, 4, 8, 16, 30 s (+-20 %)                          +------ connection lost --------+
                                                                          (wait back to 1 s if Up >= 60 s)
```

One valve (`valves.cpp`):

```text
                open(d): 1 <= d <= 600 s, else rejected; refused if the other valve is open and the ban is on
   [CLOSED] -------------------------------------------------------> [OPEN]
      ^       deadline = now + min(d, what is left of the 600 s cap)    |   open(d) again: new deadline,
      |                                                                 |   never past openedAt + 600 s
      +------ close command --------------------------------------------+
      +------ deadline reached        (ack: reason "timer") ------------+
      +------ 600 s since it opened   (ack: reason "hard_cap") ---------+
      +------ MQTT down for 30 s      (ack: reason "offline") ----------+

   power-up, reset, watchdog reset: always starts CLOSED (valves::beginSafe)
```

## 3. Complete code

Copy `include/secrets_example.h` to `include/secrets.h` and fill it in before building; the build stops with a message until you do.

### platformio.ini

```ini
; ESP32-S3 node: DS18B20 + analog pH + two relay-driven valves, MQTT to the Raspberry Pi 5 gateway.

[env:esp32-s3-devkitc-1]
platform = espressif32 @ ^6.9.0      ; Arduino core 2.0.x
board = esp32-s3-devkitc-1
framework = arduino
monitor_speed = 115200
build_flags =
    -DCORE_DEBUG_LEVEL=1
lib_deps =
    knolleary/PubSubClient @ ^2.8
    paulstoffregen/OneWire @ ^2.3.8
    milesburton/DallasTemperature @ ^3.11.0
    bblanchon/ArduinoJson @ ^7.2.1
```

### .gitignore

```text
.pio/
.vscode/
include/secrets.h
```

### include/config.h

```cpp
#pragma once
// Every tunable value of the node. Credentials live in secrets.h, not here.

#include <stdint.h>
#include <time.h>

#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "Missing include/secrets.h: copy include/secrets_example.h to include/secrets.h and fill it in."
#endif

// ------------------------------------------------------------------ identity
#define FW_VERSION "1.0.0"
constexpr const char* TOPIC_ROOT = "aqua";         // topics are aqua/<device_id>/<name>
constexpr const char* DEVICE_ID_PREFIX = "node-";  // + last 3 bytes of the WiFi MAC

// ------------------------------------------------------------------ network
// Raspberry Pi 5 gateway: Mosquitto broker and first NTP server. Give it a
// fixed address (DHCP reservation). An IP, unlike a hostname, needs no DNS or
// mDNS lookup, and those lookups block the loop.
constexpr const char* GATEWAY_IP = "192.168.1.10";
constexpr uint16_t MQTT_PORT = 1883;

constexpr uint32_t WIFI_CONNECT_TIMEOUT_MS = 15000;  // one association + DHCP attempt
constexpr uint32_t WIFI_BACKOFF_MIN_MS = 1000;
constexpr uint32_t WIFI_BACKOFF_MAX_MS = 30000;

constexpr uint16_t MQTT_KEEPALIVE_S = 15;       // broker drops a silent client after 1.5 x this
constexpr uint32_t MQTT_TCP_TIMEOUT_MS = 1500;  // TCP handshake limit for one attempt
constexpr uint16_t MQTT_SOCKET_TIMEOUT_S = 2;   // PubSubClient wait for CONNACK / rest of a packet
constexpr uint16_t MQTT_BUFFER_SIZE = 512;      // bytes; PubSubClient's default of 256 is too small
constexpr uint32_t MQTT_BACKOFF_MIN_MS = 1000;
constexpr uint32_t MQTT_BACKOFF_MAX_MS = 60000;
constexpr uint32_t MQTT_STABLE_MS = 60000;  // a connection this old resets the backoff when it drops
constexpr uint8_t BACKOFF_JITTER_PCT = 20;  // each backoff wait is randomised by +-20 %

constexpr const char* NTP_SERVER_1 = GATEWAY_IP;  // reachable without internet
constexpr const char* NTP_SERVER_2 = "pool.ntp.org";
constexpr time_t MIN_VALID_EPOCH = 1700000000;    // 2023-11-14: any earlier time means "not set"

// ------------------------------------------------------------------ pins (ESP32-S3-DevKitC-1)
constexpr uint8_t PIN_DS18B20 = 21;
constexpr uint8_t PIN_PH = 4;  // ADC1_CH3. ADC2 is shared with the WiFi driver.
constexpr uint8_t PIN_VALVE_WATER = 17;
constexpr uint8_t PIN_VALVE_OXYGEN = 18;
constexpr bool RELAY_ACTIVE_LOW = true;  // true: a LOW input energises the relay

// ------------------------------------------------------------------ sensing
constexpr uint32_t SENSE_INTERVAL_MS = 60000;
constexpr uint8_t DS18B20_RESOLUTION_BITS = 12;  // 0.0625 degC steps, 750 ms conversion
constexpr uint8_t PH_SAMPLE_COUNT = 15;          // odd, so the median is one real sample
constexpr uint32_t PH_SAMPLE_SPACING_MS = 37;   // not a multiple of the 20 ms mains period (50 Hz)

// ------------------------------------------------------------------ pH calibration
// Put the probe in each buffer, read ph_mv from the telemetry or the serial
// log once it is stable, and write the two voltages here.
constexpr float PH_BUFFER_NEUTRAL = 7.00f;
constexpr float PH_BUFFER_ACID = 4.00f;
constexpr float PH_CAL_NEUTRAL_MV = 1500.0f;  // DFRobot library default: replace with yours
constexpr float PH_CAL_ACID_MV = 2032.44f;    // DFRobot library default: replace with yours
constexpr float PH_CAL_TEMP_C = 25.0f;        // buffer temperature during calibration
constexpr float PH_ISOPOTENTIAL = 7.0f;       // pH at which the electrode voltage ignores temperature

// ------------------------------------------------------------------ fault limits
constexpr float TEMP_VALID_MIN_C = -2.0f;
constexpr float TEMP_VALID_MAX_C = 40.0f;
constexpr float PH_SIGNAL_MIN_MV = 100.0f;   // below: module unpowered or signal wire cut
constexpr float PH_SIGNAL_MAX_MV = 2900.0f;  // above: output stuck near its 3.0 V ceiling
constexpr float PH_MAX_MAD_MV = 30.0f;       // samples spread more than this: unstable
constexpr float PH_VALID_MIN = 3.0f;
constexpr float PH_VALID_MAX = 11.0f;

// ------------------------------------------------------------------ valves
constexpr uint32_t VALVE_HARD_MAX_OPEN_S = 600;  // longest a valve may stay open in one go
constexpr uint32_t OFFLINE_CLOSE_AFTER_S = 30;   // close all valves once MQTT is down this long
constexpr bool BAN_BOTH_VALVES_OPEN = false;     // true: refuse to open one while the other is open

// ------------------------------------------------------------------ commands
constexpr uint16_t CMD_MAX_PAYLOAD = 256;  // bytes
constexpr uint8_t CMD_ID_MAX_LEN = 32;     // characters
constexpr uint8_t CMD_ID_CACHE_SIZE = 8;   // executed ids remembered for duplicate detection
constexpr uint32_t CMD_MAX_AGE_S = 30;     // a command whose ts is older (or this far ahead) is refused

// ------------------------------------------------------------------ watchdog
constexpr uint32_t WDT_TIMEOUT_S = 10;

// ------------------------------------------------------------------ checks between values
static_assert(PH_SAMPLE_COUNT % 2 == 1, "PH_SAMPLE_COUNT must be odd");
static_assert(DS18B20_RESOLUTION_BITS >= 9 && DS18B20_RESOLUTION_BITS <= 12,
              "the DS18B20 supports 9 to 12 bits");
static_assert((PH_SAMPLE_COUNT - 1) * PH_SAMPLE_SPACING_MS <= (750u >> (12 - DS18B20_RESOLUTION_BITS)),
              "the pH samples must fit inside the DS18B20 conversion time");
static_assert(MQTT_TCP_TIMEOUT_MS + MQTT_SOCKET_TIMEOUT_S * 1000UL < WDT_TIMEOUT_S * 1000UL / 2,
              "one MQTT connect attempt must stay well under the watchdog timeout");
static_assert(VALVE_HARD_MAX_OPEN_S >= 1 && VALVE_HARD_MAX_OPEN_S * 1000ULL < 0x80000000ULL,
              "valve timers must stay far below the 49.7-day millis() wrap");
static_assert(BACKOFF_JITTER_PCT < 100, "jitter must be under 100 %");
```

### include/secrets_example.h

```cpp
#pragma once
// Copy this file to include/secrets.h and fill it in. secrets.h is git-ignored.

#define WIFI_SSID "your-wifi-name"
#define WIFI_PASSWORD "your-wifi-password"

// Mosquitto user for this node ("" for both to connect anonymously).
#define MQTT_USERNAME "aqua-node"
#define MQTT_PASSWORD "change-me"
```

### src/sensors.h

```cpp
#pragma once
#include <Arduino.h>

namespace sensors {

// One bit per fault. A value with a fault is never published; its fault name is.
enum Fault : uint8_t {
  TEMP_DISCONNECTED = 1 << 0,  // no probe on the bus, CRC error or -127 degC
  TEMP_POWER_ON = 1 << 1,      // exactly 85.0 degC: the conversion did not run
  TEMP_OUT_OF_RANGE = 1 << 2,
  PH_NO_SIGNAL = 1 << 3,  // module voltage near a rail: unpowered, unplugged or shorted
  PH_UNSTABLE = 1 << 4,   // samples disagree too much (MAD above the limit)
  PH_OUT_OF_RANGE = 1 << 5,
};

struct Reading {
  bool tempValid = false;
  float tempC = 0.0f;
  bool phValid = false;
  float ph = 0.0f;
  bool phCompensated = false;  // false when no valid temperature was available
  float phMv = 0.0f;           // median module voltage, published raw for calibration
  float phMadMv = 0.0f;        // median absolute deviation of the samples
  uint8_t faults = 0;          // Fault bits
  uint32_t takenAtMs = 0;      // millis() when the cycle finished
};

// Looks for the DS18B20. Call once in setup().
void begin();

// Runs the sensing state machine without blocking. Returns true once per
// cycle, when latest() holds a new reading.
bool update(uint32_t nowMs);

const Reading& latest();

// Writes the names of the fault bits that are set; returns how many.
uint8_t faultNames(uint8_t faults, const char* names[], uint8_t maxNames);

}  // namespace sensors
```

### src/sensors.cpp

```cpp
#include "sensors.h"

#include <DallasTemperature.h>
#include <OneWire.h>
#include <math.h>
#include <string.h>

#include "config.h"

namespace sensors {
namespace {

OneWire oneWire(PIN_DS18B20);
DallasTemperature dallas(&oneWire);
DeviceAddress probeAddr;
bool haveProbe = false;

enum class State : uint8_t { Idle, Sampling };
State state = State::Idle;

bool firstCycle = true;
uint32_t lastStartMs = 0;   // nominal start of the current cycle (keeps a fixed cadence)
uint32_t cycleStartMs = 0;  // actual start, used for the conversion wait
uint32_t convWaitMs = 750;
bool tempRequested = false;

float phSamples[PH_SAMPLE_COUNT];
uint8_t phCount = 0;
uint32_t lastPhSampleMs = 0;

Reading current;

void sortAscending(float* values, uint8_t count) {
  for (uint8_t i = 1; i < count; ++i) {
    const float x = values[i];
    int j = i - 1;
    while (j >= 0 && values[j] > x) {
      values[j + 1] = values[j];
      --j;
    }
    values[j + 1] = x;
  }
}

void discoverProbe() {
  dallas.begin();                      // rescans the bus, so a re-plugged probe is found
  dallas.setWaitForConversion(false);  // request*() must return at once
  haveProbe = dallas.getAddress(probeAddr, 0);
  if (haveProbe) dallas.setResolution(probeAddr, DS18B20_RESOLUTION_BITS);
}

void startCycle(uint32_t nowMs) {
  if (firstCycle) {
    firstCycle = false;
    lastStartMs = nowMs;
  } else {
    lastStartMs += SENSE_INTERVAL_MS;                                   // fixed cadence, no drift
    if (nowMs - lastStartMs >= SENSE_INTERVAL_MS) lastStartMs = nowMs;  // a whole cycle behind: resync
  }
  cycleStartMs = nowMs;

  if (!haveProbe) discoverProbe();
  tempRequested = haveProbe && dallas.requestTemperaturesByAddress(probeAddr);
  if (!tempRequested) haveProbe = false;  // it was there last cycle and has gone

  phCount = 0;
  state = State::Sampling;
}

void samplePh(uint32_t nowMs) {
  if (phCount >= PH_SAMPLE_COUNT) return;
  if (phCount > 0 && nowMs - lastPhSampleMs < PH_SAMPLE_SPACING_MS) return;
  phSamples[phCount++] = static_cast<float>(analogReadMilliVolts(PIN_PH));
  lastPhSampleMs = nowMs;
}

void readTemperature(Reading& r) {
  if (!tempRequested) {
    r.faults |= TEMP_DISCONNECTED;
    return;
  }
  const float t = dallas.getTempC(probeAddr);  // also checks the scratchpad CRC
  if (t == DEVICE_DISCONNECTED_C) {
    r.faults |= TEMP_DISCONNECTED;
    haveProbe = false;
    return;
  }
  if (t == 85.0f) {  // power-on value of the DS18B20 register
    r.faults |= TEMP_POWER_ON;
    return;
  }
  if (t < TEMP_VALID_MIN_C || t > TEMP_VALID_MAX_C) {
    r.faults |= TEMP_OUT_OF_RANGE;
    return;
  }
  r.tempValid = true;
  r.tempC = t;
}

void computePh(Reading& r) {
  float v[PH_SAMPLE_COUNT];
  memcpy(v, phSamples, sizeof(v));
  sortAscending(v, PH_SAMPLE_COUNT);
  const float median = v[PH_SAMPLE_COUNT / 2];
  for (uint8_t i = 0; i < PH_SAMPLE_COUNT; ++i) v[i] = fabsf(v[i] - median);
  sortAscending(v, PH_SAMPLE_COUNT);
  r.phMv = median;
  r.phMadMv = v[PH_SAMPLE_COUNT / 2];

  if (median < PH_SIGNAL_MIN_MV || median > PH_SIGNAL_MAX_MV) {
    r.faults |= PH_NO_SIGNAL;
    return;
  }
  if (r.phMadMv > PH_MAX_MAD_MV) {
    r.faults |= PH_UNSTABLE;
    return;
  }

  // Straight line through the two calibration points (pH per mV, negative).
  const float slope = (PH_BUFFER_ACID - PH_BUFFER_NEUTRAL) / (PH_CAL_ACID_MV - PH_CAL_NEUTRAL_MV);
  float ph = PH_BUFFER_NEUTRAL + slope * (median - PH_CAL_NEUTRAL_MV);
  if (r.tempValid) {
    // The electrode's mV per pH is proportional to absolute temperature (Nernst).
    ph = PH_ISOPOTENTIAL + (ph - PH_ISOPOTENTIAL) * (PH_CAL_TEMP_C + 273.15f) / (r.tempC + 273.15f);
    r.phCompensated = true;
  }
  if (ph < PH_VALID_MIN || ph > PH_VALID_MAX) {
    r.faults |= PH_OUT_OF_RANGE;
    return;
  }
  r.phValid = true;
  r.ph = ph;
}

}  // namespace

void begin() {
  discoverProbe();
  convWaitMs = dallas.millisToWaitForConversion(DS18B20_RESOLUTION_BITS);
  firstCycle = true;
  state = State::Idle;
}

bool update(uint32_t nowMs) {
  if (state == State::Idle) {
    if (!firstCycle && nowMs - lastStartMs < SENSE_INTERVAL_MS) return false;
    startCycle(nowMs);
  }

  samplePh(nowMs);
  if (phCount < PH_SAMPLE_COUNT) return false;
  if (tempRequested && nowMs - cycleStartMs < convWaitMs) return false;

  Reading r;
  r.takenAtMs = nowMs;
  readTemperature(r);
  computePh(r);
  current = r;
  state = State::Idle;
  return true;
}

const Reading& latest() { return current; }

uint8_t faultNames(uint8_t faults, const char* names[], uint8_t maxNames) {
  static const struct {
    uint8_t bit;
    const char* name;
  } kFaults[] = {
      {TEMP_DISCONNECTED, "temp_disconnected"}, {TEMP_POWER_ON, "temp_power_on_value"},
      {TEMP_OUT_OF_RANGE, "temp_out_of_range"}, {PH_NO_SIGNAL, "ph_no_signal"},
      {PH_UNSTABLE, "ph_unstable"},             {PH_OUT_OF_RANGE, "ph_out_of_range"},
  };
  uint8_t count = 0;
  for (const auto& f : kFaults) {
    if ((faults & f.bit) != 0 && count < maxNames) names[count++] = f.name;
  }
  return count;
}

}  // namespace sensors
```

### src/valves.h

```cpp
#pragma once
#include <Arduino.h>

namespace valves {

enum Id : uint8_t { WATER = 0, OXYGEN = 1, COUNT = 2 };

// Why a valve closed without a close command.
enum class CloseReason : uint8_t { Timer, HardCap, Offline };

enum class OpenStatus : uint8_t { Opened, Extended, RejectedDuration, RejectedInterlock };

struct OpenResult {
  OpenStatus status;
  uint32_t effectiveS;  // seconds the valve will now stay open
  bool capped;          // shortened to respect VALVE_HARD_MAX_OPEN_S
};

// Drives both relays OFF. Call first in setup(), before anything else.
void beginSafe();

// Opens (or keeps open) a valve for durationS seconds. A valve never stays
// open longer than VALVE_HARD_MAX_OPEN_S in one go, however many opens arrive.
OpenResult open(Id id, uint32_t durationS, const char* cmdId, uint32_t nowMs);

// Closes a valve; returns false if it was already closed.
bool close(Id id);

// Closes valves whose timer or hard cap has run out, and every valve once
// MQTT has been down for OFFLINE_CLOSE_AFTER_S. Call every loop.
void update(uint32_t nowMs, bool online, uint32_t offlineForMs);

bool isOpen(Id id);

// Automatic closes not reported yet (one slot per valve, the latest wins).
bool peekAutoClose(Id& id, CloseReason& reason, const char*& cmdId, uint32_t& closedAtMs);
void clearAutoClose(Id id);

const char* name(Id id);
bool fromName(const char* text, Id& id);
const char* reasonName(CloseReason reason);

}  // namespace valves
```

### src/valves.cpp

```cpp
#include "valves.h"

#include <driver/gpio.h>
#include <string.h>

#include "config.h"

namespace valves {
namespace {

const gpio_num_t kPins[COUNT] = {static_cast<gpio_num_t>(PIN_VALVE_WATER),
                                 static_cast<gpio_num_t>(PIN_VALVE_OXYGEN)};
const char* const kNames[COUNT] = {"water", "oxygen"};

struct Valve {
  bool open;
  uint32_t openedAtMs;     // start of the continuous open period (hard cap)
  uint32_t cmdStartMs;     // when the latest open command was applied
  uint32_t cmdDurationMs;  // how long that command keeps the valve open
  char cmdId[CMD_ID_MAX_LEN + 1];
  bool autoClosePending;  // closed by itself and not reported yet
  CloseReason pendingReason;
  uint32_t pendingAtMs;
  char pendingCmdId[CMD_ID_MAX_LEN + 1];
};

Valve valve[COUNT];

int level(bool on) {
  // Active-LOW boards energise the relay when their input is pulled to 0 V.
  return (on != RELAY_ACTIVE_LOW) ? 1 : 0;
}

void drive(Id id, bool on) { gpio_set_level(kPins[id], level(on)); }

void copyId(char* dst, const char* src) {
  size_t i = 0;
  if (src != nullptr) {
    for (; i < CMD_ID_MAX_LEN && src[i] != '\0'; ++i) dst[i] = src[i];
  }
  dst[i] = '\0';
}

void autoClose(Id id, CloseReason reason, uint32_t nowMs) {
  Valve& v = valve[id];
  drive(id, false);
  v.open = false;
  v.autoClosePending = true;
  v.pendingReason = reason;
  v.pendingAtMs = nowMs;
  memcpy(v.pendingCmdId, v.cmdId, sizeof(v.cmdId));
}

}  // namespace

void beginSafe() {
  for (uint8_t i = 0; i < COUNT; ++i) {
    // Put the OFF level in the output register before the output driver is
    // enabled, so the pin goes from high-impedance straight to OFF.
    gpio_set_level(kPins[i], level(false));
    gpio_config_t cfg = {};
    cfg.pin_bit_mask = 1ULL << kPins[i];
    cfg.mode = GPIO_MODE_OUTPUT;
    cfg.pull_up_en = GPIO_PULLUP_DISABLE;
    cfg.pull_down_en = GPIO_PULLDOWN_DISABLE;
    cfg.intr_type = GPIO_INTR_DISABLE;
    gpio_config(&cfg);
    gpio_set_level(kPins[i], level(false));
    valve[i] = Valve();
  }
}

OpenResult open(Id id, uint32_t durationS, const char* cmdId, uint32_t nowMs) {
  OpenResult result = {OpenStatus::RejectedDuration, 0, false};
  if (id >= COUNT || durationS == 0 || durationS > VALVE_HARD_MAX_OPEN_S) return result;

  const Id other = (id == WATER) ? OXYGEN : WATER;
  if (BAN_BOTH_VALVES_OPEN && valve[other].open) {
    result.status = OpenStatus::RejectedInterlock;
    return result;
  }

  Valve& v = valve[id];
  if (!v.open) {
    v.open = true;
    v.openedAtMs = nowMs;
    drive(id, true);
    result.status = OpenStatus::Opened;
  } else {
    result.status = OpenStatus::Extended;
  }

  // The new deadline may not pass openedAtMs + the hard cap.
  const uint32_t capMs = VALVE_HARD_MAX_OPEN_S * 1000UL;
  const uint32_t usedMs = nowMs - v.openedAtMs;
  const uint32_t leftMs = (usedMs < capMs) ? capMs - usedMs : 0;
  uint32_t wantMs = durationS * 1000UL;
  if (wantMs > leftMs) {
    wantMs = leftMs;
    result.capped = true;
  }
  v.cmdStartMs = nowMs;
  v.cmdDurationMs = wantMs;
  copyId(v.cmdId, cmdId);
  result.effectiveS = (wantMs + 999UL) / 1000UL;
  return result;
}

bool close(Id id) {
  if (id >= COUNT) return false;
  drive(id, false);  // drive OFF even if the valve is believed closed
  const bool wasOpen = valve[id].open;
  valve[id].open = false;
  return wasOpen;
}

void update(uint32_t nowMs, bool online, uint32_t offlineForMs) {
  const uint32_t capMs = VALVE_HARD_MAX_OPEN_S * 1000UL;
  const bool offlineTooLong = !online && offlineForMs >= OFFLINE_CLOSE_AFTER_S * 1000UL;
  for (uint8_t i = 0; i < COUNT; ++i) {
    Valve& v = valve[i];
    if (!v.open) continue;
    const Id id = static_cast<Id>(i);
    // Unsigned "now - start >= duration" stays correct when millis() wraps.
    if (nowMs - v.openedAtMs >= capMs) {
      autoClose(id, CloseReason::HardCap, nowMs);
    } else if (nowMs - v.cmdStartMs >= v.cmdDurationMs) {
      autoClose(id, CloseReason::Timer, nowMs);
    } else if (offlineTooLong) {
      autoClose(id, CloseReason::Offline, nowMs);
    }
  }
}

bool isOpen(Id id) { return id < COUNT && valve[id].open; }

bool peekAutoClose(Id& id, CloseReason& reason, const char*& cmdId, uint32_t& closedAtMs) {
  for (uint8_t i = 0; i < COUNT; ++i) {
    if (!valve[i].autoClosePending) continue;
    id = static_cast<Id>(i);
    reason = valve[i].pendingReason;
    cmdId = valve[i].pendingCmdId;
    closedAtMs = valve[i].pendingAtMs;
    return true;
  }
  return false;
}

void clearAutoClose(Id id) {
  if (id < COUNT) valve[id].autoClosePending = false;
}

const char* name(Id id) { return id < COUNT ? kNames[id] : "unknown"; }

bool fromName(const char* text, Id& id) {
  for (uint8_t i = 0; i < COUNT; ++i) {
    if (strcmp(text, kNames[i]) == 0) {
      id = static_cast<Id>(i);
      return true;
    }
  }
  return false;
}

const char* reasonName(CloseReason reason) {
  switch (reason) {
    case CloseReason::Timer:
      return "timer";
    case CloseReason::HardCap:
      return "hard_cap";
    case CloseReason::Offline:
      return "offline";
  }
  return "unknown";
}

}  // namespace valves
```

### src/mqtt_client.h

```cpp
#pragma once
#include <Arduino.h>

#include "sensors.h"
#include "valves.h"

namespace net {

// Builds the device ID and topics, sets up the MQTT client and starts WiFi.
// Returns at once: connecting happens in update().
void begin();

// Runs the WiFi and MQTT state machines and handles incoming commands.
// Blocks only during an MQTT connect attempt, for at most
// MQTT_TCP_TIMEOUT_MS + MQTT_SOCKET_TIMEOUT_S.
void update(uint32_t nowMs);

bool mqttConnected();

// How long MQTT has been down; 0 while connected. Counts from boot until the
// first connection.
uint32_t offlineForMs(uint32_t nowMs);

const char* deviceId();

// Both return false when the message could not be handed to the broker.
bool publishTelemetry(const sensors::Reading& reading, uint32_t seq);
bool publishAutoClose(valves::Id id, valves::CloseReason reason, const char* cmdId, uint32_t ageS);

}  // namespace net
```

### src/mqtt_client.cpp

```cpp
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
```

### src/main.cpp

```cpp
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
```


## 4. File-by-file walkthrough

### 4.1 config.h

| Constant | Unit | Meaning | Default and why |
|---|---|---|---|
| `FW_VERSION` | text | Firmware version, sent in the `info` message | `"1.0.0"`; lets the server see which build a node runs |
| `TOPIC_ROOT` | text | First level of every topic | `"aqua"`, as in the original spec |
| `DEVICE_ID_PREFIX` | text | Start of the device ID; the last 3 MAC bytes follow | `"node-"`, so IDs read `node-a1b2c3` |
| `GATEWAY_IP` | IPv4 | Raspberry Pi 5: broker and first NTP server | `"192.168.1.10"`, an example: set your Pi's reserved address. An IP avoids DNS and mDNS lookups, which block the loop |
| `MQTT_PORT` | port | Mosquitto port | 1883, plain MQTT on the farm LAN |
| `WIFI_CONNECT_TIMEOUT_MS` | ms | Time allowed for one association + DHCP | 15000: generous for a weak signal, short enough to retry soon |
| `WIFI_BACKOFF_MIN_MS` / `WIFI_BACKOFF_MAX_MS` | ms | First and largest wait between WiFi attempts | 1000 / 30000: quick first retry, then at most one try every 30 s |
| `MQTT_KEEPALIVE_S` | s | MQTT keepalive | 15: the broker drops a silent node after 22.5 s (1.5 x keepalive) and publishes its Last Will |
| `MQTT_TCP_TIMEOUT_MS` | ms | Limit for the TCP handshake of one attempt | 1500: a LAN broker answers in milliseconds; bounds the loop block |
| `MQTT_SOCKET_TIMEOUT_S` | s | PubSubClient wait for CONNACK or for the rest of a packet | 2 (its default is 15) to bound the loop block |
| `MQTT_BUFFER_SIZE` | bytes | PubSubClient packet buffer | 512: the largest message is about 230 bytes plus topic; the 256 default would make publishes fail |
| `MQTT_BACKOFF_MIN_MS` / `MQTT_BACKOFF_MAX_MS` | ms | First and largest wait between MQTT attempts | 1000 / 60000 |
| `MQTT_STABLE_MS` | ms | How long a connection must last for its loss to reset the backoff | 60000: stops a broker that accepts then drops connections from causing a reconnect storm |
| `BACKOFF_JITTER_PCT` | % | Random spread on every backoff wait | 20: 15 nodes do not retry in the same millisecond after a gateway reboot |
| `NTP_SERVER_1` / `NTP_SERVER_2` | host | Time servers | the Pi (works without internet), then `pool.ntp.org` |
| `MIN_VALID_EPOCH` | s since 1970 | A clock below this is treated as unset | 1700000000 (14 Nov 2023) |
| `PIN_DS18B20` | GPIO | 1-Wire data | 21: plain digital pin, not a strapping, flash, USB or LED pin |
| `PIN_PH` | GPIO | pH module output | 4 (ADC1_CH3): ADC2 cannot be read reliably while WiFi runs |
| `PIN_VALVE_WATER` / `PIN_VALVE_OXYGEN` | GPIO | Relay inputs | 17 / 18: free pins on both headers; keep ADC1 pins 5 to 10 for a future dissolved-oxygen probe |
| `RELAY_ACTIVE_LOW` | bool | Logic level that energises a relay | `true`, the usual case for opto-isolated relay boards; check yours |
| `SENSE_INTERVAL_MS` | ms | Sensing period | 60000, the project's sampling period |
| `DS18B20_RESOLUTION_BITS` | bits | Temperature resolution | 12: 0.0625 °C steps, 750 ms conversion, which leaves room for the pH samples |
| `PH_SAMPLE_COUNT` | samples | pH samples per cycle | 15: odd, so the median is a real sample; fits in the conversion time |
| `PH_SAMPLE_SPACING_MS` | ms | Time between pH samples | 37: not a multiple of the 20 ms period of 50 Hz mains, so successive samples fall at different points of any mains hum and the median is not pulled to one side; 15 samples span 518 ms |
| `PH_BUFFER_NEUTRAL` / `PH_BUFFER_ACID` | pH | Buffer values used for calibration | 7.00 / 4.00; change to 6.86 / 4.01 if your kit uses those buffers |
| `PH_CAL_NEUTRAL_MV` / `PH_CAL_ACID_MV` | mV | Module voltage measured in each buffer | 1500 / 2032.44, the DFRobot library defaults: replace with your own measurements |
| `PH_CAL_TEMP_C` | °C | Buffer temperature during calibration | 25 |
| `PH_ISOPOTENTIAL` | pH | pH at which the electrode voltage does not change with temperature | 7.0, typical of glass electrodes (assumption) |
| `TEMP_VALID_MIN_C` / `TEMP_VALID_MAX_C` | °C | Plausible water temperature | -2 / 40: seawater freezes near -1.9 °C, and 40 °C is far above any nursery tank |
| `PH_SIGNAL_MIN_MV` / `PH_SIGNAL_MAX_MV` | mV | Module output range treated as "a signal is present" | 100 / 2900: the V2 module outputs 0 to 3.0 V; readings near either end mean no power, a cut wire or a short |
| `PH_MAX_MAD_MV` | mV | Largest allowed sample spread (median absolute deviation) | 30, about 0.17 pH with the default calibration; tune it on the bench |
| `PH_VALID_MIN` / `PH_VALID_MAX` | pH | Plausible pH | 3 / 11: a sensor check, not a water-quality alarm (alarms belong on the server) |
| `VALVE_HARD_MAX_OPEN_S` | s | Longest continuous open time | 600: assumption, set it from the farm's procedures |
| `OFFLINE_CLOSE_AFTER_S` | s | MQTT downtime after which all valves close | 30: rides out a broker restart, limits unsupervised dosing (assumption) |
| `BAN_BOTH_VALVES_OPEN` | bool | Refuse to open one valve while the other is open | `false`: no hydraulic reason was given; set `true` if your supply cannot power both coils |
| `CMD_MAX_PAYLOAD` | bytes | Largest accepted command | 256: a valid command is under 120 bytes |
| `CMD_ID_MAX_LEN` | chars | Longest command id | 32 |
| `CMD_ID_CACHE_SIZE` | entries | Executed commands remembered for duplicate detection | 8: more than the commands a server sends in its retry window |
| `CMD_MAX_AGE_S` | s | Commands whose `ts` is older (or this far ahead) are refused | 30 |
| `WDT_TIMEOUT_S` | s | Task watchdog timeout | 10: above the 3.5 s worst-case connect attempt (a `static_assert` keeps it at least twice that), short enough to bound a stall |

The `static_assert` lines at the end stop the build when two values contradict each other, for example pH samples that would not fit in the DS18B20 conversion time.

### 4.2 sensors

**Purpose and guarantees.** Turns the DS18B20 and the pH module into one checked `Reading` per cycle. `begin()` looks for the probe; `update(nowMs)` never waits and returns `true` exactly once per cycle, when `latest()` holds the new reading; `faultNames()` turns fault bits into the codes published on MQTT.

**State.** A two-state machine (`State::Idle`, `State::Sampling`); the cadence variables `lastStartMs` (nominal start of the cycle) and `cycleStartMs` (actual start); the probe address `probeAddr` with `haveProbe`; the sample buffer `phSamples[]` with `phCount`; `current`, the last finished reading.

**Logic.** In `Idle`, `update()` starts a cycle once `SENSE_INTERVAL_MS` has passed since the previous nominal start (the first cycle runs at once). `startCycle()` advances `lastStartMs` by exactly one interval, so small loop delays never add up; it resynchronises only if a whole cycle was missed. It rediscovers the probe if needed, starts a conversion with `requestTemperaturesByAddress()` (which returns at once because of `setWaitForConversion(false)`), and takes the first pH sample. In `Sampling`, `samplePh()` stores one sample every `PH_SAMPLE_SPACING_MS` until there are 15; once `convWaitMs` has passed, `readTemperature()` and `computePh()` fill a fresh `Reading`, and the state returns to `Idle`.

**When things go wrong.** Each check sets a fault bit and leaves the value invalid instead of publishing it (rules in 4.6, topic 3). A probe that disappears is marked missing and searched for again at the next cycle, so plugging it back in needs no reboot. A temperature fault only disables the pH compensation; it does not invalidate pH.

**Rejected alternative.** Blocking conversions (`setWaitForConversion(true)`) would freeze the loop for 750 ms every minute, during which valve deadlines and MQTT would not be serviced.

### 4.3 valves

**Purpose and guarantees.** The only file that touches GPIO 17 and 18.

- `beginSafe()` leaves both relays OFF.
- `open()` energises a relay for a bounded time and returns how long it will really stay open.
- `close()` always drives the pin OFF, even when the valve is believed closed.
- `update()` closes valves whose time is up.
- `peekAutoClose()` and `clearAutoClose()` hand automatic closes to `main.cpp`, which reports them.

**State.** One `Valve` record per valve:

- `open`
- `openedAtMs`: start of the continuous open period
- `cmdStartMs` and `cmdDurationMs`: the latest open command
- `cmdId`: that command's id
- a pending-report slot: `autoClosePending`, `pendingReason`, `pendingAtMs`, `pendingCmdId`

**Logic.** `open()` rejects a duration of 0 or above `VALVE_HARD_MAX_OPEN_S`. When `BAN_BOTH_VALVES_OPEN` is true, it also refuses any open while the other valve is open. A closed valve is energised and `openedAtMs` is recorded; an open one only gets a new deadline. Either way, the new duration is cut to what is left of the hard cap, and `OpenResult::capped` says so. `update()` checks the hard cap first, then the command timer, then the offline policy; `autoClose()` drives the relay OFF and fills the report slot.

**When things go wrong.** If the same valve closes on its own twice while MQTT is down, only the latest close is reported; telemetry still shows the true relay state. The module knows what it told the relay, not what the valve did: a stuck valve is not detected (see section 9).

**Rejected alternative.** Clamping a too-long request to the cap would run the valve for a time nobody asked for; rejecting it makes the server's mistake visible.

### 4.4 mqtt_client

**Purpose and guarantees.** Owns WiFi, MQTT, NTP and the JSON messages.

- `begin()` returns at once.
- `update()` blocks only inside `mqttConnect()`, for at most `MQTT_TCP_TIMEOUT_MS` + `MQTT_SOCKET_TIMEOUT_S` (3.5 s).
- `publishTelemetry()` and `publishAutoClose()` return `false` instead of waiting when the broker is unreachable.
- `offlineForMs()` tells `valves` how long MQTT has been down.

**State.**

- Two state machines (`WifiState`, `MqttState`) with their entry times and backoff values.
- `mqttUpAtMs` and `mqttDownAtMs`.
- `ntpSynced`, set by the SNTP task through `onTimeSync()`.
- The topic strings.
- `recent[]`, the last 8 executed commands.

**Logic.** `wifiUpdate()` and `mqttUpdate()` are polled on every pass (4.6, topic 6). After a successful connect, `mqttConnect()` deletes any retained command, publishes `online` and `info`, then subscribes. Commands arrive in `onMessage()`, called from inside `mqtt.loop()`; `runCommand()` validates and executes them, and `publishAck()` answers (topic 7). `publishTelemetry()` writes `null` for invalid values and lists the fault codes.

**When things go wrong.**

- A failed attempt schedules the next one with exponential backoff and jitter.
- A lost connection is closed without an MQTT DISCONNECT packet, so the broker publishes the Last Will.
- A message that does not fit `MQTT_BUFFER_SIZE` is refused by `publishJson()`, not truncated.
- The incoming payload lives in PubSubClient's own buffer, which the ack overwrites, so `runCommand()` copies what it needs before `publishAck()` runs.

**Rejected alternatives.** ESP-IDF's own MQTT client runs in a separate task and never blocks the loop. But its callbacks would then reach the valves from another task, which needs locking; PubSubClient keeps everything in one task at the cost of the bounded 3.5 s block. Addressing the broker by hostname was rejected because a DNS or mDNS lookup can block for seconds.

### 4.5 main

**Purpose and guarantees.** Wires the modules together and fixes the order of work. `setup()` guarantees the relays are OFF before anything else runs. `loop()` guarantees the watchdog is fed once per pass and the valve deadlines are checked before and after the only step that can block.

**State.**

- `readingSeq`: sensing cycles since boot.
- `readingUnsent`: `true` while the latest reading has not been handed to the broker.

**Logic.** `setup()` calls `valves::beginSafe()`, `Serial.begin()`, `startWatchdog()`, `sensors::begin()`, then `net::begin()`. `loop()` does the following:

1. Feeds the watchdog.
2. Calls `valves::update()`, then `net::update()`, then `valves::update()` again with a fresh `millis()`.
3. Calls `sensors::update()`. On a new reading it increments `readingSeq`, sets `readingUnsent` and logs the reading.
4. If MQTT is up, publishes the reading and any pending automatic closes (`publishAutoCloses()`).

Only the newest reading is kept. After an outage the node therefore sends one reading, not a backlog, and the jump in `seq` shows how many cycles were never sent.

**When things go wrong.** If the loop stops (a library call hangs, an endless loop), the watchdog resets the chip (topic 8). If a publish fails, `readingUnsent` stays `true` and the next pass tries again.

**Rejected alternative.** Running the valve timers in their own FreeRTOS task would keep closing valves even during a connect attempt, but every valve variable would then need a lock. Checking deadlines twice per pass keeps one task, and bounds the late close to 3.5 s.

### 4.6 The ten mechanisms in detail

**1. The 60 s cycle and the 750 ms DS18B20 conversion.** At 12 bits the DS18B20 needs 750 ms to convert (`millisToWaitForConversion()`). With `setWaitForConversion(false)`, `requestTemperaturesByAddress()` only sends the "convert" command and returns.

- `sensors::update()` then takes the 15 pH samples, at 0, 37, ... 518 ms after the cycle start, on whichever loop passes come due.
- The result is read on the first pass at or after 750 ms.
- In the PC tests the probe is read exactly 750 ms after the request, and with a 7 ms loop the cycles start at 300, 60,304, 120,301 ... ms: no drift.
- With no probe, the cycle ends after the 15th pH sample.

**2. The pH pipeline.** Let V be the median of the 15 samples in mV (from `analogReadMilliVolts()`, which applies the chip's factory ADC calibration).

- Calibration line through the two buffer points:
  - k = (`PH_BUFFER_ACID` - `PH_BUFFER_NEUTRAL`) / (`PH_CAL_ACID_MV` - `PH_CAL_NEUTRAL_MV`)
  - pH_cal = `PH_BUFFER_NEUTRAL` + k (V - `PH_CAL_NEUTRAL_MV`)
  - With the defaults, k = -3 / 532.44 = -0.005634 pH per mV (177.5 mV per pH unit at the module output).
- Temperature compensation, with T the water temperature in °C:
  - pH = `PH_ISOPOTENTIAL` + (pH_cal - `PH_ISOPOTENTIAL`) (`PH_CAL_TEMP_C` + 273.15) / (T + 273.15)
- Example from the tests: V = 1460 mV and T = 21.5 °C give pH_cal = 7.225 and pH = 7.228, published as 7.23. At 1200 mV, pH is 8.69 uncompensated and 8.71 compensated at 21.5 °C.

What the compensation corrects: an electrode's voltage per pH unit is proportional to absolute temperature (the Nernst slope, 59.16 mV per pH at 25 °C), so a probe calibrated at 25 °C over-reads the distance from pH 7 in colder water.

What it does not correct:

- the real change of the water's own pH with temperature
- the buffers' own temperature dependence during calibration
- electrode ageing and offset drift
- a junction potential in seawater that differs from that in the buffers
- an isopotential point that is not exactly pH 7

**3. Fault rules.** Every cycle starts with no fault. A faulty value is replaced by `null` and its code is added to `fault`.

| Code | Condition | Published instead |
|---|---|---|
| `temp_disconnected` | no DS18B20 on the bus, the request failed, or `getTempC()` returned -127 °C (missing probe or CRC error) | `temp_c: null`; pH uncompensated, `ph_tc: false` |
| `temp_power_on_value` | exactly 85.0 °C, the value the DS18B20 holds before any conversion | `temp_c: null`; pH uncompensated |
| `temp_out_of_range` | below `TEMP_VALID_MIN_C` or above `TEMP_VALID_MAX_C` | `temp_c: null`; pH uncompensated |
| `ph_no_signal` | median below `PH_SIGNAL_MIN_MV` or above `PH_SIGNAL_MAX_MV` | `ph: null` (`ph_mv` is still sent) |
| `ph_unstable` | MAD above `PH_MAX_MAD_MV` | `ph: null` |
| `ph_out_of_range` | pH outside `PH_VALID_MIN` to `PH_VALID_MAX` | `ph: null` |

The pH checks stop at the first failure, so at most one pH code appears at a time. A fault clears at the first cycle whose reading passes every check: there is no latching and no debounce. A loose connector can therefore make a fault come and go from one cycle to the next; the server can debounce if it needs to.

**4. Boot safety.** From power-up or reset until `valves::beginSafe()` runs, GPIO 17 and 18 are inputs, so the relay board alone decides the relay state. That lasts through the ROM and second-stage bootloaders: a few hundred ms, not measured here.

- On the usual opto-isolated, active-LOW board, a floating input lets no current through the optocoupler, so the relay stays OFF.
- Section 7 still recommends a pull resistor to the OFF level, so the input can never float into ON.
- `beginSafe()` writes the OFF level into the output register first, and only then enables the output driver (`gpio_config()`). The pin goes straight from high impedance to OFF. If the output were enabled first, it would briefly drive the register's reset value, which is LOW, meaning ON for an active-LOW board.
- It runs before `Serial.begin()` and before the WiFi stack starts, so nothing that might hang or crash can come first.
- The valves are assumed normally closed: closed whenever their coil is unpowered.

**5. Valve timing.** Each valve stores start times and durations, never absolute deadlines:

- `openedAtMs` with the cap `VALVE_HARD_MAX_OPEN_S`
- `cmdStartMs` with `cmdDurationMs`

`update()` closes a valve when `nowMs - start >= duration`. This uses unsigned 32-bit subtraction, which gives the true elapsed time even when `millis()` wraps from 4,294,967,295 back to 0 after 49.7 days. In the rollover test a valve opened at 4,294,949,795 ms and closed at 12,499 ms: 30,000 ms later, as asked. A plain `nowMs >= deadline` comparison would have closed it at once or never.

How the three limits interact:

- The command timer is cut to whatever is left of the hard cap.
- The offline policy runs independently: once `offlineForMs()` reaches `OFFLINE_CLOSE_AFTER_S`, every open valve closes.
- Whichever limit is reached first wins, and its reason is reported.

Deadlines are checked twice per pass, so a valve closes within the same millisecond. There are two exceptions. During an MQTT connect attempt, the close can be up to 3.5 s late; this only happens while MQTT is down. During a stall, the valve keeps its state until the 10 s watchdog reset.

**6. Connection management.**

- **WiFi.** `begin()` turns off the core's own reconnect (`WiFi.setAutoReconnect(false)`) so that it cannot race `wifiUpdate()`. The node waits up to `WIFI_CONNECT_TIMEOUT_MS` for a link, then backs off 1, 2, 4, 8, 16, 30, 30 ... s, each wait ±20 %, before calling `WiFi.begin()` again. NTP is started on the first successful link.
- **MQTT.** It only runs while WiFi is `Up`. When WiFi comes up, the node tries at once. After a failure it waits 1, 2, 4 ... 60 s, again ±20 %. After a lost connection it restarts at 1 s if that connection had lasted at least `MQTT_STABLE_MS`; otherwise it keeps the longer wait. In the broker test the six retries came 1.0, 2.3, 3.4, 9.0, 16.0 and 36.9 s apart.
- **Last Will.** At connect the node registers the Last Will `offline` (retained, QoS 1), which the broker publishes if the node goes silent for 1.5 x 15 s = 22.5 s or its connection breaks. The node then publishes `online` (retained) itself, so the retained value of `status` always shows the latest state. `mqttLost()` closes the socket with `tcp.stop()` and never sends DISCONNECT, because a clean DISCONNECT tells the broker to discard the Will.
- **Blocking.** The only blocking call is one connect attempt. The TCP handshake is opened by `tcp.connect(..., MQTT_TCP_TIMEOUT_MS)` because PubSubClient's own `connect()` reuses an already connected socket and has no timeout parameter. The CONNACK wait is bounded by `MQTT_SOCKET_TIMEOUT_S`. Worst case: 1.5 + 2 = 3.5 s. All other calls (`WiFi.begin()`, the 1-Wire transactions, the ADC reads) take milliseconds or less.

**7. Command handling.** `runCommand()` checks, in this order, and stops at the first failure:

1. Payload at most `CMD_MAX_PAYLOAD` bytes (`too_large`).
2. Valid JSON object (`bad_json`).
3. `id`, if present: a string of 1 to 32 characters (`bad_id`). An id already in `recent[]` is not executed again; its stored result is re-sent with `"duplicate": true`.
4. `ts`, if present: an integer (`bad_ts`), the clock NTP-synced (`no_clock`), and within 30 s of the node's time either way (`stale`).
5. `valve` is `water` or `oxygen` (`bad_valve`).
6. `action` is `open` or `close` (`bad_action`).
7. For `open`: `duration_s` a whole number from 1 (`bad_duration`) to `VALVE_HARD_MAX_OPEN_S` (`duration_above_cap`).
8. The interlock (`interlock`).

Every command gets one ack on `aqua/<id>/ack` with `id` (if given), `ok`, `valve` and `action` (once known), then either `result` (`opened`, `extended`, `closed`, `already_closed`) with `duration_s` and `capped`, or `error`, plus `ts` and `ts_src`. An empty payload is ignored, because that is how retained messages are deleted. Only executed commands are cached: a refused one did nothing, so re-checking it is harmless.

QoS 1 means "at least once": the broker resends a command until the node's PUBACK arrives, and PubSubClient sends that PUBACK after `onMessage()` returns. That leaves three cases:

- **Duplicates.** Because the session is clean, the broker forgets unacknowledged messages when a connection drops instead of resending them later. Duplicates therefore come mainly from the server retrying after a missing ack, and the id cache absorbs those.
- **Queued commands.** The clean session also means nothing is queued while the node is offline: those commands are lost, the server gets no ack, and it decides whether to resend.
- **Late commands.** Commands delayed in transit are caught by the `ts` check. The empty retained message published at every connect deletes a command someone published with the retain flag, which would otherwise arrive again at every reconnect.

**8. The watchdog.** `startWatchdog()` sets the ESP-IDF task watchdog to `WDT_TIMEOUT_S` (10 s) with panic on, and subscribes the task that runs `setup()` and `loop()`. The core's default monitoring of core 0's idle task is kept, so a stuck WiFi stack is caught too. On core 2.x, calling `esp_task_wdt_init()` again reconfigures it; on core 3.x it is already running, so `esp_task_wdt_reconfigure()` is used.

- **Feeding.** It is fed once, at the top of `loop()`. If a pass takes more than 10 s, the chip prints a backtrace on the serial port and restarts.
- **During a stall.** The relays keep their last state until the reset, so the worst case is a valve open up to 10 s past its deadline.
- **After the reset.** The pins return to inputs (the relay board keeps them OFF) and `beginSafe()` drives them OFF, so every valve is closed.
- **Reporting.** On the next connection, `info.reset_reason` should read `task_wdt` (section 9).

**9. Time.** `configTime()` starts SNTP the first time WiFi comes up, with the Pi first and `pool.ntp.org` second. It runs in the network stack's own task and never blocks the loop. `onTimeSync()` sets `ntpSynced` at the first answer.

From then on, `ts` is seconds since 1970 (UTC) and `ts_src` is `"ntp"`. Before that, `ts` is seconds since boot, from `esp_timer_get_time()` (a 64-bit microsecond counter that does not wrap), and `ts_src` is `"uptime"`. The clock is never trusted before a sync in the current boot, even when it looks valid, because the chip's clock can keep its value across a software reset.

`ts` always means when the thing happened:

- the end of the sensing cycle for telemetry
- the close itself for an automatic close reported after an outage
- the moment the ack is sent for an ack

The server can therefore read `ts_src` and, for uptime stamps, map them to wall time using its receive time; `seq` restarting at 1 marks a reboot.

**10. Worst-case time from losing the broker to closed valves.**

- **Clean broker shutdown** (Mosquitto stops, the Pi stays up). The Pi closes the socket, `mqtt.loop()` returns `false` on the next pass, and the 30 s offline delay starts at once: valves are closed about 30 s after the broker stopped. The trace and the PC test show 30.000 s.
- **Dead network path** (Pi unplugged, cable cut). No packet says the connection is gone. PubSubClient sends a ping after 15 s without traffic and gives up 15 s later, so detection takes up to 30 s. With the 30 s offline delay, valves are closed up to about 60 s after the path died (plus at most one 3.5 s connect attempt).
- **Faster closing.** Lower `MQTT_KEEPALIVE_S` or `OFFLINE_CLOSE_AFTER_S` (the `static_assert` checks keep the timeouts consistent).

## 5. End-to-end traces

All times use the defaults in `config.h`. Network times are typical, not guaranteed.

**(a) Power-on to the first telemetry message** (t = 0 at the start of `setup()`)

1. Before t = 0: ROM and second-stage bootloaders (a few hundred ms). GPIO 17/18 are inputs; the relay board keeps both relays OFF.
2. t = 0: `valves::beginSafe()` latches OFF and enables both outputs. `startWatchdog()` sets 10 s. `sensors::begin()` finds the DS18B20 and sets 12 bits. `net::begin()` builds `node-xxxxxx` and the topics, configures PubSubClient and calls `WiFi.begin()`, which returns at once.
3. t = 0: first `loop()`. `sensors::update()` → `startCycle()` requests a conversion; `samplePh()` takes sample 1.
4. t = 0.037 to 0.518 s: `samplePh()` takes samples 2 to 15, one every 37 ms, while the loop keeps running.
5. t = 0.75 s: conversion time over. `readTemperature()` and `computePh()` produce reading 1 (`seq` 1). MQTT is not up, so `readingUnsent` stays `true`.
6. t ≈ 2.5 s (typical; association and DHCP depend on the access point): `wifiUpdate()` sees `WL_CONNECTED` and moves to `Up`; `configTime()` starts SNTP.
7. Same pass: `mqttUpdate()` → `mqttConnect()`. TCP opens (milliseconds on a LAN), then CONNECT/CONNACK, the empty retained message to `cmd`, `online`, `info`, and a QoS 1 subscription to `cmd`.
8. Same pass: `publishTelemetry()` sends reading 1 with `"ts_src":"uptime"` and `ts` = seconds since boot when it was taken (1 in the PC test).
9. Usually within a few seconds (if the Pi answers NTP): `onTimeSync()`. From then on messages carry `"ts_src":"ntp"`.
10. t = 60.75 s: reading 2 (cycle started at 60.00 s) is published at once. In the PC test (2.5 s association) the first telemetry left 2.5 s after `setup()` and the second at 60.75 s.

**(b) `{"id":"c-17","valve":"water","action":"open","duration_s":30}`** (t = 0 when the broker receives it)

1. t = 0: the broker forwards the PUBLISH (QoS 1) to the subscribed node.
2. t ≈ a few ms (WiFi latency; modem sleep is off): the next `loop()` pass. `net::update()` → `mqtt.loop()` reads the packet and calls `onMessage()`.
3. `runCommand()` checks size, JSON, id `c-17` (not in `recent[]`), valve, action and duration (30 ≤ 600).
4. `valves::open(WATER, 30, "c-17", now)`: GPIO 17 goes LOW (relay ON), with `openedAtMs` = `cmdStartMs` = now and `cmdDurationMs` = 30000.
5. `remember()` stores the result; `publishAck()` sends `{"id":"c-17","ok":true,"valve":"water","action":"open","result":"opened","duration_s":30,"capped":false,...}`.
6. `onMessage()` returns, and PubSubClient sends the PUBACK, which ends QoS 1 delivery.
7. If the server resends `c-17` (for example, its ack was lost), the node answers with the same result plus `"duplicate":true` and does not touch the timer.
8. t = 30.000 s: `valves::update()` at the top of `loop()` finds 30000 ms elapsed, and `autoClose(WATER, Timer)` drives GPIO 17 HIGH (OFF).
9. Same pass: `publishAutoCloses()` → `publishAutoClose()` sends `{"id":"c-17","ok":true,"valve":"water","result":"auto_closed","reason":"timer",...}`, then `clearAutoClose()`.
10. The next telemetry shows `"water":false`. The PC test measured the close at exactly 30,000 ms.

**(c) Broker unreachable while a valve is open** (oxygen valve opened with `duration_s` 300 at t = 0, connection up for more than 60 s)

1. t = 60 s: Mosquitto is stopped on the Pi, and the Pi closes the TCP connection.
2. t = 60 s: `mqtt.loop()` returns `false`. `mqttLost()` calls `tcp.stop()` (no DISCONNECT) and sets `mqttDownAtMs` = 60 s. Because the connection lasted ≥ 60 s, the backoff restarts at 1 s.
3. t ≈ 61, 63, 67, 75, 91 s (each wait ±20 %): `mqttConnect()` fails at once (connection refused), and the waits grow 2, 4, 8, 16, 32 s.
4. t = 90 s: `valves::update()` sees `offlineForMs()` = 30000 ≥ `OFFLINE_CLOSE_AFTER_S` and calls `autoClose(OXYGEN, Offline)`: relay OFF. The report waits in the valve's slot.
5. Telemetry keeps being measured every 60 s; only the newest reading is kept.
6. t = 100 s: Mosquitto is back.
7. t ≈ 123 s: the next attempt succeeds. It deletes any retained command, then publishes `online` and `info` and subscribes.
8. Same pass: `publishAutoCloses()` sends `{"id":"o-1","ok":true,"valve":"oxygen","result":"auto_closed","reason":"offline","ts":...}`. Its `ts` is the time of the close (90 s), not of the report. The latest reading is published, with a jump in `seq` if cycles were missed.
9. If instead the path had died silently, step 2 would happen up to 30 s later (keepalive), and the Pi's broker would publish `offline` 22.5 s after the node's last packet.

The PC test measured the offline close at exactly 30,000 ms after the loss was detected, and the reconnect after the broker returned with the `offline` report.

## 6. Failure modes

| Failure | How it is detected | What the node does | What appears on MQTT |
|---|---|---|---|
| DS18B20 disconnected | no address on the bus, failed request, or -127 °C | marks the probe missing, rescans every cycle, pH sent uncompensated | `temp_c: null`, `fault: ["temp_disconnected"]`, `ph_tc: false` |
| DS18B20 returns 85.0 °C | exact power-on value | same as above, for that cycle | `temp_c: null`, `fault: ["temp_power_on_value"]` |
| pH module unplugged or shorted | median below 100 mV or above 2900 mV | drops the pH value | `ph: null`, `fault: ["ph_no_signal"]`, raw `ph_mv` |
| pH out of range | pH below 3 or above 11 after calibration | drops the pH value | `ph: null`, `fault: ["ph_out_of_range"]` |
| WiFi lost | `WiFi.status()` not `WL_CONNECTED` | WiFi backoff 1 to 30 s; MQTT marked down; valves close after 30 s | broker publishes `status: offline` after ≤ 22.5 s; on return: `online`, `info`, `auto_closed` with `reason: offline` |
| Broker unreachable | socket closed, or keepalive timeout (≤ 30 s) | MQTT backoff 1 to 60 s with jitter; valves close 30 s after detection | as above |
| Malformed command | `runCommand()` checks | nothing is executed | ack `ok: false`, `error`: `too_large`, `bad_json`, `bad_id`, `bad_ts`, `bad_valve`, `bad_action` or `bad_duration` |
| Duration above the hard cap | `duration_s` > 600 | rejected, valve unchanged | ack `error: "duration_above_cap"` |
| Second valve while the ban is on | `BAN_BOTH_VALVES_OPEN` and the other valve open | rejected, valve unchanged | ack `error: "interlock"` |
| Command late or repeated | `ts` more than 30 s off; id in `recent[]` | not executed | ack `error: "stale"`; or the stored result with `duplicate: true` |
| NTP unavailable | no sync callback | timestamps fall back to uptime; commands carrying `ts` are refused | `ts_src: "uptime"`; ack `error: "no_clock"` for commands with `ts` |
| Main loop stalled | task watchdog, no feed for 10 s | panic, reboot, relays OFF in `setup()` | possibly `status: offline` (Will, see section 9), then `online`; `info.reset_reason: "task_wdt"`; `seq` restarts at 1 |

## 7. Wiring

| Pin | Component | Notes |
|---|---|---|
| 3V3 | DS18B20 VDD (red), pH module VCC | 3-wire DS18B20: parasite power is not supported by this code |
| 3V3 and 5V | relay board VCC (input side) and JD-VCC (coil side) | input side from 3.3 V and coil side from 5 V with the JD-VCC jumper removed, if your board has one; see section 9 |
| GND | DS18B20 GND (black), pH module GND, relay board GND | one ground point near the board |
| GPIO 21 | DS18B20 DQ (yellow) | 4.7 kΩ pull-up from DQ to 3.3 V |
| GPIO 4 (ADC1_CH3) | pH module signal output (0 to 3.0 V) | Optional 1 MΩ resistor from signal to GND: an unplugged module then reads near 0 mV (`ph_no_signal`) instead of floating. Keep the probe cable away from the valve wiring |
| GPIO 17 | relay IN1: water valve | 10 kΩ resistor from IN1 to the OFF level (3.3 V on an active-LOW board) so the input never floats while the ESP32 is in reset |
| GPIO 18 | relay IN2: oxygen valve | same as IN1 |
| 5V / USB | board power | power the board from the "UART" USB port or a 5 V supply; `Serial` goes to that port |
| (separate supply) | solenoid valves through the relay contacts | own 12 or 24 V supply sized for both coils; flyback diode across each DC coil (cathode to +); normally-closed valves |
| GPIO 5 to 10 | free ADC1 pins | reserved for a dissolved-oxygen probe later |

## 8. MQTT messages and tests without the server

Messages from the PC tests (there the mock reported a watchdog reset, so `info` said `task_wdt`; a normal power-up says `power_on`, as shown):

```text
aqua/node-a1b2c3/status     online                                  (retained; Last Will: offline)
aqua/node-a1b2c3/info       {"fw":"1.0.0","mac":"7C:DE:F0:A1:B2:C3","ip":"192.168.1.23","reset_reason":"power_on"}   (retained)
aqua/node-a1b2c3/telemetry  {"seq":1,"ts":1,"ts_src":"uptime","uptime_s":2,"temp_c":21.5,"ph":7.23,"ph_tc":true,"ph_mv":1460,"valves":{"water":false,"oxygen":false},"fault":null,"rssi":-61}
aqua/node-a1b2c3/ack        {"id":"c-17","ok":true,"valve":"water","action":"open","result":"opened","duration_s":30,"capped":false,"ts":2,"ts_src":"uptime"}
aqua/node-a1b2c3/ack        {"id":"c-17","ok":true,"valve":"water","result":"auto_closed","reason":"timer","ts":32,"ts_src":"uptime"}
aqua/node-a1b2c3/ack        {"id":"c-20","ok":false,"valve":"water","action":"open","error":"duration_above_cap","ts":1793632095,"ts_src":"ntp"}
aqua/node-a1b2c3/ack        {"id":"c-21","ok":true,"valve":"oxygen","action":"open","result":"opened","duration_s":20,"capped":false,"duplicate":true,"ts":1793632095,"ts_src":"ntp"}
```

Commands to run from the Pi or any PC on the LAN. The node prints its ID on the serial monitor at boot (`[net] device node-...`).

```sh
BROKER=192.168.1.10
NODE=node-a1b2c3
AUTH="-u server -P server-password"

# watch everything the node publishes (retained status and info appear at once)
mosquitto_sub -h $BROKER $AUTH -v -t "aqua/$NODE/#"

# open the water valve for 30 s (watch the opened ack, then auto_closed 30 s later)
mosquitto_pub -h $BROKER $AUTH -q 1 -t "aqua/$NODE/cmd" -m '{"id":"c-17","valve":"water","action":"open","duration_s":30}'

# send the same id again within the 30 s: the ack repeats the result with "duplicate":true
mosquitto_pub -h $BROKER $AUTH -q 1 -t "aqua/$NODE/cmd" -m '{"id":"c-17","valve":"water","action":"open","duration_s":30}'

# rejected: above the 600 s hard cap
mosquitto_pub -h $BROKER $AUTH -q 1 -t "aqua/$NODE/cmd" -m '{"id":"c-20","valve":"water","action":"open","duration_s":900}'

# rejected: not JSON
mosquitto_pub -h $BROKER $AUTH -q 1 -t "aqua/$NODE/cmd" -m 'open water'

# close it now
mosquitto_pub -h $BROKER $AUTH -q 1 -t "aqua/$NODE/cmd" -m '{"id":"c-18","valve":"water","action":"close"}'

# with a timestamp (needs NTP on the node; "stale" if the Pi's clock is off by more than 30 s)
mosquitto_pub -h $BROKER $AUTH -q 1 -t "aqua/$NODE/cmd" -m "{\"id\":\"c-19\",\"valve\":\"oxygen\",\"action\":\"open\",\"duration_s\":20,\"ts\":$(date +%s)}"

# Last Will: keep mosquitto_sub running and unplug the node's power.
# About 22 s later (1.5 x 15 s keepalive): aqua/<node>/status offline.
# Plug it back: status online, then info with reset_reason power_on.
```

Never publish commands with `-r` (retain). The node deletes a retained command when it connects, but until then a retained command would be delivered again at every reconnect.

## 9. Assumptions and things to verify

**Hardware**

- **Valves.** Normally closed (closed without power). The whole fail-safe design depends on it.
- **Relay board and 3.3 V logic.** Many 5 V opto-isolated relay boards are active-LOW. When their input side is powered from 5 V, a 3.3 V "high" may not switch them fully off. Measure the input current with the pin HIGH, or:
  - power the input side (VCC) from 3.3 V and the coil side (JD-VCC) from 5 V with the jumper removed, or
  - use a board rated for 3.3 V inputs.

  Then set `RELAY_ACTIVE_LOW` to match.
- **Boot glitches.** Check with an LED or a scope that GPIO 17 and 18 do not pulse during power-up and reset.
- **Valve power.** Separate supply, a flyback diode across each DC coil, and coil wiring kept away from the pH cable. A pH probe in a tank with pumps can also pick up stray currents, so if readings jump when equipment switches, add an analog signal isolator.
- **pH calibration.**
  1. Rinse the probe and put it in the pH 7 buffer.
  2. Wait until `ph_mv` is stable (1 to 2 min) and note it.
  3. Rinse again and do the same in the pH 4 buffer.
  4. Write both values into `PH_CAL_NEUTRAL_MV` and `PH_CAL_ACID_MV`, set `PH_CAL_TEMP_C` to the buffer temperature, and rebuild.

  The two voltages should differ by roughly the default 532 mV; a much smaller gap points to a worn electrode. Readings in seawater can differ from a lab seawater-pH method; they are fine for trends. Check `analogReadMilliVolts()` against a multimeter at 2 or 3 voltages.
- **Board variant.** PlatformIO's `esp32-s3-devkitc-1` board definition does not enable PSRAM. For a board with more flash or with PSRAM (for example N16R8), set the flash size and PSRAM options in `platformio.ini`. If you use the native USB port instead of the UART port for the serial monitor, add `-DARDUINO_USB_CDC_ON_BOOT=1`.

**Mosquitto 2.x on the Pi**

Mosquitto 2 only accepts other machines if a listener is declared. Create `/etc/mosquitto/conf.d/aqua.conf`:

```text
listener 1883
allow_anonymous false
password_file /etc/mosquitto/passwd
acl_file /etc/mosquitto/aclfile
```

Create the users with `sudo mosquitto_passwd -c /etc/mosquitto/passwd aqua-node`, then `sudo mosquitto_passwd /etc/mosquitto/passwd server`. Then write `/etc/mosquitto/aclfile`:

```text
# each node may only use its own topics (client ID = device ID)
pattern readwrite aqua/%c/#
# the server sees and commands every node
user server
topic readwrite aqua/#
```

The node needs write access to its own `cmd` topic, because it deletes retained commands there. For NTP without internet, run chrony on the Pi with `allow 192.168.1.0/24` and `local stratum 10`, and give the Pi a time source of its own: internet now and then, or its RTC with a backup battery.

**Library and core behaviour, checked or flagged**

- **PubSubClient 2.8** (checked in its source):
  - `connect()` uses an already connected client as is, which is what bounds the TCP time.
  - The keepalive gives up after two silent keepalive periods.
  - The callback payload lives in the shared buffer, which is why `runCommand()` copies everything first.
- **PubSubClient limits:**
  - It publishes at QoS 0 only, so acks and telemetry can be lost: gaps show up in `seq`, and a lost ack makes the server retry, which the duplicate cache handles.
  - It does not tell the callback whether a message was retained, hence the delete at connect.
- **WiFiClient (core 2.0.17)** (checked in source): `connect(ip, port, timeout)` takes milliseconds.
- **Watchdog reset reason.** `esp_reset_reason()` should report `task_wdt` after a watchdog reset. This is expected, not tested: force a stall once, for example a temporary `while (true) {}` in `loop()`, and check `info.reset_reason`.
- **Will at session takeover.** Not tested: whether Mosquitto publishes the old Will when a rebooted node reconnects with the same client ID before the 22.5 s timeout. Either way, the node's own `online` comes after the new connection, so the retained `status` ends as `online`.
- **Library pins.** DallasTemperature is pinned to `^3.11.0`, which is the code that was compiled. My prompt said version 4.0 changes the API; in fact the `request_t` return type already exists in 3.11, and 4.0 is a large rewrite, so the pin is a precaution. ArduinoJson 7.4.3 was used; `^7.2.1` allows it.

**Design gaps**

- The duplicate cache is lost at reboot. Always send `ts`, so a retried command cannot run after a reboot.
- Only the latest automatic close per valve, and only the latest reading, survive an outage.
- There is no feedback that a valve really moved; a flow or position switch would close that gap.
- Plain MQTT without TLS: protect the WiFi with WPA2 and the broker with passwords and the ACL above.
- One DS18B20 is assumed (bus index 0). Durations and timestamps are in whole seconds.
- The pH compensation assumes an isopotential point at pH 7.
- A valve can close up to 3.5 s late during a connect attempt, or up to 10 s late during a stall before the watchdog reset.
- There is no dissolved-oxygen sensor yet; the project's forecast needs one, and ADC1 pins 5 to 10 are free for it.
