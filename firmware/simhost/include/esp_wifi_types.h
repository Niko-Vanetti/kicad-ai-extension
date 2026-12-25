#ifndef KSIM_ESP_WIFI_TYPES_H
#define KSIM_ESP_WIFI_TYPES_H
#include <stdint.h>
#include <stdbool.h>
#define ESP_ERR_WIFI_BASE 0x3000
typedef enum { WIFI_MODE_NULL = 0, WIFI_MODE_STA, WIFI_MODE_AP, WIFI_MODE_APSTA, WIFI_MODE_NAN, WIFI_MODE_MAX } wifi_mode_t;
typedef enum { ESP_IF_WIFI_STA = 0, ESP_IF_WIFI_AP } esp_interface_t;
typedef enum { WIFI_IF_STA = ESP_IF_WIFI_STA, WIFI_IF_AP = ESP_IF_WIFI_AP, WIFI_IF_MAX } wifi_interface_t;
typedef enum { WIFI_SECOND_CHAN_NONE = 0, WIFI_SECOND_CHAN_ABOVE, WIFI_SECOND_CHAN_BELOW } wifi_second_chan_t;
typedef enum { WIFI_PS_NONE, WIFI_PS_MIN_MODEM, WIFI_PS_MAX_MODEM } wifi_ps_type_t;
typedef enum { WIFI_STORAGE_FLASH, WIFI_STORAGE_RAM } wifi_storage_t;
typedef enum { WIFI_SEND_SUCCESS = 0, WIFI_SEND_FAIL } wifi_tx_status_t;
typedef enum { WIFI_PHY_RATE_1M_L = 0x00, WIFI_PHY_RATE_2M_L = 0x01, WIFI_PHY_RATE_5M_L = 0x02,
               WIFI_PHY_RATE_11M_L = 0x03, WIFI_PHY_RATE_6M = 0x0B, WIFI_PHY_RATE_54M = 0x0C,
               WIFI_PHY_RATE_LORA_250K = 0x29, WIFI_PHY_RATE_LORA_500K = 0x2A } wifi_phy_rate_t;
#define WIFI_PROTOCOL_11B 0x1
#define WIFI_PROTOCOL_11G 0x2
#define WIFI_PROTOCOL_11N 0x4
#define WIFI_PROTOCOL_LR 0x8
/* Del encabezado de recepción, los campos que se suelen mirar. */
typedef struct { signed rssi : 8; unsigned rate : 5; unsigned channel : 4; unsigned timestamp : 32;
                 signed noise_floor : 8; unsigned sig_len : 12; } wifi_pkt_rx_ctrl_t;
typedef struct { uint8_t *des_addr; uint8_t *src_addr; wifi_interface_t ifidx; uint8_t *data;
                 uint8_t data_len; wifi_phy_rate_t rate; wifi_tx_status_t tx_status; } wifi_tx_info_t;
#endif
