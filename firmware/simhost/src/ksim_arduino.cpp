/* Arduino-ESP32 sobre el modelo de GPIO/LEDC del simulador propio. */
#include <stdarg.h>
#include <stdlib.h>
#include "Arduino.h"
#include "ksim.h"
#include "esp_timer.h"
#include "esp_rom_sys.h"
#include "driver/gpio.h"
#include "driver/ledc.h"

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

static int adc_bits = 12;
void analogReadResolution(uint8_t bits) { adc_bits = bits; }
uint16_t analogRead(uint8_t pin) {
    int raw = ksim_analog_input(pin);
    if (raw < 0) {
        ksim_warn("analogRead(%d) sin estímulo analógico: devuelve 0", pin);
        return 0;
    }
    return (uint16_t)(adc_bits >= 12 ? raw << (adc_bits - 12) : raw >> (12 - adc_bits));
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
