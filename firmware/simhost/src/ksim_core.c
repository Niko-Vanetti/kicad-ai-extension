/* Planificador en tiempo virtual, eventos y estímulos del simulador propio.
 *
 * Cada tarea de FreeRTOS es un hilo de la PC, pero solo una corre a la vez:
 * la que el planificador elige. El tiempo solo avanza cuando todas las tareas
 * listas ceden (vTaskDelay, esp_rom_delay_us, taskYIELD), igual que en el
 * chip, y nunca depende de la velocidad de la PC.
 *
 * Modo en vivo (KSIM_LIVE=1): el programa corre a la par del simulador del
 * circuito. Las órdenes llegan por stdin, una por línea:
 *
 *   R <t_ns>              corre todo lo que toca hasta t_ns (incluido)
 *   D <t_ns> <gpio> <0|1> nivel digital que el circuito pone en una entrada
 *   A <gpio> <mV>         tensión en un pin analógico (la lee el ADC)
 *   S <t_ns> <puerto> <hex>  bytes que llegan por la UART (lo que teclea la persona)
 *   X y K                 radio: un paquete que llega y la respuesta al propio (ksim_air.h)
 *   F                     escribe una marca (0x1E y salto) en la consola serie
 *   Q                     termina
 *
 * Los eventos "@KSIM ..." salen por stderr (stdout queda para la consola
 * serie). Tras cada R contesta "@KSIM idle <t_us> <próximo_ns|-1>": hasta ese
 * instante el programa no hace nada, así que el circuito puede avanzar sin
 * preguntar mientras sus entradas no cambien.
 */
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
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
#include "esp_wifi.h"
#include "esp_now.h"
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
    void *blocked_on;           /* objeto de FreeRTOS que espera (cola, semáforo...) */
    int woken;                  /* lo despertó ese objeto y no el plazo */
    uint32_t notify_value;      /* notificaciones directas a la tarea */
    int notify_pending;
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
static int live;                   /* modo en vivo con el simulador del circuito */
static FILE *proto;                /* órdenes del circuito (la entrada original) */
static uint64_t live_until;        /* el circuito dejó correr el programa hasta aquí */
static unsigned long spins;        /* cambios de tarea seguidos sin que avance el tiempo */
int ksim_in_isr;                   /* 1 mientras corre una interrupción */

#define FOREVER UINT64_MAX
#define MAX_SPINS 2000000UL

extern void ksim_gpio_apply_input(int gpio, int level);   /* ksim_gpio.c */
extern void ksim_gpio_set_analog(int gpio, int value);
extern void ksim_gpio_set_mv(int gpio, int mv);
extern void ksim_uart_feed(int port, const uint8_t *data, size_t n);
extern void ksim_air_command(char kind, const char *args);   /* ksim_air.c */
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
        else if (s->kind == 'V' || s->kind == 'v')
            ksim_gpio_set_mv(s->gpio, s->value);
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

/* Modo en vivo, con M tomado: avisa hasta cuándo no hay nada que hacer y
 * atiende las órdenes del circuito hasta la próxima R. */
static void live_sync_locked(uint64_t next_ns) {
    fflush(stdout);
    if (next_ns == FOREVER)
        fprintf(events, "@KSIM idle %llu.%03llu -1\n", (unsigned long long)(now_ns / 1000),
                (unsigned long long)(now_ns % 1000));
    else
        fprintf(events, "@KSIM idle %llu.%03llu %llu\n", (unsigned long long)(now_ns / 1000),
                (unsigned long long)(now_ns % 1000), (unsigned long long)next_ns);
    fflush(events);
    char line[8300];
    for (;;) {
        if (!fgets(line, sizeof line, proto)) finish();   /* el circuito se fue */
        unsigned long long t;
        int gpio, value;
        switch (line[0]) {
        case 'R':
            if (sscanf(line + 1, "%llu", &t) == 1) {
                live_until = t;
                spins = 0;
                return;
            }
            break;
        case 'D':
            if (sscanf(line + 1, "%llu %d %d", &t, &gpio, &value) == 3) {
                /* Antes del próximo instante con trabajo no corre nada: el tiempo
                 * puede saltar hasta la entrada sin saltarse código. */
                if (t > now_ns) now_ns = t < next_ns ? t : next_ns;
                ksim_gpio_apply_input(gpio, value ? 1 : 0);
                /* Una interrupción pudo despertar tareas: se vuelve a planificar. */
                if (pick() && pick()->wake_ns <= now_ns) next_ns = now_ns;
            }
            break;
        case 'A':
            if (sscanf(line + 1, "%d %d", &gpio, &value) == 2) ksim_gpio_set_mv(gpio, value);
            break;
        case 'S': {                     /* "S <t_ns> <puerto> <hex>": teclas de la consola */
            char *q = line + 1;
            unsigned long long ts = strtoull(q, &q, 10);
            if (ts > now_ns) now_ns = ts < next_ns ? ts : next_ns;   /* como en D */
            int port = (int)strtol(q, &q, 10);
            while (*q == ' ') q++;
            uint8_t data[4096];
            size_t n = 0;
            while (q[0] && q[1] && q[0] != '\n' && n < sizeof data) {
                unsigned v;
                if (sscanf(q, "%2x", &v) != 1) break;
                data[n++] = (uint8_t)v;
                q += 2;
            }
            ksim_uart_feed(port, data, n);
            if (pick() && pick()->wake_ns <= now_ns) next_ns = now_ns;
            break;
        }
        case 'X': case 'K': {
            char *q = line + 1;
            unsigned long long ts = strtoull(q, &q, 10);
            if (ts > now_ns) now_ns = ts < next_ns ? ts : next_ns;   /* como en D */
            ksim_air_command(line[0], q);
            fflush(events);
            if (pick() && pick()->wake_ns <= now_ns) next_ns = now_ns;
            break;
        }
        case 'F':
            /* Marca en la consola: quien lee sabe que ya tiene todo lo escrito hasta aquí. */
            fflush(stdout);
            fputs("\x1e\n", stdout);
            fflush(stdout);
            break;
        case 'Q':
            finish();
            break;
        default:
            break;
        }
    }
}

/* Con M tomado: elige la próxima tarea, avanza el tiempo y le da el turno. */
static void run_next_locked(void) {
    for (;;) {
        ksim_task_t *next = pick();
        if (!next) {
            if (!live) finish();
            live_sync_locked(FOREVER);    /* sin tareas: solo las entradas despiertan */
            continue;
        }
        uint64_t target = next->wake_ns > now_ns ? next->wake_ns : now_ns;
        if (live && target > live_until) {
            live_sync_locked(target);
            continue;
        }
        if (target == now_ns) {
            if (++spins > MAX_SPINS) {
                printf("ksim: el programa cambia de tarea sin dejar pasar el tiempo "
                       "(taskYIELD o vTaskDelay(0) en un lazo sin fin)\n");
                ksim_warn("lazo sin fin que no deja pasar el tiempo virtual");
                finish_code(4);
            }
        } else {
            spins = 0;
        }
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
    if (ksim_in_isr) {
        ksim_warn("una interrupción intentó esperar: en el chip eso se cuelga");
        return;
    }
    pthread_mutex_lock(&M);
    self->wake_ns = wake_ns;
    run_next_locked();
    while (current != self) pthread_cond_wait(&self->cv, &M);
    pthread_mutex_unlock(&M);
}

/* ---- espera en objetos de FreeRTOS -------------------------------------- */

/* Una sola tarea corre a la vez y las interrupciones corren dentro del
 * planificador, así que las colas y semáforos no necesitan otro candado. */
int ksim_block_on(void *obj, uint64_t deadline_ns) {
    if (!self || ksim_in_isr) return 0;
    self->blocked_on = obj;
    self->woken = 0;
    ksim_yield_until(deadline_ns);
    self->blocked_on = NULL;
    return self->woken;
}

uint64_t ksim_deadline(uint32_t ticks) {
    if (ticks == 0xffffffffu) return FOREVER;
    return now_ns + (uint64_t)ticks * (1000000000ULL / CONFIG_FREERTOS_HZ);
}

/* Despierta a la tarea de mayor prioridad que espera en obj (todas si all).
 * Devuelve la prioridad más alta despertada, o -1. */
int ksim_wake_waiters(void *obj, int all) {
    int best_prio = -1;
    for (;;) {
        ksim_task_t *best = NULL;
        for (int i = 0; i < MAX_TASKS; i++) {
            ksim_task_t *t = &tasks[i];
            if (t->used && !t->done && t->blocked_on == obj &&
                (!best || t->prio > best->prio || (t->prio == best->prio && t->seq < best->seq)))
                best = t;
        }
        if (!best) break;
        best->blocked_on = NULL;
        best->woken = 1;
        best->wake_ns = now_ns;
        if (best->prio > best_prio) best_prio = best->prio;
        if (!all) break;
    }
    return best_prio;
}

/* Tras despertar a alguien desde una tarea: si tiene más prioridad, le cede
 * el turno al momento, como hace FreeRTOS. */
void ksim_preempt_if(int woken_prio) {
    if (!ksim_in_isr && self && woken_prio > self->prio) ksim_yield_until(now_ns);
}

int ksim_current_prio(void) { return self ? self->prio : 0; }

/* ---- notificaciones directas a la tarea ---------------------------------- */

static BaseType_t do_notify(TaskHandle_t task, uint32_t value, eNotifyAction action,
                            uint32_t *previous, int *woken_prio) {
    ksim_task_t *t = task;
    if (!t || !t->used || t->done) return pdFAIL;
    if (previous) *previous = t->notify_value;
    switch (action) {
    case eSetBits: t->notify_value |= value; break;
    case eIncrement: t->notify_value++; break;
    case eSetValueWithOverwrite: t->notify_value = value; break;
    case eSetValueWithoutOverwrite:
        if (t->notify_pending) return pdFAIL;
        t->notify_value = value;
        break;
    default: break;
    }
    t->notify_pending = 1;
    *woken_prio = -1;
    if (t->blocked_on == &t->notify_pending) {
        t->blocked_on = NULL;
        t->woken = 1;
        t->wake_ns = now_ns;
        *woken_prio = t->prio;
    }
    return pdPASS;
}

BaseType_t xTaskGenericNotify(TaskHandle_t task, uint32_t value, eNotifyAction action,
                              uint32_t *previous) {
    int prio;
    BaseType_t r = do_notify(task, value, action, previous, &prio);
    ksim_preempt_if(prio);
    return r;
}

BaseType_t xTaskGenericNotifyFromISR(TaskHandle_t task, uint32_t value, eNotifyAction action,
                                     uint32_t *previous, BaseType_t *woken) {
    int prio;
    BaseType_t r = do_notify(task, value, action, previous, &prio);
    if (woken && prio > ksim_current_prio()) *woken = pdTRUE;
    return r;
}

uint32_t ulTaskNotifyTake(BaseType_t clear_on_exit, TickType_t wait) {
    if (!self) return 0;
    uint64_t deadline = ksim_deadline(wait);
    while (self->notify_value == 0 && wait != 0) {
        if (!ksim_block_on(&self->notify_pending, deadline) && self->notify_value == 0) break;
    }
    uint32_t v = self->notify_value;
    if (v) self->notify_value = clear_on_exit ? 0 : v - 1;
    self->notify_pending = 0;
    return v;
}

BaseType_t xTaskNotifyWait(uint32_t clear_on_entry, uint32_t clear_on_exit, uint32_t *value,
                           TickType_t wait) {
    if (!self) return pdFAIL;
    if (!self->notify_pending) self->notify_value &= ~clear_on_entry;
    uint64_t deadline = ksim_deadline(wait);
    while (!self->notify_pending && wait != 0) {
        if (!ksim_block_on(&self->notify_pending, deadline) && !self->notify_pending) break;
    }
    if (value) *value = self->notify_value;
    if (!self->notify_pending) return pdFALSE;
    self->notify_pending = 0;
    self->notify_value &= ~clear_on_exit;
    return pdTRUE;
}
void *ksim_current_task(void) { return self; }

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
    case ESP_ERR_WIFI_NOT_INIT: return "ESP_ERR_WIFI_NOT_INIT";
    case ESP_ERR_WIFI_NOT_STARTED: return "ESP_ERR_WIFI_NOT_STARTED";
    case ESP_ERR_WIFI_MODE: return "ESP_ERR_WIFI_MODE";
    case ESP_ERR_ESPNOW_NOT_INIT: return "ESP_ERR_ESPNOW_NOT_INIT";
    case ESP_ERR_ESPNOW_ARG: return "ESP_ERR_ESPNOW_ARG";
    case ESP_ERR_ESPNOW_NO_MEM: return "ESP_ERR_ESPNOW_NO_MEM";
    case ESP_ERR_ESPNOW_FULL: return "ESP_ERR_ESPNOW_FULL";
    case ESP_ERR_ESPNOW_NOT_FOUND: return "ESP_ERR_ESPNOW_NOT_FOUND";
    case ESP_ERR_ESPNOW_INTERNAL: return "ESP_ERR_ESPNOW_INTERNAL";
    case ESP_ERR_ESPNOW_EXIST: return "ESP_ERR_ESPNOW_EXIST";
    case ESP_ERR_ESPNOW_IF: return "ESP_ERR_ESPNOW_IF";
    case ESP_ERR_ESPNOW_CHAN: return "ESP_ERR_ESPNOW_CHAN";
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
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);      /* un "\r\n" del programa no gana otro "\r" */
#endif
    setvbuf(stdout, NULL, _IOLBF, 0);
    const char *lv = getenv("KSIM_LIVE");
    live = lv && *lv && *lv != '0';
    const char *ev = getenv("KSIM_EVENTS");
    events = !live && ev && *ev ? fopen(ev, "w") : stderr;
    if (!events) {
        fprintf(stderr, "ksim: no pude crear %s: %s\n", ev, strerror(errno));
        return 2;
    }
    setvbuf(events, NULL, _IOLBF, 0);
    const char *end = getenv("KSIM_END_US");
    if (end && *end) end_ns = (uint64_t)(atof(end) * 1000.0);
    if (live) {
        end_ns = FOREVER;
        /* Las órdenes siguen llegando por la entrada original, pero el programa ve
         * una entrada vacía: un getchar() del firmware no se come el protocolo. */
        proto = fdopen(dup(0), "r");
#ifdef _WIN32
        if (!freopen("NUL", "r", stdin)) clearerr(stdin);
#else
        if (!freopen("/dev/null", "r", stdin)) clearerr(stdin);
#endif
        if (!proto) {
            fprintf(stderr, "ksim: no pude abrir el canal de órdenes\n");
            return 2;
        }
    }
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
