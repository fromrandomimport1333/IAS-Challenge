#pragma once
#include <stdint.h>
#include <string>
#include <vector>
typedef enum { GPIO_NUM_0 = 0, GPIO_NUM_MAX = 49 } gpio_num_t;
typedef enum { GPIO_MODE_OUTPUT = 2 } gpio_mode_t;
typedef enum { GPIO_PULLUP_DISABLE = 0 } gpio_pullup_t;
typedef enum { GPIO_PULLDOWN_DISABLE = 0 } gpio_pulldown_t;
typedef enum { GPIO_INTR_DISABLE = 0 } gpio_int_type_t;
typedef struct {
  uint64_t pin_bit_mask;
  gpio_mode_t mode;
  gpio_pullup_t pull_up_en;
  gpio_pulldown_t pull_down_en;
  gpio_int_type_t intr_type;
} gpio_config_t;
extern int g_level[64];
extern bool g_isOutput[64];
extern std::vector<std::string> g_gpioLog;
inline int gpio_set_level(gpio_num_t pin, uint32_t level) {
  g_level[pin] = static_cast<int>(level);
  g_gpioLog.push_back("level " + std::to_string(pin) + "=" + std::to_string(level) +
                      (g_isOutput[pin] ? " (driven)" : " (latched)"));
  return 0;
}
inline int gpio_config(const gpio_config_t* c) {
  for (int p = 0; p < 64; ++p)
    if (c->pin_bit_mask & (1ULL << p)) {
      g_isOutput[p] = true;
      g_gpioLog.push_back("output enabled " + std::to_string(p) + " at level " + std::to_string(g_level[p]));
    }
  return 0;
}
