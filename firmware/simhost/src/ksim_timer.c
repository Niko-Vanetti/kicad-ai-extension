/* esp_timer y gptimer en tiempo virtual.
 *
 * Cada temporizador armado es una alarma con su instante de disparo. Dos
 * tareas del simulador las atienden: "esp_timer" (prioridad 22, como la de
 * ESP-IDF) para esp_timer, y una de prioridad máxima para gptimer, cuyo
 * aviso corre como interrupción. Arrancar o parar un temporizador despierta a
 * su tarea para que vuelva a mirar cuál vence primero. */
#include <stdlib.h>
#include <string.h>
#include "ksim.h"
#include "esp_err.h"
#include "esp_timer.h"
#include "driver/gptimer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define FOREVER UINT64_MAX
#define MAX_ALARMS 64

typedef struct alarm {
    int used, active, isr;
    uint64_t expiry_ns, period_ns;
    void (*fire)(struct alarm *);
    void *owner;
} alarm_t;

static alarm_t alarms[MAX_ALARMS];
static char kick[2];                 /* dónde espera cada tarea: [0] esp_timer, [1] gptimer */
static int started[2];

static alarm_t *alarm_new(int isr, void (*fire)(alarm_t *), void *owner) {
    for (int i = 0; i < MAX_ALARMS; i++)
        if (!alarms[i].used) {
            alarms[i] = (alarm_t){.used = 1, .isr = isr, .fire = fire, .owner = owner};
            return &alarms[i];
        }
    return NULL;
}

static void dispatcher(void *arg) {
    int isr = (int)(intptr_t)arg;
    for (;;) {
        alarm_t *next = NULL;
        for (int i = 0; i < MAX_ALARMS; i++) {
            alarm_t *a = &alarms[i];
            if (a->used && a->active && a->isr == isr && (!next || a->expiry_ns < next->expiry_ns))
                next = a;
        }
        if (!next) {
            ksim_block_on(&kick[isr], FOREVER);
            continue;
        }
        if (next->expiry_ns > ksim_now_ns()) {
            ksim_block_on(&kick[isr], next->expiry_ns);
            continue;
        }
        if (next->period_ns)
            next->expiry_ns += next->period_ns;
        else
            next->active = 0;
        if (isr) ksim_in_isr++;
        next->fire(next);
        if (isr) ksim_in_isr--;
    }
}

static void arm(alarm_t *a, uint64_t first_ns, uint64_t period_ns) {
    if (!started[a->isr]) {
        started[a->isr] = 1;
        ksim_task_create(dispatcher, a->isr ? "ksim_isr_timer" : "esp_timer",
                         a->isr ? 99 : configMAX_PRIORITIES - 3, (void *)(intptr_t)a->isr);
    }
    a->expiry_ns = first_ns;
    a->period_ns = period_ns;
    a->active = 1;
    ksim_wake_waiters(&kick[a->isr], 1);
}

static void disarm(alarm_t *a) {
    a->active = 0;
    ksim_wake_waiters(&kick[a->isr], 1);
}

/* ---- alarmas para otros periféricos (LEDC) ------------------------------- */

typedef struct { ksim_alarm_fn fn; void *owner; } ext_t;

static void ext_fire(alarm_t *a) {
    ext_t *e = a->owner;
    e->fn(e->owner);
}

void *ksim_alarm_new(int isr, ksim_alarm_fn fire, void *owner) {
    ext_t *e = calloc(1, sizeof *e);
    if (!e) return NULL;
    e->fn = fire;
    e->owner = owner;
    alarm_t *a = alarm_new(isr ? 1 : 0, ext_fire, e);
    if (!a) free(e);
    return a;
}

void ksim_alarm_arm(void *alarm, uint64_t first_ns, uint64_t period_ns) {
    if (alarm) arm(alarm, first_ns, period_ns);
}

void ksim_alarm_disarm(void *alarm) {
    if (alarm && ((alarm_t *)alarm)->active) disarm(alarm);
}

void ksim_alarm_free(void *alarm) {
    alarm_t *a = alarm;
    if (!a) return;
    ksim_alarm_disarm(a);
    free(a->owner);
    a->used = 0;
}

/* ---- esp_timer ---------------------------------------------------------- */

struct esp_timer {
    esp_timer_create_args_t args;
    alarm_t *alarm;
};

static void esp_timer_fire(alarm_t *a) {
    struct esp_timer *t = a->owner;
    t->args.callback(t->args.arg);
}

int64_t esp_timer_get_next_alarm(void) {
    uint64_t best = FOREVER;
    for (int i = 0; i < MAX_ALARMS; i++)
        if (alarms[i].used && alarms[i].active && !alarms[i].isr && alarms[i].expiry_ns < best)
            best = alarms[i].expiry_ns;
    return best == FOREVER ? INT64_MAX : (int64_t)(best / 1000);
}

esp_err_t esp_timer_create(const esp_timer_create_args_t *args, esp_timer_handle_t *out) {
    if (!args || !args->callback || !out || args->dispatch_method >= ESP_TIMER_MAX)
        return ESP_ERR_INVALID_ARG;
    struct esp_timer *t = calloc(1, sizeof *t);
    if (!t) return ESP_ERR_NO_MEM;
    t->args = *args;
    t->alarm = alarm_new(0, esp_timer_fire, t);
    if (!t->alarm) { free(t); return ESP_ERR_NO_MEM; }
    *out = t;
    return ESP_OK;
}

esp_err_t esp_timer_start_once(esp_timer_handle_t t, uint64_t timeout_us) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (t->alarm->active) return ESP_ERR_INVALID_STATE;
    arm(t->alarm, ksim_now_ns() + timeout_us * 1000ULL, 0);
    return ESP_OK;
}

esp_err_t esp_timer_start_periodic(esp_timer_handle_t t, uint64_t period_us) {
    if (!t || !period_us) return ESP_ERR_INVALID_ARG;
    if (t->alarm->active) return ESP_ERR_INVALID_STATE;
    arm(t->alarm, ksim_now_ns() + period_us * 1000ULL, period_us * 1000ULL);
    return ESP_OK;
}

esp_err_t esp_timer_restart(esp_timer_handle_t t, uint64_t timeout_us) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (!t->alarm->active) return ESP_ERR_INVALID_STATE;
    uint64_t period = t->alarm->period_ns ? timeout_us * 1000ULL : 0;
    arm(t->alarm, ksim_now_ns() + timeout_us * 1000ULL, period);
    return ESP_OK;
}

esp_err_t esp_timer_stop(esp_timer_handle_t t) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (!t->alarm->active) return ESP_ERR_INVALID_STATE;
    disarm(t->alarm);
    return ESP_OK;
}

esp_err_t esp_timer_delete(esp_timer_handle_t t) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (t->alarm->active) return ESP_ERR_INVALID_STATE;
    t->alarm->used = 0;
    free(t);
    return ESP_OK;
}

bool esp_timer_is_active(esp_timer_handle_t t) { return t && t->alarm->active; }

esp_err_t esp_timer_get_period(esp_timer_handle_t t, uint64_t *period) {
    if (!t || !period) return ESP_ERR_INVALID_ARG;
    *period = t->alarm->period_ns / 1000;
    return ESP_OK;
}

esp_err_t esp_timer_get_expiry_time(esp_timer_handle_t t, uint64_t *expiry) {
    if (!t || !expiry) return ESP_ERR_INVALID_ARG;
    if (t->alarm->period_ns) return ESP_ERR_NOT_SUPPORTED;   /* como ESP-IDF: solo de un disparo */
    if (!t->alarm->active) return ESP_ERR_INVALID_STATE;
    *expiry = t->alarm->expiry_ns / 1000;
    return ESP_OK;
}

/* ---- gptimer ------------------------------------------------------------- */

struct gptimer_t {
    gptimer_config_t cfg;
    int enabled, running, alarm_set;
    uint64_t base_count, base_ns;     /* la cuenta valía base_count en base_ns */
    gptimer_alarm_config_t alarm_cfg;
    gptimer_event_callbacks_t cbs;
    void *user;
    alarm_t *alarm;
};

static uint64_t ticks_between(gptimer_handle_t t, uint64_t ns) {
    return (uint64_t)((double)ns * (double)t->cfg.resolution_hz / 1e9);
}

static uint64_t count_now(gptimer_handle_t t) {
    if (!t->running) return t->base_count;
    uint64_t n = ticks_between(t, ksim_now_ns() - t->base_ns);
    return t->cfg.direction == GPTIMER_COUNT_UP ? t->base_count + n : t->base_count - n;
}

static uint64_t ns_for_ticks(gptimer_handle_t t, uint64_t ticks) {
    return (uint64_t)((double)ticks * 1e9 / (double)t->cfg.resolution_hz + 0.5);
}

static void schedule(gptimer_handle_t t) {
    if (!t->running || !t->alarm_set) {
        if (t->alarm->active) disarm(t->alarm);
        return;
    }
    uint64_t now_count = count_now(t), target = t->alarm_cfg.alarm_count;
    uint64_t dist;
    if (t->cfg.direction == GPTIMER_COUNT_UP)
        dist = target > now_count ? target - now_count : 0;
    else
        dist = now_count > target ? now_count - target : 0;
    if (dist == 0 && !t->alarm_cfg.flags.auto_reload_on_alarm) {
        if (t->alarm->active) disarm(t->alarm);   /* ya pasó y no se recarga */
        return;
    }
    arm(t->alarm, ksim_now_ns() + ns_for_ticks(t, dist), 0);
}

static void gptimer_fire(alarm_t *a) {
    gptimer_handle_t t = a->owner;
    gptimer_alarm_event_data_t ed = {count_now(t), t->alarm_cfg.alarm_count};
    if (t->alarm_cfg.flags.auto_reload_on_alarm) {
        t->base_count = t->alarm_cfg.reload_count;
        t->base_ns = ksim_now_ns();
    }
    if (t->cbs.on_alarm) t->cbs.on_alarm(t, &ed, t->user);
    if (t->alarm_cfg.flags.auto_reload_on_alarm) schedule(t);
}

esp_err_t gptimer_new_timer(const gptimer_config_t *cfg, gptimer_handle_t *ret) {
    if (!cfg || !ret || !cfg->resolution_hz) return ESP_ERR_INVALID_ARG;
    gptimer_handle_t t = calloc(1, sizeof *t);
    if (!t) return ESP_ERR_NO_MEM;
    t->cfg = *cfg;
    t->alarm = alarm_new(1, gptimer_fire, t);
    if (!t->alarm) { free(t); return ESP_ERR_NO_MEM; }
    *ret = t;
    return ESP_OK;
}

esp_err_t gptimer_del_timer(gptimer_handle_t t) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (t->enabled) return ESP_ERR_INVALID_STATE;
    t->alarm->used = 0;
    free(t);
    return ESP_OK;
}

esp_err_t gptimer_set_raw_count(gptimer_handle_t t, uint64_t value) {
    if (!t) return ESP_ERR_INVALID_ARG;
    t->base_count = value;
    t->base_ns = ksim_now_ns();
    schedule(t);
    return ESP_OK;
}

esp_err_t gptimer_get_raw_count(gptimer_handle_t t, uint64_t *value) {
    if (!t || !value) return ESP_ERR_INVALID_ARG;
    *value = count_now(t);
    return ESP_OK;
}

esp_err_t gptimer_get_captured_count(gptimer_handle_t t, uint64_t *value) {
    return gptimer_get_raw_count(t, value);
}

esp_err_t gptimer_get_resolution(gptimer_handle_t t, uint32_t *out) {
    if (!t || !out) return ESP_ERR_INVALID_ARG;
    *out = t->cfg.resolution_hz;
    return ESP_OK;
}

esp_err_t gptimer_register_event_callbacks(gptimer_handle_t t, const gptimer_event_callbacks_t *cbs,
                                           void *user) {
    if (!t || !cbs) return ESP_ERR_INVALID_ARG;
    if (t->enabled) return ESP_ERR_INVALID_STATE;   /* como ESP-IDF: antes de habilitarlo */
    t->cbs = *cbs;
    t->user = user;
    return ESP_OK;
}

esp_err_t gptimer_set_alarm_action(gptimer_handle_t t, const gptimer_alarm_config_t *cfg) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (cfg) {
        t->alarm_cfg = *cfg;
        t->alarm_set = 1;
    } else {
        t->alarm_set = 0;
    }
    schedule(t);
    return ESP_OK;
}

esp_err_t gptimer_enable(gptimer_handle_t t) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (t->enabled) return ESP_ERR_INVALID_STATE;
    t->enabled = 1;
    return ESP_OK;
}

esp_err_t gptimer_disable(gptimer_handle_t t) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (!t->enabled || t->running) return ESP_ERR_INVALID_STATE;
    t->enabled = 0;
    return ESP_OK;
}

esp_err_t gptimer_start(gptimer_handle_t t) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (!t->enabled || t->running) return ESP_ERR_INVALID_STATE;
    t->running = 1;
    t->base_ns = ksim_now_ns();
    schedule(t);
    return ESP_OK;
}

esp_err_t gptimer_stop(gptimer_handle_t t) {
    if (!t) return ESP_ERR_INVALID_ARG;
    if (!t->running) return ESP_ERR_INVALID_STATE;
    t->base_count = count_now(t);
    t->running = 0;
    schedule(t);
    return ESP_OK;
}
