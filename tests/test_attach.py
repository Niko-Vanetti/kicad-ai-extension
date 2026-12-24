# KiCad AI - asistente de diseño electrónico para KiCad
# SPDX-License-Identifier: GPL-3.0-or-later
"""Piezas pegadas a su pin y nombres que no quedan debajo de nada."""

import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

from fakesheet import FakeEditor  # noqa: E402
from kicad_ai.draw import names  # noqa: E402
from kicad_ai.draw.tools import draw_steps, tidiness_report  # noqa: E402

CHIP = {"do": "place", "lib": "Test:Chip", "ref": "U1", "x": 101.6, "y": 101.6}


def caps(*values):
    return [{"lib": "Device:C", "ref": f"C{i}", "value": v} for i, v in enumerate(values, start=1)]


class AttachTests(unittest.TestCase):
    def setUp(self):
        self.ed = FakeEditor()

    def draw(self, *steps):
        out = draw_steps(self.ed.link, list(steps), pause_s=0)
        self.assertNotIn("failed", out)
        return out

    def part(self, ref):
        return next(s for s in self.ed.state()["symbols"] if s["ref"] == ref)

    def test_decoupling_next_to_its_pin_in_one_row(self):
        for pin in ("U1.VDD", "U1.VM"):
            with self.subTest(pin=pin):
                self.ed = FakeEditor()
                self.draw(CHIP, {"do": "attach", "pin": pin, "parts": caps("100nF 50V", "10uF 25V", "2.2uF")},
                          {"do": "power", "name": "+5V", "pin": pin})
                three = [self.part(f"C{i}") for i in (1, 2, 3)]
                self.assertEqual(len({c["at"][1] for c in three}), 1)
                nets = self.ed.nets()
                self.assertTrue({"C1.1", "C2.1", "C3.1"} <= nets[pin.replace("VDD", "1").replace("VM", "5")])
                self.assertTrue({"C1.2", "C2.2", "C3.2"} <= nets["C1.2"])
                self.assertNotIn("C1.2", nets["C1.1"])
                self.assertEqual(sum(s["lib"] == "power:GND" for s in self.ed.state()["symbols"]), 1)
                self.assertEqual(tidiness_report(self.ed.state()), [])
                left = min(three, key=lambda c: c["at"][0])
                self.assertLess(min(abs(c["at"][0] - 101.6) for c in three), 25)
                # Las letras de la primera pareja, hacia fuera.
                self.assertLess(left["texts"][0][2], left["body"][0])

    def test_twins_are_close(self):
        self.draw(CHIP, {"do": "attach", "pin": "U1.VDD", "parts": caps("100nF", "10uF")})
        self.assertLessEqual(abs(self.part("C1")["at"][0] - self.part("C2")["at"][0]), 5.08)

    def test_one_resistor_to_ground_and_a_pull_up(self):
        self.draw(CHIP, {"do": "attach", "pin": "U1.CFG", "parts": [{"lib": "Device:R", "ref": "R1", "value": "5.1k"}]},
                  {"do": "attach", "pin": "U1.OUT", "to": "+5V", "parts": [{"lib": "Device:R", "ref": "R2", "value": "10k"}]})
        nets = self.ed.nets()
        self.assertEqual(nets["U1.2"], {"U1.2", "R1.1"})
        self.assertEqual(nets["U1.4"], {"U1.4", "R2.2"})
        self.assertEqual({s["lib"] for s in self.ed.state()["symbols"] if s["power"]}, {"power:GND", "power:+5V"})
        self.assertEqual(tidiness_report(self.ed.state()), [])

    def test_parts_already_there_are_brought_closer(self):
        self.draw(CHIP, {"do": "place", "lib": "Device:C_Small", "ref": "C1", "value": "100nF", "x": 200, "y": 160},
                  {"do": "connect", "from": "C1.1", "to": "U1.VDD"}, {"do": "power", "name": "GND", "pin": "C1.2"})
        self.draw({"do": "attach", "pin": "U1.VDD", "parts": [{"ref": "C1"}]})
        self.assertEqual(self.ed.nets()["U1.1"], {"U1.1", "C1.1"})
        self.assertLess(abs(self.part("C1")["at"][0] - 101.6), 25)
        self.assertEqual(sum(s["power"] for s in self.ed.state()["symbols"]), 1)

    def test_what_cannot_be_hung_leaves_nothing_behind(self):
        before = len(self.ed.items)
        out = draw_steps(self.ed.link, [CHIP, {"do": "attach", "pin": "U1.VDD", "to": "SEÑAL", "parts": caps("1u")},
                                        {"do": "attach", "pin": "U1.VDD", "parts": [{"ref": "C9"}]},
                                        {"do": "attach", "pin": "U1.VDD", "parts": [{"lib": "Test:Chip"}]}], pause_s=0)
        self.assertEqual((len(out["failed"]), len(self.ed.items) - before), (3, 1))


class NameTests(unittest.TestCase):
    def test_a_wire_over_the_letters_sends_them_to_the_other_side(self):
        ed = FakeEditor()
        draw_steps(ed.link, [{"do": "place", "lib": "Device:C_Small", "ref": "C1", "value": "2.2uF 100V",
                              "x": 101.6, "y": 101.6}], pause_s=0)
        [c] = ed.state()["symbols"]
        self.assertGreater(c["texts"][0][0], c["body"][2])          # a la derecha
        ed.wires["w"] = {"a": [106.68, 90.17], "b": [106.68, 114.3]}
        ed.labels["l"] = {"text": "X", "kind": "local", "side": "right", "at": [106.68, 90.17], "box": [107, 88, 109, 90]}
        state = ed.state()
        [c] = state["symbols"]
        self.assertGreater(names.messy(state, c), 0)
        names.arrange(ed.link, state, [c])
        [c] = ed.state()["symbols"]
        self.assertLess(c["texts"][0][2], c["body"][0])             # y ahora a la izquierda
        self.assertEqual(names.messy(ed.state(), c), 0)
        self.assertEqual(names.arrange(ed.link, ed.state(), [c]), 0)    # ya está bien: no se toca
        ed.link.named.clear()
        draw_steps(ed.link, [{"do": "letters"}], pause_s=0)
        self.assertEqual(names.messy(ed.state(), ed.state()["symbols"][0]), 0)


if __name__ == "__main__":
    unittest.main()
