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
