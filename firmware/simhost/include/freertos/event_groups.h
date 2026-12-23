/* Grupos de eventos de FreeRTOS (ksim_rtos.c). Como en el ESP32, los 8 bits
 * altos de los 32 quedan reservados: se usan los 24 de abajo. */
#ifndef KSIM_FREERTOS_EVENT_GROUPS_H
#define KSIM_FREERTOS_EVENT_GROUPS_H
#include "FreeRTOS.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef struct ksim_event_group *EventGroupHandle_t;
typedef uint32_t EventBits_t;
EventGroupHandle_t xEventGroupCreate(void);
EventGroupHandle_t xEventGroupCreateStatic(StaticEventGroup_t *buffer);
void vEventGroupDelete(EventGroupHandle_t eg);
EventBits_t xEventGroupSetBits(EventGroupHandle_t eg, EventBits_t bits);
EventBits_t xEventGroupClearBits(EventGroupHandle_t eg, EventBits_t bits);
EventBits_t xEventGroupWaitBits(EventGroupHandle_t eg, EventBits_t bits, BaseType_t clear_on_exit,
                                BaseType_t wait_for_all, TickType_t wait);
EventBits_t xEventGroupSync(EventGroupHandle_t eg, EventBits_t set, EventBits_t wait_bits,
                            TickType_t wait);
BaseType_t xEventGroupSetBitsFromISR(EventGroupHandle_t eg, EventBits_t bits, BaseType_t *woken);
BaseType_t xEventGroupClearBitsFromISR(EventGroupHandle_t eg, EventBits_t bits);
#define xEventGroupGetBits(eg) xEventGroupClearBits((eg), 0)
#define xEventGroupGetBitsFromISR(eg) xEventGroupClearBits((eg), 0)
#ifdef __cplusplus
}
#endif
#endif
