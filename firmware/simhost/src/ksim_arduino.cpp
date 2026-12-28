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

/* Lectura con plazo, como Stream de Arduino: espera en tiempo virtual. */
extern "C" int ksim_uart_wait(int port, uint64_t deadline_ns);
int HardwareSerial::timedRead() {
    if (!ksim_uart_available(0) &&
        !ksim_uart_wait(0, ksim_now_ns() + (uint64_t)timeout_ms_ * 1000000ULL))
        return -1;
    return ksim_uart_read(0);
}
int HardwareSerial::timedPeek() {
    if (!ksim_uart_available(0) &&
        !ksim_uart_wait(0, ksim_now_ns() + (uint64_t)timeout_ms_ * 1000000ULL))
        return -1;
    return ksim_uart_peek(0);
}
size_t HardwareSerial::readBytes(char *buf, size_t len) {
    size_t n = 0;
    while (n < len) {
        int c = timedRead();
        if (c < 0) break;
        buf[n++] = (char)c;
    }
    return n;
}
size_t HardwareSerial::readBytesUntil(char end, char *buf, size_t len) {
    size_t n = 0;
    while (n < len) {
        int c = timedRead();
        if (c < 0 || c == end) break;
        buf[n++] = (char)c;
    }
    return n;
}
long HardwareSerial::parseInt() {
    int c;
    while ((c = timedPeek()) >= 0 && c != '-' && (c < '0' || c > '9')) ksim_uart_read(0);
    if (c < 0) return 0;
    bool neg = false;
    long v = 0;
    if (c == '-') { neg = true; ksim_uart_read(0); }
    while ((c = timedPeek()) >= '0' && c <= '9') { v = v * 10 + (c - '0'); ksim_uart_read(0); }
    return neg ? -v : v;
}
float HardwareSerial::parseFloat() {
    int c;
    while ((c = timedPeek()) >= 0 && c != '-' && c != '.' && (c < '0' || c > '9')) ksim_uart_read(0);
    if (c < 0) return 0;
    bool neg = false, frac = false;
    double v = 0, scale = 1;
    if (c == '-') { neg = true; ksim_uart_read(0); }
    while ((c = timedPeek()) >= 0 && ((c >= '0' && c <= '9') || (c == '.' && !frac))) {
        ksim_uart_read(0);
        if (c == '.') { frac = true; continue; }
        if (frac) { scale /= 10; v += (c - '0') * scale; } else { v = v * 10 + (c - '0'); }
    }
    return (float)(neg ? -v : v);
}
bool HardwareSerial::find(const char *target) {
    size_t len = strlen(target), matched = 0;
    if (!len) return true;
    int c;
    while ((c = timedRead()) >= 0) {
        matched = (c == target[matched]) ? matched + 1 : (c == target[0] ? 1 : 0);
        if (matched == len) return true;
    }
    return false;
}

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

/* ledc 3.x: un canal por pin (el primero libre o el que se pida); cada par de
 * canales comparte temporizador, como en Arduino-ESP32. */
static int pin_chan[64];
static int chan_used[LEDC_CHANNEL_MAX];
static int chan_bits[LEDC_CHANNEL_MAX];
static int chan_pin[LEDC_CHANNEL_MAX];
static int chan_invert[LEDC_CHANNEL_MAX];

static ledc_timer_t timer_of(int ch) { return (ledc_timer_t)((ch / 2) % LEDC_TIMER_MAX); }

static bool attach(uint8_t pin, uint32_t freq, uint8_t resolution, int ch) {
    if (pin >= 64 || ch < 0 || ch >= LEDC_CHANNEL_MAX || chan_used[ch]) return false;
    ledc_timer_config_t t = {};
    t.speed_mode = LEDC_LOW_SPEED_MODE;
    t.duty_resolution = (ledc_timer_bit_t)resolution;
    t.timer_num = timer_of(ch);
    t.freq_hz = freq;
    if (ledc_timer_config(&t) != ESP_OK) return false;
    ledc_channel_config_t c = {};
    c.gpio_num = pin;
    c.speed_mode = LEDC_LOW_SPEED_MODE;
    c.channel = (ledc_channel_t)ch;
    c.timer_sel = t.timer_num;
    c.flags.output_invert = chan_invert[ch];
    if (ledc_channel_config(&c) != ESP_OK) return false;
    chan_used[ch] = 1;
    chan_bits[ch] = resolution;
    chan_pin[ch] = pin;
    pin_chan[pin] = ch + 1;
    return true;
}

bool ledcAttach(uint8_t pin, uint32_t freq, uint8_t resolution) {
    for (int ch = 0; ch < LEDC_CHANNEL_MAX; ch++)
        if (!chan_used[ch]) return attach(pin, freq, resolution, ch);
    ksim_warn("ledcAttach(%d): no quedan canales LEDC", pin);
    return false;
}

bool ledcAttachChannel(uint8_t pin, uint32_t freq, uint8_t resolution, int8_t channel) {
    return attach(pin, freq, resolution, channel);
}

static int chan_of(uint8_t pin) { return pin < 64 ? pin_chan[pin] - 1 : -1; }

bool ledcWriteChannel(uint8_t channel, uint32_t duty) {
    if (channel >= LEDC_CHANNEL_MAX || !chan_used[channel]) return false;
    /* Como Arduino: el máximo enciende del todo (2^bits). */
    uint32_t max = (1u << chan_bits[channel]) - 1;
    if (duty == max) duty = max + 1;
    ledc_set_duty(LEDC_LOW_SPEED_MODE, (ledc_channel_t)channel, duty);
    return ledc_update_duty(LEDC_LOW_SPEED_MODE, (ledc_channel_t)channel) == ESP_OK;
}

bool ledcWrite(uint8_t pin, uint32_t duty) {
    int ch = chan_of(pin);
    return ch >= 0 && ledcWriteChannel((uint8_t)ch, duty);
}

uint32_t ledcRead(uint8_t pin) {
    int ch = chan_of(pin);
    return ch >= 0 ? ledc_get_duty(LEDC_LOW_SPEED_MODE, (ledc_channel_t)ch) : 0;
}

uint32_t ledcReadFreq(uint8_t pin) {
    int ch = chan_of(pin);
    return ch >= 0 && ledcRead(pin) ? ledc_get_freq(LEDC_LOW_SPEED_MODE, timer_of(ch)) : 0;
}

uint32_t ledcWriteTone(uint8_t pin, uint32_t freq) {
    int ch = chan_of(pin);
    if (ch < 0) return 0;
    if (!freq) { ledcWrite(pin, 0); return 0; }
    ledc_set_freq(LEDC_LOW_SPEED_MODE, timer_of(ch), freq);
    ledc_set_duty(LEDC_LOW_SPEED_MODE, (ledc_channel_t)ch, 1u << (chan_bits[ch] - 1));
    ledc_update_duty(LEDC_LOW_SPEED_MODE, (ledc_channel_t)ch);
    return freq;
}

uint32_t ledcWriteNote(uint8_t pin, note_t note, uint8_t octave) {
    /* Tabla y fórmula de esp32-hal-ledc.c de Arduino-ESP32 3.x. */
    static const uint16_t base[12] = {4186, 4435, 4699, 4978, 5274, 5588, 5920, 6272, 6645,
                                      7040, 7459, 7902};
    if (octave > 8 || note >= NOTE_MAX) return 0;
    return ledcWriteTone(pin, base[note] / (1u << (8 - octave)));
}

uint32_t ledcChangeFrequency(uint8_t pin, uint32_t freq, uint8_t resolution) {
    int ch = chan_of(pin);
    if (ch < 0) return 0;
    ledc_timer_config_t t = {};
    t.speed_mode = LEDC_LOW_SPEED_MODE;
    t.duty_resolution = (ledc_timer_bit_t)resolution;
    t.timer_num = timer_of(ch);
    t.freq_hz = freq;
    if (ledc_timer_config(&t) != ESP_OK) return 0;
    chan_bits[ch] = resolution;
    return freq;
}

bool ledcOutputInvert(uint8_t pin, bool invert) {
    int ch = chan_of(pin);
    if (ch < 0) return false;
    chan_invert[ch] = invert;
    ledc_channel_config_t c = {};
    c.gpio_num = pin;
    c.speed_mode = LEDC_LOW_SPEED_MODE;
    c.channel = (ledc_channel_t)ch;
    c.timer_sel = timer_of(ch);
    c.duty = ledcRead(pin);
    c.flags.output_invert = invert;
    return ledc_channel_config(&c) == ESP_OK;
}

struct fade_box { void (*fn)(void); void (*fn_arg)(void *); void *arg; };
static fade_box fade_boxes[LEDC_CHANNEL_MAX];

static bool IRAM_ATTR fade_done(const ledc_cb_param_t *p, void *arg) {
    fade_box *b = (fade_box *)arg;
    if (p->event == LEDC_FADE_END_EVT) {
        if (b->fn) b->fn();
        if (b->fn_arg) b->fn_arg(b->arg);
    }
    return false;
}

static bool fade(uint8_t pin, uint32_t start, uint32_t target, int ms, void (*fn)(void),
                 void (*fn_arg)(void *), void *arg) {
    int ch = chan_of(pin);
    if (ch < 0) return false;
    static bool installed;
    if (!installed) { ledc_fade_func_install(0); installed = true; }
    uint32_t max = (1u << chan_bits[ch]) - 1;
    if (start == max) start = max + 1;
    if (target == max) target = max + 1;
    ledc_set_duty(LEDC_LOW_SPEED_MODE, (ledc_channel_t)ch, start);
    ledc_update_duty(LEDC_LOW_SPEED_MODE, (ledc_channel_t)ch);
    fade_boxes[ch] = {fn, fn_arg, arg};
    ledc_cbs_t cbs = {fade_done};
    ledc_cb_register(LEDC_LOW_SPEED_MODE, (ledc_channel_t)ch, &cbs, &fade_boxes[ch]);
    if (ledc_set_fade_with_time(LEDC_LOW_SPEED_MODE, (ledc_channel_t)ch, target, ms) != ESP_OK)
        return false;
    return ledc_fade_start(LEDC_LOW_SPEED_MODE, (ledc_channel_t)ch, LEDC_FADE_NO_WAIT) == ESP_OK;
}

bool ledcFade(uint8_t pin, uint32_t s, uint32_t t, int ms) { return fade(pin, s, t, ms, NULL, NULL, NULL); }
bool ledcFadeWithInterrupt(uint8_t pin, uint32_t s, uint32_t t, int ms, void (*fn)(void)) {
    return fade(pin, s, t, ms, fn, NULL, NULL);
}
bool ledcFadeWithInterruptArg(uint8_t pin, uint32_t s, uint32_t t, int ms, void (*fn)(void *),
                              void *arg) {
    return fade(pin, s, t, ms, NULL, fn, arg);
}

bool ledcDetach(uint8_t pin) {
    int ch = chan_of(pin);
    if (ch < 0) return false;
    ledc_stop(LEDC_LOW_SPEED_MODE, (ledc_channel_t)ch, 0);
    chan_used[ch] = 0;
    pin_chan[pin] = 0;
    return true;
}

static uint32_t analog_freq = 1000;            /* 1 kHz, 8 bits, como Arduino-ESP32 */
static uint8_t analog_bits = 8;

void analogWrite(uint8_t pin, int value) {
    if (pin < 64 && !pin_chan[pin]) ledcAttach(pin, analog_freq, analog_bits);
    ledcWrite(pin, (uint32_t)value);
}

/* En Arduino-ESP32 3.x las dos fallan, sin guardar nada, si el pin todavía no tiene PWM. */
static bool analog_change(const char *who, uint8_t pin, uint32_t freq, uint8_t bits) {
    if (chan_of(pin) < 0)
        ksim_warn("%s(%d) no hace nada antes del primer analogWrite de ese pin: ponlo después", who, pin);
    return ledcChangeFrequency(pin, freq, bits) != 0;
}
void analogWriteFrequency(uint8_t pin, uint32_t freq) {
    if (analog_change("analogWriteFrequency", pin, freq, analog_bits)) analog_freq = freq;
}
void analogWriteResolution(uint8_t pin, uint8_t bits) {
    if (analog_change("analogWriteResolution", pin, analog_freq, bits)) analog_bits = bits;
}

/* tone(): como en Arduino-ESP32, vuelve enseguida y suena en un solo pin a la vez. */
static int tone_pin = -1;
static esp_timer_handle_t tone_end;
static void tone_stop(void *) { if (tone_pin >= 0) noTone((uint8_t)tone_pin); }
void tone(uint8_t pin, unsigned int frequency, unsigned long duration) {
    if (tone_pin >= 0 && tone_pin != pin) {
        ksim_warn("tone(%d): ya suena el pin %d; llama antes a noTone", pin, tone_pin);
        return;
    }
    if (chan_of(pin) < 0 && !ledcAttach(pin, frequency ? frequency : 1000, 10)) return;
    tone_pin = pin;
    ledcWriteTone(pin, frequency);
    if (!tone_end) {
        esp_timer_create_args_t a = {};
        a.callback = tone_stop;
        a.name = "tone";
        esp_timer_create(&a, &tone_end);
    }
    esp_timer_stop(tone_end);
    if (duration) esp_timer_start_once(tone_end, (uint64_t)duration * 1000ULL);
}
void noTone(uint8_t pin) {
    if (tone_pin != pin) return;
    if (tone_end) esp_timer_stop(tone_end);
    ledcDetach(pin);
    digitalWrite(pin, LOW);
    tone_pin = -1;
}

/* Espera a que el pin esté (o deje de estar) en `state`. False si se acaba el plazo. */
static bool pulse_wait(uint8_t pin, uint8_t state, bool equal, uint64_t until_ns) {
    while ((digitalRead(pin) == state) != equal) {
        if (ksim_now_ns() >= until_ns) return false;
        ksim_yield_until(ksim_now_ns() + 1000);
    }
    return true;
}
unsigned long pulseIn(uint8_t pin, uint8_t state, unsigned long timeout) {
    uint64_t until = ksim_now_ns() + (uint64_t)timeout * 1000ULL;
    if (!pulse_wait(pin, state, false, until) || !pulse_wait(pin, state, true, until)) return 0;
    uint64_t start = ksim_now_ns();
    return pulse_wait(pin, state, false, until) ? (unsigned long)((ksim_now_ns() - start) / 1000) : 0;
}

void shiftOut(uint8_t dataPin, uint8_t clockPin, uint8_t bitOrder, uint8_t val) {
    for (int i = 0; i < 8; i++) {
        digitalWrite(dataPin, bitRead(val, bitOrder == LSBFIRST ? i : 7 - i));
        digitalWrite(clockPin, HIGH);
        digitalWrite(clockPin, LOW);
    }
}
uint8_t shiftIn(uint8_t dataPin, uint8_t clockPin, uint8_t bitOrder) {
    uint8_t v = 0;
    for (int i = 0; i < 8; i++) {
        digitalWrite(clockPin, HIGH);
        v |= digitalRead(dataPin) << (bitOrder == LSBFIRST ? i : 7 - i);
        digitalWrite(clockPin, LOW);
    }
    return v;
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
