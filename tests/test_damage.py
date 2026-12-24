"""Pruebas de las fichas de los chips y de las piezas que se queman."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai import fichas, problems  # noqa: E402
from kicad_ai.sim import damage, live, panel  # noqa: E402
from kicad_ai.sim.board import Board, Pad, Part as BoardPart  # noqa: E402
from kicad_ai.sim.circuit import Circuit  # noqa: E402
from kicad_ai.sim.engine import find_library  # noqa: E402
from kicad_ai.sim.schematic import Component, Pin  # noqa: E402
from kicad_ai.sim.session import SimSession  # noqa: E402

needs_library = unittest.skipUnless(find_library(), "falta la biblioteca de ngspice")
S3 = json.loads((fichas.BUNDLED / "esp32-s3.json").read_text(encoding="utf-8"))
BUNDLED = list(fichas._read(fichas.BUNDLED, True).values())


def part(ref, value, symbol, pins, **more) -> Component:
    return Component(ref, value, part=symbol, pins={
        n: Pin(n, function, "passive", net) for n, (function, net) in pins.items()}, **more)


def esp(net: str, symbol: str = "ESP32-S3-WROOM-1") -> Component:
    return part("U1", symbol, symbol, {"2": ("3V3", net), "1": ("GND_1", "GND")})


class FichaTests(unittest.TestCase):
    def test_every_published_ficha_is_valid(self):
        paths = list(fichas.BUNDLED.glob("*.json"))
        self.assertGreater(len(paths), 15)
        for path in paths:
            with self.subTest(path.name):
                ficha = fichas.parse(json.loads(path.read_text(encoding="utf-8")))
                self.assertEqual(ficha.id, path.stem)

    def test_each_part_gets_its_own_ficha(self):
        for name, wanted in {"ESP32-S3-WROOM-1": "esp32-s3", "ESP32-WROOM-32E": "esp32",
                             "ESP32-C6-MINI-1": "esp32-c6", "ESP32-C61-WROOM-1": None,
                             "ESP32-CAM": "esp32", "ESP32-D0WD-V3": "esp32", "ESP32-H4": None,
                             "ATmega328P-AU": "atmega328p", "LM7805_TO220": "ua78xx",
                             "NE555P": "ne555", "R": None, "": None}.items():
            with self.subTest(name):
                found = fichas.find([name], BUNDLED)
                self.assertEqual(found and found.id, wanted)

    def refuse(self, change, words):
        data = copy.deepcopy(S3)
        change(data)
        with self.assertRaisesRegex(fichas.FichaError, words):
            fichas.parse(data)

    def test_a_wrong_number_does_not_get_in(self):
        self.refuse(lambda d: d["rails"][0].update(max_v=5.0), "no dice 5 V")
        self.refuse(lambda d: d["rails"][0].update(min_v=3.6, top_v=3.0), "orden")
        self.refuse(lambda d: d["rails"][0].update(max_v="3.6"), "tensión")
        self.refuse(lambda d: d["rails"][0].pop("max_source"), "página")
        self.refuse(lambda d: d["datasheet"].update(url="https://foro.example/esp32.pdf"),
                    "fabricante")
        self.refuse(lambda d: d["datasheet"].update(url="https://espressif.com.malo.net/a.pdf"),
                    "fabricante")
        self.refuse(lambda d: d.update(parts=["R"]), "parts")
        self.refuse(lambda d: d.update(run="rm"), "no existen")

    def test_the_quote_must_be_in_the_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "s3.pdf"
            pdf.write_bytes(b"pdf")
            data = copy.deepcopy(S3)
            data["datasheet"]["sha256"] = hashlib.sha256(b"pdf").hexdigest()
            with mock.patch("kicad_ai.layout.rules.quote_in_pdf", return_value=True):
                self.assertEqual(fichas.check_against_pdf(data, pdf).id, "esp32-s3")
            with mock.patch("kicad_ai.layout.rules.quote_in_pdf", return_value=False), \
                    self.assertRaisesRegex(fichas.FichaError, "no dice"):
                fichas.check_against_pdf(data, pdf)
            with self.assertRaisesRegex(fichas.FichaError, "no es el mismo"):
                fichas.check_against_pdf(S3, pdf)

    def test_what_others_publish_arrives_and_a_broken_one_does_not(self):
        good = fichas.to_json({**S3, "id": "xyz1234", "parts": ["XYZ1234"]}).encode()
        bad = fichas.to_json({**S3, "id": "malo", "rails": []}).encode()
        files = {"xyz1234.json": good, "malo.json": bad}

        def get(url, _limit):
            if url.startswith("https://api.github.com/"):
                return json.dumps([{"name": n, "sha": fichas._blob(d)} for n, d in files.items()]
                                  + [{"name": "../fuera.json", "sha": "x"}]).encode()
            return files[url.rsplit("/", 1)[1]]

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fichas, "_home", lambda: Path(tmp)):
            self.assertEqual(fichas.refresh(get), 1)
            self.assertEqual(fichas.refresh(get), 0)            # una vez al día
            self.assertEqual(fichas.find(["XYZ1234"], fichas.load()).id, "xyz1234")
            files.pop("xyz1234.json")                          # la retiraron
            fichas.refresh(get, force=True)
            self.assertIsNone(fichas.find(["XYZ1234"], fichas.load()))

    def test_the_link_to_publish_carries_the_ficha_and_no_key(self):
        link = fichas.publish_link(S3)
        self.assertTrue(link.startswith("https://github.com/Niko-Vanetti/kicad-ai-extension/new/main/"))
        self.assertNotIn("token", link)


class StaticTests(unittest.TestCase):
    def test_twelve_volts_on_an_esp32(self):
        fault, = damage.static_faults([esp("+12V")], BUNDLED)
        self.assertEqual(fault.text, "U1 se quemaría: le llegan 12 V y aguanta 3,6 V")
        self.assertFalse(damage.static_faults([esp("+3V3")], BUNDLED))
        self.assertFalse(damage.static_faults([esp("Net-(U1-3V3)")], BUNDLED))

    def test_five_volts_are_fine_for_an_arduino_and_not_for_an_esp32(self):
        mega = part("U2", "ATmega328P-AU", "ATmega328P-A", {"4": ("VCC", "+5V"), "3": ("GND", "GND")})
        self.assertEqual([f.ref for f in damage.static_faults([mega, esp("+5V")], BUNDLED)], ["U1"])

    def test_the_problem_list_says_it_with_and_without_board(self):
        board = Board(parts={"U1": BoardPart("U1", "ESP32-S3-WROOM-1", "RF:ESP32-S3-WROOM-1", 10, 20)},
                      pads=[Pad("U1", "2", "+12V", 10, 20, function="3V3"),
                            Pad("U1", "1", "GND", 11, 20, function="GND")])
        with mock.patch("kicad_ai.fichas.load", return_value=BUNDLED), \
                mock.patch.object(damage, "load", return_value=BUNDLED):
            found = problems.board_problems(board, checks=["tension"])
            alone = problems.no_board(problems.from_faults([esp("+12V")]), "x.kicad_sch")
            both = problems.merge(copy.deepcopy(found), problems.from_faults([esp("+12V")]))
        for out in (found, alone, both):
            self.assertEqual([(p["id"], p["category"]) for p in out["problems"]],
                             [("tension-U1", "error")])
            self.assertEqual(out["counts"]["error"], 1)


@needs_library
class LiveDamageTests(unittest.TestCase):
    def run_circuit(self, text, components, until):
        circuit = Circuit.from_spice(text)
        ready = panel.Ready(SimSession(circuit=circuit), text, None, None, [], [], "", [],
                            components={c.ref: c for c in components})
        events = []
        with mock.patch.object(damage, "load", return_value=BUNDLED):
            sim = live.LiveSim(ready, events.append, 0.01)
        thread = threading.Thread(target=sim.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (sim.stop(), thread.join(10)))
        sim.command("speed", {"value": 16})
        end = time.monotonic() + 15
        while time.monotonic() < end and not until(sim, events):
            time.sleep(0.02)
        return sim, events

    def faults(self, events):
        return {f["ref"]: f["text"] for e in list(events) if e["type"] == "sim_damage"
                for f in e["damage"]}

    def test_the_esp32_burns_at_twelve_volts(self):
        _, events = self.run_circuit("t\nV1 +12V 0 DC 12\nR1 +12V 0 10k\n.end\n", [esp("+12V")],
                                     lambda s, e: self.faults(e))
        self.assertEqual(self.faults(events), {"U1": "U1 se quemó: le llegan 12 V y aguanta 3,6 V"})

    def test_a_small_resistor_burns_and_stops_conducting(self):
        r = part("R1", "10", "R", {"1": ("", "+12V"), "2": ("", "GND")})
        sim, events = self.run_circuit("t\nV1 +12V 0 DC 12\nR1 +12V 0 10\n.end\n", [r],
                                       lambda s, e: self.faults(e) and s.now > 0.05)
        self.assertRegex(self.faults(events)["R1"], "disipa 14,[234] W")
        self.assertLess(abs(sim._seen[-1][1]["i(r1)"]), 1e-3)

    def test_what_is_well_sized_survives(self):
        parts = [part("R1", "330", "R", {"1": ("", "+3V3"), "2": ("", "a")}),
                 part("C1", "10u/16V", "C_Polarized", {"1": ("", "+3V3"), "2": ("", "GND")}),
                 esp("+3V3")]
        sim, events = self.run_circuit(
            "t\nV1 +3V3 0 DC 3.3\nR1 +3V3 a 330\nR2 a 0 10\nC1 +3V3 0 10u\n.end\n", parts,
            lambda s, e: s.now > 0.05)
        self.assertGreater(sim.now, 0.05)
        self.assertEqual(self.faults(events), {})

    def test_a_reversed_electrolytic_explodes(self):
        c = part("C1", "10u/16V", "C_Polarized", {"1": ("", "GND"), "2": ("", "+12V")})
        _, events = self.run_circuit("t\nV1 +12V 0 DC 12\nR1 +12V x 1\nC1 0 x 10u\n.end\n", [c],
                                     lambda s, e: self.faults(e))
        self.assertIn("polaridad al revés", self.faults(events)["C1"])

    def test_a_led_without_resistor_burns(self):
        d = part("D1", "LED", "LED", {"1": ("K", "GND"), "2": ("A", "+5V")})
        _, events = self.run_circuit(
            "t\nV1 +5V 0 DC 5\nD1 +5V 0 rojo\n.model rojo D(IS=1e-18 N=1.8 RS=10)\n.end\n", [d],
            lambda s, e: self.faults(e))
        self.assertIn("resistencia en serie", self.faults(events)["D1"])


if __name__ == "__main__":
    unittest.main()
