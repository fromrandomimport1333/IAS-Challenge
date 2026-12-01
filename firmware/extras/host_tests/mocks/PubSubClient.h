#pragma once
// Mock of knolleary/PubSubClient 2.8: same public signatures, scripted broker.
#include <deque>
#include "Arduino.h"
#include "WiFi.h"

#define MQTT_CALLBACK_SIGNATURE std::function<void(char*, uint8_t*, unsigned int)> callback

struct Published {
  std::string topic, payload;
  bool retained;
  uint32_t at;
};
extern std::vector<Published> g_published;
extern std::vector<std::string> g_events;
extern bool g_linkUp;  // false: the open connection has died
class PubSubClient;
extern PubSubClient* g_client;

class PubSubClient {
 public:
  explicit PubSubClient(WiFiClient& c) : client_(c) { g_client = this; }
  PubSubClient& setServer(IPAddress, uint16_t) { return *this; }
  PubSubClient& setKeepAlive(uint16_t k) { keepAlive = k; return *this; }
  PubSubClient& setSocketTimeout(uint16_t t) { socketTimeout = t; return *this; }
  bool setBufferSize(uint16_t n) { bufferSize = n; buf_.assign(n, 0); return true; }
  PubSubClient& setCallback(MQTT_CALLBACK_SIGNATURE) { this->callback = callback; return *this; }
  bool connect(const char* id, const char* user, const char* pass, const char* willTopic, uint8_t willQos,
               bool willRetain, const char* willMessage, bool cleanSession) {
    g_events.push_back(std::string("connect tcp_open=") + (client_.open_ ? "1" : "0"));
    if (!client_.open_ || !g_brokerUp) { state_ = -2; return false; }
    clientId = id; this->user = user ? user : "(none)"; this->pass = pass ? pass : "(none)";
    this->willTopic = willTopic; this->willQos = willQos; this->willRetain = willRetain;
    this->willMessage = willMessage; this->cleanSession = cleanSession;
    connected_ = true; state_ = 0; g_linkUp = true;
    return true;
  }
  bool publish(const char* topic, const char* payload, bool retained) {
    return publish(topic, reinterpret_cast<const uint8_t*>(payload), strlen(payload), retained);
  }
  bool publish(const char* topic, const uint8_t* payload, unsigned int length, bool retained) {
    if (!connected_ || !g_linkUp) return false;
    if (5 + 2 + strlen(topic) + length > bufferSize) return false;  // PubSubClient's own size check
    std::string p(reinterpret_cast<const char*>(payload), length);
    // the real library builds the packet in the same buffer the callback payload points into
    memset(buf_.data(), '#', buf_.size());
    g_published.push_back({topic, p, retained, millis()});
    g_events.push_back(std::string("publish ") + topic + (retained ? " retained" : "") + " len=" + std::to_string(length));
    return true;
  }
  bool subscribe(const char* topic, uint8_t qos) {
    if (!connected_) return false;
    g_events.push_back(std::string("subscribe ") + topic + " qos" + std::to_string(qos));
    return true;
  }
  bool loop() {
    if (!connected_) return false;
    if (!g_linkUp || !client_.open_) { connected_ = false; state_ = -3; return false; }
    if (!inbox_.empty()) {
      auto m = inbox_.front();
      inbox_.pop_front();
      // the payload is handed over inside the shared buffer, like the real library
      std::string t = m.first;
      memcpy(buf_.data(), m.second.data(), m.second.size());
      if (callback) callback(&t[0], buf_.data(), m.second.size());
      g_events.push_back("puback");
    }
    return true;
  }
  void disconnect() { g_events.push_back("DISCONNECT sent"); connected_ = false; client_.stop(); }
  int state() { return state_; }
  bool connected() { return connected_ && client_.open_; }
  void inject(const std::string& topic, const std::string& payload) { inbox_.push_back({topic, payload}); }

  uint16_t keepAlive = 15, socketTimeout = 15, bufferSize = 256;
  std::string clientId, user, pass, willTopic, willMessage;
  uint8_t willQos = 0;
  bool willRetain = false, cleanSession = false;
  MQTT_CALLBACK_SIGNATURE;

 private:
  WiFiClient& client_;
  bool connected_ = false;
  int state_ = -1;
  std::vector<uint8_t> buf_ = std::vector<uint8_t>(256, 0);
  std::deque<std::pair<std::string, std::string>> inbox_;
};
