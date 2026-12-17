#ifndef KSIM_ESP_TIMER_H
#define KSIM_ESP_TIMER_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
int64_t esp_timer_get_time(void);   /* microsegundos de tiempo virtual */
#ifdef __cplusplus
}
#endif
#endif
