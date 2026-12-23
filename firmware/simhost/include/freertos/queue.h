/* Colas de FreeRTOS sobre el planificador del simulador (ksim_rtos.c). */
#ifndef KSIM_FREERTOS_QUEUE_H
#define KSIM_FREERTOS_QUEUE_H
#include "FreeRTOS.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef struct ksim_queue *QueueHandle_t;
typedef QueueHandle_t QueueSetHandle_t;
QueueHandle_t xQueueCreate(UBaseType_t length, UBaseType_t item_size);
QueueHandle_t xQueueCreateStatic(UBaseType_t length, UBaseType_t item_size, uint8_t *storage,
                                 StaticQueue_t *buffer);
void vQueueDelete(QueueHandle_t q);
BaseType_t xQueueGenericSend(QueueHandle_t q, const void *item, TickType_t wait, BaseType_t pos);
BaseType_t xQueueGenericSendFromISR(QueueHandle_t q, const void *item, BaseType_t *woken,
                                    BaseType_t pos);
BaseType_t xQueueReceive(QueueHandle_t q, void *buffer, TickType_t wait);
BaseType_t xQueuePeek(QueueHandle_t q, void *buffer, TickType_t wait);
BaseType_t xQueueReceiveFromISR(QueueHandle_t q, void *buffer, BaseType_t *woken);
BaseType_t xQueuePeekFromISR(QueueHandle_t q, void *buffer);
UBaseType_t uxQueueMessagesWaiting(QueueHandle_t q);
UBaseType_t uxQueueSpacesAvailable(QueueHandle_t q);
BaseType_t xQueueReset(QueueHandle_t q);
BaseType_t xQueueIsQueueEmptyFromISR(QueueHandle_t q);
BaseType_t xQueueIsQueueFullFromISR(QueueHandle_t q);
#define queueSEND_TO_BACK 0
#define queueSEND_TO_FRONT 1
#define queueOVERWRITE 2
#define errQUEUE_EMPTY 0
#define errQUEUE_FULL 0
#define xQueueSend(q, i, w) xQueueGenericSend((q), (i), (w), queueSEND_TO_BACK)
#define xQueueSendToBack(q, i, w) xQueueGenericSend((q), (i), (w), queueSEND_TO_BACK)
#define xQueueSendToFront(q, i, w) xQueueGenericSend((q), (i), (w), queueSEND_TO_FRONT)
#define xQueueOverwrite(q, i) xQueueGenericSend((q), (i), 0, queueOVERWRITE)
#define xQueueSendFromISR(q, i, w) xQueueGenericSendFromISR((q), (i), (w), queueSEND_TO_BACK)
#define xQueueSendToBackFromISR(q, i, w) xQueueGenericSendFromISR((q), (i), (w), queueSEND_TO_BACK)
#define xQueueSendToFrontFromISR(q, i, w) xQueueGenericSendFromISR((q), (i), (w), queueSEND_TO_FRONT)
#define xQueueOverwriteFromISR(q, i, w) xQueueGenericSendFromISR((q), (i), (w), queueOVERWRITE)
#define uxQueueMessagesWaitingFromISR(q) uxQueueMessagesWaiting(q)
#ifdef __cplusplus
}
#endif
#endif
