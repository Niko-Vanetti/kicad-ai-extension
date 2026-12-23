"""Compilador Zig para el simulador propio en PCs sin gcc ni clang (firmware/zigcc.py)."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import sys
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from firmware import zigcc  # noqa: E402
from firmware.backends.base import SimRun, SimulationError  # noqa: E402
from firmware.backends.host import HostBackend  # noqa: E402
from firmware.targets import get_target  # noqa: E402
from firmware.toolchain import ToolStatus  # noqa: E402


def fake_wheel() -> bytes:
    buf = io.BytesIO()
    exe = "zig.exe" if os.name == "nt" else "zig"
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"ziglang/{exe}", "#!/bin/sh\necho zig\n")
        zf.writestr("ziglang/lib/README", "")
    return buf.getvalue()


class ZigInstallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="zig-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.data = fake_wheel()
        self.key = ("prueba", "x")
        zigcc.WHEELS[self.key] = ("aa/bb/ziglang-prueba.whl", hashlib.sha256(self.data).hexdigest())
        self.addCleanup(zigcc.WHEELS.pop, self.key)
        self.fetched = []

    def fetch(self, url, dest):
        self.fetched.append(url)
        dest.write_bytes(self.data)

    def test_installs_once_and_checks_the_sum(self):
        exe = zigcc.install_zig(self.root, self.key, self.fetch)
        self.assertTrue(exe.is_file())
        self.assertEqual(exe, zigcc.installed_zig(self.root))
        self.assertTrue(self.fetched[0].startswith("https://files.pythonhosted.org/packages/"))
        zigcc.install_zig(self.root, self.key, self.fetch)
        self.assertEqual(len(self.fetched), 1)              # ya estaba: no vuelve a bajar

    def test_a_wrong_download_installs_nothing(self):
        self.data = b"otra cosa"
        with self.assertRaises(zigcc.ZigError) as ctx:
            zigcc.install_zig(self.root, self.key, self.fetch)
        self.assertIn("no coincide", str(ctx.exception))
        self.assertIsNone(zigcc.installed_zig(self.root))

    def test_every_pinned_wheel_has_a_sum(self):
        for key, (rel, sha) in zigcc.WHEELS.items():
            if key == self.key:
                continue
            self.assertIn(zigcc.ZIG_VERSION, rel)
            self.assertRegex(sha, r"^[0-9a-f]{64}$")
        self.assertIn(("win32", "amd64"), zigcc.WHEELS)

    def test_zig_gets_its_subcommand(self):
        self.assertEqual(zigcc.compiler_commands("/x/zig", "/x/zig"),
                         (["/x/zig", "cc"], ["/x/zig", "c++"]))
        self.assertEqual(zigcc.compiler_commands("gcc", "g++"), (["gcc"], ["g++"]))


@unittest.skipUnless(zigcc.installed_zig(), "Zig no está instalado en ~/.kicad-ai/tools")
class ZigBuildTests(unittest.TestCase):
    """Con Zig ya instalado: el simulador compila sin gcc, también para Windows."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="zigbuild-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        main = self.tmp / "p" / "main"
        main.mkdir(parents=True)
        (main / "main.c").write_text(textwrap.dedent("""
            #include <stdio.h>
            #include "driver/gpio.h"
            #include "driver/dac_oneshot.h"
            #include "freertos/FreeRTOS.h"
            #include "freertos/task.h"
            void app_main(void) {
                gpio_set_direction(2, GPIO_MODE_OUTPUT);
                for (int i = 0; i < 3; i++) { gpio_set_level(2, i & 1); vTaskDelay(1); }
                printf("fin\\n");
            }
        """), encoding="utf-8")

    def build(self, backend):
        sim = SimRun(target=get_target("esp32"), workdir=self.tmp / "w", project=self.tmp / "p")
        return backend.compile(sim, ToolStatus())

    def test_cross_compiles_for_windows(self):
        exe = self.build(HostBackend(cross_target="x86_64-windows-gnu"))
        self.assertEqual(exe.suffix, ".exe")
        self.assertEqual(exe.read_bytes()[:2], b"MZ")        # ejecutable de Windows

    def test_native_build_without_gcc_runs(self):
        backend = HostBackend()
        sim = SimRun(target=get_target("esp32"), workdir=self.tmp / "w", project=self.tmp / "p",
                     timeout_ms=100)
        result = backend.run(sim, ToolStatus())
        self.assertIn("fin", result.serial)

    def test_without_zig_allowed_it_says_what_is_missing(self):
        with self.assertRaises(SimulationError):
            self.build(HostBackend(allow_zig=False))


if __name__ == "__main__":
    unittest.main()
