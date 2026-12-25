/* El bucle de eventos se crea y no recibe nada: la simulación no se conecta a ninguna red. */
#ifndef KSIM_ESP_EVENT_H
#define KSIM_ESP_EVENT_H
#include <stdint.h>
#include "esp_err.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef const char *esp_event_base_t;
esp_err_t esp_event_loop_create_default(void);
esp_err_t esp_event_loop_delete_default(void);
#ifdef __cplusplus
}
#endif
#endif
