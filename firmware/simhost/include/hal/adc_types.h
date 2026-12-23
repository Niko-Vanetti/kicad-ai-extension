/* Tipos del ADC de ESP-IDF v6.1 (hal/adc_types.h). */
#ifndef KSIM_HAL_ADC_TYPES_H
#define KSIM_HAL_ADC_TYPES_H
#include "sdkconfig.h"
#ifndef SOC_ADC_SUPPORTED
#error "Este chip no tiene ADC en ESP-IDF."
#endif
typedef enum { ADC_UNIT_1, ADC_UNIT_2 } adc_unit_t;
typedef enum { ADC_CHANNEL_0, ADC_CHANNEL_1, ADC_CHANNEL_2, ADC_CHANNEL_3, ADC_CHANNEL_4,
               ADC_CHANNEL_5, ADC_CHANNEL_6, ADC_CHANNEL_7, ADC_CHANNEL_8, ADC_CHANNEL_9 } adc_channel_t;
typedef enum { ADC_ATTEN_DB_0 = 0, ADC_ATTEN_DB_2_5 = 1, ADC_ATTEN_DB_6 = 2, ADC_ATTEN_DB_12 = 3,
               ADC_ATTEN_DB_11 = ADC_ATTEN_DB_12 } adc_atten_t;
typedef enum { ADC_BITWIDTH_DEFAULT = 0, ADC_BITWIDTH_9 = 9, ADC_BITWIDTH_10 = 10,
               ADC_BITWIDTH_11 = 11, ADC_BITWIDTH_12 = 12, ADC_BITWIDTH_13 = 13 } adc_bitwidth_t;
typedef enum { ADC_ULP_MODE_DISABLE = 0, ADC_ULP_MODE_FSM = 1, ADC_ULP_MODE_RISCV = 2,
               ADC_ULP_MODE_LP_CORE = 3 } adc_ulp_mode_t;
typedef int adc_oneshot_clk_src_t;
#endif
