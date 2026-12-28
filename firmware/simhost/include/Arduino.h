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
#include "pgmspace.h"
#include "WString.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define ARDUINO_ISR_ATTR IRAM_ATTR     /* esp32-hal.h */
#define ARDUINO_ISR_FLAG 0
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
#define LSBFIRST 0
#define MSBFIRST 1
#define bit(b) (1UL << (b))
#define bitRead(v, b) (((v) >> (b)) & 0x01)
#define bitSet(v, b) ((v) |= (1UL << (b)))
#define bitClear(v, b) ((v) &= ~(1UL << (b)))
#define bitWrite(v, b, x) ((x) ? bitSet(v, b) : bitClear(v, b))
#define bitToggle(v, b) ((v) ^= (1UL << (b)))
#define lowByte(w) ((uint8_t)((w) & 0xff))
#define highByte(w) ((uint8_t)((w) >> 8))
#define PI 3.1415926535897932384626433832795
#define HALF_PI 1.5707963267948966192313216916398
#define TWO_PI 6.283185307179586476925286766559
#define DEG_TO_RAD 0.017453292519943295769236907684886
#define RAD_TO_DEG 57.295779513082320876798154814105
#define interrupts() ((void)0)
#define noInterrupts() ((void)0)
#define radians(deg) ((deg) * DEG_TO_RAD)
#define degrees(rad) ((rad) * RAD_TO_DEG)
#define sq(x) ((x) * (x))
#ifndef _BV
#define _BV(b) (1UL << (b))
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
uint32_t analogReadMilliVolts(uint8_t pin);
typedef enum { ADC_0db, ADC_2_5db, ADC_6db, ADC_11db, ADC_ATTENDB_MAX } adc_attenuation_t;
void analogSetAttenuation(adc_attenuation_t attenuation);
void analogSetPinAttenuation(uint8_t pin, adc_attenuation_t attenuation);
/* Temporizadores de Arduino-ESP32 3.x (sobre gptimer). */
typedef struct ksim_hw_timer hw_timer_t;
hw_timer_t *timerBegin(uint32_t frequency);
void timerEnd(hw_timer_t *timer);
void timerStart(hw_timer_t *timer);
void timerStop(hw_timer_t *timer);
void timerRestart(hw_timer_t *timer);
void timerWrite(hw_timer_t *timer, uint64_t val);
uint64_t timerRead(hw_timer_t *timer);
uint64_t timerReadMicros(hw_timer_t *timer);
uint64_t timerReadMillis(hw_timer_t *timer);
uint64_t timerReadMilis(hw_timer_t *timer);     /* así se llama en Arduino-ESP32 3.x */
double timerReadSeconds(hw_timer_t *timer);
uint32_t timerGetFrequency(hw_timer_t *timer);
void timerAttachInterrupt(hw_timer_t *timer, void (*userFunc)(void));
void timerAttachInterruptArg(hw_timer_t *timer, void (*userFunc)(void *), void *arg);
void timerDetachInterrupt(hw_timer_t *timer);
void timerAlarm(hw_timer_t *timer, uint64_t alarm_value, bool autoreload, uint64_t reload_count);
void analogWrite(uint8_t pin, int value);
void analogWriteFrequency(uint8_t pin, uint32_t freq);
void analogWriteResolution(uint8_t pin, uint8_t resolution);
void tone(uint8_t pin, unsigned int frequency, unsigned long duration = 0);
void noTone(uint8_t pin);
unsigned long pulseIn(uint8_t pin, uint8_t state, unsigned long timeout = 1000000UL);
void shiftOut(uint8_t dataPin, uint8_t clockPin, uint8_t bitOrder, uint8_t val);
uint8_t shiftIn(uint8_t dataPin, uint8_t clockPin, uint8_t bitOrder);
void analogReadResolution(uint8_t bits);
bool ledcAttach(uint8_t pin, uint32_t freq, uint8_t resolution);
bool ledcWrite(uint8_t pin, uint32_t duty);
uint32_t ledcWriteTone(uint8_t pin, uint32_t freq);
bool ledcDetach(uint8_t pin);
bool ledcAttachChannel(uint8_t pin, uint32_t freq, uint8_t resolution, int8_t channel);
bool ledcWriteChannel(uint8_t channel, uint32_t duty);
uint32_t ledcRead(uint8_t pin);
uint32_t ledcReadFreq(uint8_t pin);
typedef enum { NOTE_C, NOTE_Cs, NOTE_D, NOTE_Eb, NOTE_E, NOTE_F, NOTE_Fs, NOTE_G, NOTE_Gs, NOTE_A,
               NOTE_Bb, NOTE_B, NOTE_MAX } note_t;
uint32_t ledcWriteNote(uint8_t pin, note_t note, uint8_t octave);
uint32_t ledcChangeFrequency(uint8_t pin, uint32_t freq, uint8_t resolution);
bool ledcOutputInvert(uint8_t pin, bool out_invert);
bool ledcFade(uint8_t pin, uint32_t start_duty, uint32_t target_duty, int max_fade_time_ms);
bool ledcFadeWithInterrupt(uint8_t pin, uint32_t start_duty, uint32_t target_duty,
                           int max_fade_time_ms, void (*userFunc)(void));
bool ledcFadeWithInterruptArg(uint8_t pin, uint32_t start_duty, uint32_t target_duty,
                              int max_fade_time_ms, void (*userFunc)(void *), void *arg);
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
/* Macro como en el núcleo: admite mezclar tipos, constrain(x_float, 0, 255). */
#define constrain(amt, low, high) ((amt) < (low) ? (low) : ((amt) > (high) ? (high) : (amt)))
#ifndef min
#define min(a, b) ((a) < (b) ? (a) : (b))
#endif
#ifndef max
#define max(a, b) ((a) > (b) ? (a) : (b))
#endif

extern "C" int ksim_uart_available(int port);
extern "C" int ksim_uart_read(int port);
extern "C" int ksim_uart_peek(int port);
class HardwareSerial {
public:
    void begin(unsigned long baud, uint32_t config = 0, int8_t rx = -1, int8_t tx = -1);
    void end() {}
    /* Entrada: lo que la persona teclea en la consola de KiCad AI (UART0). */
    int available() { return ksim_uart_available(0); }
    int read() { return ksim_uart_read(0); }
    int peek() { return ksim_uart_peek(0); }
    void setTimeout(unsigned long ms) { timeout_ms_ = ms; }
    unsigned long getTimeout() { return timeout_ms_; }
    size_t readBytes(char *buf, size_t len);
    size_t readBytes(uint8_t *buf, size_t len) { return readBytes((char *)buf, len); }
    size_t readBytesUntil(char end, char *buf, size_t len);
    long parseInt();
    float parseFloat();
    bool find(const char *target);
    void flush() { fflush(stdout); }
    size_t write(uint8_t c) { putchar(c); return 1; }
    size_t write(const char *s) { return print(s); }
    size_t write(const uint8_t *b, size_t n) { return fwrite(b, 1, n, stdout); }
    String readString() { String s; int c; while ((c = timedRead()) >= 0) s += (char)c; return s; }
    String readStringUntil(char end) { String s; int c; while ((c = timedRead()) >= 0 && c != end) s += (char)c; return s; }
    size_t print(const char *s) { return (size_t)printf("%s", s); }
    size_t print(const String &s) { return print(s.c_str()); }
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
private:
    int timedRead();
    int timedPeek();
    unsigned long timeout_ms_ = 1000;
};
extern HardwareSerial Serial;
extern HardwareSerial Serial0;

void setup(void);
void loop(void);
#endif
