"""Prueba de punta a punta con las herramientas reales: ESP-IDF compila el control
web, el QEMU con GPIO (con el parche del router) lo corre, y la página se usa
desde la PC por HTTP como lo haría el navegador.

Solo corre con KICAD_AI_REAL_TESTS=1 y con idf.py y libqemu instalados; tarda
unos minutos por variante. Para probar la IP tal cual, añade antes el alias
(en Linux: sudo ip addr add 192.168.1.50/32 dev lo).
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware import FirmwareManager  # noqa: E402
from firmware.network import address_on_this_pc  # noqa: E402

REAL = os.environ.get("KICAD_AI_REAL_TESTS") == "1"


def _press(url: str, value: str) -> str:
    data = urllib.parse.urlencode({"v": value}).encode()
    with urllib.request.urlopen(urllib.request.Request(url + "led", data=data),
                                timeout=15) as resp:      # sigue el 303 a "/"
        return resp.read().decode()


@unittest.skipUnless(REAL, "KICAD_AI_REAL_TESTS=1 para encender la placa de verdad")
class RealWebControlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.fm = FirmwareManager(cls.tmp / "work")
        tools = cls.fm.tools()
        if tools.idf is None or not tools.libqemu:
            raise unittest.SkipTest("Faltan idf.py o libqemu")
        cls.fm.new_project(cls.tmp / "web", "webctl", 2, template="webctl")

    def tearDown(self):
        self.fm.stop_live()

    def _run(self, target: str):
        session = self.fm.start_live(self.tmp / "web", target, wait_s=150)
        status = session.status()
        self.assertEqual(status["wifi"], "conectado", status["serial"][-15:])
        self.assertEqual(status["ip_seen"], "192.168.1.50")
        url = status["urls"][0]
        self.assertIn("LED: apagado", urllib.request.urlopen(url, timeout=15).read().decode())
        for value, word, level in (("1", "encendido", 1), ("0", "apagado", 0)):
            self.assertIn(f"LED: {word}", _press(url, value))
            time.sleep(0.3)
            self.assertEqual(self.fm.live_status(session.id)["pins"].get("2"), level)
        serial = "\n".join(session.serial())
        self.assertIn("WPA2 handshake done", serial)
        self.assertIn("Botón: LED apagado", serial)
        if address_on_this_pc("192.168.1.50"):
            self.assertTrue(status["alias_active"])
            self.assertEqual(url, "http://192.168.1.50/")

    def test_esp32(self):
        self._run("esp32")

    def test_esp32c3(self):
        self._run("esp32c3")

    def test_wrong_password_of_your_router(self):
        session = self.fm.start_live(self.tmp / "web", "esp32", share="local",
                                     router={"password": "otra-clave-distinta"}, wait_s=90)
        status = session.status()
        self.assertTrue(status["wifi"].startswith("contraseña rechazada"), status["serial"][-10:])
        self.assertIsNone(status["ip_seen"])


if __name__ == "__main__":
    unittest.main()
