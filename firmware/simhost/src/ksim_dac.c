/* Modelo del DAC de 8 bits del ESP32 y el ESP32-S2.
 *
 * Fuente: guía "Digital To Analog Converter (DAC)" de ESP-IDF v6.1.1:
 * out_voltage = Vref * digi_val / 255, con Vref = VDD3P3_RTC; canal 0 en
 * GPIO25 y canal 1 en GPIO26 (ESP32), GPIO17 y GPIO18 (ESP32-S2, de
 * soc/esp32s2/include/soc/dac_channel.h). La tensión la calcula el simulador
 * del circuito con su VDD a partir del evento "dac <gpio> <código> 255".
 * No se modela la impedancia de salida del DAC ni el modo coseno o DMA. */
#include <stdlib.h>
#include "ksim.h"
#include "ksim_target.h"
#include "esp_err.h"

#if KSIM_DAC_COUNT > 0
#include "driver/dac_oneshot.h"

struct dac_oneshot_s { int chan, gpio; uint8_t value; };

static const int dac_gpio[] = KSIM_DAC_GPIOS;
static struct dac_oneshot_s *active[KSIM_DAC_COUNT];

int ksim_dac_channel_of(int gpio) {
    for (int i = 0; i < KSIM_DAC_COUNT; i++)
        if (dac_gpio[i] == gpio) return i;
    return -1;
}

esp_err_t dac_oneshot_new_channel(const dac_oneshot_config_t *cfg, dac_oneshot_handle_t *ret) {
    if (!cfg || !ret || (int)cfg->chan_id < 0 || (int)cfg->chan_id >= KSIM_DAC_COUNT)
        return ESP_ERR_INVALID_ARG;
    if (active[cfg->chan_id]) {
        ksim_warn("dac_oneshot_new_channel: el canal %d ya está en uso", (int)cfg->chan_id);
        return ESP_ERR_INVALID_STATE;
    }
    struct dac_oneshot_s *h = calloc(1, sizeof *h);
    if (!h) return ESP_ERR_NO_MEM;
    h->chan = cfg->chan_id;
    h->gpio = dac_gpio[cfg->chan_id];
    active[h->chan] = h;
    ksim_event("dir %d dac", h->gpio);
    ksim_event("dac %d 0 255", h->gpio);
    *ret = h;
    return ESP_OK;
}

esp_err_t dac_oneshot_del_channel(dac_oneshot_handle_t h) {
    if (!h || active[h->chan] != h) return ESP_ERR_INVALID_ARG;
    active[h->chan] = NULL;
    ksim_event("dir %d off", h->gpio);
    free(h);
    return ESP_OK;
}

esp_err_t dac_oneshot_output_voltage(dac_oneshot_handle_t h, uint8_t value) {
    if (!h || active[h->chan] != h) return ESP_ERR_INVALID_ARG;
    if (h->value != value) {
        h->value = value;
        ksim_event("dac %d %u 255", h->gpio, (unsigned)value);
    }
    return ESP_OK;
}

uint8_t dac_oneshot_get_bitwidth(dac_oneshot_handle_t h) { return h ? 8 : 0; }

/* Para dacWrite de Arduino: abre el canal del pin si hace falta. */
int ksim_dac_write(int gpio, int value) {
    int ch = ksim_dac_channel_of(gpio);
    if (ch < 0) {
        ksim_warn("dacWrite: GPIO%d no tiene DAC en %s", gpio, KSIM_TARGET_NAME);
        return 0;
    }
    if (!active[ch]) {
        dac_oneshot_config_t cfg = {(dac_channel_t)ch};
        dac_oneshot_handle_t h;
        if (dac_oneshot_new_channel(&cfg, &h) != ESP_OK) return 0;
    }
    return dac_oneshot_output_voltage(active[ch], (uint8_t)(value < 0 ? 0 : value > 255 ? 255 : value))
           == ESP_OK;
}

void ksim_dac_disable(int gpio) {
    int ch = ksim_dac_channel_of(gpio);
    if (ch >= 0 && active[ch]) dac_oneshot_del_channel(active[ch]);
}
#endif
