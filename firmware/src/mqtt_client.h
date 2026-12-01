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
