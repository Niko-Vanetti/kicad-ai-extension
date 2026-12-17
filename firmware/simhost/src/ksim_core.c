/* Planificador en tiempo virtual, eventos y estímulos del simulador propio.
 *
 * Cada tarea de FreeRTOS es un hilo de la PC, pero solo una corre a la vez:
 * la que el planificador elige. El tiempo solo avanza cuando todas las tareas
 * listas ceden (vTaskDelay, esp_rom_delay_us, taskYIELD), igual que en el
 * chip, y nunca depende de la velocidad de la PC.
 */
#include <errno.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "ksim.h"
#include "ksim_target.h"
#include "esp_err.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define MAX_TASKS 64
#define MAX_STIM 100000

typedef struct ksim_task {
    int used, done, prio;
    char name[32];
    ksim_task_fn fn;
    void *arg;
    uint64_t wake_ns, seq;
    pthread_t th;
    pthread_cond_t cv;
} ksim_task_t;

typedef struct { uint64_t t_ns; char kind; int gpio; int value; } stim_t;

static ksim_task_t tasks[MAX_TASKS];
static pthread_mutex_t M = PTHREAD_MUTEX_INITIALIZER;
static ksim_task_t *current;
static uint64_t now_ns, end_ns = 10ULL * 1000000000ULL, seq_counter;
static __thread ksim_task_t *self;
static FILE *events;
static stim_t *stim;
static int nstim, stim_next;

extern void ksim_gpio_apply_input(int gpio, int level);   /* ksim_gpio.c */
extern void ksim_gpio_set_analog(int gpio, int value);
void app_main(void);

uint64_t ksim_now_ns(void) { return now_ns; }

static void emit_line(const char *kind, const char *fmt, va_list ap) {
    fprintf(events, "@KSIM %s %llu.%03llu ", kind, (unsigned long long)(now_ns / 1000),
            (unsigned long long)(now_ns % 1000));
    vfprintf(events, fmt, ap);
    fputc('\n', events);
}

void ksim_event(const char *fmt, ...) {
    /* fmt empieza con el tipo de evento, p. ej. "pin %d %d" */
    char kind[8] = {0};
    size_t i = 0;
    while (fmt[i] && fmt[i] != ' ' && i < sizeof kind - 1) { kind[i] = fmt[i]; i++; }
    va_list ap;
    va_start(ap, fmt);
    emit_line(kind, fmt[i] ? fmt + i + 1 : "", ap);
    va_end(ap);
}

void ksim_warn(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    emit_line("warn", fmt, ap);
    va_end(ap);
}

static void finish_code(int code) {
    fflush(stdout);
    fprintf(events, "@KSIM end %llu.%03llu\n", (unsigned long long)(now_ns / 1000),
            (unsigned long long)(now_ns % 1000));
    fflush(events);
    _exit(code);
}

static void finish(void) { finish_code(0); }

static int cmp_stim(const void *a, const void *b) {
    const stim_t *x = a, *y = b;
    return x->t_ns < y->t_ns ? -1 : x->t_ns > y->t_ns;
}

static void load_stimulus(const char *path) {
    FILE *f = fopen(path, "r");
    if (!f) {
        fprintf(stderr, "ksim: no pude abrir el estímulo %s\n", path);
        exit(2);
    }
    stim = calloc(MAX_STIM, sizeof *stim);
    char line[256];
    while (fgets(line, sizeof line, f) && nstim < MAX_STIM) {
        double t_us;
        char kind;
        int gpio, value;
        if (line[0] == '#' || sscanf(line, "%lf %c %d %d", &t_us, &kind, &gpio, &value) != 4)
            continue;
        stim[nstim++] = (stim_t){(uint64_t)(t_us * 1000.0 + 0.5), kind, gpio, value};
    }
    fclose(f);
    qsort(stim, nstim, sizeof *stim, cmp_stim);
}

static void apply_stim_upto(uint64_t t) {
    while (stim_next < nstim && stim[stim_next].t_ns <= t) {
        stim_t *s = &stim[stim_next++];
        now_ns = s->t_ns > now_ns ? s->t_ns : now_ns;
        if (s->kind == 'A' || s->kind == 'a')
            ksim_gpio_set_analog(s->gpio, s->value);
        else
            ksim_gpio_apply_input(s->gpio, s->value ? 1 : 0);
    }
}

static ksim_task_t *pick(void) {
    ksim_task_t *best = NULL;
    uint64_t best_wake = 0;
    for (int i = 0; i < MAX_TASKS; i++) {
        ksim_task_t *t = &tasks[i];
        if (!t->used || t->done) continue;
        uint64_t wake = t->wake_ns > now_ns ? t->wake_ns : now_ns;
        if (!best || wake < best_wake || (wake == best_wake && (t->prio > best->prio ||
            (t->prio == best->prio && t->seq < best->seq)))) {
            best = t;
            best_wake = wake;
        }
    }
    return best;
}

/* Con M tomado: elige la próxima tarea, avanza el tiempo y le da el turno. */
static void run_next_locked(void) {
    for (;;) {
        ksim_task_t *next = pick();
        if (!next) finish();
        uint64_t target = next->wake_ns > now_ns ? next->wake_ns : now_ns;
        if (stim_next < nstim && stim[stim_next].t_ns <= target) {
            if (stim[stim_next].t_ns > end_ns) { now_ns = end_ns; finish(); }
            apply_stim_upto(stim[stim_next].t_ns);  /* puede despertar ISR */
            continue;
        }
        if (target > end_ns) { now_ns = end_ns; finish(); }
        now_ns = target;
        next->seq = ++seq_counter;
        current = next;
        if (next != self) pthread_cond_signal(&next->cv);
        return;
    }
}

void ksim_yield_until(uint64_t wake_ns) {
    if (!self) return;
    pthread_mutex_lock(&M);
    self->wake_ns = wake_ns;
    run_next_locked();
    while (current != self) pthread_cond_wait(&self->cv, &M);
    pthread_mutex_unlock(&M);
}

void ksim_task_exit(void) {
    pthread_mutex_lock(&M);
    self->done = 1;
    run_next_locked();
    pthread_mutex_unlock(&M);
    pthread_exit(NULL);
}

static void *task_entry(void *p) {
    ksim_task_t *t = p;
    self = t;
    pthread_mutex_lock(&M);
    while (current != t) pthread_cond_wait(&t->cv, &M);
    pthread_mutex_unlock(&M);
    t->fn(t->arg);
    ksim_task_exit();
    return NULL;
}

void *ksim_task_create(ksim_task_fn fn, const char *name, int prio, void *arg) {
    ksim_task_t *t = NULL;
    for (int i = 0; i < MAX_TASKS; i++)
        if (!tasks[i].used) { t = &tasks[i]; break; }
    if (!t) return NULL;
    memset(t, 0, sizeof *t);
    t->used = 1;
    t->prio = prio;
    t->fn = fn;
    t->arg = arg;
    t->wake_ns = now_ns;
    t->seq = ++seq_counter;
    snprintf(t->name, sizeof t->name, "%s", name ? name : "task");
    pthread_cond_init(&t->cv, NULL);
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 1 << 20);
    pthread_create(&t->th, &attr, task_entry, t);
    pthread_attr_destroy(&attr);
    if (self && prio > self->prio) ksim_yield_until(now_ns);  /* desalojo, como FreeRTOS */
    return t;
}

/* ---- FreeRTOS ---------------------------------------------------------- */

static const uint64_t TICK_NS = 1000000000ULL / configTICK_RATE_HZ;

BaseType_t xTaskCreate(TaskFunction_t fn, const char *name, uint32_t stack, void *arg,
                       UBaseType_t prio, TaskHandle_t *handle) {
    (void)stack;
    void *t = ksim_task_create(fn, name, (int)prio, arg);
    if (handle) *handle = t;
    return t ? pdPASS : pdFAIL;
}

BaseType_t xTaskCreatePinnedToCore(TaskFunction_t fn, const char *name, uint32_t stack,
                                   void *arg, UBaseType_t prio, TaskHandle_t *handle,
                                   BaseType_t core) {
    (void)core;
    return xTaskCreate(fn, name, stack, arg, prio, handle);
}

void vTaskDelete(TaskHandle_t task) {
    if (task == NULL || task == self) ksim_task_exit();
    pthread_mutex_lock(&M);
    ((ksim_task_t *)task)->done = 1;
    pthread_mutex_unlock(&M);
}

void vTaskDelay(TickType_t ticks) { ksim_yield_until(now_ns + (uint64_t)ticks * TICK_NS); }

BaseType_t xTaskDelayUntil(TickType_t *previous_wake, TickType_t increment) {
    uint64_t wake = ((uint64_t)*previous_wake + increment) * TICK_NS;
    *previous_wake += increment;
    if (wake <= now_ns) { ksim_yield_until(now_ns); return pdFALSE; }
    ksim_yield_until(wake);
    return pdTRUE;
}

TickType_t xTaskGetTickCount(void) { return (TickType_t)(now_ns / TICK_NS); }
TaskHandle_t xTaskGetCurrentTaskHandle(void) { return self; }
void ksim_task_yield(void) { ksim_yield_until(now_ns); }

/* ---- esp_timer, esp_rom, esp_log, esp_err ------------------------------ */

int64_t esp_timer_get_time(void) { return (int64_t)(now_ns / 1000); }
void esp_rom_delay_us(uint32_t us) { ksim_yield_until(now_ns + (uint64_t)us * 1000); }
uint32_t esp_log_timestamp(void) { return (uint32_t)(now_ns / 1000000); }

const char *esp_err_to_name(esp_err_t code) {
    switch (code) {
    case ESP_OK: return "ESP_OK";
    case ESP_FAIL: return "ESP_FAIL";
    case ESP_ERR_NO_MEM: return "ESP_ERR_NO_MEM";
    case ESP_ERR_INVALID_ARG: return "ESP_ERR_INVALID_ARG";
    case ESP_ERR_INVALID_STATE: return "ESP_ERR_INVALID_STATE";
    case ESP_ERR_INVALID_SIZE: return "ESP_ERR_INVALID_SIZE";
    case ESP_ERR_NOT_FOUND: return "ESP_ERR_NOT_FOUND";
    case ESP_ERR_NOT_SUPPORTED: return "ESP_ERR_NOT_SUPPORTED";
    case ESP_ERR_TIMEOUT: return "ESP_ERR_TIMEOUT";
    default: return "UNKNOWN ERROR";
    }
}

void ksim_error_check_failed(esp_err_t rc, const char *file, int line, const char *expr) {
    printf("ESP_ERROR_CHECK failed: esp_err_t 0x%x (%s) at %s:%d\nexpression: %s\n",
           rc, esp_err_to_name(rc), file, line, expr);
    printf("abort() was called\n");
    ksim_warn("abort %s", expr);
    finish_code(3);
}

void esp_restart(void) {
    printf("ksim: esp_restart() termina la simulación\n");
    finish();
}

uint32_t esp_get_free_heap_size(void) { return 300000; }

/* ---- arranque ------------------------------------------------------------ */

static void main_task(void *arg) {
    (void)arg;
    app_main();
}

int main(void) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    const char *ev = getenv("KSIM_EVENTS");
    events = ev && *ev ? fopen(ev, "w") : stderr;
    if (!events) {
        fprintf(stderr, "ksim: no pude crear %s: %s\n", ev, strerror(errno));
        return 2;
    }
    setvbuf(events, NULL, _IOLBF, 0);
    const char *end = getenv("KSIM_END_US");
    if (end && *end) end_ns = (uint64_t)(atof(end) * 1000.0);
    const char *st = getenv("KSIM_STIMULUS");
    if (st && *st) load_stimulus(st);
    fprintf(events, "@KSIM start 0.000 %s\n", KSIM_TARGET_NAME);
    printf("ksim: %s simulado en la PC (modelo de la API, tiempo virtual)\n", KSIM_TARGET_NAME);
    apply_stim_upto(0);
    pthread_mutex_lock(&M);
    ksim_task_create(main_task, "main", 1, NULL);
    run_next_locked();
    pthread_mutex_unlock(&M);
    pthread_exit(NULL);
}
