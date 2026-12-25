/* WiFi de Arduino-ESP32: lo que hace falta para encender la radio y usar ESP-NOW. */
#ifndef KSIM_WIFI_ARDUINO_H
#define KSIM_WIFI_ARDUINO_H
#include "Arduino.h"
#include "WString.h"
#include "esp_wifi.h"
#define WIFI_OFF WIFI_MODE_NULL
#define WIFI_STA WIFI_MODE_STA
#define WIFI_AP WIFI_MODE_AP
#define WIFI_AP_STA WIFI_MODE_APSTA
class WiFiClass {
public:
    bool mode(wifi_mode_t m);
    wifi_mode_t getMode();
    bool disconnect(bool wifioff = false, bool eraseap = false, unsigned long timeout = 100);
    bool setChannel(uint8_t primary, wifi_second_chan_t secondary = WIFI_SECOND_CHAN_NONE);
    int32_t channel();
    bool setSleep(bool on) { return esp_wifi_set_ps(on ? WIFI_PS_MIN_MODEM : WIFI_PS_NONE) == ESP_OK; }
    uint8_t *macAddress(uint8_t *mac);
    String macAddress();
    uint8_t *softAPmacAddress(uint8_t *mac);
    String softAPmacAddress();
};
extern WiFiClass WiFi;
#endif
