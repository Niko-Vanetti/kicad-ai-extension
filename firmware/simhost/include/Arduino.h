/* Subconjunto de Arduino-ESP32 3.x sobre el simulador propio.
 * Pines, delay/millis, Serial, analogRead/analogWrite, dacWrite, ledcAttach/ledcWrite
 * e interrupciones. Lo que falta da error de compilación con el nombre. */
#ifndef KSIM_ARDUINO_H
#define KSIM_ARDUINO_H
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <math.h>
#include "sdkconfig.h"
#include "esp_attr.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define HIGH 1
#define LOW 0
#define INPUT 0x01
#define OUTPUT 0x03
#define PULLUP 0x04
#define INPUT_PULLUP 0x05
#define PULLDOWN 0x08
#define INPUT_PULLDOWN 0x09
#define OPEN_DRAIN 0x10
#define OUTPUT_OPEN_DRAIN 0x13
#define RISING 0x01
#define FALLING 0x02
#define CHANGE 0x03
#define ONLOW 0x04
#define ONHIGH 0x05
#define digitalPinToInterrupt(p) (p)
#ifdef KSIM_LED_BUILTIN
#define LED_BUILTIN KSIM_LED_BUILTIN
#endif
#define DEC 10
#define HEX 16
#define BIN 2
#define OCT 8

typedef uint8_t byte;
typedef bool boolean;

void pinMode(uint8_t pin, uint8_t mode);
void digitalWrite(uint8_t pin, uint8_t val);
int digitalRead(uint8_t pin);
uint16_t analogRead(uint8_t pin);
void analogWrite(uint8_t pin, int value);
void analogReadResolution(uint8_t bits);
bool ledcAttach(uint8_t pin, uint32_t freq, uint8_t resolution);
bool ledcWrite(uint8_t pin, uint32_t duty);
uint32_t ledcWriteTone(uint8_t pin, uint32_t freq);
bool ledcDetach(uint8_t pin);
#ifdef SOC_DAC_SUPPORTED
void dacWrite(uint8_t pin, uint8_t value);   /* solo ESP32 y ESP32-S2 tienen DAC */
void dacDisable(uint8_t pin);
#endif
void delay(uint32_t ms);
void delayMicroseconds(uint32_t us);
unsigned long millis(void);
unsigned long micros(void);
void yield(void);
void attachInterrupt(uint8_t pin, void (*fn)(void), int mode);
void attachInterruptArg(uint8_t pin, void (*fn)(void *), void *arg, int mode);
void detachInterrupt(uint8_t pin);
long map(long x, long in_min, long in_max, long out_min, long out_max);
long random(long max);
long random(long min, long max);
void randomSeed(unsigned long seed);
template <class T> static inline T constrain(T x, T lo, T hi) { return x < lo ? lo : (x > hi ? hi : x); }
#ifndef min
#define min(a, b) ((a) < (b) ? (a) : (b))
#endif
#ifndef max
#define max(a, b) ((a) > (b) ? (a) : (b))
#endif

class HardwareSerial {
public:
    void begin(unsigned long baud, uint32_t config = 0, int8_t rx = -1, int8_t tx = -1);
    void end() {}
    int available() { return 0; }
    int read() { return -1; }
    int peek() { return -1; }
    void flush() { fflush(stdout); }
    size_t write(uint8_t c) { putchar(c); return 1; }
    size_t write(const char *s) { return print(s); }
    size_t print(const char *s) { return (size_t)printf("%s", s); }
    size_t print(char c) { putchar(c); return 1; }
    size_t print(int v, int base = DEC) { return print((long)v, base); }
    size_t print(unsigned int v, int base = DEC) { return print((unsigned long)v, base); }
    size_t print(long v, int base = DEC);
    size_t print(unsigned long v, int base = DEC);
    size_t print(double v, int digits = 2) { return (size_t)printf("%.*f", digits, v); }
    template <class T> size_t println(T v) { size_t n = print(v); return n + println(); }
    template <class T> size_t println(T v, int f) { size_t n = print(v, f); return n + println(); }
    size_t println() { return (size_t)printf("\r\n"); }
    size_t printf(const char *fmt, ...) __attribute__((format(printf, 2, 3)));
    operator bool() const { return true; }
};
extern HardwareSerial Serial;
extern HardwareSerial Serial0;

void setup(void);
void loop(void);
#endif
