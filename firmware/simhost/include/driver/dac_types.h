/* Tipos del DAC de ESP-IDF (driver/dac_types.h). */
#ifndef KSIM_DAC_TYPES_H
#define KSIM_DAC_TYPES_H
#include "sdkconfig.h"
#ifndef SOC_DAC_SUPPORTED
#error "Este chip no tiene DAC: en la familia ESP32 solo lo traen el ESP32 y el ESP32-S2."
#endif
typedef enum { DAC_CHAN_0 = 0, DAC_CHAN_1 = 1, DAC_CHAN_MAX } dac_channel_t;
#define DAC_CHANNEL_1 DAC_CHAN_0
#define DAC_CHANNEL_2 DAC_CHAN_1
#endif
