"""El ESP32 vivo (firmware/live_mcu.py): el programa corre a la par del circuito."""

from __future__ import annotations

import shutil
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from firmware import zigcc  # noqa: E402

from firmware.live_mcu import LiveMcu, LiveMcuError  # noqa: E402
from firmware.zigcc import installed_zig  # noqa: E402

# Con gcc o clang, o con el Zig que el simulador baja la primera vez (Windows).
HAS_CC = bool((shutil.which("gcc") or shutil.which("clang")) and
              (shutil.which("g++") or shutil.which("clang++"))) or zigcc.installed_zig() is not None

# Entrada en GPIO4: con 1, rampa por el DAC (GPIO25) y GPIO2 en alto; con 0, cuadrada.
GENERADOR_IDF = """
#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "driver/gpio.h"
#include "driver/dac_oneshot.h"
#include "esp_rom_sys.h"
void app_main(void) {
    gpio_config_t c = {.pin_bit_mask = 1ULL << 4, .mode = GPIO_MODE_INPUT, .pull_down_en = 1};
    gpio_config(&c);
    gpio_set_direction(2, GPIO_MODE_OUTPUT);
    dac_oneshot_handle_t h;
    dac_oneshot_config_t cfg = {.chan_id = DAC_CHAN_0};
    ESP_ERROR_CHECK(dac_oneshot_new_channel(&cfg, &h));
    int v = 0, d = 1, last = -1;
    for (;;) {
        int in = gpio_get_level(4);
        if (in != last) { printf("modo %d\\n", in); last = in; gpio_set_level(2, in); }
        if (in) { v += d * 5; if (v >= 255) { v = 255; d = -1; } if (v <= 0) { v = 0; d = 1; } }
        else { v = v ? 0 : 255; }
        dac_oneshot_output_voltage(h, v);
        esp_rom_delay_us(100);
    }
}
"""

ARDUINO = """
void setup() {
  Serial.begin(115200);
  pinMode(4, INPUT_PULLUP);
  analogWrite(18, 64);            // 1 kHz, 25 %
}
void loop() {
  dacWrite(26, digitalRead(4) ? 200 : 50);
  delay(1);
}
"""


def idf_project(root: Path, code: str) -> Path:
    (root / "main").mkdir(parents=True)
    (root / "main" / "main.c").write_text(textwrap.dedent(code), encoding="utf-8")
    return root


@unittest.skipUnless(HAS_CC, "hace falta gcc o clang")
class LiveMcuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="livemcu-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def start(self, code: str, target="esp32", **kw) -> LiveMcu:
        mcu = LiveMcu.start(idf_project(self.tmp / "p", code), target, self.tmp / "w", **kw)
        self.addCleanup(mcu.stop)
        return mcu

    def run_until(self, mcu, t_end, step=10e-6, inputs=None, probe=None):
        t, seen = 0.0, []
        while t < t_end - 1e-12:
            t += step
            mcu.advance(t)
            for pin, fn in (inputs or {}).items():
                if pin not in mcu.outputs:
                    mcu.on_input(pin, t, fn(t))
            if probe:
                seen.append((t, mcu.output_voltage(probe, t)))
        return seen

    def sketch(self, code: str) -> LiveMcu:
        (self.tmp / "p").mkdir()
        (self.tmp / "p" / "p.ino").write_text(textwrap.dedent(code), encoding="utf-8")
        mcu = LiveMcu.start(self.tmp / "p", "esp32c6", self.tmp / "w")
        self.addCleanup(mcu.stop)
        return mcu

    def test_arduino_changes_the_frequency_of_analogwrite(self):
        mcu = self.sketch("""
            void setup() {
              analogWriteFrequency(3, 5000);     // antes del primer analogWrite el núcleo real no le hace caso
              analogWrite(2, 64);
              analogWriteFrequency(2, 20000);
              analogWriteResolution(2, 10);
              analogWrite(2, constrain(256.5f, 0, 1023));
            }
            void loop() { delay(1); }
        """)
        self.run_until(mcu, 0.002, step=50e-6)
        high = [mcu.output_voltage("GPIO2", 0.001 + i * 1e-6) > 1.6 for i in range(1000)]
        ups = sum(b and not a for a, b in zip(high, high[1:]))
        self.assertAlmostEqual(ups, 20, delta=1)                     # 20 kHz
        self.assertAlmostEqual(sum(high), 250, delta=20)             # 256 de 1024
        self.assertTrue(any("analogWriteFrequency(3)" in w for w in mcu.warnings()), mcu.warnings())

    def test_arduino_everyday_functions(self):
        mcu = self.sketch("""
            void setup() {
              Serial.begin(115200);
              pinMode(4, INPUT); pinMode(5, OUTPUT); pinMode(6, OUTPUT);
              tone(7, 2000, 5);
              shiftOut(5, 6, MSBFIRST, 0xA5);
              Serial.println(pulseIn(4, HIGH));
              Serial.println(pulseIn(4, HIGH, 1000));
              Serial.println(highByte(0x1234) + (int)sq(3) + (int)degrees(PI));
            }
            void loop() { delay(1); }
        """)
        seen = self.run_until(mcu, 0.02, inputs={"GPIO4": lambda t: 3.3 if 0.002 <= t < 0.0035 else 0.0}, probe="GPIO7")
        self.assertTrue(mcu.flush_serial())
        self.assertEqual([int(line) for line in mcu.serial() if line.strip().isdigit()], [1500, 0, 207])
        self.assertGreater(max(v for t, v in seen if t < 0.005), 3)
        self.assertEqual(max(v for t, v in seen if t > 0.006), 0)    # los 5 ms de tone() se acabaron

    def test_the_output_follows_the_input_while_it_runs(self):
        mcu = self.start(GENERADOR_IDF)
        self.assertEqual(mcu.outputs, {"GPIO2", "GPIO25"})
        self.assertEqual(mcu.pulls, {"GPIO4": "down"})
        seen = self.run_until(mcu, 0.02, inputs={"GPIO4": lambda t: 3.3 if t >= 0.01 else 0.0},
                              probe="GPIO25")
        self.assertIsNone(mcu.error)
        before = {round(v, 3) for t, v in seen if 0.001 < t < 0.0099}
        self.assertEqual(before, {0.0, 3.3})                       # cuadrada
        ramp = [v for t, v in seen if 0.0102 < t < 0.0150]
        self.assertGreater(len({round(v, 3) for v in ramp}), 40)  # rampa: muchos niveles
        self.assertAlmostEqual(mcu.output_voltage("GPIO2", 0.015), 3.3)
        self.assertAlmostEqual(mcu.output_voltage("GPIO2", 0.005), 0.0)
        self.assertTrue(mcu.flush_serial())
        self.assertEqual([l for l in mcu.serial() if l.startswith("modo")], ["modo 0", "modo 1"])

    def test_dac_voltage_follows_the_espressif_formula(self):
        mcu = self.start("""
            #include "driver/dac_oneshot.h"
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            void app_main(void) {
                dac_oneshot_handle_t h;
                dac_oneshot_config_t cfg = {.chan_id = DAC_CHAN_1};
                dac_oneshot_new_channel(&cfg, &h);
                dac_oneshot_output_voltage(h, 51);
                vTaskDelay(1);
                dac_oneshot_output_voltage(h, 255);
            }
        """)
        self.assertIn("GPIO26", mcu.outputs)
        self.assertAlmostEqual(mcu.output_voltage("GPIO26", 0.001), 3.3 * 51 / 255)
        mcu.advance(0.02)
        self.assertAlmostEqual(mcu.output_voltage("GPIO26", 0.02), 3.3)
        # ngspice repite un paso anterior: se contesta sin mover el programa.
        self.assertAlmostEqual(mcu.output_voltage("GPIO26", 0.005), 3.3 * 51 / 255)

    def test_the_dac_only_exists_on_esp32_and_s2(self):
        with self.assertRaises(LiveMcuError) as ctx:
            self.start('#include "driver/dac_oneshot.h"\nvoid app_main(void) {}\n', "esp32c3")
        self.assertIn("DAC", str(ctx.exception))

    def test_arduino_pullup_pwm_edges_and_dacwrite(self):
        sketch = self.tmp / "p"
        sketch.mkdir()
        (sketch / "p.ino").write_text(ARDUINO, encoding="utf-8")
        mcu = LiveMcu.start(sketch, "esp32", self.tmp / "w")
        self.addCleanup(mcu.stop)
        self.assertEqual(mcu.pulls.get("GPIO4"), "up")
        self.run_until(mcu, 0.005, inputs={"GPIO4": lambda t: 3.3}, step=50e-6)
        self.assertIn("GPIO18", mcu.outputs)
        # PWM visto como flancos: 25 % del periodo de 1 ms en alto.
        samples = [mcu.output_voltage("GPIO18", 0.003 + i * 1e-5) for i in range(100)]
        self.assertEqual(sum(1 for v in samples if v > 1.6), 25)
        self.assertAlmostEqual(mcu.output_voltage("GPIO26", 0.005), 3.3 * 200 / 255)
        self.run_until(mcu, 0.002, inputs={"GPIO4": lambda t: 0.0}, step=50e-6)  # no retrocede
        for t in (0.0055, 0.006, 0.0065, 0.007, 0.0075, 0.008):
            mcu.advance(t)
            mcu.on_input("GPIO4", t, 0.0)
        self.assertAlmostEqual(mcu.output_voltage("GPIO26", 0.008), 3.3 * 50 / 255)

    def test_a_program_that_never_yields_cannot_hang_the_simulator(self):
        mcu = self.start("""
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            volatile int x;
            void app_main(void) { vTaskDelay(1); for (;;) x++; }
        """, timeout_s=1.0)
        start = time.monotonic()
        mcu.advance(0.05)
        self.assertLess(time.monotonic() - start, 5)
        self.assertIn("no devolvió el control", mcu.error)
        mcu.advance(0.06)                        # ya detenido: no vuelve a esperar
        self.assertFalse(mcu.alive)

    def test_yield_without_time_and_crashes_end_with_a_clear_message(self):
        mcu = self.start("""
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            void app_main(void) { vTaskDelay(1); for (;;) taskYIELD(); }
        """)
        mcu.advance(0.05)
        self.assertIn("sin dejar pasar el tiempo", mcu.error)
        crash = LiveMcu.start(idf_project(self.tmp / "q", """
            #include "esp_err.h"
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            void app_main(void) { vTaskDelay(2); ESP_ERROR_CHECK(ESP_FAIL); }
        """), "esp32", self.tmp / "w2")
        self.addCleanup(crash.stop)
        crash.advance(0.05)
        self.assertIn("ESP_ERROR_CHECK", crash.error)

    def test_speed_meets_the_goal(self):
        """Meta del encargo: 10 ms simulados por segundo real con pasos de 10 µs."""
        mcu = self.start(GENERADOR_IDF)
        start = time.perf_counter()
        self.run_until(mcu, 0.010, inputs={"GPIO4": lambda t: 3.3 if t > 0.005 else 0.0},
                       probe="GPIO25")
        self.assertLess(time.perf_counter() - start, 1.0)

    def high_fraction(self, mcu, pin, t0, period, n=200):
        return sum(1 for i in range(n) if mcu.output_voltage(pin, t0 + i * period / n) > 1.6) / n

    def test_ledc_hpoint_invert_pause_and_fade(self):
        mcu = self.start("""
            #include "driver/ledc.h"
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            void app_main(void) {
                ledc_timer_config_t t = {.speed_mode = LEDC_LOW_SPEED_MODE, .timer_num = LEDC_TIMER_0,
                                         .duty_resolution = LEDC_TIMER_10_BIT, .freq_hz = 1000};
                ledc_timer_config(&t);
                ledc_channel_config_t a = {.gpio_num = 18, .speed_mode = LEDC_LOW_SPEED_MODE,
                                           .channel = LEDC_CHANNEL_0, .timer_sel = LEDC_TIMER_0,
                                           .duty = 256, .hpoint = 512};
                ledc_channel_config(&a);
                ledc_channel_config_t b = {.gpio_num = 19, .speed_mode = LEDC_LOW_SPEED_MODE,
                                           .channel = LEDC_CHANNEL_1, .timer_sel = LEDC_TIMER_0,
                                           .duty = 256, .flags.output_invert = 1};
                ledc_channel_config(&b);
                vTaskDelay(pdMS_TO_TICKS(10));
                ledc_timer_pause(LEDC_LOW_SPEED_MODE, LEDC_TIMER_0);
                vTaskDelay(pdMS_TO_TICKS(10));
                ledc_timer_resume(LEDC_LOW_SPEED_MODE, LEDC_TIMER_0);
                vTaskDelay(pdMS_TO_TICKS(10));
                ledc_fade_func_install(0);
                ledc_set_fade_time_and_start(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0, 1024, 100,
                                             LEDC_FADE_WAIT_DONE);
                printf("fin del fundido %u\\n", (unsigned)ledc_get_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0));
            }
        """)
        mcu.advance(0.005)
        # hpoint a mitad de periodo: alto de 0,5 a 0,75 ms dentro de cada milisegundo.
        self.assertGreater(mcu.output_voltage("GPIO18", 0.0046), 1.6)
        self.assertLess(mcu.output_voltage("GPIO18", 0.0042), 1.6)
        self.assertAlmostEqual(self.high_fraction(mcu, "GPIO18", 0.003, 1e-3), 0.25, delta=0.01)
        self.assertAlmostEqual(self.high_fraction(mcu, "GPIO19", 0.003, 1e-3), 0.75, delta=0.01)
        mcu.advance(0.015)
        paused = {mcu.output_voltage("GPIO18", 0.012 + i * 1e-4) for i in range(60)}
        self.assertEqual(len(paused), 1)                      # quieto mientras está en pausa
        mcu.advance(0.025)
        self.assertAlmostEqual(self.high_fraction(mcu, "GPIO18", 0.023, 1e-3), 0.25, delta=0.01)
        mcu.advance(0.08)
        middle = self.high_fraction(mcu, "GPIO18", 0.078, 1e-3)
        self.assertGreater(middle, 0.4)
        self.assertLess(middle, 0.9)
        mcu.advance(0.2)
        self.assertTrue(mcu.flush_serial())
        self.assertIn("fin del fundido 1024", mcu.serial())
        self.assertAlmostEqual(self.high_fraction(mcu, "GPIO18", 0.15, 1e-3), 1.0)

    def test_arduino_note_and_fade_with_interrupt(self):
        sketch = self.tmp / "nota"
        sketch.mkdir()
        (sketch / "nota.ino").write_text("""
            volatile bool done;
            void ARDUINO_ISR_ATTR finished() { done = true; }
            void setup() {
              Serial.begin(115200);
              ledcAttach(21, 1000, 8);
              Serial.printf("la4 %u\\n", ledcWriteNote(21, NOTE_A, 4));
              ledcAttach(22, 5000, 8);
              ledcFadeWithInterrupt(22, 0, 255, 50, finished);
            }
            void loop() { if (done) { Serial.println("fundido listo"); done = false; } delay(5); }
        """, encoding="utf-8")
        mcu = LiveMcu.start(sketch, "esp32", self.tmp / "wn")
        self.addCleanup(mcu.stop)
        mcu.advance(0.1)
        self.assertTrue(mcu.flush_serial())
        serial = mcu.serial()
        self.assertIn("la4 440", serial)
        self.assertIn("fundido listo", serial)
        self.assertAlmostEqual(self.high_fraction(mcu, "GPIO21", 0.08, 1 / 440), 0.5, delta=0.02)
        self.assertAlmostEqual(self.high_fraction(mcu, "GPIO22", 0.09, 2e-4), 1.0)

    def test_serial_input_reaches_arduino_and_the_uart_driver(self):
        sketch = self.tmp / "eco"
        sketch.mkdir()
        (sketch / "eco.ino").write_text("""
            void setup() { Serial.begin(115200); Serial.setTimeout(50); }
            void loop() {
              if (Serial.available()) {
                if (Serial.peek() == '#') { Serial.read(); Serial.printf("numero %ld\\n", Serial.parseInt()); }
                else { char b[64]; size_t n = Serial.readBytesUntil('\\n', b, sizeof b - 1); b[n] = 0;
                       Serial.printf("eco [%s]\\n", b); }
              }
              delay(1);
            }
        """, encoding="utf-8")
        mcu = LiveMcu.start(sketch, "esp32", self.tmp / "we")
        self.addCleanup(mcu.stop)
        mcu.advance(0.01)
        mcu.write_serial("hola mundo\n")
        mcu.advance(0.02)
        mcu.write_serial("#-42\n")
        mcu.advance(0.2)
        self.assertTrue(mcu.flush_serial())
        serial = mcu.serial()
        self.assertIn("eco [hola mundo]", serial)
        self.assertIn("numero -42", serial)

        idf = self.start("""
            #include <stdio.h>
            #include "driver/uart.h"
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            void app_main(void) {
                uart_driver_install(UART_NUM_0, 256, 0, 0, NULL, 0);
                printf("getchar %d\\n", getchar());     /* no se come las órdenes */
                uint8_t buf[16];
                int n = uart_read_bytes(UART_NUM_0, buf, 3, pdMS_TO_TICKS(500));
                printf("leidos %d en %lld ms: %.*s\\n", n, (long long)(xTaskGetTickCount() * 10),
                       n, buf);
                n = uart_read_bytes(UART_NUM_0, buf, 3, pdMS_TO_TICKS(30));
                printf("sin datos %d\\n", n);
            }
        """)
        idf.advance(0.1)
        idf.write_serial("abcdef")
        idf.advance(0.5)
        self.assertTrue(idf.flush_serial())
        out = idf.serial()
        self.assertIn("getchar -1", out)
        self.assertIn("leidos 3 en 100 ms: abc", out)
        self.assertIn("sin datos 3", out)          # quedaban "def" en el búfer

    def test_it_can_take_the_place_of_the_fake_mcu(self):
        for name in ("advance", "output_voltage", "on_input", "serial", "stop", "warnings"):
            self.assertTrue(callable(getattr(LiveMcu, name)))
        mcu = self.start("void app_main(void) {}\n")
        self.assertEqual((mcu.vdd, mcu.outputs), (3.3, set()))
        self.assertIn("no es el código máquina", mcu.note.lower())
        mcu.advance(1.0)                         # sin tareas: no hay nada que correr
        self.assertLessEqual(mcu.trips, 1)


if __name__ == "__main__":
    unittest.main()
