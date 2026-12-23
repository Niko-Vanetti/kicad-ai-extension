/* Modelo de LEDC (PWM) de ESP-IDF v6.1.
 *
 * Cada cambio de frecuencia, ciclo útil o punto de subida (hpoint) se publica
 * como "pwm <gpio> <frecuencia> <ciclo 0..1> <hpoint 0..1> <fase 0..1>", donde
 * fase es dónde va el contador del temporizador en ese instante. Con eso el
 * simulador del circuito dibuja los flancos reales. Como en el chip, un ciclo
 * útil nuevo entra al empezar el periodo siguiente (lo resuelve quien dibuja).
 * Los fundidos cambian el ciclo útil una vez por cada `cycle_num` periodos,
 * con una alarma en tiempo virtual; el aviso de fin corre como interrupción.
 * Pausar el temporizador congela la salida en el nivel que tenía. */
#include <math.h>
#include "ksim.h"
#include "driver/ledc.h"
#include "freertos/FreeRTOS.h"

typedef struct {
    uint32_t freq;
    int bits, set, paused;
    uint64_t origin_ns;          /* el contador estaba en 0 aquí (descontadas las pausas) */
    uint64_t paused_at;
} tmr_t;

typedef struct {
    int gpio, timer, set, invert;
    uint32_t duty, pending, hpoint, pending_hpoint;
    /* fundido */
    void *alarm;
    int fading;
    int64_t fade_from, fade_to, fade_step;
    uint32_t fade_cycles;
    char fade_wait;
    ledc_cb_t cb;
    void *cb_arg;
    int mode, ch;
} chn_t;

static tmr_t timers[LEDC_SPEED_MODE_MAX][LEDC_TIMER_MAX];
static chn_t chans[LEDC_SPEED_MODE_MAX][LEDC_CHANNEL_MAX];
static int fade_installed;

static double timer_phase(tmr_t *t) {
    if (!t->freq) return 0.0;
    uint64_t at = t->paused ? t->paused_at : ksim_now_ns();
    double cycles = (double)(at - t->origin_ns) * t->freq / 1e9;
    return cycles - floor(cycles);
}

static void publish(int mode, int ch) {
    chn_t *c = &chans[mode][ch];
    tmr_t *t = &timers[mode][c->timer];
    if (!c->set || !t->set) return;
    double full = (double)(1UL << t->bits);
    double d = (double)c->duty / full;
    if (d > 1.0) d = 1.0;
    double h = (double)c->hpoint / full;
    if (c->invert) {               /* la salida invertida es la misma onda corrida */
        h = fmod(h + d, 1.0);
        d = 1.0 - d;
    }
    if (t->paused) {
        double p = fmod(timer_phase(t) - h + 1.0, 1.0);
        ksim_event("pwm %d 0 0", c->gpio);
        ksim_event("pin %d %d", c->gpio, p < d ? 1 : 0);
        return;
    }
    ksim_event("pwm %d %u %.6f %.6f %.6f", c->gpio, t->freq, d, h, timer_phase(t));
}

static int valid(ledc_mode_t mode, ledc_channel_t ch) {
    return (int)mode >= 0 && mode < LEDC_SPEED_MODE_MAX && (int)ch >= 0 && ch < LEDC_CHANNEL_MAX;
}

esp_err_t ledc_timer_config(const ledc_timer_config_t *cfg) {
    if (!cfg || cfg->speed_mode >= LEDC_SPEED_MODE_MAX || cfg->timer_num >= LEDC_TIMER_MAX)
        return ESP_ERR_INVALID_ARG;
    tmr_t *t = &timers[cfg->speed_mode][cfg->timer_num];
    if (cfg->deconfigure) {
        *t = (tmr_t){0};
        return ESP_OK;
    }
    if (cfg->duty_resolution < 1 || cfg->duty_resolution >= LEDC_TIMER_BIT_MAX || !cfg->freq_hz)
        return ESP_ERR_INVALID_ARG;
    t->freq = cfg->freq_hz;
    t->bits = cfg->duty_resolution;
    t->set = 1;
    t->paused = 0;
    t->origin_ns = ksim_now_ns();
    for (int ch = 0; ch < LEDC_CHANNEL_MAX; ch++)
        if (chans[cfg->speed_mode][ch].set && chans[cfg->speed_mode][ch].timer == (int)cfg->timer_num)
            publish(cfg->speed_mode, ch);
    return ESP_OK;
}

esp_err_t ledc_channel_config(const ledc_channel_config_t *cfg) {
    if (!cfg || !valid(cfg->speed_mode, cfg->channel)) return ESP_ERR_INVALID_ARG;
    if (!ksim_gpio_is_output(cfg->gpio_num)) {
        ksim_warn("ledc_channel_config: GPIO%d no puede ser salida", cfg->gpio_num);
        return ESP_ERR_INVALID_ARG;
    }
    chn_t *c = &chans[cfg->speed_mode][cfg->channel];
    c->gpio = cfg->gpio_num;
    c->timer = cfg->timer_sel;
    c->duty = c->pending = cfg->duty;
    c->hpoint = c->pending_hpoint = (uint32_t)(cfg->hpoint < 0 ? 0 : cfg->hpoint);
    c->invert = cfg->flags.output_invert;
    c->mode = cfg->speed_mode;
    c->ch = cfg->channel;
    c->set = 1;
    ksim_event("dir %d out", c->gpio);
    publish(cfg->speed_mode, cfg->channel);
    return ESP_OK;
}

esp_err_t ledc_set_duty_with_hpoint(ledc_mode_t mode, ledc_channel_t ch, uint32_t duty,
                                    uint32_t hpoint) {
    if (!valid(mode, ch)) return ESP_ERR_INVALID_ARG;
    chans[mode][ch].pending = duty;
    chans[mode][ch].pending_hpoint = hpoint;
    return ESP_OK;
}

esp_err_t ledc_set_duty(ledc_mode_t mode, ledc_channel_t ch, uint32_t duty) {
    if (!valid(mode, ch)) return ESP_ERR_INVALID_ARG;
    chans[mode][ch].pending = duty;
    return ESP_OK;
}

esp_err_t ledc_update_duty(ledc_mode_t mode, ledc_channel_t ch) {
    if (!valid(mode, ch)) return ESP_ERR_INVALID_ARG;
    chn_t *c = &chans[mode][ch];
    c->duty = c->pending;
    c->hpoint = c->pending_hpoint;
    publish(mode, ch);
    return ESP_OK;
}

esp_err_t ledc_set_duty_and_update(ledc_mode_t mode, ledc_channel_t ch, uint32_t duty,
                                   uint32_t hpoint) {
    esp_err_t e = ledc_set_duty_with_hpoint(mode, ch, duty, hpoint);
    return e != ESP_OK ? e : ledc_update_duty(mode, ch);
}

uint32_t ledc_get_duty(ledc_mode_t mode, ledc_channel_t ch) {
    return valid(mode, ch) ? chans[mode][ch].duty : 0;
}

int ledc_get_hpoint(ledc_mode_t mode, ledc_channel_t ch) {
    return valid(mode, ch) ? (int)chans[mode][ch].hpoint : -1;
}

static void republish_timer(int mode, int timer) {
    for (int ch = 0; ch < LEDC_CHANNEL_MAX; ch++)
        if (chans[mode][ch].set && chans[mode][ch].timer == timer) publish(mode, ch);
}

esp_err_t ledc_set_freq(ledc_mode_t mode, ledc_timer_t timer, uint32_t freq) {
    if (mode >= LEDC_SPEED_MODE_MAX || timer >= LEDC_TIMER_MAX || !freq) return ESP_ERR_INVALID_ARG;
    timers[mode][timer].freq = freq;
    timers[mode][timer].origin_ns = ksim_now_ns();
    republish_timer(mode, timer);
    return ESP_OK;
}

uint32_t ledc_get_freq(ledc_mode_t mode, ledc_timer_t timer) {
    return (mode < LEDC_SPEED_MODE_MAX && timer < LEDC_TIMER_MAX) ? timers[mode][timer].freq : 0;
}

esp_err_t ledc_timer_pause(ledc_mode_t mode, ledc_timer_t timer) {
    if (mode >= LEDC_SPEED_MODE_MAX || timer >= LEDC_TIMER_MAX) return ESP_ERR_INVALID_ARG;
    tmr_t *t = &timers[mode][timer];
    if (!t->paused) {
        t->paused_at = ksim_now_ns();
        t->paused = 1;
        republish_timer(mode, timer);
    }
    return ESP_OK;
}

esp_err_t ledc_timer_resume(ledc_mode_t mode, ledc_timer_t timer) {
    if (mode >= LEDC_SPEED_MODE_MAX || timer >= LEDC_TIMER_MAX) return ESP_ERR_INVALID_ARG;
    tmr_t *t = &timers[mode][timer];
    if (t->paused) {
        t->origin_ns += ksim_now_ns() - t->paused_at;   /* el contador sigue donde quedó */
        t->paused = 0;
        republish_timer(mode, timer);
    }
    return ESP_OK;
}

esp_err_t ledc_timer_rst(ledc_mode_t mode, ledc_timer_t timer) {
    if (mode >= LEDC_SPEED_MODE_MAX || timer >= LEDC_TIMER_MAX) return ESP_ERR_INVALID_ARG;
    tmr_t *t = &timers[mode][timer];
    t->origin_ns = ksim_now_ns();
    if (t->paused) t->paused_at = t->origin_ns;
    republish_timer(mode, timer);
    return ESP_OK;
}

esp_err_t ledc_bind_channel_timer(ledc_mode_t mode, ledc_channel_t ch, ledc_timer_t timer) {
    if (!valid(mode, ch) || timer >= LEDC_TIMER_MAX) return ESP_ERR_INVALID_ARG;
    chans[mode][ch].timer = timer;
    publish(mode, ch);
    return ESP_OK;
}

esp_err_t ledc_stop(ledc_mode_t mode, ledc_channel_t ch, uint32_t idle_level) {
    if (!valid(mode, ch)) return ESP_ERR_INVALID_ARG;
    chn_t *c = &chans[mode][ch];
    if (c->alarm) ksim_alarm_disarm(c->alarm);
    c->fading = 0;
    if (c->set) {
        ksim_event("pwm %d 0 0", c->gpio);
        ksim_event("pin %d %d", c->gpio, idle_level ? 1 : 0);
    }
    return ESP_OK;
}

/* ---- fundidos ---------------------------------------------------------------- */

esp_err_t ledc_fade_func_install(int flags) {
    (void)flags;
    if (fade_installed) return ESP_ERR_INVALID_STATE;
    fade_installed = 1;
    return ESP_OK;
}

void ledc_fade_func_uninstall(void) { fade_installed = 0; }

esp_err_t ledc_cb_register(ledc_mode_t mode, ledc_channel_t ch, ledc_cbs_t *cbs, void *arg) {
    if (!valid(mode, ch) || !cbs) return ESP_ERR_INVALID_ARG;
    if (!fade_installed) return ESP_ERR_INVALID_STATE;
    chans[mode][ch].cb = cbs->fade_cb;
    chans[mode][ch].cb_arg = arg;
    return ESP_OK;
}

static void fade_step(void *owner) {
    chn_t *c = owner;
    if (!c->fading) return;
    int64_t next = (int64_t)c->duty + c->fade_step;
    int done = c->fade_step >= 0 ? next >= c->fade_to : next <= c->fade_to;
    c->duty = c->pending = (uint32_t)(done ? c->fade_to : next);
    publish(c->mode, c->ch);
    if (!done) return;
    c->fading = 0;
    ksim_alarm_disarm(c->alarm);
    if (c->cb) {
        ledc_cb_param_t p = {LEDC_FADE_END_EVT, (uint32_t)c->mode, (uint32_t)c->ch, c->duty};
        c->cb(&p, c->cb_arg);
    }
    ksim_wake_waiters(&c->fade_wait, 1);
}

static esp_err_t set_fade(ledc_mode_t mode, ledc_channel_t ch, uint32_t target, uint32_t scale,
                          uint32_t cycles) {
    if (!valid(mode, ch) || !chans[mode][ch].set) return ESP_ERR_INVALID_ARG;
    if (!fade_installed) {
        ksim_warn("ledc: falta ledc_fade_func_install antes del fundido");
        return ESP_ERR_INVALID_STATE;
    }
    chn_t *c = &chans[mode][ch];
    tmr_t *t = &timers[mode][c->timer];
    if (target > (1UL << t->bits)) return ESP_ERR_INVALID_ARG;
    c->fade_from = c->duty;
    c->fade_to = target;
    c->fade_step = target >= c->duty ? (int64_t)(scale ? scale : 1) : -(int64_t)(scale ? scale : 1);
    c->fade_cycles = cycles ? cycles : 1;
    return ESP_OK;
}

esp_err_t ledc_set_fade_with_step(ledc_mode_t mode, ledc_channel_t ch, uint32_t target,
                                  uint32_t scale, uint32_t cycle_num) {
    return set_fade(mode, ch, target, scale, cycle_num);
}

esp_err_t ledc_set_fade_with_time(ledc_mode_t mode, ledc_channel_t ch, uint32_t target,
                                  int ms) {
    if (!valid(mode, ch)) return ESP_ERR_INVALID_ARG;
    chn_t *c = &chans[mode][ch];
    tmr_t *t = &timers[mode][c->timer];
    uint32_t span = target > c->duty ? target - c->duty : c->duty - target;
    uint64_t periods = (uint64_t)(ms < 0 ? 0 : ms) * t->freq / 1000;
    if (!span || !periods) return set_fade(mode, ch, target, span ? span : 1, 1);
    /* Paso de una unidad cada tantos periodos, o varias unidades por periodo. */
    if (periods >= span) return set_fade(mode, ch, target, 1, (uint32_t)(periods / span));
    return set_fade(mode, ch, target, (uint32_t)((span + periods - 1) / periods), 1);
}

esp_err_t ledc_fade_start(ledc_mode_t mode, ledc_channel_t ch, ledc_fade_mode_t fade_mode) {
    if (!valid(mode, ch) || !chans[mode][ch].set) return ESP_ERR_INVALID_ARG;
    chn_t *c = &chans[mode][ch];
    tmr_t *t = &timers[mode][c->timer];
    if (!c->alarm) c->alarm = ksim_alarm_new(1, fade_step, c);
    if (!c->alarm || !t->freq) return ESP_ERR_NO_MEM;
    if ((int64_t)c->duty == c->fade_to) {
        c->fading = 1;
        fade_step(c);                     /* nada que recorrer: termina enseguida */
        return ESP_OK;
    }
    uint64_t period = (uint64_t)(1e9 * c->fade_cycles / t->freq + 0.5);
    c->fading = 1;
    ksim_alarm_arm(c->alarm, ksim_now_ns() + period, period);
    if (fade_mode == LEDC_FADE_WAIT_DONE)
        while (c->fading) ksim_block_on(&c->fade_wait, UINT64_MAX);
    return ESP_OK;
}

esp_err_t ledc_set_fade_time_and_start(ledc_mode_t mode, ledc_channel_t ch, uint32_t target,
                                       uint32_t ms, ledc_fade_mode_t fade_mode) {
    esp_err_t e = ledc_set_fade_with_time(mode, ch, target, (int)ms);
    return e != ESP_OK ? e : ledc_fade_start(mode, ch, fade_mode);
}

esp_err_t ledc_set_fade_step_and_start(ledc_mode_t mode, ledc_channel_t ch, uint32_t target,
                                       uint32_t scale, uint32_t cycle_num,
                                       ledc_fade_mode_t fade_mode) {
    esp_err_t e = ledc_set_fade_with_step(mode, ch, target, scale, cycle_num);
    return e != ESP_OK ? e : ledc_fade_start(mode, ch, fade_mode);
}

esp_err_t ledc_fade_stop(ledc_mode_t mode, ledc_channel_t ch) {
    if (!valid(mode, ch)) return ESP_ERR_INVALID_ARG;
    chn_t *c = &chans[mode][ch];
    c->fading = 0;
    if (c->alarm) ksim_alarm_disarm(c->alarm);
    ksim_wake_waiters(&c->fade_wait, 1);
    return ESP_OK;
}
