#pragma once
#include <stdint.h>
typedef int esp_err_t;
#define ESP_OK 0
extern uint32_t g_wdtTimeoutS, g_wdtFeeds;
extern bool g_wdtPanic, g_wdtAdded;
inline esp_err_t esp_task_wdt_init(uint32_t s, bool panic) { g_wdtTimeoutS = s; g_wdtPanic = panic; return ESP_OK; }
inline esp_err_t esp_task_wdt_add(void*) { g_wdtAdded = true; return ESP_OK; }
inline esp_err_t esp_task_wdt_reset() { ++g_wdtFeeds; return ESP_OK; }
