"""Ejemplo del generador (firmware/ejemplos/generador) en el ESP32 vivo: las tres ondas."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from firmware import zigcc  # noqa: E402

from firmware.live_mcu import LiveMcu  # noqa: E402

# Con gcc o clang, o con el Zig que el simulador baja la primera vez (Windows).
HAS_CC = bool((shutil.which("gcc") or shutil.which("clang")) and
              (shutil.which("g++") or shutil.which("clang++"))) or zigcc.installed_zig() is not None
EJEMPLO = ROOT / "firmware" / "ejemplos" / "generador"
STEP = 10e-6


@unittest.skipUnless(HAS_CC, "hace falta gcc o clang")
class GeneradorTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="generador-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.mcu = LiveMcu.start(EJEMPLO, "esp32", tmp / "w")
        self.addCleanup(self.mcu.stop)
        self.t = 0.0

    def run_for(self, seconds, mode_v, pot_v):
        samples = []
        end = self.t + seconds
        while self.t < end - 1e-12:
            self.t += STEP
            self.mcu.advance(self.t)
            self.mcu.on_input("GPIO4", self.t, mode_v)
            self.mcu.on_input("GPIO34", self.t, pot_v)
            samples.append(self.mcu.output_voltage("GPIO25", self.t))
        self.assertIsNone(self.mcu.error)
        return samples

    @staticmethod
    def rising_edges(samples, level=1.65):
        return sum(1 for a, b in zip(samples, samples[1:]) if a < level <= b)

    def test_square_with_the_input_at_0(self):
        self.run_for(0.03, 0.0, 0.0)                 # arranque y primera lectura del ADC
        wave = self.run_for(0.1, 0.0, 0.0)
        self.assertEqual({round(v, 2) for v in wave}, {0.0, 3.3})
        self.assertIn(self.rising_edges(wave), (4, 5, 6))   # 50 Hz en 100 ms
        self.assertTrue(self.mcu.flush_serial())
        self.assertIn("Modo: cuadrada", self.mcu.serial())

    def test_triangle_with_the_input_at_1(self):
        self.run_for(0.03, 3.3, 0.0)
        wave = self.run_for(0.04, 3.3, 0.0)          # dos periodos de 50 Hz
        self.assertGreater(len({round(v, 2) for v in wave}), 80)
        # Sube y baja de a poco: ninguna muestra salta más de un 5 % del rango.
        steps = [abs(b - a) for a, b in zip(wave, wave[1:])]
        self.assertLess(max(steps), 0.05 * 3.3)
        self.assertGreater(max(wave), 3.2)
        self.assertLess(min(wave), 0.1)

    def test_the_adc_sets_the_frequency_and_the_mode_changes_at_once(self):
        self.run_for(0.03, 0.0, 3.3)
        fast = self.run_for(0.1, 0.0, 3.3)
        self.assertIn(self.rising_edges(fast), range(48, 53))   # 500 Hz en 100 ms
        self.assertTrue(self.mcu.flush_serial())
        serial = self.mcu.serial()
        self.assertIn("Frecuencia: 500 Hz", serial)
        # Cambiar la entrada a 1 cambia la onda en el siguiente paso de 100 µs.
        after = self.run_for(0.002, 3.3, 3.3)
        self.assertGreater(len({round(v, 2) for v in after[20:]}), 5)
        self.assertTrue(self.mcu.flush_serial())
        self.assertIn("Modo: triangular", self.mcu.serial())


if __name__ == "__main__":
    unittest.main()
