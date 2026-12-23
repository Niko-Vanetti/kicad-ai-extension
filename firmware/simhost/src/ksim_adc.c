/* Modelo del ADC de la familia ESP32, ideal y ya calibrado.
 *
 * Fuente: guía "Analog to Digital Converter (ADC)" de ESP-IDF v6.1.1:
 * Vdata = (Vref / k) * data / (2^bitwidth - 1), con Vref nominal de 1100 mV y
 * k ~ 100 %, 75 %, 50 % y 25 % para ADC_ATTEN_DB_0, _2_5, _6 y _12. Aquí se
 * usa al revés: data = Vin * k / Vref * (2^bitwidth - 1), recortado al
 * rango. Canal → GPIO de soc/<chip>/include/soc/adc_channel.h (ksim.py lo
 * pasa en KSIM_ADC1_GPIOS y KSIM_ADC2_GPIOS). No se modelan la falta de
 * linealidad cerca de los extremos, el ruido ni la dispersión de Vref entre
 * chips (1000 a 1200 mV según la misma guía). */
#include <stdlib.h>
#include "ksim.h"
#include "ksim_target.h"
#include "sdkconfig.h"
#include "esp_err.h"

#ifdef SOC_ADC_SUPPORTED
#include "esp_adc/adc_oneshot.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"

#define VREF_MV 1100.0
static const double K_ATTEN[4] = {1.0, 0.75, 0.5, 0.25};
static const int adc1_gpio[] = KSIM_ADC1_GPIOS;
static const int adc2_gpio[] = KSIM_ADC2_GPIOS;

static int gpio_of(int unit, int chan) {
    if (unit == ADC_UNIT_1 && chan >= 0 && chan < KSIM_ADC1_COUNT) return adc1_gpio[chan];
    if (unit == ADC_UNIT_2 && chan >= 0 && chan < KSIM_ADC2_COUNT) return adc2_gpio[chan];
    return -1;
}

static int width(adc_bitwidth_t bw) {
    return bw == ADC_BITWIDTH_DEFAULT ? KSIM_ADC_BITS : (int)bw;
}

/* Lectura cruda de un pin con esa atenuación y ancho. Usada también por Arduino. */
int ksim_adc_read(int gpio, int atten, int bits) {
    int max = (1 << bits) - 1;
    int mv = ksim_gpio_mv(gpio);
    if (mv < 0) {
        int raw = ksim_analog_input(gpio);       /* estímulo antiguo: crudo de 12 bits */
        if (raw >= 0) return bits >= 12 ? raw << (bits - 12) : raw >> (12 - bits);
        ksim_warn("ADC en GPIO%d sin tensión del circuito: lee 0", gpio);
        return 0;
    }
    double k = K_ATTEN[atten < 0 || atten > 3 ? 3 : atten];
    double raw = mv * k / VREF_MV * max + 0.5;
    return raw > max ? max : (int)raw;
}

int ksim_adc_to_mv(int raw, int atten, int bits) {
    double k = K_ATTEN[atten < 0 || atten > 3 ? 3 : atten];
    return (int)(raw * (VREF_MV / k) / ((1 << bits) - 1) + 0.5);
}

int ksim_adc_is_pin(int gpio) {
    for (int c = 0; c < KSIM_ADC1_COUNT; c++) if (adc1_gpio[c] == gpio) return 1;
    for (int c = 0; c < KSIM_ADC2_COUNT; c++) if (adc2_gpio[c] == gpio) return 1;
    return 0;
}

struct adc_oneshot_unit_ctx_t {
    adc_unit_t unit;
    int configured[10];
    adc_oneshot_chan_cfg_t cfg[10];
};

static struct adc_oneshot_unit_ctx_t *units[2];

esp_err_t adc_oneshot_new_unit(const adc_oneshot_unit_init_cfg_t *cfg,
                               adc_oneshot_unit_handle_t *ret) {
    if (!cfg || !ret || cfg->unit_id > ADC_UNIT_2) return ESP_ERR_INVALID_ARG;
    if ((cfg->unit_id == ADC_UNIT_1 && !KSIM_ADC1_COUNT) ||
        (cfg->unit_id == ADC_UNIT_2 && !KSIM_ADC2_COUNT)) {
        ksim_warn("adc_oneshot_new_unit: %s no tiene la unidad ADC%d", KSIM_TARGET_NAME,
                  (int)cfg->unit_id + 1);
        return ESP_ERR_NOT_SUPPORTED;
    }
    if (units[cfg->unit_id]) return ESP_ERR_NOT_FOUND;   /* ESP-IDF: unidad ya en uso */
    struct adc_oneshot_unit_ctx_t *u = calloc(1, sizeof *u);
    if (!u) return ESP_ERR_NO_MEM;
    u->unit = cfg->unit_id;
    units[u->unit] = u;
    *ret = u;
    return ESP_OK;
}

esp_err_t adc_oneshot_config_channel(adc_oneshot_unit_handle_t u, adc_channel_t chan,
                                     const adc_oneshot_chan_cfg_t *cfg) {
    if (!u || !cfg || gpio_of(u->unit, chan) < 0 || (int)cfg->atten > 3) return ESP_ERR_INVALID_ARG;
    int w = width(cfg->bitwidth);
    if (w < 9 || w > KSIM_ADC_BITS) {
        ksim_warn("adc_oneshot_config_channel: %d bits no existen en %s", w, KSIM_TARGET_NAME);
        return ESP_ERR_INVALID_ARG;
    }
    u->cfg[chan] = *cfg;
    u->configured[chan] = 1;
    ksim_event("dir %d in", gpio_of(u->unit, chan));
    return ESP_OK;
}

esp_err_t adc_oneshot_read(adc_oneshot_unit_handle_t u, adc_channel_t chan, int *out_raw) {
    if (!u || !out_raw || gpio_of(u->unit, chan) < 0) return ESP_ERR_INVALID_ARG;
    if (!u->configured[chan]) {
        ksim_warn("adc_oneshot_read: el canal %d no se configuró", (int)chan);
        return ESP_ERR_INVALID_STATE;
    }
    *out_raw = ksim_adc_read(gpio_of(u->unit, chan), u->cfg[chan].atten, width(u->cfg[chan].bitwidth));
    return ESP_OK;
}

esp_err_t adc_oneshot_del_unit(adc_oneshot_unit_handle_t u) {
    if (!u || units[u->unit] != u) return ESP_ERR_INVALID_ARG;
    units[u->unit] = NULL;
    free(u);
    return ESP_OK;
}

esp_err_t adc_oneshot_io_to_channel(int io, adc_unit_t *unit, adc_channel_t *chan) {
    if (!unit || !chan) return ESP_ERR_INVALID_ARG;
    for (int c = 0; c < KSIM_ADC1_COUNT; c++)
        if (adc1_gpio[c] == io) { *unit = ADC_UNIT_1; *chan = (adc_channel_t)c; return ESP_OK; }
    for (int c = 0; c < KSIM_ADC2_COUNT; c++)
        if (adc2_gpio[c] == io) { *unit = ADC_UNIT_2; *chan = (adc_channel_t)c; return ESP_OK; }
    return ESP_ERR_NOT_FOUND;
}

esp_err_t adc_oneshot_channel_to_io(adc_unit_t unit, adc_channel_t chan, int *io) {
    if (!io) return ESP_ERR_INVALID_ARG;
    int g = gpio_of(unit, chan);
    if (g < 0) return ESP_ERR_INVALID_ARG;
    *io = g;
    return ESP_OK;
}

/* ---- calibración ----------------------------------------------------------- */

struct adc_cali_scheme_t { int atten, bits; };

static esp_err_t cali_new(int atten, adc_bitwidth_t bw, adc_cali_handle_t *ret) {
    if (!ret || atten < 0 || atten > 3) return ESP_ERR_INVALID_ARG;
    struct adc_cali_scheme_t *h = calloc(1, sizeof *h);
    if (!h) return ESP_ERR_NO_MEM;
    h->atten = atten;
    h->bits = width(bw);
    *ret = h;
    return ESP_OK;
}

esp_err_t adc_cali_raw_to_voltage(adc_cali_handle_t h, int raw, int *voltage) {
    if (!h || !voltage) return ESP_ERR_INVALID_ARG;
    *voltage = ksim_adc_to_mv(raw, h->atten, h->bits);
    return ESP_OK;
}

esp_err_t adc_oneshot_get_calibrated_result(adc_oneshot_unit_handle_t u, adc_cali_handle_t h,
                                            adc_channel_t chan, int *result) {
    int raw;
    esp_err_t e = adc_oneshot_read(u, chan, &raw);
    return e != ESP_OK ? e : adc_cali_raw_to_voltage(h, raw, result);
}

#if ADC_CALI_SCHEME_CURVE_FITTING_SUPPORTED
esp_err_t adc_cali_create_scheme_curve_fitting(const adc_cali_curve_fitting_config_t *cfg,
                                               adc_cali_handle_t *ret) {
    return cfg ? cali_new(cfg->atten, cfg->bitwidth, ret) : ESP_ERR_INVALID_ARG;
}
esp_err_t adc_cali_delete_scheme_curve_fitting(adc_cali_handle_t h) { free(h); return ESP_OK; }
#endif
#if ADC_CALI_SCHEME_LINE_FITTING_SUPPORTED
esp_err_t adc_cali_create_scheme_line_fitting(const adc_cali_line_fitting_config_t *cfg,
                                              adc_cali_handle_t *ret) {
    if (!cfg)
        return ESP_ERR_INVALID_ARG;
#if CONFIG_IDF_TARGET_ESP32
    /* esp_adc/esp32/adc_cali_line_fitting.c (ESP-IDF v6.1.1): sin calibración en eFuse
     * usa default_vref, y si vale 0 devuelve ESP_ERR_INVALID_ARG. Aquí no hay eFuse que
     * leer, así que se calibra igual, pero se avisa: en un chip sin Vref grabado (y en
     * QEMU, que tiene el eFuse en blanco) ese firmware se detiene. */
    if (cfg->default_vref == 0)
        ksim_warn("adc_cali_create_scheme_line_fitting sin default_vref: en un ESP32 sin Vref "
                  "en el eFuse (y en QEMU) devuelve ESP_ERR_INVALID_ARG; pon .default_vref = 1100");
#endif
    return cali_new(cfg->atten, cfg->bitwidth, ret);
}
esp_err_t adc_cali_delete_scheme_line_fitting(adc_cali_handle_t h) { free(h); return ESP_OK; }
#endif
#else
/* Chip sin ADC en ESP-IDF: Arduino enlaza igual, pero cada lectura avisa. */
int ksim_adc_read(int gpio, int atten, int bits) {
    (void)atten; (void)bits;
    ksim_warn("analogRead(%d): %s no tiene ADC", gpio, KSIM_TARGET_NAME);
    return 0;
}
int ksim_adc_to_mv(int raw, int atten, int bits) { (void)raw; (void)atten; (void)bits; return 0; }
int ksim_adc_is_pin(int gpio) { (void)gpio; return 1; }
#endif
