"""La radio del simulador propio: dos programas de verdad que se hablan por ESP-NOW y por nRF24."""

from __future__ import annotations

import shutil
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from firmware import zigcc  # noqa: E402
from firmware.live_mcu import LiveMcu  # noqa: E402

pytestmark = pytest.mark.skipif(not (shutil.which("gcc") or zigcc.installed_zig()), reason="sin compilador de C")

CONTROL_MAC, CARRO_MAC = "24:6f:28:aa:00:10", "24:6f:28:bb:00:10"
WIRING = "nrf24:ce=4,csn=5,irq=2,sck=18,mosi=23,miso=19"


def air(chips: list[LiveMcu], seconds: float, step: float = 1e-4) -> list[tuple[str, int, bool]]:
    """El aire de la mesa, como lo mueve RealSim."""
    flying, log, t = [], [], getattr(chips[0], "_t", 0.0)
    for _ in range(int(round(seconds / step))):
        t += step
        for chip in chips:
            chip.advance(t)
            flying += [(p.t + p.air_s, chip, p) for p in chip.sent()]
        for at, who, packet in [f for f in flying if f[0] <= t]:
            got = [c.hear(t, packet) for c in chips if c is not who]
            if packet.wants_ack:
                who.heard(t, packet, any(got))
            log.append((packet.how, len(packet.data), any(got)))
        flying = [f for f in flying if f[0] > t]
    chips[0]._t = t
    for chip in chips:
        assert chip.error is None, chip.error
        chip.flush_serial()
    return log


@pytest.fixture
def program(tmp_path):
    chips = []

    def start(name: str, code: str, arduino: bool = False, extra=None, **env) -> LiveMcu:
        folder = tmp_path / name
        source = folder / f"{name}.ino" if arduino else folder / "main" / "main.c"
        source.parent.mkdir(parents=True)
        source.write_text(textwrap.dedent(code), encoding="utf-8")
        for file in extra or []:
            shutil.copy(file, folder)
        chip = LiveMcu.start(folder, "esp32", tmp_path / f"{name}-run", extra_env=env)
        chips.append(chip)
        return chip

    yield start
    for chip in chips:
        chip.stop()


NOW_START = """
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/gpio.h"
#include "esp_wifi.h"
#include "esp_now.h"
#include "esp_mac.h"
#include "nvs_flash.h"
static void radio(int channel) {
    ESP_ERROR_CHECK(nvs_flash_init());
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_channel(channel, WIFI_SECOND_CHAN_NONE));
    ESP_ERROR_CHECK(esp_now_init());
}
"""
NOW_CONTROL = NOW_START + """
static const uint8_t carro[6] = {0x24, 0x6f, 0x28, 0xbb, 0x00, 0x10};
static void sent(const esp_now_send_info_t *info, esp_now_send_status_t st) { printf("envio %s\\n", st == ESP_NOW_SEND_SUCCESS ? "bien" : "mal"); }
void app_main(void) {
    gpio_config_t c = {.pin_bit_mask = 1ULL << 15, .mode = GPIO_MODE_INPUT, .pull_up_en = 1};
    gpio_config(&c);
    radio(6);
    esp_now_register_send_cb(sent);
    esp_now_peer_info_t p = {.channel = 6, .ifidx = WIFI_IF_STA};
    memcpy(p.peer_addr, carro, 6);
    ESP_ERROR_CHECK(esp_now_add_peer(&p));
    for (;;) {
        uint8_t go = !gpio_get_level(15);
        esp_now_send(carro, &go, 1);
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}
"""
NOW_CARRO = NOW_START + """
static void got(const esp_now_recv_info_t *i, const uint8_t *data, int len) {
    static int last = -1;
    gpio_set_level(2, data[0]);
    if (data[0] != last) printf("de " MACSTR ": %d (%d)\\n", MAC2STR(i->src_addr), data[0], len);
    last = data[0];
}
void app_main(void) {
    gpio_set_direction(2, GPIO_MODE_OUTPUT);
    radio(CHANNEL);
    esp_now_register_recv_cb(got);
}
"""


def test_esp_now_moves_the_pin_of_the_other_board(program):
    control = program("control", NOW_CONTROL, KSIM_MAC=CONTROL_MAC)
    carro = program("carro", NOW_CARRO.replace("CHANNEL", "6"), KSIM_MAC=CARRO_MAC)
    control.on_input("GPIO15", 0, 3.3)
    log = air([control, carro], 0.05)
    assert log and all(entry == ("ESP-NOW", 1, True) for entry in log)
    assert carro.output_voltage("GPIO2", 0.05) == 0
    control.on_input("GPIO15", 0.05, 0.0)
    air([control, carro], 0.05)
    assert carro.output_voltage("GPIO2", 0.1) == pytest.approx(3.3)
    assert any("de 24:6f:28:aa:00:10: 1 (1)" in line for line in carro.serial())
    assert "envio bien" in control.serial()


def test_esp_now_on_another_channel_does_not_arrive_and_the_sender_knows(program):
    control = program("control", NOW_CONTROL, KSIM_MAC=CONTROL_MAC)
    carro = program("carro", NOW_CARRO.replace("CHANNEL", "1"), KSIM_MAC=CARRO_MAC)
    air([control, carro], 0.06)
    assert "envio mal" in control.serial()
    assert not any("de 24" in line for line in carro.serial())


NOW_ARDUINO = """
#include <WiFi.h>
#include <esp_now.h>
struct Orden { int16_t izq, der; };
uint8_t todos[] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
void enviado(const uint8_t *mac, esp_now_send_status_t st) { Serial.println(st == ESP_NOW_SEND_SUCCESS ? "ok" : "fallo"); }
void llega(const esp_now_recv_info_t *info, const uint8_t *data, int len) {
  Orden o; memcpy(&o, data, sizeof o);
  Serial.printf("izq %d der %d\\n", o.izq, o.der);
}
void setup() {
  Serial.begin(115200);
  WiFi.mode(WIFI_STA);
  Serial.println("MAC " + WiFi.macAddress());
  if (esp_now_init() != ESP_OK) { Serial.println("sin radio"); return; }
  esp_now_register_send_cb(enviado);
  esp_now_register_recv_cb(llega);
  esp_now_peer_info_t p = {};
  memcpy(p.peer_addr, todos, 6);
  esp_now_add_peer(&p);
}
void loop() {
  Orden o = {120, -80};
  if (HABLA) esp_now_send(todos, (uint8_t *)&o, sizeof o);
  delay(10);
}
"""


def test_esp_now_from_arduino_to_everyone(program):
    one = program("uno", NOW_ARDUINO.replace("HABLA", "true"), True, KSIM_MAC=CONTROL_MAC)
    two = program("dos", NOW_ARDUINO.replace("HABLA", "false"), True, KSIM_MAC=CARRO_MAC)
    air([one, two], 0.03)
    assert "MAC 24:6F:28:AA:00:10" in one.serial()
    assert "izq 120 der -80" in two.serial()


# Un nRF24 manejado a mano con spi_master, según la hoja de datos.
NRF_START = """
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_rom_sys.h"
static spi_device_handle_t nrf;
static uint8_t xfer(uint8_t cmd, const uint8_t *out, uint8_t *in, int n) {
    uint8_t tx[33] = {cmd}, rx[33];
    if (out) memcpy(tx + 1, out, n);
    spi_transaction_t t = {.length = 8 * (n + 1), .tx_buffer = tx, .rx_buffer = rx};
    ESP_ERROR_CHECK(spi_device_polling_transmit(nrf, &t));
    if (in) memcpy(in, rx + 1, n);
    return rx[0];
}
static void wr(uint8_t r, uint8_t v) { xfer(0x20 | r, &v, NULL, 1); }
static uint8_t rd(uint8_t r) { uint8_t v; xfer(r, NULL, &v, 1); return v; }
static void begin(int rx) {
    spi_bus_config_t b = {.mosi_io_num = 23, .miso_io_num = MISO, .sclk_io_num = 18, .quadwp_io_num = -1, .quadhd_io_num = -1};
    spi_device_interface_config_t d = {.clock_speed_hz = 8000000, .mode = 0, .spics_io_num = 5, .queue_size = 1};
    ESP_ERROR_CHECK(spi_bus_initialize(SPI3_HOST, &b, SPI_DMA_CH_AUTO));
    ESP_ERROR_CHECK(spi_bus_add_device(SPI3_HOST, &d, &nrf));
    gpio_set_direction(4, GPIO_MODE_OUTPUT);
    vTaskDelay(pdMS_TO_TICKS(10));
    printf("canal %d config %02x\\n", rd(0x05), rd(0x00));
    wr(0x05, 76); wr(0x11, 4); wr(0x04, 0x13);
    wr(0x00, 0x0e | rx);
    esp_rom_delay_us(5000);
}
"""
NRF_TX = NRF_START + """
void app_main(void) {
    begin(0);
    for (int n = 0;; n++) {
        uint8_t p[4] = {n, 1, 2, 3};
        xfer(0xa0, p, NULL, 4);
        gpio_set_level(4, 1); esp_rom_delay_us(15); gpio_set_level(4, 0);
        uint8_t s;
        do { esp_rom_delay_us(50); s = xfer(0xff, NULL, NULL, 0); } while (!(s & 0x30));
        printf("%s reenvios %d\\n", s & 0x20 ? "TX_DS" : "MAX_RT", rd(0x08) & 15);
        wr(0x07, 0x70);
        if (s & 0x10) xfer(0xe1, NULL, NULL, 0);
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}
"""
NRF_RX = NRF_START + """
static TaskHandle_t me;
static void irq(void *arg) { BaseType_t w = pdFALSE; vTaskNotifyGiveFromISR(me, &w); portYIELD_FROM_ISR(w); }
void app_main(void) {
    me = xTaskGetCurrentTaskHandle();
    gpio_config_t c = {.pin_bit_mask = 1ULL << 2, .mode = GPIO_MODE_INPUT, .pull_up_en = 1, .intr_type = GPIO_INTR_NEGEDGE};
    gpio_config(&c);
    gpio_install_isr_service(0);
    gpio_isr_handler_add(2, irq, NULL);
    begin(1);
    gpio_set_level(4, 1);
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        while (!(rd(0x17) & 1)) {
            uint8_t p[4];
            xfer(0x61, NULL, p, 4);
            printf("llega %d %d%d%d\\n", p[0], p[1], p[2], p[3]);
        }
        wr(0x07, 0x40);
    }
}
"""


def test_nrf24_by_its_registers_with_ack_and_interrupt(program):
    tx = program("emisor", NRF_TX.replace("MISO", "19"), KSIM_SPI=WIRING)
    rx = program("receptor", NRF_RX.replace("MISO", "19"), KSIM_SPI=WIRING)
    rx.on_input("GPIO2", 0, 0.0)                         # la IRQ la maneja el chip, no el circuito
    air([tx, rx], 0.08)
    said, got = tx.serial(), rx.serial()
    assert "canal 2 config 08" in said                   # valores de fábrica de la hoja de datos
    assert "TX_DS reenvios 0" in said and not any("MAX_RT" in line for line in said)
    assert "llega 0 123" in got and "llega 1 123" in got


def test_nrf24_alone_retries_and_gives_up(program):
    tx = program("emisor", NRF_TX.replace("MISO", "19"), KSIM_SPI=WIRING)
    log = air([tx], 0.06)
    assert "MAX_RT reenvios 3" in tx.serial()
    assert len(log) >= 4


def test_a_swapped_wire_is_noticed(program):
    tx = program("emisor", NRF_TX.replace("MISO", "22"), KSIM_SPI=WIRING)
    tx.advance(0.03)
    tx.flush_serial()
    assert "canal 255 config ff" in tx.serial()
    assert any("MISO" in w for w in tx.warnings())
