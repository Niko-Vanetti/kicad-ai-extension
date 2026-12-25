/* SPIClass de Arduino-ESP32 3.x sobre el SPI del simulador. */
#ifndef KSIM_SPI_ARDUINO_H
#define KSIM_SPI_ARDUINO_H
#include "Arduino.h"
#define SPI_HAS_TRANSACTION
#define FSPI 0
#define HSPI 1
#define VSPI 2
#define SPI_LSBFIRST 0
#define SPI_MSBFIRST 1
#define SPI_MODE0 0
#define SPI_MODE1 1
#define SPI_MODE2 2
#define SPI_MODE3 3
class SPISettings {
public:
    SPISettings() {}
    SPISettings(uint32_t clock, uint8_t order, uint8_t mode) : _clock(clock), _bitOrder(order), _dataMode(mode) {}
    uint32_t _clock = 1000000;
    uint8_t _bitOrder = SPI_MSBFIRST, _dataMode = SPI_MODE0;
};
class SPIClass {
public:
    SPIClass(uint8_t bus = HSPI) : bus_(bus) {}
    bool begin(int8_t sck = -1, int8_t miso = -1, int8_t mosi = -1, int8_t ss = -1);
    void end() { on_ = false; }
    void setHwCs(bool use) { hw_cs_ = use; }
    void setBitOrder(uint8_t o) { set_._bitOrder = o; }
    void setDataMode(uint8_t m) { set_._dataMode = m; }
    void setFrequency(uint32_t f) { set_._clock = f; }
    void beginTransaction(SPISettings s) { set_ = s; }
    void endTransaction() {}
    uint8_t transfer(uint8_t data) { uint8_t in = 0; transferBytes(&data, &in, 1); return in; }
    uint16_t transfer16(uint16_t data);
    uint32_t transfer32(uint32_t data);
    void transfer(void *data, uint32_t size) { transferBytes((const uint8_t *)data, (uint8_t *)data, size); }
    void transferBytes(const uint8_t *data, uint8_t *out, uint32_t size);
    void write(uint8_t data) { transfer(data); }
    void write16(uint16_t data) { transfer16(data); }
    void write32(uint32_t data) { transfer32(data); }
    void writeBytes(const uint8_t *data, uint32_t size) { transferBytes(data, nullptr, size); }
    int8_t pinSS() { return ss_; }
private:
    uint8_t bus_;
    int8_t sck_ = -1, miso_ = -1, mosi_ = -1, ss_ = -1;
    bool on_ = false, hw_cs_ = false;
    SPISettings set_;
};
extern SPIClass SPI;
#endif
