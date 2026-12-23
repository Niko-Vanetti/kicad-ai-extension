"""Caché de compilación del simulador propio: si nada cambió, no se compila nada."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from firmware import zigcc  # noqa: E402

from firmware.backends import host  # noqa: E402
from firmware.backends.base import SimRun, SimulationError  # noqa: E402
from firmware.targets import get_target  # noqa: E402
from firmware.toolchain import detect_tools  # noqa: E402

# Con gcc o clang, o con el Zig que el simulador baja la primera vez (Windows).
HAS_CC = bool((shutil.which("gcc") or shutil.which("clang")) and
              (shutil.which("g++") or shutil.which("clang++"))) or zigcc.installed_zig() is not None


@unittest.skipUnless(HAS_CC, "hace falta gcc o clang")
class CompileCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ksimcache-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.dict(os.environ, {"KICAD_AI_HOME": str(self.tmp / "home")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.project = self.tmp / "p"
        (self.project / "main").mkdir(parents=True)
        (self.project / "main" / "valor.h").write_text("#define VALOR 1\n", encoding="utf-8")
        self.write_main("VALOR")
        self.tools = detect_tools()
        self.calls = []
        real = host.run_streaming

        def counting(cmd, *args, **kwargs):
            self.calls.append(cmd)
            return real(cmd, *args, **kwargs)
        patcher = mock.patch.object(host, "run_streaming", side_effect=counting)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_main(self, expr):
        (self.project / "main" / "main.c").write_text(
            '#include <stdio.h>\n#include "valor.h"\n'
            f'void app_main(void) {{ printf("v=%d\\n", {expr}); }}\n', encoding="utf-8")

    def build(self, target="esp32", n=0):
        self.calls.clear()
        sim = SimRun(target=get_target(target), workdir=self.tmp / f"w{n}", project=self.project)
        return host.HostBackend().compile(sim, self.tools)

    def compiled(self):
        return [c for c in self.calls if "-c" in c]

    def linked(self):
        return [c for c in self.calls if "-c" not in c]

    def test_nothing_changed_means_nothing_runs(self):
        first = self.build(n=1)
        self.assertGreater(len(self.compiled()), 3)
        second = self.build(n=2)
        self.assertEqual(self.calls, [])
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertNotEqual(first, second)                   # cada carpeta tiene su copia

    def test_only_what_changed_is_compiled_again(self):
        self.build(n=1)
        self.write_main("VALOR + 1")
        self.build(n=2)
        self.assertEqual([Path(c[c.index("-c") + 1]).name for c in self.compiled()], ["main.c"])
        self.assertEqual(len(self.linked()), 1)
        (self.project / "main" / "valor.h").write_text("#define VALOR 7\n", encoding="utf-8")
        self.build(n=3)
        self.assertEqual([Path(c[c.index("-c") + 1]).name for c in self.compiled()], ["main.c"])

    def test_another_chip_uses_its_own_objects(self):
        self.build("esp32", n=1)
        self.build("esp32c3", n=2)
        self.assertGreater(len(self.compiled()), 3)

    def test_a_failed_build_leaves_nothing_cached(self):
        self.write_main("NO_EXISTE")
        with self.assertRaises(SimulationError):
            self.build(n=1)
        with self.assertRaises(SimulationError):
            self.build(n=2)
        self.assertEqual([Path(c[c.index("-c") + 1]).name for c in self.compiled()], ["main.c"])


if __name__ == "__main__":
    unittest.main()
