#ifndef KSIM_ESP_SYSTEM_H
#define KSIM_ESP_SYSTEM_H
#include <stdint.h>
#include "esp_err.h"
#include "esp_attr.h"
#ifdef __cplusplus
extern "C" {
#endif
void esp_restart(void);                 /* en el simulador termina la corrida */
uint32_t esp_get_free_heap_size(void);
#ifdef __cplusplus
}
#endif
#endif
