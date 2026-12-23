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

from firmware.live_mcu import LiveMcu, LiveMcuError  # noqa: E402
from firmware.zigcc import installed_zig  # noqa: E402

HAS_CC = installed_zig() is not None or bool((shutil.which("gcc") or shutil.which("clang")) and
              (shutil.which("g++") or shutil.which("clang++")))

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
