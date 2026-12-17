#ifndef KSIM_ESP_ATTR_H
#define KSIM_ESP_ATTR_H
/* En la PC no hay IRAM ni RTC RAM: los atributos no cambian nada. */
#define IRAM_ATTR
#define DRAM_ATTR
#define RTC_DATA_ATTR
#define RTC_NOINIT_ATTR
#define EXT_RAM_BSS_ATTR
#endif
