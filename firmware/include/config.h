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
