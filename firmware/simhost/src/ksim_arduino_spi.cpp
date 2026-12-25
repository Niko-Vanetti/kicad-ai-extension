/* SPI y WiFi de Arduino-ESP32 sobre los modelos en C. */
#include "SPI.h"
#include "WiFi.h"
#include "esp_wifi.h"
#include "ksim.h"
extern "C" {
#include "ksim_spi.h"
}

/* Pines de fábrica de VSPI en el ESP32 y de FSPI en los demás (pins_arduino.h de cada placa «Dev Module»). */
#if defined(CONFIG_IDF_TARGET_ESP32)
enum { D_SCK = 18, D_MISO = 19, D_MOSI = 23, D_SS = 5 };
SPIClass SPI(VSPI);
#elif defined(CONFIG_IDF_TARGET_ESP32S3)
enum { D_SCK = 12, D_MISO = 13, D_MOSI = 11, D_SS = 10 };
SPIClass SPI(FSPI);
#elif defined(CONFIG_IDF_TARGET_ESP32S2)
enum { D_SCK = 36, D_MISO = 37, D_MOSI = 35, D_SS = 34 };
SPIClass SPI(FSPI);
#elif defined(CONFIG_IDF_TARGET_ESP32C3)
enum { D_SCK = 4, D_MISO = 5, D_MOSI = 6, D_SS = 7 };
SPIClass SPI(FSPI);
#elif defined(CONFIG_IDF_TARGET_ESP32C6)
enum { D_SCK = 21, D_MISO = 20, D_MOSI = 19, D_SS = 18 };
SPIClass SPI(FSPI);
#else
enum { D_SCK = -1, D_MISO = -1, D_MOSI = -1, D_SS = -1 };
SPIClass SPI(FSPI);
#endif

bool SPIClass::begin(int8_t sck, int8_t miso, int8_t mosi, int8_t ss) {
    if (on_) return true;
    if (sck == -1 && miso == -1 && mosi == -1 && ss == -1) {
#ifdef CONFIG_IDF_TARGET_ESP32
        bool h = bus_ == HSPI;                  /* HSPI: 14, 12, 13 y 15 */
        sck_ = h ? 14 : D_SCK; miso_ = h ? 12 : D_MISO; mosi_ = h ? 13 : D_MOSI; ss_ = h ? 15 : D_SS;
#else
        sck_ = D_SCK; miso_ = D_MISO; mosi_ = D_MOSI; ss_ = D_SS;
        if (sck_ < 0) ksim_warn("SPI.begin(): para este chip hay que decir los pines, SPI.begin(sck, miso, mosi)");
#endif
    } else {
        sck_ = sck; miso_ = miso; mosi_ = mosi; ss_ = ss;
    }
    on_ = true;
    return true;
}
void SPIClass::transferBytes(const uint8_t *data, uint8_t *out, uint32_t size) {
    if (!on_) { ksim_warn("SPI: falta SPI.begin()"); if (out) memset(out, 0, size); return; }
    if (hw_cs_) ksim_spi_select(ss_, 1);
    ksim_spi_exchange(sck_, mosi_, miso_, set_._clock, set_._bitOrder == SPI_LSBFIRST, set_._dataMode, data, out, size);
    if (hw_cs_) ksim_spi_select(ss_, 0);
}
uint16_t SPIClass::transfer16(uint16_t v) {
    uint8_t b[2] = {(uint8_t)(v >> 8), (uint8_t)v};
    transfer(b, 2);
    return (uint16_t)(b[0] << 8 | b[1]);
}
uint32_t SPIClass::transfer32(uint32_t v) {
    uint8_t b[4] = {(uint8_t)(v >> 24), (uint8_t)(v >> 16), (uint8_t)(v >> 8), (uint8_t)v};
    transfer(b, 4);
    return (uint32_t)b[0] << 24 | (uint32_t)b[1] << 16 | (uint32_t)b[2] << 8 | b[3];
}

WiFiClass WiFi;

bool WiFiClass::mode(wifi_mode_t m) {
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    if (esp_wifi_init(&cfg) != ESP_OK || esp_wifi_set_mode(m) != ESP_OK) return false;
    return m == WIFI_MODE_NULL ? esp_wifi_stop() == ESP_OK : esp_wifi_start() == ESP_OK;
}
wifi_mode_t WiFiClass::getMode() { wifi_mode_t m; return esp_wifi_get_mode(&m) == ESP_OK ? m : WIFI_MODE_NULL; }
bool WiFiClass::disconnect(bool off, bool, unsigned long) { if (off) mode(WIFI_MODE_NULL); return true; }
bool WiFiClass::setChannel(uint8_t ch, wifi_second_chan_t s) { return esp_wifi_set_channel(ch, s) == ESP_OK; }
int32_t WiFiClass::channel() { uint8_t c = 0; esp_wifi_get_channel(&c, nullptr); return c; }
uint8_t *WiFiClass::macAddress(uint8_t *mac) {
    if (esp_wifi_get_mac(WIFI_IF_STA, mac) != ESP_OK) esp_read_mac(mac, ESP_MAC_WIFI_STA);
    return mac;
}
static String text(const uint8_t *m) {
    char s[18];
    snprintf(s, sizeof s, "%02X:%02X:%02X:%02X:%02X:%02X", m[0], m[1], m[2], m[3], m[4], m[5]);
    return String(s);
}
String WiFiClass::macAddress() { uint8_t m[6]; return text(macAddress(m)); }
uint8_t *WiFiClass::softAPmacAddress(uint8_t *mac) {
    if (esp_wifi_get_mac(WIFI_IF_AP, mac) != ESP_OK) esp_read_mac(mac, ESP_MAC_WIFI_SOFTAP);
    return mac;
}
String WiFiClass::softAPmacAddress() { uint8_t m[6]; return text(softAPmacAddress(m)); }
