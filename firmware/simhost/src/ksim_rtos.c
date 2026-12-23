/* Colas, semáforos, mutex y grupos de eventos de FreeRTOS en tiempo virtual.
 *
 * Una sola tarea corre a la vez y las interrupciones corren dentro del
 * planificador (ksim_core.c), así que basta con esperar con ksim_block_on y
 * despertar con ksim_wake_waiters. Igual que FreeRTOS: al liberar un hueco o
 * dar un elemento despierta a la tarea de más prioridad que espera, y si es
 * de más prioridad que la que corre (y no estamos en una interrupción) le
 * cede el turno al momento. No se modela la herencia de prioridad del mutex. */
#include <stdlib.h>
#include <string.h>
#include "ksim.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/event_groups.h"

struct ksim_queue {
    int kind;                    /* 0 cola, KSIM_SEM_* semáforo */
    size_t item, len, count, head;
    uint8_t *buf;
    void *owner;                 /* mutex: tarea que lo tiene */
    int depth;                   /* mutex recursivo */
    char rx, tx;                 /* direcciones donde se espera */
};

static void notify(void *obj, BaseType_t *woken) {
    int prio = ksim_wake_waiters(obj, 0);
    if (woken && prio > ksim_current_prio()) *woken = pdTRUE;
    if (!woken) ksim_preempt_if(prio);
}

QueueHandle_t xQueueCreate(UBaseType_t length, UBaseType_t item_size) {
    if (!length) return NULL;
    struct ksim_queue *q = calloc(1, sizeof *q);
    if (!q) return NULL;
    q->item = item_size;
    q->len = length;
    if (item_size && !(q->buf = calloc(length, item_size))) { free(q); return NULL; }
    return q;
}

QueueHandle_t xQueueCreateStatic(UBaseType_t length, UBaseType_t item_size, uint8_t *storage,
                                 StaticQueue_t *buffer) {
    (void)storage; (void)buffer;
    return xQueueCreate(length, item_size);
}

void vQueueDelete(QueueHandle_t q) {
    if (!q) return;
    free(q->buf);
    free(q);
}

static void put(QueueHandle_t q, const void *item, BaseType_t pos) {
    if (pos == queueOVERWRITE && q->count == q->len && q->count) {
        size_t last = (q->head + q->count - 1) % q->len;
        if (q->item) memcpy(q->buf + last * q->item, item, q->item);
        return;
    }
    if (pos == queueSEND_TO_FRONT) {
        q->head = (q->head + q->len - 1) % q->len;
        if (q->item) memcpy(q->buf + q->head * q->item, item, q->item);
    } else if (q->item) {
        memcpy(q->buf + ((q->head + q->count) % q->len) * q->item, item, q->item);
    }
    q->count++;
}

static void take(QueueHandle_t q, void *buffer, int remove) {
    if (q->item && buffer) memcpy(buffer, q->buf + q->head * q->item, q->item);
    if (remove) {
        q->head = (q->head + 1) % q->len;
        q->count--;
    }
}

BaseType_t xQueueGenericSend(QueueHandle_t q, const void *item, TickType_t wait, BaseType_t pos) {
    if (!q) return pdFAIL;
    uint64_t deadline = ksim_deadline(wait);
    while (q->count >= q->len && pos != queueOVERWRITE) {
        if (wait == 0 || ksim_in_isr) return errQUEUE_FULL;
        if (!ksim_block_on(&q->tx, deadline) && q->count >= q->len) return errQUEUE_FULL;
    }
    put(q, item, pos);
    notify(&q->rx, NULL);
    return pdPASS;
}

BaseType_t xQueueGenericSendFromISR(QueueHandle_t q, const void *item, BaseType_t *woken,
                                    BaseType_t pos) {
    if (!q || (q->count >= q->len && pos != queueOVERWRITE)) return errQUEUE_FULL;
    put(q, item, pos);
    BaseType_t dummy = pdFALSE;
    notify(&q->rx, woken ? woken : &dummy);
    return pdPASS;
}

static BaseType_t receive(QueueHandle_t q, void *buffer, TickType_t wait, int remove) {
    if (!q) return pdFAIL;
    uint64_t deadline = ksim_deadline(wait);
    while (q->count == 0) {
        if (wait == 0 || ksim_in_isr) return errQUEUE_EMPTY;
        if (!ksim_block_on(&q->rx, deadline) && q->count == 0) return errQUEUE_EMPTY;
    }
    take(q, buffer, remove);
    if (remove) notify(&q->tx, NULL);
    else ksim_wake_waiters(&q->rx, 0);   /* quien solo mira deja el dato para otro */
    return pdPASS;
}

BaseType_t xQueueReceive(QueueHandle_t q, void *buffer, TickType_t wait) {
    return receive(q, buffer, wait, 1);
}

BaseType_t xQueuePeek(QueueHandle_t q, void *buffer, TickType_t wait) {
    return receive(q, buffer, wait, 0);
}

BaseType_t xQueueReceiveFromISR(QueueHandle_t q, void *buffer, BaseType_t *woken) {
    if (!q || q->count == 0) return errQUEUE_EMPTY;
    take(q, buffer, 1);
    BaseType_t dummy = pdFALSE;
    notify(&q->tx, woken ? woken : &dummy);
    return pdPASS;
}

BaseType_t xQueuePeekFromISR(QueueHandle_t q, void *buffer) {
    if (!q || q->count == 0) return errQUEUE_EMPTY;
    take(q, buffer, 0);
    return pdPASS;
}

UBaseType_t uxQueueMessagesWaiting(QueueHandle_t q) { return q ? (UBaseType_t)q->count : 0; }
UBaseType_t uxQueueSpacesAvailable(QueueHandle_t q) {
    return q ? (UBaseType_t)(q->len - q->count) : 0;
}
BaseType_t xQueueIsQueueEmptyFromISR(QueueHandle_t q) { return !q || q->count == 0; }
BaseType_t xQueueIsQueueFullFromISR(QueueHandle_t q) { return q && q->count >= q->len; }

BaseType_t xQueueReset(QueueHandle_t q) {
    if (!q) return pdFAIL;
    q->count = q->head = 0;
    ksim_wake_waiters(&q->tx, 1);
    return pdPASS;
}

/* ---- semáforos y mutex ---------------------------------------------------- */

SemaphoreHandle_t ksim_sem_create(int kind, UBaseType_t max, UBaseType_t initial) {
    if (!max || initial > max) return NULL;
    struct ksim_queue *q = xQueueCreate(max, 0);
    if (!q) return NULL;
    q->kind = kind;
    q->count = initial;
    return q;
}

BaseType_t xSemaphoreTake(SemaphoreHandle_t s, TickType_t wait) {
    if (!s) return pdFAIL;
    if (s->kind == KSIM_SEM_MUTEX || s->kind == KSIM_SEM_RECURSIVE) {
        if (ksim_in_isr) return pdFAIL;
    }
    BaseType_t ok = receive(s, NULL, wait, 1);
    if (ok && (s->kind == KSIM_SEM_MUTEX || s->kind == KSIM_SEM_RECURSIVE)) {
        s->owner = ksim_current_task();
        s->depth = 1;
    }
    return ok;
}

BaseType_t xSemaphoreGive(SemaphoreHandle_t s) {
    if (!s) return pdFAIL;
    if (s->kind == KSIM_SEM_MUTEX || s->kind == KSIM_SEM_RECURSIVE) {
        if (s->owner != ksim_current_task()) {
            ksim_warn("xSemaphoreGive: la tarea devuelve un mutex que no tiene");
            return pdFAIL;
        }
        s->owner = NULL;
        s->depth = 0;
    }
    if (s->count >= s->len) return pdFAIL;
    s->count++;
    notify(&s->rx, NULL);
    return pdPASS;
}

BaseType_t xSemaphoreTakeRecursive(SemaphoreHandle_t s, TickType_t wait) {
    if (s && s->kind == KSIM_SEM_RECURSIVE && s->owner && s->owner == ksim_current_task()) {
        s->depth++;
        return pdPASS;
    }
    return xSemaphoreTake(s, wait);
}

BaseType_t xSemaphoreGiveRecursive(SemaphoreHandle_t s) {
    if (s && s->kind == KSIM_SEM_RECURSIVE && s->owner == ksim_current_task() && s->depth > 1) {
        s->depth--;
        return pdPASS;
    }
    return xSemaphoreGive(s);
}

BaseType_t xSemaphoreGiveFromISR(SemaphoreHandle_t s, BaseType_t *woken) {
    if (!s || s->kind == KSIM_SEM_MUTEX || s->kind == KSIM_SEM_RECURSIVE) return pdFAIL;
    if (s->count >= s->len) return pdFAIL;
    s->count++;
    BaseType_t dummy = pdFALSE;
    notify(&s->rx, woken ? woken : &dummy);
    return pdPASS;
}

BaseType_t xSemaphoreTakeFromISR(SemaphoreHandle_t s, BaseType_t *woken) {
    (void)woken;
    if (!s || s->count == 0 || s->kind == KSIM_SEM_MUTEX || s->kind == KSIM_SEM_RECURSIVE)
        return pdFAIL;
    s->count--;
    return pdPASS;
}

UBaseType_t uxSemaphoreGetCount(SemaphoreHandle_t s) { return s ? (UBaseType_t)s->count : 0; }
TaskHandle_t xSemaphoreGetMutexHolder(SemaphoreHandle_t s) { return s ? s->owner : NULL; }

/* ---- grupos de eventos ----------------------------------------------------- */

#define EG_MASK 0x00ffffffu

struct ksim_event_group { EventBits_t bits; char wait; };

EventGroupHandle_t xEventGroupCreate(void) { return calloc(1, sizeof(struct ksim_event_group)); }
EventGroupHandle_t xEventGroupCreateStatic(StaticEventGroup_t *buffer) {
    (void)buffer;
    return xEventGroupCreate();
}
void vEventGroupDelete(EventGroupHandle_t eg) { free(eg); }

EventBits_t xEventGroupSetBits(EventGroupHandle_t eg, EventBits_t bits) {
    if (!eg) return 0;
    eg->bits |= bits & EG_MASK;
    EventBits_t now = eg->bits;
    /* Cada tarea que espera vuelve a mirar sus bits al despertar. */
    ksim_preempt_if(ksim_wake_waiters(&eg->wait, 1));
    return now;
}

EventBits_t xEventGroupClearBits(EventGroupHandle_t eg, EventBits_t bits) {
    if (!eg) return 0;
    EventBits_t before = eg->bits;
    eg->bits &= ~(bits & EG_MASK);
    return before;
}

static int satisfied(EventBits_t have, EventBits_t want, BaseType_t all) {
    return all ? (have & want) == want : (have & want) != 0;
}

EventBits_t xEventGroupWaitBits(EventGroupHandle_t eg, EventBits_t bits, BaseType_t clear_on_exit,
                                BaseType_t wait_for_all, TickType_t wait) {
    if (!eg) return 0;
    uint64_t deadline = ksim_deadline(wait);
    for (;;) {
        EventBits_t have = eg->bits;
        if (satisfied(have, bits, wait_for_all)) {
            if (clear_on_exit) eg->bits &= ~bits;
            return have;
        }
        if (wait == 0 || ksim_in_isr) return have;
        if (!ksim_block_on(&eg->wait, deadline) && !satisfied(eg->bits, bits, wait_for_all))
            return eg->bits;
    }
}

EventBits_t xEventGroupSync(EventGroupHandle_t eg, EventBits_t set, EventBits_t wait_bits,
                            TickType_t wait) {
    if (!eg) return 0;
    xEventGroupSetBits(eg, set);
    return xEventGroupWaitBits(eg, wait_bits, pdTRUE, pdTRUE, wait);
}

BaseType_t xEventGroupSetBitsFromISR(EventGroupHandle_t eg, EventBits_t bits, BaseType_t *woken) {
    if (!eg) return pdFAIL;
    eg->bits |= bits & EG_MASK;
    int prio = ksim_wake_waiters(&eg->wait, 1);
    if (woken && prio > ksim_current_prio()) *woken = pdTRUE;
    return pdPASS;
}

BaseType_t xEventGroupClearBitsFromISR(EventGroupHandle_t eg, EventBits_t bits) {
    xEventGroupClearBits(eg, bits);
    return pdPASS;
}
