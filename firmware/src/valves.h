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
