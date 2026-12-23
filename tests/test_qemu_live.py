"""QEMU con GPIO en vivo: el proceso de qemu_gpio_worker.py habla el protocolo de LiveMcu.

No hay libqemu de verdad en las pruebas: una biblioteca falsa hace de QEMU con su reloj
virtual, sus temporizadores y un "firmware" mínimo. Comprueba el lado de Python (paradas,
entradas a tiempo, consola a la velocidad de la UART, ADC); que el QEMU real se pare igual
hay que verlo con la biblioteca compilada del fork.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from firmware import zigcc
from firmware.live_mcu import LiveMcu, LiveMcuError
from firmware.qemu_gpio_worker import adc_raw
from firmware.targets import get_target
from firmware.toolchain import ToolStatus

CC = shutil.which("gcc") or shutil.which("clang")
HAS_CC = CC is not None or zigcc.installed_zig() is not None

# Imita lo que usa el modo en vivo: struct QEMUTimer (include/qemu/timer.h), el reloj
# virtual y las funciones qemu_picsimlab_* del fork. El "firmware": GPIO2 cambia cada
# 1 ms; GPIO3 copia la entrada GPIO9; la consola devuelve en mayúsculas cada línea que
# recibe; cada lectura nueva del ADC se escribe por la consola.
FAKE_LIVE_QEMU = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif
typedef struct {
  void (*write_pin)(int, int); void (*dir_pin)(int, int);
  int (*i2c)(const uint8_t, const uint8_t, const uint16_t);
  uint8_t (*spi)(const uint8_t, const uint16_t);
  void (*uart_tx)(const uint8_t, const uint8_t); const short *pinmap;
  void (*rmt)(const uint8_t, const uint32_t, const uint32_t);
} callbacks_t;
typedef void timer_cb(void *);
typedef struct QEMUTimer {
  int64_t expire_time; void *timer_list; timer_cb *cb; void *opaque; void *next;
  int attributes; int scale;
} QEMUTimer;
static callbacks_t cb; static int64_t clk; static QEMUTimer *timers[4]; static int ntimers;
static int in9 = -1, out3 = -1, adc_seen[32], adc_val[32];
static char rx[256]; static int nrx;
static int slot_of(int g) { for (int i = 1; i <= cb.pinmap[0]; i++) if (cb.pinmap[i] == g) return i; return 0; }
EXPORT void qemu_picsimlab_register_callbacks(void *a) { cb = *(callbacks_t *)a; }
EXPORT void qemu_picsimlab_set_pin(int slot, int v) { if (slot == slot_of(9)) in9 = v; }
EXPORT void qemu_picsimlab_set_apin(int c, int v) { adc_val[c] = v; adc_seen[c] = 1; }
EXPORT void qemu_picsimlab_uart_receive(const int id, const uint8_t *buf, int size) {
  (void)id; for (int i = 0; i < size && nrx < 255; i++) rx[nrx++] = (char)buf[i];
}
EXPORT int64_t qemu_clock_get_ns(int type) { return type == 1 ? clk : 0; }
EXPORT void qemu_init(int argc, char **argv) { (void)argc; (void)argv; }
#ifndef NO_TIMER
EXPORT void timer_init_full(QEMUTimer *ts, void *tlg, int type, int scale, int attr,
                            timer_cb *f, void *opaque) {
  (void)tlg; (void)type; ts->expire_time = -1; ts->cb = f; ts->opaque = opaque;
  ts->scale = scale; ts->attributes = attr; timers[ntimers++] = ts;
}
EXPORT void timer_mod_ns(QEMUTimer *ts, int64_t t) { ts->expire_time = t; }
#endif
static void say(const char *s) { for (; *s; s++) cb.uart_tx(0, (uint8_t)*s); }
static void step(void) {
  if (clk % 1000000 == 0) cb.write_pin(slot_of(2), (int)((clk / 1000000) & 1));
  if (in9 >= 0 && in9 != out3) { out3 = in9; cb.write_pin(slot_of(3), out3); }
  for (int i = 0; i < nrx; i++) if (rx[i] == '\n') {
    char line[260]; int n = 0;
    for (int j = 0; j <= i; j++) line[n++] = (rx[j] >= 'a' && rx[j] <= 'z') ? rx[j] - 32 : rx[j];
    line[n] = 0; say(line); memmove(rx, rx + i + 1, nrx - i - 1); nrx -= i + 1; break;
  }
  for (int c = 0; c < 32; c++) if (adc_seen[c]) {
    char m[40]; snprintf(m, sizeof m, "adc %d %d\n", c, adc_val[c]); say(m); adc_seen[c] = 0;
  }
}
EXPORT int qemu_main_loop(void) {
  say("ESP-ROM:fake\n");
  cb.dir_pin(-1, 0); cb.dir_pin(slot_of(2), 1); cb.dir_pin(slot_of(3), 1);
  out3 = 0; cb.write_pin(slot_of(3), 0); cb.write_pin(slot_of(2), 0);
  for (;;) {
    int64_t next = clk + 10000;                  /* una "instrucción" cada 10 us */
    for (int i = 0; i < ntimers; i++) {
      QEMUTimer *t = timers[i];
      if (t->expire_time >= 0 && t->expire_time <= clk) {
        t->expire_time = -1; t->cb(t->opaque); i = -1; continue;
      }
    }
    for (int i = 0; i < ntimers; i++)
      if (timers[i]->expire_time >= 0 && timers[i]->expire_time < next) next = timers[i]->expire_time;
    if (next > clk && next % 10000 && (clk / 10000 != next / 10000)) next = (clk / 10000 + 1) * 10000;
    if (next == clk) next = clk + 1;
    int on_step = (next % 10000) == 0;
    clk = next;
    if (on_step) step();
  }
  return 0;
}
"""


def build_fake(tmp: Path, name: str, no_timer: bool = False) -> Path:
    src = tmp / "fake_live_qemu.c"
    src.write_text(FAKE_LIVE_QEMU, encoding="utf-8")
    lib = tmp / (name + (".dll" if sys.platform == "win32" else ".so"))
    extra = ["-DNO_TIMER"] if no_timer else []
    if CC:
        cmd = [CC, "-shared", "-fPIC", "-O1", *extra, "-o", str(lib), str(src)]
    else:
        cmd = [str(zigcc.installed_zig()), "cc", "-shared", "-O1", *extra, "-o", str(lib), str(src)]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)
    return lib


class AdcRawTests(unittest.TestCase):
    def test_formula_12db(self):
        # Vdata = 4400 mV * data / 4095 (Vref 1100 mV, k = 0,25)
        self.assertEqual(adc_raw(0), 0)
        self.assertEqual(adc_raw(1650), 1536)
        self.assertEqual(adc_raw(4400), 4095)
        self.assertEqual(adc_raw(9999), 4095)


@unittest.skipUnless(HAS_CC, "hace falta gcc, clang o Zig para la biblioteca falsa")
class QemuLiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)        # después de parar el proceso: Windows no borra su carpeta antes
        self.tmp = Path(tmp.name)
        self.image = self.tmp / "flash.bin"
        self.image.write_bytes(b"\xff" * 16)

    def start(self, target="esp32", **kw):
        tgt = get_target(target)
        lib = build_fake(self.tmp, tgt.qemu_gpio["lib"], **kw)
        tools = ToolStatus(libqemu={tgt.qemu_gpio["lib"]: str(lib)})
        mcu = LiveMcu.start_qemu(self.image, tgt, self.tmp / "work", tools=tools)
        self.addCleanup(mcu.stop)
        return mcu

    def test_pins_follow_virtual_time(self):
        mcu = self.start()
        self.assertIn("QEMU", mcu.note)
        mcu.advance(0.0045)
        self.assertIsNone(mcu.error)
        self.assertIn("GPIO2", mcu.outputs)
        # Cambia en cada milisegundo: 0 en [0, 1), 1 en [1, 2), 0 en [2, 3)...
        self.assertEqual(mcu.output_voltage("GPIO2", 0.0005), 0.0)
        self.assertAlmostEqual(mcu.output_voltage("GPIO2", 0.0015), 3.3)
        self.assertEqual(mcu.output_voltage("GPIO2", 0.0025), 0.0)
        self.assertAlmostEqual(mcu.output_voltage("GPIO2", 0.0035), 3.3)
        # No corrió de más: el cambio de t = 5 ms todavía no está.
        self.assertAlmostEqual(mcu.output_voltage("GPIO2", 0.0049), 0.0)

    def test_input_arrives_at_its_time(self):
        mcu = self.start()
        mcu.advance(0.002)
        mcu.on_input("GPIO9", 0.002, 3.3)
        mcu.advance(0.003)
        self.assertIn("GPIO3", mcu.outputs)
        # El "firmware" copia la entrada en su siguiente paso (10 us después).
        self.assertEqual(mcu.output_voltage("GPIO3", 0.00200), 0.0)
        self.assertAlmostEqual(mcu.output_voltage("GPIO3", 0.00202), 3.3)
        mcu.on_input("GPIO9", 0.0031, 0.2)
        mcu.advance(0.004)
        self.assertEqual(mcu.output_voltage("GPIO3", 0.0032), 0.0)
        self.assertIsNone(mcu.error)

    def test_serial_paced_like_uart(self):
        mcu = self.start()
        mcu.advance(0.001)
        self.assertTrue(mcu.flush_serial())
        self.assertIn("ESP-ROM:fake", mcu.serial())
        mcu.write_serial("hola\n")
        # 5 bytes a 115200 baudios: unos 434 us. A los 200 us aún no llegó la línea.
        mcu.advance(0.0012)
        self.assertTrue(mcu.flush_serial())
        self.assertEqual(mcu.serial(), [])
        mcu.advance(0.002)
        self.assertTrue(mcu.flush_serial())
        self.assertEqual(mcu.serial(), ["HOLA"])

    def test_adc_channel_and_code(self):
        mcu = self.start()
        mcu.advance(0.001)
        mcu.on_input("GPIO34", 0.001, 1.65)     # ADC1 canal 6 del ESP32
        mcu.on_input("GPIO27", 0.001, 3.3)      # ADC2 canal 7: casilla 8 + 7
        mcu.advance(0.0011)
        mcu.advance(0.0012)
        self.assertTrue(mcu.flush_serial())
        lines = mcu.serial()
        self.assertIn("adc 6 1536", lines)
        self.assertIn("adc 15 3071", lines)
        self.assertTrue(any("12 dB" in w for w in mcu.warnings()))

    def test_c3_adc2_is_not_mixed(self):
        mcu = self.start("esp32c3")
        mcu.advance(0.001)
        mcu.on_input("GPIO5", 0.001, 1.0)       # ADC2 del C3: el modelo lo mezcla, no se usa
        mcu.advance(0.0011)
        mcu.advance(0.0012)
        self.assertTrue(mcu.flush_serial())
        self.assertFalse([l for l in mcu.serial() if l.startswith("adc")])
        self.assertTrue(any("ADC2" in w for w in mcu.warnings()))

    def test_stop_ends_process(self):
        mcu = self.start()
        mcu.advance(0.001)
        proc = mcu._proc
        mcu.stop()
        self.assertIsNotNone(proc.poll())
        self.assertFalse(mcu.alive)

    def test_library_without_timer_explains(self):
        with self.assertRaises(LiveMcuError) as ctx:
            self.start(no_timer=True)
        self.assertIn("pausar el reloj virtual", str(ctx.exception))

    def test_missing_library(self):
        with self.assertRaises(LiveMcuError) as ctx:
            LiveMcu.start_qemu(self.image, "esp32", self.tmp / "w", tools=ToolStatus())
        self.assertIn("libqemu-xtensa", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
