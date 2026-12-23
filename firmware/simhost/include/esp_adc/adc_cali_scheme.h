/* Esquemas de calibración (esp_adc/adc_cali_scheme.h). Cada chip trae uno:
 * ver ADC_CALI_SCHEME_*_SUPPORTED en sdkconfig.h, generado por ksim.py. */
#ifndef KSIM_ADC_CALI_SCHEME_H
#define KSIM_ADC_CALI_SCHEME_H
#include <stdint.h>
#include "esp_adc/adc_cali.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef struct {
    adc_unit_t unit_id;
    adc_channel_t chan;
    adc_atten_t atten;
    adc_bitwidth_t bitwidth;
} adc_cali_curve_fitting_config_t;
typedef struct {
    adc_unit_t unit_id;
    adc_atten_t atten;
    adc_bitwidth_t bitwidth;
#if CONFIG_IDF_TARGET_ESP32
    uint32_t default_vref;   /* mV; solo en ESP32, como en ESP-IDF */
#endif
} adc_cali_line_fitting_config_t;
#if ADC_CALI_SCHEME_CURVE_FITTING_SUPPORTED
esp_err_t adc_cali_create_scheme_curve_fitting(const adc_cali_curve_fitting_config_t *config,
                                               adc_cali_handle_t *ret_handle);
esp_err_t adc_cali_delete_scheme_curve_fitting(adc_cali_handle_t handle);
#endif
#if ADC_CALI_SCHEME_LINE_FITTING_SUPPORTED
esp_err_t adc_cali_create_scheme_line_fitting(const adc_cali_line_fitting_config_t *config,
                                              adc_cali_handle_t *ret_handle);
esp_err_t adc_cali_delete_scheme_line_fitting(adc_cali_handle_t handle);
#endif
#ifdef __cplusplus
}
#endif
#endif
