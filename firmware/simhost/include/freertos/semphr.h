/* Semáforos y mutex de FreeRTOS: colas sin datos, como en FreeRTOS (ksim_rtos.c). */
#ifndef KSIM_FREERTOS_SEMPHR_H
#define KSIM_FREERTOS_SEMPHR_H
#include "queue.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef QueueHandle_t SemaphoreHandle_t;
SemaphoreHandle_t ksim_sem_create(int kind, UBaseType_t max, UBaseType_t initial);
BaseType_t xSemaphoreTake(SemaphoreHandle_t s, TickType_t wait);
BaseType_t xSemaphoreGive(SemaphoreHandle_t s);
BaseType_t xSemaphoreTakeRecursive(SemaphoreHandle_t s, TickType_t wait);
BaseType_t xSemaphoreGiveRecursive(SemaphoreHandle_t s);
BaseType_t xSemaphoreGiveFromISR(SemaphoreHandle_t s, BaseType_t *woken);
BaseType_t xSemaphoreTakeFromISR(SemaphoreHandle_t s, BaseType_t *woken);
UBaseType_t uxSemaphoreGetCount(SemaphoreHandle_t s);
TaskHandle_t xSemaphoreGetMutexHolder(SemaphoreHandle_t s);
#define KSIM_SEM_BINARY 1
#define KSIM_SEM_COUNTING 2
#define KSIM_SEM_MUTEX 3
#define KSIM_SEM_RECURSIVE 4
#define xSemaphoreCreateBinary() ksim_sem_create(KSIM_SEM_BINARY, 1, 0)
#define xSemaphoreCreateBinaryStatic(b) ((void)(b), ksim_sem_create(KSIM_SEM_BINARY, 1, 0))
#define xSemaphoreCreateCounting(m, i) ksim_sem_create(KSIM_SEM_COUNTING, (m), (i))
#define xSemaphoreCreateCountingStatic(m, i, b) ((void)(b), ksim_sem_create(KSIM_SEM_COUNTING, (m), (i)))
#define xSemaphoreCreateMutex() ksim_sem_create(KSIM_SEM_MUTEX, 1, 1)
#define xSemaphoreCreateMutexStatic(b) ((void)(b), ksim_sem_create(KSIM_SEM_MUTEX, 1, 1))
#define xSemaphoreCreateRecursiveMutex() ksim_sem_create(KSIM_SEM_RECURSIVE, 1, 1)
#define xSemaphoreCreateRecursiveMutexStatic(b) ((void)(b), ksim_sem_create(KSIM_SEM_RECURSIVE, 1, 1))
#define vSemaphoreDelete(s) vQueueDelete(s)
#ifdef __cplusplus
}
#endif
#endif
