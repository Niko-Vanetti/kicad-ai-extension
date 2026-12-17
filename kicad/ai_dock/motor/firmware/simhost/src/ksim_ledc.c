/* Modelo de LEDC (PWM): cada cambio de frecuencia o ciclo útil se publica como
 * evento "pwm" para que el simulador del circuito arme la onda. */
#include "ksim.h"
#include "driver/ledc.h"

typedef struct { uint32_t freq; int bits; int set; } tmr_t;
typedef struct { int gpio, timer, set, invert; uint32_t duty, pending; } chn_t;

static tmr_t timers[LEDC_SPEED_MODE_MAX][LEDC_TIMER_MAX];
static chn_t chans[LEDC_SPEED_MODE_MAX][LEDC_CHANNEL_MAX];

static void publish(int mode, int ch) {
    chn_t *c = &chans[mode][ch];
    tmr_t *t = &timers[mode][c->timer];
    if (!c->set || !t->set) return;
    double d = (double)c->duty / (double)(1UL << t->bits);
    if (d > 1.0) d = 1.0;
    if (c->invert) d = 1.0 - d;
    ksim_event("pwm %d %u %.6f", c->gpio, t->freq, d);
}

esp_err_t ledc_timer_config(const ledc_timer_config_t *cfg) {
    if (!cfg || cfg->speed_mode >= LEDC_SPEED_MODE_MAX || cfg->timer_num >= LEDC_TIMER_MAX ||
        cfg->duty_resolution < 1 || cfg->duty_resolution >= LEDC_TIMER_BIT_MAX || !cfg->freq_hz)
        return ESP_ERR_INVALID_ARG;
    tmr_t *t = &timers[cfg->speed_mode][cfg->timer_num];
    t->freq = cfg->freq_hz;
    t->bits = cfg->duty_resolution;
    t->set = 1;
    for (int ch = 0; ch < LEDC_CHANNEL_MAX; ch++)
        if (chans[cfg->speed_mode][ch].set && chans[cfg->speed_mode][ch].timer == (int)cfg->timer_num)
            publish(cfg->speed_mode, ch);
    return ESP_OK;
}

esp_err_t ledc_channel_config(const ledc_channel_config_t *cfg) {
    if (!cfg || cfg->speed_mode >= LEDC_SPEED_MODE_MAX || cfg->channel >= LEDC_CHANNEL_MAX)
        return ESP_ERR_INVALID_ARG;
    if (!ksim_gpio_is_output(cfg->gpio_num)) {
        ksim_warn("ledc_channel_config: GPIO%d no puede ser salida", cfg->gpio_num);
        return ESP_ERR_INVALID_ARG;
    }
    chn_t *c = &chans[cfg->speed_mode][cfg->channel];
    c->gpio = cfg->gpio_num;
    c->timer = cfg->timer_sel;
    c->duty = c->pending = cfg->duty;
    c->invert = cfg->flags.output_invert;
    c->set = 1;
    ksim_event("dir %d out", c->gpio);
    publish(cfg->speed_mode, cfg->channel);
    return ESP_OK;
}

esp_err_t ledc_set_duty(ledc_mode_t mode, ledc_channel_t ch, uint32_t duty) {
    if (mode >= LEDC_SPEED_MODE_MAX || ch >= LEDC_CHANNEL_MAX) return ESP_ERR_INVALID_ARG;
    chans[mode][ch].pending = duty;
    return ESP_OK;
}

esp_err_t ledc_update_duty(ledc_mode_t mode, ledc_channel_t ch) {
    if (mode >= LEDC_SPEED_MODE_MAX || ch >= LEDC_CHANNEL_MAX) return ESP_ERR_INVALID_ARG;
    chans[mode][ch].duty = chans[mode][ch].pending;
    publish(mode, ch);
    return ESP_OK;
}

uint32_t ledc_get_duty(ledc_mode_t mode, ledc_channel_t ch) {
    return (mode < LEDC_SPEED_MODE_MAX && ch < LEDC_CHANNEL_MAX) ? chans[mode][ch].duty : 0;
}

esp_err_t ledc_set_freq(ledc_mode_t mode, ledc_timer_t timer, uint32_t freq) {
    if (mode >= LEDC_SPEED_MODE_MAX || timer >= LEDC_TIMER_MAX || !freq) return ESP_ERR_INVALID_ARG;
    timers[mode][timer].freq = freq;
    for (int ch = 0; ch < LEDC_CHANNEL_MAX; ch++)
        if (chans[mode][ch].set && chans[mode][ch].timer == (int)timer) publish(mode, ch);
    return ESP_OK;
}

uint32_t ledc_get_freq(ledc_mode_t mode, ledc_timer_t timer) {
    return (mode < LEDC_SPEED_MODE_MAX && timer < LEDC_TIMER_MAX) ? timers[mode][timer].freq : 0;
}

esp_err_t ledc_stop(ledc_mode_t mode, ledc_channel_t ch, uint32_t idle_level) {
    if (mode >= LEDC_SPEED_MODE_MAX || ch >= LEDC_CHANNEL_MAX) return ESP_ERR_INVALID_ARG;
    chn_t *c = &chans[mode][ch];
    if (c->set) {
        ksim_event("pwm %d 0 0", c->gpio);
        ksim_event("pin %d %d", c->gpio, idle_level ? 1 : 0);
    }
    return ESP_OK;
}
