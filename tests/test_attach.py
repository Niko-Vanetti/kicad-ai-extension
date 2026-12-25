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
                                        {"do": "attach", "pin": "U1.VDD", "parts": [{"lib": "Test:Chip"}]},
                                        {"do": "attach", "pin": "U1.VDD", "parts": [
                                            {"lib": "Device:R", "ref": "R1", "under": "R9"}]}], pause_s=0)
        self.assertEqual((len(out["failed"]), len(self.ed.items) - before), (4, 1))


    def test_a_whole_buck_in_rows(self):
        from unittest import mock

        from fakesheet import LIBS
        small = ((-0.8, -1.3, 0.8, 1.3), {"1": ("", 0, -2.54), "2": ("", 0, 2.54)}, "R")
        with mock.patch.dict(LIBS, {"Device:R_Small": small}):
            self.whole_buck()

    def whole_buck(self):
        def two(ref, value, **more):
            return {"lib": f"Device:{ref[0]}_Small", "ref": ref, "value": value, **more}
        self.draw(CHIP, {"do": "attach", "pin": "U1.VDD", "parts": caps("100nF 50V", "2.2uF 100V", "2.2uF 100V")},
                  {"do": "attach", "pin": "U1.CFG", "parts": [two("R8", "16.9k"), two("C10", "4.7nF", under="R8"),
                                                             two("C11", "47pF")]},
                  {"do": "attach", "pin": "U1.OUT", "parts": [two("C8", "47uF"), two("C9", "47uF"), two("R6", "31.6k"),
                                                             two("R7", "10k", under="R6")]},
                  {"do": "power", "name": "+5V", "pin": "U1.VDD"})
        nets = self.ed.nets()
        self.assertEqual(nets["U1.2"], {"U1.2", "R8.1", "C11.1"})
        self.assertEqual(nets["R8.2"], {"R8.2", "C10.1"})
        self.assertEqual(nets["R6.2"], {"R6.2", "R7.1"})
        self.assertEqual(nets["U1.4"], {"U1.4", "C8.1", "C9.1", "R6.1"})
        for ref, (x, y) in {"R8": (91.44, 101.6), "C11": (91.44, 101.6), "C8": (111.76, 96.52), "R6": (111.76, 96.52)}.items():
            at = self.part(ref)["at"]
            self.assertLess(abs(at[0] - x) + abs(at[1] - y), 25, ref)
        self.assertEqual(tidiness_report(self.ed.state()), [])

    def test_polarity_survives_pins_in_any_order_and_mirrored_parts(self):
        from unittest import mock

        from fakesheet import LIBS
        cap = LIBS["Device:C_Small"]
        with mock.patch.dict(LIBS, {"Test:Polar": (cap[0], {"2": cap[1]["2"], "1": cap[1]["1"]}, "C")}):
            for rot in (0, 90, 180, 270):
                self.ed = FakeEditor()
                self.draw(CHIP, {"do": "place", "lib": "Test:Polar", "ref": "C1", "x": 200, "y": 150, "rot": rot},
                          {"do": "attach", "pin": "U1.VM", "parts": [{"ref": "C1"}]})
                self.assertEqual(self.ed.nets()["U1.5"], {"U1.5", "C1.1"}, rot)

    def test_a_rail_on_the_pin_goes_back_after(self):
        self.draw(CHIP, {"do": "power", "name": "+5V", "pin": "U1.VDD"},
                  {"do": "attach", "pin": "U1.VDD", "parts": caps("100nF", "1uF")})
        self.assertIn("power:+5V", {s["lib"] for s in self.ed.state()["symbols"]})
        net = self.ed.nets()["U1.1"]
        self.assertEqual(len([n for n in net if n.startswith("#PWR")]), 1)
        self.assertEqual(tidiness_report(self.ed.state()), [])


    def test_decoupling_over_a_pin_lies_down_in_a_pair(self):
        self.draw(CHIP, {"do": "attach", "pin": "U1.VM", "parts": caps("100nF", "10uF 10V")},
                  {"do": "power", "name": "+5V", "pin": "U1.VM"})
        one, two = self.part("C1"), self.part("C2")
        self.assertEqual({one["rot"] % 180, two["rot"] % 180}, {90})
        self.assertEqual((one["at"][0], round(abs(one["at"][1] - two["at"][1]), 2)), (two["at"][0], 3.81))
        self.assertLess(abs(one["at"][0] - 101.6), 12)
        self.assertEqual(self.ed.nets()["C1.2"], self.ed.nets()["C2.2"])
        self.assertIn("power:GND", {s["lib"] for s in self.ed.state()["symbols"]})
        self.assertEqual(tidiness_report(self.ed.state()), [])

    def test_twin_blocks_come_out_alike_wherever_they_are(self):
        seen = set()
        for x in (101.6, 102.87, 127.0, 186.69):
            self.setUp()
            self.draw({"do": "place", "lib": "Test:Chip", "ref": "U1", "x": x, "y": 101.6},
                      {"do": "attach", "pin": "U1.OUT", "to": "GND", "parts": [{"lib": "Device:R", "ref": "R1", "value": "1k"}]})
            one, chip = self.part("R1"), self.part("U1")
            seen.add((one["rot"], *(round(one["at"][k] - chip["at"][k], 2) for k in (0, 1))))
        self.assertEqual(len(seen), 1, seen)

    def test_a_loose_divider_is_pulled_together_before_its_frame(self):
        def at(lib, ref, x, y):
            return {"do": "place", "lib": lib, "ref": ref, "value": "100k 1%", "x": x, "y": y}
        steps = [at("Device:C_Small", "R1", 100, 60), at("Device:C_Small", "R2", 100, 100), at("Device:C_Small", "C3", 140, 100),
                 {"do": "connect", "from": "R1.2", "to": "R2.1"}, {"do": "connect", "from": "R2.1", "to": "C3.1"},
                 {"do": "connect", "from": "R2.2", "to": "C3.2"}, {"do": "power", "name": "GND", "pin": "R2.2"},
                 {"do": "power", "name": "+5V", "pin": "R1.1"}, {"do": "label", "pin": "C3.1", "text": "BAT_ADC", "kind": "global"}]
        self.draw(*steps)
        self.assertTrue(any("lejos de R1.2" in m for m in tidiness_report(self.ed.state())))
        before = {k: {x for x in v if x[0] != "#"} for k, v in self.ed.nets().items() if k[0] != "#"}
        self.draw({"do": "block", "title": "Medida", "refs": ["R1", "R2", "C3"]})
        self.assertEqual({k: {x for x in v if x[0] != "#"} for k, v in self.ed.nets().items() if k[0] != "#"}, before)
        ats = [self.part(r)["at"] for r in ("R1", "R2", "C3")]
        self.assertLess(max(a[0] for a in ats) - min(a[0] for a in ats), 13)
        self.assertLess(max(a[1] for a in ats) - min(a[1] for a in ats), 18)
        self.assertEqual([la["text"] for la in self.ed.state()["labels"]], ["BAT_ADC"])
        self.assertEqual(tidiness_report(self.ed.state()), [])
        there = [self.part(r)["at"] for r in ("R1", "R2", "C3")]
        self.draw({"do": "compact"})
        self.assertEqual([self.part(r)["at"] for r in ("R1", "R2", "C3")], there)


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
