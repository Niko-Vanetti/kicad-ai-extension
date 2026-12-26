"""La IA escribe el programa del ESP32 y enciende la simulación (kicad_ai/firmware_code.py)."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.zigcc import installed_zig  # noqa: E402
from kicad_ai.draw.link import EditorLink  # noqa: E402
from kicad_ai.firmware_code import FirmwareCode  # noqa: E402
from kicad_ai.sim.live_firmware import chip_in  # noqa: E402
from kicad_ai.sim.tools import on_screen  # noqa: E402
from kicad_ai.tools import build_tools  # noqa: E402

HAS_CC = installed_zig() is not None or bool(shutil.which("gcc") and shutil.which("g++"))
BLINK = "void setup() { pinMode(2, OUTPUT); }\nvoid loop() { digitalWrite(2, 1); delay(1); }\n"


class CodeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="kicad_ai_cod_"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.sheet = self.root / "placa.kicad_sch"
        self.sheet.write_text('(kicad_sch (symbol (lib_id "RF_Module:ESP32-S3-WROOM-1")))',
                              encoding="utf-8")
        self.code = FirmwareCode(lambda: str(self.sheet))
        self.check = mock.patch.object(FirmwareCode, "check", return_value={"compiles": True})

    def test_writes_only_in_the_firmware_folder(self):
        with self.check:
            out = self.code.write([{"name": "firmware.ino", "content": BLINK}])
        self.assertEqual(out["written"], ["firmware.ino"])
        self.assertEqual((self.root / "firmware" / "firmware.ino").read_text("utf-8"), BLINK)
        for bad in ("../fuera.ino", "C:/x.ino", "/etc/x.c", "a.exe", "main/../../x.c", ""):
            with self.assertRaises(ValueError):
                self.code.write([{"name": bad, "content": ""}])
        self.assertEqual({p.name for p in self.root.iterdir()}, {"placa.kicad_sch", "firmware"})

    def test_does_not_step_on_what_the_person_wrote(self):
        with self.check:
            self.code.write([{"name": "firmware.ino", "content": BLINK}])
            self.code.write([{"name": "firmware.ino", "content": BLINK + "// 2\n"}])
            mine = self.root / "firmware" / "firmware.ino"
            mine.write_bytes(b"// de la persona\n")
            with self.assertRaisesRegex(ValueError, "firmware_read_code"):
                self.code.write([{"name": "firmware.ino", "content": BLINK}])
            self.assertEqual(self.code.read()["files"][0]["content"], "// de la persona\n")
            self.code.write([{"name": "firmware.ino", "content": BLINK}])

    def test_needs_a_saved_project_and_a_whole_one(self):
        with self.assertRaisesRegex(ValueError, "guardado"):
            FirmwareCode(lambda: "").read()
        with self.assertRaisesRegex(ValueError, "CMakeLists"):
            self.code.write([{"name": "main/main.c", "content": ""}])

    def test_the_chip_comes_from_the_schematic(self):
        self.assertEqual(chip_in(self.sheet), "esp32s3")
        self.assertEqual(chip_in(ROOT / "ejemplos/generador-esp32/generador.kicad_sch"), "esp32")
        self.assertIsNone(chip_in(self.root / "no.kicad_sch"))

    @unittest.skipUnless(HAS_CC, "hace falta un compilador")
    def test_compiles_and_says_what_failed(self):
        good = self.code.write([{"name": "firmware.ino", "content": BLINK}])
        self.assertTrue(good["compiles"], good)
        bad = self.code.write([{"name": "firmware.ino", "content": BLINK + "int x = nada;\n"}])
        self.assertFalse(bad["compiles"])
        self.assertIn("nada", bad["error"])


class ShowTests(unittest.TestCase):
    def setUp(self):
        self.link = EditorLink()
        self.orders = []

        def send(call, order):
            self.orders.append(order)
            self.link.answer(call, {"ok": True, "symbols": self.symbols})
        self.symbols = [{"ref": "R1", "pins": [{"net": "/SALIDA"}, {"net": "GND"}]},
                        {"ref": "U1", "pins": [{"net": "/SALIDA"}, {"net": "GND"}, {"net": "VCC"}, {"net": ""}]}]
        self.send = send

    def test_sim_show_asks_the_panel(self):
        _specs, run = build_tools(mock.Mock(), editor=self.link, project=lambda: "")
        with self.assertRaisesRegex(ValueError, "Abre el esquema"):
            run("sim_show", {})
        self.link.attach(self.send)
        out = run("sim_show", {"probes": ["SALIDA", "OUT"]})
        self.assertEqual((out["started"], out["no_existen"]), (True, ["OUT"]))
        self.assertEqual(self.orders[-1], {"op": "simulate", "editor": "eeschema", "probes": ["SALIDA"]})
        out = run("sim_show", {"probes": ["i(r1)", "i(U1|salida)", "i(U1)", "i(U9)", "i(U1|OTRA)"]})
        self.assertEqual(self.orders[-1]["probes"], ["i(R1)", "i(U1|/SALIDA)"])
        self.assertEqual(out["no_existen"], ["i(U1)", "i(U9)", "i(U1|OTRA)"])
        self.symbols = []
        with self.assertRaisesRegex(ValueError, "ningún circuito"):
            run("sim_show", {})

    def test_the_open_sheet_is_read_from_the_screen(self):
        with tempfile.TemporaryDirectory() as tmp:
            sheet = Path(tmp) / "a.kicad_sch"
            sheet.write_text("x", encoding="utf-8")
            with mock.patch("kicad_ai.draw.tools.snapshot", return_value="copia") as copy:
                self.assertEqual(on_screen(str(sheet), self.link, lambda: str(sheet), tmp), "copia")
                self.assertEqual(on_screen(str(sheet), self.link, lambda: "", tmp), str(sheet))
                self.assertEqual(copy.call_count, 1)


if __name__ == "__main__":
    unittest.main()
