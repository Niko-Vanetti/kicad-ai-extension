#ifndef KSIM_FREERTOS_TASK_H
#define KSIM_FREERTOS_TASK_H
#include "FreeRTOS.h"
#ifdef __cplusplus
extern "C" {
#endif
BaseType_t xTaskCreate(TaskFunction_t fn, const char *name, uint32_t stack, void *arg,
                       UBaseType_t prio, TaskHandle_t *handle);
BaseType_t xTaskCreatePinnedToCore(TaskFunction_t fn, const char *name, uint32_t stack,
                                   void *arg, UBaseType_t prio, TaskHandle_t *handle, BaseType_t core);
void vTaskDelete(TaskHandle_t task);
void vTaskDelay(TickType_t ticks);
BaseType_t xTaskDelayUntil(TickType_t *previous_wake, TickType_t increment);
#define vTaskDelayUntil(prev, inc) ((void)xTaskDelayUntil((prev), (inc)))
TickType_t xTaskGetTickCount(void);
TaskHandle_t xTaskGetCurrentTaskHandle(void);
#define taskYIELD() ksim_task_yield()
/* Notificaciones directas a la tarea (ksim_rtos.c). */
typedef enum { eNoAction = 0, eSetBits, eIncrement, eSetValueWithOverwrite,
               eSetValueWithoutOverwrite } eNotifyAction;
BaseType_t xTaskGenericNotify(TaskHandle_t task, uint32_t value, eNotifyAction action,
                              uint32_t *previous);
BaseType_t xTaskGenericNotifyFromISR(TaskHandle_t task, uint32_t value, eNotifyAction action,
                                     uint32_t *previous, BaseType_t *woken);
uint32_t ulTaskNotifyTake(BaseType_t clear_on_exit, TickType_t wait);
BaseType_t xTaskNotifyWait(uint32_t clear_on_entry, uint32_t clear_on_exit, uint32_t *value,
                           TickType_t wait);
#define xTaskNotifyGive(t) xTaskGenericNotify((t), 0, eIncrement, NULL)
#define vTaskNotifyGiveFromISR(t, w) ((void)xTaskGenericNotifyFromISR((t), 0, eIncrement, NULL, (w)))
#define xTaskNotify(t, v, a) xTaskGenericNotify((t), (v), (a), NULL)
#define xTaskNotifyAndQuery(t, v, a, p) xTaskGenericNotify((t), (v), (a), (p))
#define xTaskNotifyFromISR(t, v, a, w) xTaskGenericNotifyFromISR((t), (v), (a), NULL, (w))
#ifdef __cplusplus
}
#endif
#endif
