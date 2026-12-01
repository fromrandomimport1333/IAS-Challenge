#pragma once
#include "Arduino.h"

enum wl_status_t { WL_IDLE_STATUS = 0, WL_CONNECTED = 3, WL_DISCONNECTED = 6 };
enum wifi_mode_t { WIFI_STA = 1 };

extern bool g_apUp;            // access point reachable
extern uint32_t g_wifiAssocMs;  // time from begin() to WL_CONNECTED
extern bool g_brokerUp;        // Mosquitto accepting connections
extern bool g_brokerHostDown;  // host silent: TCP connect waits for its timeout
extern std::vector<uint32_t> g_tcpAttempts;

class WiFiClient {
 public:
  int connect(IPAddress ip, uint16_t port, int32_t timeoutMs);
  void stop() { open_ = false; }
  uint8_t connected() { return open_; }
  bool open_ = false;
};

class WiFiClass {
 public:
  void persistent(bool) {}
  bool setAutoReconnect(bool v) { autoReconnect = v; return true; }
  bool setHostname(const char* h) { hostname = h; return true; }
  bool mode(wifi_mode_t) { return true; }
  bool setSleep(bool s) { sleep = s; return true; }
  wl_status_t begin(const char*, const char*) {
    ++begins;
    beginTimes.push_back(millis());
    connecting = true;
    beganAt = millis();
    return WL_DISCONNECTED;
  }
  bool disconnect(bool = false, bool = false) { connecting = false; linked = false; ++disconnects; return true; }
  wl_status_t status() {
    if (!g_apUp) { linked = false; }
    else if (connecting && millis() - beganAt >= g_wifiAssocMs) { linked = true; connecting = false; }
    return linked ? WL_CONNECTED : WL_DISCONNECTED;
  }
  IPAddress localIP() { return IPAddress(192, 168, 1, 23); }
  int8_t RSSI() { return -61; }
  bool autoReconnect = true, sleep = true, connecting = false, linked = false;
  std::string hostname;
  uint32_t beganAt = 0;
  int begins = 0, disconnects = 0;
  std::vector<uint32_t> beginTimes;
};
extern WiFiClass WiFi;
