#pragma once
// Host-side stand-ins for the Arduino-ESP32 API used by the firmware (tests only).
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <algorithm>
#include <functional>
#include <string>
#include <vector>

typedef uint8_t byte;
typedef std::string String;

extern uint32_t g_millis;
inline uint32_t millis() { return g_millis; }
long random(long lo, long hi);
uint32_t analogReadMilliVolts(uint8_t pin);

struct SerialMock {
  void begin(unsigned long) {}
  int printf(const char* fmt, ...) __attribute__((format(printf, 2, 3)));
  void println(const char* s);
};
extern SerialMock Serial;

struct EspMock {
  uint64_t getEfuseMac() { return 0x0000C3B2A1F0DE7CULL; }  // bytes 7C:DE:F0:A1:B2:C3
};
extern EspMock ESP;

void configTime(long gmtOffset, int dstOffset, const char* s1, const char* s2 = nullptr, const char* s3 = nullptr);

class IPAddress {
 public:
  IPAddress() : a_{0, 0, 0, 0} {}
  IPAddress(uint8_t a, uint8_t b, uint8_t c, uint8_t d) : a_{a, b, c, d} {}
  bool fromString(const char* s) {
    unsigned v[4];
    char extra;
    if (sscanf(s, "%u.%u.%u.%u%c", &v[0], &v[1], &v[2], &v[3], &extra) != 4) return false;
    for (int i = 0; i < 4; ++i) {
      if (v[i] > 255) return false;
      a_[i] = static_cast<uint8_t>(v[i]);
    }
    return true;
  }
  String toString() const {
    char b[16];
    snprintf(b, sizeof(b), "%u.%u.%u.%u", a_[0], a_[1], a_[2], a_[3]);
    return b;
  }

 private:
  uint8_t a_[4];
};
