/* SPI maestro (API de ESP-IDF 5.5; Arduino lo usa desde ksim_arduino_spi.cpp). Cada byte le llega al chip que
 * tiene su CSN en bajo y sus tres hilos en los pines del bus, según el esquema. Si no hay ninguno, MISO se lee
 * en alto, como un hilo suelto con el pull-up del módulo. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ksim.h"
#include "ksim_spi.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"

#define MAX_CHIPS 4
static ksim_spi_chip_t chips[MAX_CHIPS];
static int nchips, loaded;

static void load(void) {
    if (loaded) return;
    loaded = 1;
    const char *env = getenv("KSIM_SPI");
    while (env && *env && nchips < MAX_CHIPS) {
        ksim_spi_chip_t c = {-1, -1, -1, -1, -1, -1, 0, NULL};
        if (sscanf(env, "nrf24:ce=%d,csn=%d,irq=%d,sck=%d,mosi=%d,miso=%d", &c.ce, &c.csn, &c.irq, &c.sck, &c.mosi, &c.miso) == 6) {
            chips[nchips] = c;
            chips[nchips].model = ksim_nrf24_new(&chips[nchips]);
            nchips++;
        }
        env = strchr(env, ';');
        if (env) env++;
    }
}

void ksim_spi_select(int gpio, int active) {
    load();
    for (int i = 0; i < nchips; i++)
        if (gpio >= 0 && chips[i].csn == gpio && chips[i].selected != active) {
            chips[i].selected = active;
            ksim_nrf24_select(chips[i].model, active);
        }
}

void ksim_spi_pin(int gpio, int level) {
    ksim_spi_select(gpio, !level);
    for (int i = 0; i < nchips; i++)
        if (chips[i].ce == gpio) ksim_nrf24_ce(chips[i].model, level);
}

static uint8_t flip(uint8_t b) {
    b = (uint8_t)((b & 0xf0) >> 4 | (b & 0x0f) << 4);
    b = (uint8_t)((b & 0xcc) >> 2 | (b & 0x33) << 2);
    return (uint8_t)((b & 0xaa) >> 1 | (b & 0x55) << 1);
}

void ksim_spi_exchange(int sck, int mosi, int miso, uint32_t hz, int lsb_first, int mode, const uint8_t *out, uint8_t *in, size_t n) {
    load();
    if (!hz) hz = 1000000;
    ksim_spi_chip_t *c = NULL;
    for (int i = 0; i < nchips; i++) if (chips[i].selected) c = &chips[i];
    int hears = c && c->sck == sck && c->mosi == mosi, answers = c && c->miso == miso;
    if (c && !hears)
        ksim_warn("SPI: el nRF24 tiene SCK en GPIO%d y MOSI en GPIO%d, y el programa usa GPIO%d y GPIO%d: no lo oye", c->sck, c->mosi, sck, mosi);
    else if (c && !answers)
        ksim_warn("SPI: el nRF24 contesta por GPIO%d (MISO) y el programa escucha en GPIO%d", c->miso, miso);
    if (hears && hz > 10000000)
        ksim_warn("SPI a %u Hz: el nRF24L01+ admite 10 MHz como mucho", (unsigned)hz);
    if (hears && mode != 0) {
        ksim_warn("SPI en modo %d: el nRF24L01+ usa el modo 0", mode);
        hears = 0;
    }
    for (size_t i = 0; i < n; i++) {
        uint8_t b = out ? out[i] : 0, r = 0xff;
        if (hears) {
            r = ksim_nrf24_byte(c->model, lsb_first ? flip(b) : b);
            if (!answers) r = 0xff;
            else if (lsb_first) r = flip(r);
        }
        if (in) in[i] = r;
    }
    /* Lo que tardan los bits, y 1 us de preparar el envío. */
    if (!ksim_in_isr) ksim_yield_until(ksim_now_ns() + 1000 + (uint64_t)n * 8000000000ULL / hz);
}

/* ---- API de ESP-IDF --------------------------------------------------------------- */

typedef struct { int used, mosi, miso, sclk; } bus_t;
static bus_t buses[SPI_HOST_MAX];
struct spi_device_t {
    spi_host_device_t host;
    spi_device_interface_config_t cfg;
    spi_transaction_t *done[16];
    int ndone;
};

esp_err_t spi_bus_initialize(spi_host_device_t host, const spi_bus_config_t *cfg, spi_dma_chan_t dma) {
    (void)dma;
    if (host < 0 || host >= SPI_HOST_MAX || !cfg) return ESP_ERR_INVALID_ARG;
    if (buses[host].used) return ESP_ERR_INVALID_STATE;
    buses[host] = (bus_t){1, cfg->mosi_io_num, cfg->miso_io_num, cfg->sclk_io_num};
    return ESP_OK;
}
esp_err_t spi_bus_free(spi_host_device_t host) {
    if (host < 0 || host >= SPI_HOST_MAX) return ESP_ERR_INVALID_ARG;
    if (!buses[host].used) return ESP_ERR_INVALID_STATE;
    buses[host].used = 0;
    return ESP_OK;
}
esp_err_t spi_bus_add_device(spi_host_device_t host, const spi_device_interface_config_t *cfg, spi_device_handle_t *handle) {
    if (host < 0 || host >= SPI_HOST_MAX || !cfg || !handle) return ESP_ERR_INVALID_ARG;
    if (!buses[host].used) return ESP_ERR_INVALID_STATE;
    struct spi_device_t *d = calloc(1, sizeof *d);
    if (!d) return ESP_ERR_NO_MEM;
    d->host = host;
    d->cfg = *cfg;
    if (cfg->spics_io_num >= 0) {
        gpio_set_level(cfg->spics_io_num, 1);
        gpio_set_direction(cfg->spics_io_num, GPIO_MODE_OUTPUT);
    }
    *handle = d;
    return ESP_OK;
}
esp_err_t spi_bus_remove_device(spi_device_handle_t d) { if (!d) return ESP_ERR_INVALID_ARG; free(d); return ESP_OK; }

static size_t put_bits(uint8_t *buf, size_t at, uint64_t value, int bits) {
    for (int i = bits - 1; i >= 0; i--, at++)
        if (value >> i & 1) buf[at / 8] |= (uint8_t)(0x80 >> (at % 8));
    return at;
}

esp_err_t spi_device_polling_transmit(spi_device_handle_t d, spi_transaction_t *t) {
    if (!d || !t) return ESP_ERR_INVALID_ARG;
    const bus_t *bus = &buses[d->host];
    int cmd = d->cfg.command_bits, addr = d->cfg.address_bits, dummy = d->cfg.dummy_bits;
    spi_transaction_ext_t *x = (spi_transaction_ext_t *)t;
    if (t->flags & SPI_TRANS_VARIABLE_CMD) cmd = x->command_bits;
    if (t->flags & SPI_TRANS_VARIABLE_ADDR) addr = x->address_bits;
    if (t->flags & SPI_TRANS_VARIABLE_DUMMY) dummy = x->dummy_bits;
    int half = (d->cfg.flags & SPI_DEVICE_HALFDUPLEX) != 0;
    const uint8_t *out = t->flags & SPI_TRANS_USE_TXDATA ? t->tx_data : t->tx_buffer;
    uint8_t *in = t->flags & SPI_TRANS_USE_RXDATA ? t->rx_data : t->rx_buffer;
    size_t tx_bits = out || !half ? t->length : 0, rx_bits = t->rxlength ? t->rxlength : (half ? 0 : t->length);
    size_t head = (size_t)(cmd + addr + dummy), total = half ? head + tx_bits + rx_bits : head + tx_bits;
    if (!half && rx_bits > t->length) return ESP_ERR_INVALID_ARG;
    if ((head | tx_bits | rx_bits) % 8) {
        ksim_warn("SPI: el simulador solo envía bytes enteros");
        return ESP_ERR_NOT_SUPPORTED;
    }
    size_t n = total / 8;
    uint8_t *mosi = calloc(1, n + 1), *miso = calloc(1, n + 1);
    if (!mosi || !miso) { free(mosi); free(miso); return ESP_ERR_NO_MEM; }
    size_t at = put_bits(mosi, 0, t->cmd, cmd);
    put_bits(mosi, at, t->addr, addr);
    if (out && tx_bits) memcpy(mosi + head / 8, out, tx_bits / 8);
    if (d->cfg.pre_cb) { ksim_in_isr++; d->cfg.pre_cb(t); ksim_in_isr--; }
    int cs = d->cfg.spics_io_num;
    ksim_spi_select(cs, 1);
    ksim_spi_exchange(bus->sclk, bus->mosi, bus->miso, (uint32_t)d->cfg.clock_speed_hz, (d->cfg.flags & SPI_DEVICE_BIT_LSBFIRST) != 0,
                      d->cfg.mode, mosi, miso, n);
    if (!(t->flags & SPI_TRANS_CS_KEEP_ACTIVE)) ksim_spi_select(cs, 0);
    if (in && rx_bits) memcpy(in, miso + (half ? (head + tx_bits) / 8 : head / 8), rx_bits / 8);
    if (d->cfg.post_cb) { ksim_in_isr++; d->cfg.post_cb(t); ksim_in_isr--; }
    free(mosi);
    free(miso);
    return ESP_OK;
}
esp_err_t spi_device_transmit(spi_device_handle_t d, spi_transaction_t *t) { return spi_device_polling_transmit(d, t); }
esp_err_t spi_device_queue_trans(spi_device_handle_t d, spi_transaction_t *t, TickType_t wait) {
    (void)wait;
    if (!d || !t) return ESP_ERR_INVALID_ARG;
    if (d->ndone >= 16 || d->ndone >= d->cfg.queue_size) return ESP_ERR_TIMEOUT;
    esp_err_t r = spi_device_polling_transmit(d, t);
    if (r == ESP_OK) d->done[d->ndone++] = t;
    return r;
}
esp_err_t spi_device_get_trans_result(spi_device_handle_t d, spi_transaction_t **t, TickType_t wait) {
    (void)wait;
    if (!d || !t) return ESP_ERR_INVALID_ARG;
    if (!d->ndone) return ESP_ERR_TIMEOUT;
    *t = d->done[0];
    memmove(d->done, d->done + 1, (size_t)--d->ndone * sizeof d->done[0]);
    return ESP_OK;
}
esp_err_t spi_device_polling_start(spi_device_handle_t d, spi_transaction_t *t, TickType_t wait) { (void)wait; return spi_device_polling_transmit(d, t); }
esp_err_t spi_device_polling_end(spi_device_handle_t d, TickType_t wait) { (void)wait; return d ? ESP_OK : ESP_ERR_INVALID_ARG; }
esp_err_t spi_device_acquire_bus(spi_device_handle_t d, TickType_t wait) { (void)wait; return d ? ESP_OK : ESP_ERR_INVALID_ARG; }
void spi_device_release_bus(spi_device_handle_t d) { (void)d; }
esp_err_t spi_device_get_actual_freq(spi_device_handle_t d, int *khz) {
    if (!d || !khz) return ESP_ERR_INVALID_ARG;
    *khz = d->cfg.clock_speed_hz / 1000;
    return ESP_OK;
}
