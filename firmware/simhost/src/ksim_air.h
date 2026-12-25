/* El aire que comparten las placas de la mesa. Lo que sale de una placa viaja como evento
 *   @KSIM air <t_us> <id> <cómo> <ns en el aire> <espera respuesta 0|1> <cabecera> <datos en hex o ->
 * y a las demás les llega con la orden
 *   X <t_ns> <cómo> <cabecera> <hex o ->       contestan "@KSIM heard <t_us> <0|1> <respuesta en hex o ->"
 * Quien esperaba respuesta la recibe con
 *   K <t_ns> <id> <0|1> <hex o ->
 * La cabecera (canal, direcciones...) solo la entienden los modelos de la misma radio. */
#ifndef KSIM_AIR_H
#define KSIM_AIR_H
#include <stddef.h>
#include <stdint.h>
#define AIR_MAX 256
unsigned ksim_air_send(const char *how, uint64_t air_ns, int wants_ack, const char *head, const uint8_t *data, size_t n);
/* Los modelos: 1 si lo oyó y contestó, con lo que manda de vuelta en `back`. */
int ksim_now_hear(const char *head, const uint8_t *data, size_t n);
int ksim_nrf24_hear(const char *head, const uint8_t *data, size_t n, uint8_t *back, size_t *back_n);
void ksim_now_heard(unsigned id, int ok);
void ksim_nrf24_heard(unsigned id, int ok, const uint8_t *back, size_t n);
#endif
