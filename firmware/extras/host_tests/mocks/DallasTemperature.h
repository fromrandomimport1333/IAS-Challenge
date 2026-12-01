#pragma once
// Mock of DallasTemperature 3.11 (same signatures as used by the firmware).
#include "Arduino.h"
#include "OneWire.h"
typedef uint8_t DeviceAddress[8];
#define DEVICE_DISCONNECTED_C -127
extern bool g_probePresent, g_probeConverts;
extern float g_probeTempC;
extern int g_dallasBegins;
extern std::vector<uint32_t> g_tempReadDelays;  // ms between request and read
class DallasTemperature {
 public:
  struct request_t {
    bool result;
    unsigned long timestamp;
    operator bool() { return result; }
  };
  explicit DallasTemperature(OneWire*) {}
  void begin() { ++g_dallasBegins; }
  void setWaitForConversion(bool w) { wait = w; }
  bool getAddress(uint8_t* a, uint8_t index) {
    if (!g_probePresent || index != 0) return false;
    memset(a, 0x28, 8);
    return true;
  }
  bool setResolution(const uint8_t*, uint8_t bits, bool = false) { resolution = bits; return true; }
  request_t requestTemperaturesByAddress(const uint8_t*) {
    request_t r = {g_probePresent, millis()};
    if (g_probePresent) { requested = true; requestedAt = millis(); }
    return r;
  }
  float getTempC(const uint8_t*) {
    if (!g_probePresent) return DEVICE_DISCONNECTED_C;
    if (requested) g_tempReadDelays.push_back(millis() - requestedAt);
    const bool done = requested && millis() - requestedAt >= 750 && g_probeConverts;
    requested = false;
    return done ? g_probeTempC : 85.0f;
  }
  static uint16_t millisToWaitForConversion(uint8_t bits) { return 750 >> (12 - bits); }
  bool wait = true;
  uint8_t resolution = 0;
  bool requested = false;
  uint32_t requestedAt = 0;
};
