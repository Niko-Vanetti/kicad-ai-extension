/* Núcleo del simulador propio de ESP32 en la PC (kicad-ai "ksim").
 *
 * No ejecuta código máquina del chip: compila el mismo código fuente de la
 * aplicación para la PC y reemplaza la API de ESP-IDF (GPIO, LEDC, FreeRTOS,
 * esp_timer, esp_log) y la de Arduino-ESP32 por modelos que corren en tiempo
 * virtual. Cada cambio de pin se escribe en el archivo de eventos (KSIM_EVENTS)
 * con el formato de firmware/ksim.py:
 *
 *   @KSIM dir <t_us> <gpio> <in|out|od|io|off>
 *   @KSIM pin <t_us> <gpio> <0|1>
 *   @KSIM pwm <t_us> <gpio> <freq_hz> <duty 0..1>
 *   @KSIM warn <t_us> <texto>
 *   @KSIM end <t_us>
 *
 * Variables de entorno: KSIM_EVENTS (archivo de eventos, por defecto stderr),
 * KSIM_STIMULUS (entradas: "t_us D gpio nivel" o "t_us A gpio valor"),
 * KSIM_END_US (tiempo virtual máximo), KSIM_LIVE=1 (modo en vivo, ver ksim_core.c).
 * En el estímulo, "t_us V gpio mV" da una tensión que el ADC convierte.
 *
 *   @KSIM pull <t_us> <gpio> <up|down|both|none>
 *   @KSIM dac <t_us> <gpio> <código> <fondo>   (tensión = VDD * código / fondo)
 */
#ifndef KSIM_H
#define KSIM_H

#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

uint64_t ksim_now_ns(void);
void ksim_yield_until(uint64_t wake_ns);   /* cede el turno hasta ese tiempo virtual */
void ksim_task_exit(void);
void ksim_event(const char *fmt, ...);      /* línea "@KSIM ..." sin el tiempo */
void ksim_warn(const char *fmt, ...);
int  ksim_gpio_is_valid(int gpio);
int  ksim_gpio_is_output(int gpio);
int  ksim_analog_input(int gpio);           /* valor crudo del estímulo, -1 si no hay */

/* Espera en objetos de FreeRTOS (ksim_core.c). deadline_ns UINT64_MAX = sin plazo. */
extern int ksim_in_isr;
int ksim_block_on(void *obj, uint64_t deadline_ns);   /* 1 si lo despertó obj */
uint64_t ksim_deadline(uint32_t ticks);                /* portMAX_DELAY = sin plazo */
int ksim_wake_waiters(void *obj, int all);             /* prioridad despertada o -1 */
void ksim_preempt_if(int woken_prio);
int ksim_current_prio(void);
void *ksim_current_task(void);
void ksim_gpio_set_mv(int gpio, int mv);
int ksim_gpio_mv(int gpio);                 /* tensión del circuito en mV, -1 si no hay */

/* Alarmas en tiempo virtual (ksim_timer.c), para los periféricos que cuentan solos. */
typedef void (*ksim_alarm_fn)(void *owner);
void *ksim_alarm_new(int isr, ksim_alarm_fn fire, void *owner);
void ksim_alarm_arm(void *alarm, uint64_t first_ns, uint64_t period_ns);
void ksim_alarm_disarm(void *alarm);
void ksim_alarm_free(void *alarm);

typedef void (*ksim_task_fn)(void *);
void *ksim_task_create(ksim_task_fn fn, const char *name, int prio, void *arg);

#ifdef __cplusplus
}
#endif
#endif
