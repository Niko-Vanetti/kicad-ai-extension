/* Los chips SPI que el esquema conecta al ESP32. KSIM_SPI los trae separados por ';':
 *   nrf24:ce=4,csn=5,irq=2,sck=18,mosi=23,miso=19        (-1: ese pin no llega al ESP32) */
#ifndef KSIM_SPI_H
#define KSIM_SPI_H
#include <stddef.h>
#include <stdint.h>
typedef struct {
    int ce, csn, irq, sck, mosi, miso;
    int selected;                   /* CSN en bajo */
    void *model;
} ksim_spi_chip_t;
/* Un tramo de bytes a la vez en los dos sentidos por un bus con esos pines. */
void ksim_spi_exchange(int sck, int mosi, int miso, uint32_t hz, int lsb_first, int mode, const uint8_t *out, uint8_t *in, size_t n);
void ksim_spi_select(int gpio, int active);          /* el CSN que maneja el propio periférico */
void ksim_spi_pin(int gpio, int level);              /* un GPIO de salida cambió */
void ksim_gpio_own_input(int gpio, int level);       /* un pin que maneja un modelo y no el circuito */
/* nRF24L01+ */
void *ksim_nrf24_new(ksim_spi_chip_t *chip);
void ksim_nrf24_select(void *model, int active);
void ksim_nrf24_ce(void *model, int level);
uint8_t ksim_nrf24_byte(void *model, uint8_t out);
#endif
