#ifndef KSIM_ESP_NETIF_H
#define KSIM_ESP_NETIF_H
#include "esp_err.h"
#ifdef __cplusplus
extern "C" {
#endif
typedef struct esp_netif_obj esp_netif_t;
esp_err_t esp_netif_init(void);
esp_netif_t *esp_netif_create_default_wifi_sta(void);
esp_netif_t *esp_netif_create_default_wifi_ap(void);
#ifdef __cplusplus
}
#endif
#endif
