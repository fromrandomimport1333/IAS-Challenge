#pragma once
#include <stdint.h>
extern int64_t g_uptimeUs;
inline int64_t esp_timer_get_time() { return g_uptimeUs; }
