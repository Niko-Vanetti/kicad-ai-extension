/* Calibración del ADC (esp_adc/adc_cali.h): en el simulador el ADC es ideal,
 * así que la calibración solo deshace la conversión. */
#ifndef KSIM_ADC_CALI_H
#define KSIM_ADC_CALI_H
#include "esp_err.h"
#include "hal/adc_types.h"
#ifdef __cplusplus
extern "C" {
#endif
struct adc_cali_scheme_t;
typedef struct adc_cali_scheme_t *adc_cali_handle_t;
esp_err_t adc_cali_raw_to_voltage(adc_cali_handle_t handle, int raw, int *voltage);
#ifdef __cplusplus
}
#endif
#endif
