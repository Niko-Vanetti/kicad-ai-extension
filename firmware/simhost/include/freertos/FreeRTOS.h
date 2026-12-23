#ifndef KSIM_FREERTOS_H
#define KSIM_FREERTOS_H
#include <stdint.h>
#include <stddef.h>
#include "sdkconfig.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef uint32_t TickType_t;
typedef int BaseType_t;
typedef unsigned int UBaseType_t;
typedef void *TaskHandle_t;
typedef void (*TaskFunction_t)(void *);
#ifndef CONFIG_FREERTOS_HZ
#define CONFIG_FREERTOS_HZ 100
#endif
#define configTICK_RATE_HZ CONFIG_FREERTOS_HZ
#define portTICK_PERIOD_MS (1000 / configTICK_RATE_HZ)
#define portTICK_RATE_MS portTICK_PERIOD_MS
#define pdMS_TO_TICKS(ms) ((TickType_t)(((uint64_t)(ms) * configTICK_RATE_HZ) / 1000U))
#define pdTICKS_TO_MS(t) ((uint32_t)(((uint64_t)(t) * 1000U) / configTICK_RATE_HZ))
#define portMAX_DELAY ((TickType_t)0xffffffffUL)
#define pdTRUE 1
#define pdFALSE 0
#define pdPASS 1
#define pdFAIL 0
#define tskIDLE_PRIORITY 0
#define tskNO_AFFINITY 0x7fffffff
#define configMAX_PRIORITIES 25

/* Secciones críticas: en el simulador corre una sola tarea a la vez y las
 * interrupciones corren dentro del planificador, así que no hace falta más. */
typedef struct { int owner; int count; } portMUX_TYPE;
typedef portMUX_TYPE spinlock_t;
#define portMUX_INITIALIZER_UNLOCKED {0, 0}
#define SPINLOCK_INITIALIZER portMUX_INITIALIZER_UNLOCKED
#define portMUX_INIT(m) ((void)(m))
#define spinlock_initialize(m) ((void)(m))
#define portENTER_CRITICAL(m) ((void)(m))
#define portEXIT_CRITICAL(m) ((void)(m))
#define portENTER_CRITICAL_ISR(m) ((void)(m))
#define portEXIT_CRITICAL_ISR(m) ((void)(m))
#define portENTER_CRITICAL_SAFE(m) ((void)(m))
#define portEXIT_CRITICAL_SAFE(m) ((void)(m))
#define taskENTER_CRITICAL(m) ((void)(m))
#define taskEXIT_CRITICAL(m) ((void)(m))
#define taskENTER_CRITICAL_ISR(m) ((void)(m))
#define taskEXIT_CRITICAL_ISR(m) ((void)(m))
#define taskDISABLE_INTERRUPTS() ((void)0)
#define taskENABLE_INTERRUPTS() ((void)0)
/* Tras una interrupción el planificador ya elige la tarea de más prioridad. */
#define portYIELD_FROM_ISR(...) ((void)0)
#define portEND_SWITCHING_ISR(x) ((void)(x))
#define portYIELD() ksim_task_yield()
void ksim_task_yield(void);
typedef struct { uint8_t opaque[96]; } StaticQueue_t;
typedef StaticQueue_t StaticSemaphore_t;
typedef struct { uint8_t opaque[64]; } StaticEventGroup_t;
#ifdef __cplusplus
}
#endif
#endif
