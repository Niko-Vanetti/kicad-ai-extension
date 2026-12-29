"""Grabar una placa física: qué se le dice, cuándo se niega y qué se ve. Sin placa y sin red."""

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from firmware import FirmwareError, FirmwareManager, device, esp_tools, get_target
from firmware.build import BuildError, BuildResult

ID = ["Chip type:          {chip}", "Features: Wi-Fi, BT 5, Embedded PSRAM {ram}MB (AP_3v3)", "Detected flash size: 16MB"]


def said(chip="ESP32-S3 (QFN56) (revision v0.2)", ram=8):
    return lambda cmd, on_line=None, timeout_s=0: (0, [t.format(chip=chip, ram=ram) for t in ID])


class Home(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for patch in (mock.patch.dict(os.environ, {"KICAD_AI_HOME": str(self.root / "home")}),
                      mock.patch.object(esp_tools, "esptool", return_value="esptool")):
            patch.start()
            self.addCleanup(patch.stop)

    def file(self, rel, text="x"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class Talking(Home):
    def test_que_chip_es(self):
        for text, chip in (("ESP32-S3 (QFN56)", "esp32s3"), ("ESP32-D0WD-V3", "esp32"), ("ESP32-C6FH4", "esp32c6"), ("ESP32-C61", ""), ("ESP32-H2", "esp32h2")):
            self.assertEqual(device.identify("COM5", said(text)).id, chip, text)
        self.assertEqual([device.identify("COM5", said(ram=n)).psram for n in (2, 8)], ["quad", "octal"])

    def test_los_fallos_dicen_que_hacer(self):
        for line, want in (("could not open port 'COM5': PermissionError(13)", "Otro programa"), ("Failed to connect to ESP32: Wrong boot mode", "BOOT"),
                           ("could not open port 'COM5': FileNotFoundError", "desenchufó")):
            with self.assertRaisesRegex(BuildError, want):
                device.identify("COM5", lambda *a, **k: (2, [line]))

    def test_graba_cada_pieza_en_su_sitio(self):
        build = BuildResult(self.root, "esp32s3", {0x10000: self.file("app.bin", "a" * 900), 0x0: self.file("boot.bin", "b" * 100)}, "arduino")
        seen, parts = [], []

        def run(cmd, on_line=None, timeout_s=0):
            seen.extend(cmd)
            for at in ("00000000", "00010000", "000101c2"):
                on_line(f"Writing at 0x{at} [====>    ]")
            return 0, []
        device.write("COM5", get_target("esp32s3"), build, parts.append, run)
        self.assertEqual([a for a in seen if a.startswith("0x")], ["0x0", "0x10000"])
        self.assertNotIn("erase-flash", seen)
        self.assertEqual(parts, [0.0, 0.1, 0.55])

    def test_la_velocidad_de_la_consola(self):
        self.file("p/p.ino", "void setup(){ Serial.begin(9600); }")
        self.assertEqual(device.speed_of(self.root / "p"), 9600)
        self.assertEqual(device.speed_of(self.root / "nada"), 115200)

    def test_puertos_en_linux(self):
        self.file("usb/idVendor", "10c4\n")
        self.file("usb/product", "CP2102\n")
        with mock.patch.object(Path, "resolve", lambda p, strict=False: self.root / "usb" / "a" / "b" if p.name == "device" else p):
            (self.root / "tty" / "ttyUSB0").mkdir(parents=True)
            (self.root / "tty" / "ttyS0").mkdir()
            got = device._unix(self.root / "dev", self.root / "tty")
        self.assertEqual([(p.name, p.vid, p.text) for p in got], [("/dev/ttyUSB0", "10C4", "CP2102")])


class Session(Home):
    def begin(self, chip="ESP32-S3", build=None, monitor="import sys;print('hola');sys.stdout.write('listo> ');sys.stdout.flush();print(sys.stdin.readline().upper())"):
        for patch in (mock.patch.object(esp_tools, "install"), mock.patch.object(esp_tools, "options", return_value="fqbn"),
                      mock.patch.object(device, "ports", return_value=[device.Port("COM5", "1A86", "CH340")]),
                      mock.patch.object(device, "identify", return_value=device.identify("COM5", said(chip))),
                      mock.patch.object(esp_tools, "command", return_value=[sys.executable, "-c", monitor]),
                      mock.patch.object(device, "write", side_effect=lambda *a: self.wrote.append(a[0]))):
            patch.start()
            self.addCleanup(patch.stop)
        self.wrote = []
        session = device.DeviceSession(self.root, get_target("esp32s3"), "COM5", build or (lambda *a: "hecho"))
        self.addCleanup(session.stop)
        return session

    def until(self, check):
        end = time.monotonic() + 10
        while not check():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.02)

    def test_graba_y_se_habla_con_ella(self):
        s = self.begin()
        self.until(lambda: s.status()["serial_open"] == "listo> ")
        self.assertEqual((s.status()["serial"], s.status()["serial_total"], s.status()["device"]["stage"]), (["hola"], 1, "Funcionando"))
        s.write("si\n")
        self.until(lambda: "listo> SI" in s.status()["serial"])
        s.stop()
        self.assertFalse(s.running())
        self.assertNotIn("error", s.status())

    def test_no_graba_un_chip_que_no_es_el_del_proyecto(self):
        s = self.begin("ESP32-C3")
        self.until(lambda: not s.running())
        self.assertIn("No grabé nada", s.status()["error"])
        self.assertEqual(self.wrote, [])

    def test_si_no_compila_no_toca_la_placa(self):
        def bad(*_):
            raise BuildError("falta un punto y coma")
        s = self.begin(build=bad)
        self.until(lambda: not s.running())
        self.assertEqual((s.status()["error"], self.wrote), ("falta un punto y coma", []))

    def test_el_puerto_es_de_uno_solo(self):
        first = self.begin()
        self.until(lambda: first.flashed)
        second = device.DeviceSession(self.root, get_target("esp32s3"), "COM5", lambda *a: "hecho")
        self.addCleanup(second.stop)
        self.assertFalse(first.running())

    def test_el_gestor_no_graba_en_un_puerto_vacio(self):
        with mock.patch.object(device, "ports", return_value=[]), self.assertRaisesRegex(FirmwareError, "COM5"):
            FirmwareManager().flash_device(self.root, "esp32s3", "COM5")


class Tools(Home):
    def zip(self, **files):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            for name, text in files.items():
                z.writestr(name.replace("__", "/"), text)
        return data.getvalue()

    def piece(self, data):
        return {"name": "cosa", "url": "u", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "dest": esp_tools.home() / "cosa"}

    def test_se_instala_una_vez_y_no_si_la_descarga_no_es_la_esperada(self):
        data = self.zip(raiz__a="1", raiz__b__c="2")
        piece = self.piece(data)
        with mock.patch.object(esp_tools, "pieces", return_value=[piece]), mock.patch.object(esp_tools, "_configure"):
            with self.assertRaisesRegex(BuildError, "no coincide"):
                esp_tools.install("esp32s3", opener=lambda *a, **k: io.BytesIO(b"otra cosa"))
            self.assertEqual(len(esp_tools.missing("esp32s3")), 1)
            esp_tools.install("esp32s3", opener=lambda *a, **k: io.BytesIO(data))
            self.assertEqual((piece["dest"] / "b" / "c").read_text(), "2")
            esp_tools.install("esp32s3", opener=lambda *a, **k: self.fail("la bajó otra vez"))

    def test_nada_sale_de_su_carpeta(self):
        archive = self.root / "malo.zip"
        archive.write_bytes(self.zip(**{"..__fuera": "x", "a": "y"}))
        with self.assertRaises(BuildError):
            esp_tools._unpack(archive, self.root / "home" / "cosa", lambda: None)

    def test_las_piezas_conocidas_de_cada_chip(self):
        self.assertIn("esp32s3", esp_tools.chips())
        for chip in esp_tools.chips():
            got = esp_tools.pieces(chip)
            self.assertEqual(len(got), 5, chip)
            self.assertTrue(all(len(p["sha256"]) == 64 and p["url"].startswith("https://") for p in got))

    def test_arma_el_sketch_aparte(self):
        self.file("Luz/Luz.ino", "void setup(){}")
        self.file("Luz/extra.h", "int a;")
        sketch, _ = esp_tools.sketch_of(self.root / "Luz")
        self.assertEqual(sorted(p.name for p in sketch.iterdir()), ["Luz.ino", "extra.h"])
        self.assertEqual(sorted(p.name for p in (self.root / "Luz").iterdir()), ["Luz.ino", "extra.h"])

    def test_un_proyecto_idf_y_lo_que_no_se_puede(self):
        self.file("P/main/main.c", "void app_main(void){}")
        sketch, includes = esp_tools.sketch_of(self.root / "P")
        self.assertIn("#define app_main kicad_app_main", (sketch / "src/main/main.c").read_text(encoding="utf-8"))
        self.assertIn(sketch / "src/main", includes)
        self.file("P/main/CMakeLists.txt", 'idf_component_register(EMBED_FILES "web.html")')
        with self.assertRaisesRegex(BuildError, "EMBED_FILES"):
            esp_tools.sketch_of(self.root / "P")


if __name__ == "__main__":
    unittest.main()
