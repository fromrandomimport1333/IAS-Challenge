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
