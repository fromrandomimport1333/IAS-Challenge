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
