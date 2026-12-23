/* Arduino-ESP32 sobre el modelo de GPIO/LEDC del simulador propio. */
#include <stdarg.h>
#include <stdlib.h>
#include "Arduino.h"
#include "ksim.h"
#include "esp_timer.h"
#include "esp_rom_sys.h"
#include "driver/gpio.h"
#include "driver/ledc.h"
#include "driver/gptimer.h"

HardwareSerial Serial;
HardwareSerial Serial0;

void HardwareSerial::begin(unsigned long baud, uint32_t, int8_t, int8_t) { (void)baud; }

size_t HardwareSerial::print(long v, int base) {
    if (base == DEC) return (size_t)::printf("%ld", v);
    if (v < 0) { putchar('-'); return 1 + print((unsigned long)(-v), base); }
    return print((unsigned long)v, base);
}

size_t HardwareSerial::print(unsigned long v, int base) {
    if (base == DEC) return (size_t)::printf("%lu", v);
    char buf[72];
    int i = 0;
    do { int d = (int)(v % base); buf[i++] = (char)(d < 10 ? '0' + d : 'A' + d - 10); v /= base; } while (v);
    for (int k = i - 1; k >= 0; k--) putchar(buf[k]);
    return (size_t)i;
}

size_t HardwareSerial::printf(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    int n = vprintf(fmt, ap);
    va_end(ap);
    return n > 0 ? (size_t)n : 0;
}

void pinMode(uint8_t pin, uint8_t mode) {
    gpio_config_t c = {};
    c.pin_bit_mask = 1ULL << pin;
    c.mode = (mode & OUTPUT) == OUTPUT ? ((mode & OPEN_DRAIN) ? GPIO_MODE_INPUT_OUTPUT_OD : GPIO_MODE_INPUT_OUTPUT)
                                       : GPIO_MODE_INPUT;
    c.pull_up_en = (mode & PULLUP) ? GPIO_PULLUP_ENABLE : GPIO_PULLUP_DISABLE;
    c.pull_down_en = (mode & PULLDOWN) ? GPIO_PULLDOWN_ENABLE : GPIO_PULLDOWN_DISABLE;
    c.intr_type = GPIO_INTR_DISABLE;
    gpio_config(&c);
}

void digitalWrite(uint8_t pin, uint8_t val) { gpio_set_level((gpio_num_t)pin, val); }
int digitalRead(uint8_t pin) { return gpio_get_level((gpio_num_t)pin); }

/* ADC como Arduino-ESP32 3.x: 11 dB (ADC_ATTEN_DB_12) y el ancho máximo del chip
 * por omisión; analogReadResolution reescala, como hace el núcleo. */
extern "C" int ksim_adc_read(int gpio, int atten, int bits);
extern "C" int ksim_adc_to_mv(int raw, int atten, int bits);
extern "C" int ksim_adc_is_pin(int gpio);
#ifndef SOC_ADC_RTC_MAX_BITWIDTH
#define SOC_ADC_RTC_MAX_BITWIDTH 12
#endif
static int adc_bits = SOC_ADC_RTC_MAX_BITWIDTH;
static int adc_atten_all = ADC_11db;
static int pin_atten[64];
static int pin_atten_set[64];
void analogReadResolution(uint8_t bits) { adc_bits = bits ? bits : 1; }
void analogSetAttenuation(adc_attenuation_t a) { adc_atten_all = a; }
void analogSetPinAttenuation(uint8_t pin, adc_attenuation_t a) {
    if (pin < 64) { pin_atten[pin] = a; pin_atten_set[pin] = 1; }
}
static int atten_of(uint8_t pin) { return pin < 64 && pin_atten_set[pin] ? pin_atten[pin] : adc_atten_all; }
static int adc_raw(uint8_t pin) {
    if (!ksim_adc_is_pin(pin)) {
        ksim_warn("analogRead(%d): GPIO%d no es un pin del ADC en este chip", pin, pin);
        return 0;
    }
    return ksim_adc_read(pin, atten_of(pin), SOC_ADC_RTC_MAX_BITWIDTH);
}
uint16_t analogRead(uint8_t pin) {
    int raw = adc_raw(pin), from = SOC_ADC_RTC_MAX_BITWIDTH;
    return (uint16_t)(adc_bits >= from ? raw << (adc_bits - from) : raw >> (from - adc_bits));
}
uint32_t analogReadMilliVolts(uint8_t pin) {
    return (uint32_t)ksim_adc_to_mv(adc_raw(pin), atten_of(pin), SOC_ADC_RTC_MAX_BITWIDTH);
}

/* ---- temporizadores de Arduino-ESP32 3.x sobre gptimer ---- */
struct ksim_hw_timer {
    gptimer_handle_t gp;
    uint32_t freq;
    void (*fn)(void);
    void (*fn_arg)(void *);
    void *arg;
    uint64_t reloads_left;   /* 0: sin límite */
    bool limited;
};

static bool IRAM_ATTR hw_timer_isr(gptimer_handle_t, const gptimer_alarm_event_data_t *, void *ctx) {
    hw_timer_t *t = (hw_timer_t *)ctx;
    if (t->fn) t->fn();
    if (t->fn_arg) t->fn_arg(t->arg);
    if (t->limited && t->reloads_left && --t->reloads_left == 0)
        gptimer_set_alarm_action(t->gp, NULL);   /* se acabaron las recargas pedidas */
    return false;
}

hw_timer_t *timerBegin(uint32_t frequency) {
    hw_timer_t *t = (hw_timer_t *)calloc(1, sizeof *t);
    gptimer_config_t c = {};
    c.direction = GPTIMER_COUNT_UP;
    c.resolution_hz = frequency;
    if (!t || gptimer_new_timer(&c, &t->gp) != ESP_OK) { free(t); return NULL; }
    t->freq = frequency;
    gptimer_event_callbacks_t cb = {hw_timer_isr};
    gptimer_register_event_callbacks(t->gp, &cb, t);
    gptimer_enable(t->gp);
    gptimer_start(t->gp);          /* en 3.x el temporizador arranca al crearlo */
    return t;
}
void timerEnd(hw_timer_t *t) {
    if (!t) return;
    gptimer_stop(t->gp);
    gptimer_disable(t->gp);
    gptimer_del_timer(t->gp);
    free(t);
}
void timerStart(hw_timer_t *t) { if (t) gptimer_start(t->gp); }
void timerStop(hw_timer_t *t) { if (t) gptimer_stop(t->gp); }
void timerRestart(hw_timer_t *t) { if (t) gptimer_set_raw_count(t->gp, 0); }
void timerWrite(hw_timer_t *t, uint64_t v) { if (t) gptimer_set_raw_count(t->gp, v); }
uint64_t timerRead(hw_timer_t *t) { uint64_t v = 0; if (t) gptimer_get_raw_count(t->gp, &v); return v; }
uint64_t timerReadMicros(hw_timer_t *t) { return t ? timerRead(t) * 1000000ULL / t->freq : 0; }
uint64_t timerReadMillis(hw_timer_t *t) { return t ? timerRead(t) * 1000ULL / t->freq : 0; }
uint64_t timerReadMilis(hw_timer_t *t) { return timerReadMillis(t); }
double timerReadSeconds(hw_timer_t *t) { return t ? (double)timerRead(t) / t->freq : 0.0; }
uint32_t timerGetFrequency(hw_timer_t *t) { return t ? t->freq : 0; }
void timerAttachInterrupt(hw_timer_t *t, void (*fn)(void)) { if (t) { t->fn = fn; t->fn_arg = NULL; } }
void timerAttachInterruptArg(hw_timer_t *t, void (*fn)(void *), void *arg) {
    if (t) { t->fn_arg = fn; t->arg = arg; t->fn = NULL; }
}
void timerDetachInterrupt(hw_timer_t *t) { if (t) { t->fn = NULL; t->fn_arg = NULL; } }
void timerAlarm(hw_timer_t *t, uint64_t alarm_value, bool autoreload, uint64_t reload_count) {
    if (!t) return;
    gptimer_alarm_config_t a = {};
    a.alarm_count = alarm_value;
    a.reload_count = 0;
    a.flags.auto_reload_on_alarm = autoreload;
    t->limited = autoreload && reload_count;
    t->reloads_left = reload_count;
    gptimer_set_alarm_action(t->gp, &a);
}

/* ledc 3.x: un canal por pin, asignado en orden */
static int pin_chan[64];
static int next_chan;
static int chan_bits[LEDC_CHANNEL_MAX];

bool ledcAttach(uint8_t pin, uint32_t freq, uint8_t resolution) {
    if (next_chan >= LEDC_CHANNEL_MAX || pin >= 64) return false;
    int ch = next_chan++;
    pin_chan[pin] = ch + 1;
    chan_bits[ch] = resolution;
    ledc_timer_config_t t = {};
    t.speed_mode = LEDC_LOW_SPEED_MODE;
    t.duty_resolution = (ledc_timer_bit_t)resolution;
    t.timer_num = (ledc_timer_t)(ch % LEDC_TIMER_MAX);
    t.freq_hz = freq;
    if (ledc_timer_config(&t) != ESP_OK) return false;
    ledc_channel_config_t c = {};
    c.gpio_num = pin;
    c.speed_mode = LEDC_LOW_SPEED_MODE;
    c.channel = (ledc_channel_t)ch;
    c.timer_sel = t.timer_num;
    return ledc_channel_config(&c) == ESP_OK;
}

bool ledcWrite(uint8_t pin, uint32_t duty) {
    if (pin >= 64 || !pin_chan[pin]) return false;
    ledc_channel_t ch = (ledc_channel_t)(pin_chan[pin] - 1);
    ledc_set_duty(LEDC_LOW_SPEED_MODE, ch, duty);
    return ledc_update_duty(LEDC_LOW_SPEED_MODE, ch) == ESP_OK;
}

uint32_t ledcWriteTone(uint8_t pin, uint32_t freq) {
    if (pin >= 64 || !pin_chan[pin]) return 0;
    int ch = pin_chan[pin] - 1;
    if (!freq) { ledcWrite(pin, 0); return 0; }
    ledc_set_freq(LEDC_LOW_SPEED_MODE, (ledc_timer_t)(ch % LEDC_TIMER_MAX), freq);
    ledcWrite(pin, 1u << (chan_bits[ch] - 1));
    return freq;
}

bool ledcDetach(uint8_t pin) {
    if (pin >= 64 || !pin_chan[pin]) return false;
    ledc_stop(LEDC_LOW_SPEED_MODE, (ledc_channel_t)(pin_chan[pin] - 1), 0);
    pin_chan[pin] = 0;
    return true;
}

void analogWrite(uint8_t pin, int value) {   /* 1 kHz, 8 bits, como Arduino-ESP32 */
    if (pin < 64 && !pin_chan[pin]) ledcAttach(pin, 1000, 8);
    ledcWrite(pin, (uint32_t)value);
}

#ifdef SOC_DAC_SUPPORTED
extern "C" int ksim_dac_write(int gpio, int value);
extern "C" void ksim_dac_disable(int gpio);
void dacWrite(uint8_t pin, uint8_t value) { ksim_dac_write(pin, value); }
void dacDisable(uint8_t pin) { ksim_dac_disable(pin); }
#endif

void delay(uint32_t ms) { ksim_yield_until(ksim_now_ns() + (uint64_t)ms * 1000000ULL); }
void delayMicroseconds(uint32_t us) { esp_rom_delay_us(us); }
unsigned long millis(void) { return (unsigned long)(esp_timer_get_time() / 1000); }
unsigned long micros(void) { return (unsigned long)esp_timer_get_time(); }
void yield(void) { ksim_yield_until(ksim_now_ns()); }

struct isr_box { void (*fn)(void); };
static isr_box boxes[64];
static void call_box(void *arg) { ((isr_box *)arg)->fn(); }

static gpio_int_type_t intr_of(int mode) {
    switch (mode) {
    case RISING: return GPIO_INTR_POSEDGE;
    case FALLING: return GPIO_INTR_NEGEDGE;
    case CHANGE: return GPIO_INTR_ANYEDGE;
    case ONLOW: return GPIO_INTR_LOW_LEVEL;
    case ONHIGH: return GPIO_INTR_HIGH_LEVEL;
    default: return GPIO_INTR_DISABLE;
    }
}

void attachInterruptArg(uint8_t pin, void (*fn)(void *), void *arg, int mode) {
    gpio_install_isr_service(0);
    gpio_set_intr_type((gpio_num_t)pin, intr_of(mode));
    gpio_isr_handler_add((gpio_num_t)pin, fn, arg);
    gpio_intr_enable((gpio_num_t)pin);
}

void attachInterrupt(uint8_t pin, void (*fn)(void), int mode) {
    if (pin >= 64) return;
    boxes[pin].fn = fn;
    attachInterruptArg(pin, call_box, &boxes[pin], mode);
}

void detachInterrupt(uint8_t pin) { gpio_isr_handler_remove((gpio_num_t)pin); }

long map(long x, long in_min, long in_max, long out_min, long out_max) {
    return (x - in_min) * (out_max - out_min) / (in_max - in_min) + out_min;
}
long random(long max) { return max > 0 ? rand() % max : 0; }
long random(long min, long max) { return min >= max ? min : min + rand() % (max - min); }
void randomSeed(unsigned long seed) { srand((unsigned)seed); }

/* Como el loopTask de Arduino-ESP32: setup() una vez y loop() sin fin. Cada
 * vuelta de loop() avanza 1 µs de tiempo virtual para que un loop() sin
 * delay no congele la simulación. */
static void loop_task(void *) {
    setup();
    for (;;) {
        loop();
        ksim_yield_until(ksim_now_ns() + 1000);
    }
}

extern "C" void app_main(void) {
    xTaskCreate(loop_task, "loopTask", 8192, NULL, 1, NULL);
}
