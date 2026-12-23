/* DAC en modo de un disparo, como driver/dac_oneshot.h de ESP-IDF v6.1. */
#ifndef KSIM_DAC_ONESHOT_H
#define KSIM_DAC_ONESHOT_H
#include <stdint.h>
#include "esp_err.h"
#include "driver/dac_types.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef struct dac_oneshot_s *dac_oneshot_handle_t;
typedef struct { dac_channel_t chan_id; } dac_oneshot_config_t;
esp_err_t dac_oneshot_new_channel(const dac_oneshot_config_t *oneshot_cfg,
                                  dac_oneshot_handle_t *ret_handle);
esp_err_t dac_oneshot_del_channel(dac_oneshot_handle_t handle);
esp_err_t dac_oneshot_output_voltage(dac_oneshot_handle_t handle, uint8_t digi_value);
uint8_t dac_oneshot_get_bitwidth(dac_oneshot_handle_t handle);
#ifdef __cplusplus
}
#endif
#endif
