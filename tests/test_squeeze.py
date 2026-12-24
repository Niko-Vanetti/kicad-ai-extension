# KiCad AI - asistente de diseño electrónico para KiCad
# SPDX-License-Identifier: GPL-3.0-or-later
"""Apretar un bloque: menos hueco, mismas conexiones y nada encima de las letras."""

import random
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

from fakesheet import FakeEditor  # noqa: E402
from kicad_ai.draw import names, squeeze  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet  # noqa: E402
from kicad_ai.draw.tools import draw_steps, tidiness_report  # noqa: E402


def put(lib, ref, x, y, **more):
    return {"do": "place", "lib": lib, "ref": ref, "x": x, "y": y, "value": "1k", **more}


def size(state):
    at = [s["at"] for s in state["symbols"]]
    return max(a[0] for a in at) - min(a[0] for a in at), max(a[1] for a in at) - min(a[1] for a in at)


class SqueezeTests(unittest.TestCase):
    def setUp(self):
        self.ed = FakeEditor()

    def draw(self, *steps):
        out = draw_steps(self.ed.link, list(steps), pause_s=0)
        self.assertNotIn("failed", out)
        return out

    def test_far_chips_come_together(self):
        self.draw(put("Test:Chip", "U1", 60, 80), put("Test:Chip", "U2", 200, 120),
                  {"do": "connect", "from": "U1.OUT", "to": "U2.VDD"}, {"do": "power", "name": "GND", "pin": "U1.GND"},
                  {"do": "power", "name": "GND", "pin": "U2.GND"})
        nets, before = LiveSheet.pins_joined(self.ed.state()), size(self.ed.state())
        self.draw({"do": "compact"})
        self.assertEqual(LiveSheet.pins_joined(self.ed.state()), nets)
        self.assertLess(size(self.ed.state())[0], before[0] / 2)
        self.assertEqual(tidiness_report(self.ed.state()), [])

    def test_letters_are_30_mils(self):
        self.draw(put("Device:R", "R1", 100, 100), {"do": "power", "name": "GND", "pin": "R1.2"},
                  {"do": "power", "name": "+5V", "pin": "R1.1"})
        sizes = {o["names"]["size"] for o in self.ed.log if o["op"] == "edit" and "names" in o}
        self.assertEqual(sizes, {names.SMALL})
        self.assertAlmostEqual(names.SMALL, 30 * 0.0254)

    def test_loose_capacitors_become_one_row(self):
        self.draw(put("Test:Chip", "U1", 100, 120), {"do": "power", "name": "+5V", "pin": "U1.VM"},
                  *(s for i, (x, y) in enumerate([(30, 50), (170, 60), (240, 150)], start=1) for s in (
                      put("Device:C", f"C{i}", x, y), {"do": "power", "name": "+5V", "pin": f"C{i}.1"},
                      {"do": "power", "name": "GND", "pin": f"C{i}.2"})))
        sheet = LiveSheet(self.ed.link, 0)
        nets = sheet.joined_pins()
        self.assertTrue(squeeze.squeeze(sheet))
        self.assertEqual(sheet.joined_pins(), nets)
        caps = [s for s in sheet.state["symbols"] if s["ref"].startswith("C")]
        self.assertEqual(len({c["at"][1] for c in caps}), 1)
        self.assertEqual(tidiness_report(sheet.state), [])

    def test_random_sheets_keep_every_net(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                self.ed, rnd = FakeEditor(), random.Random(seed)
                steps = [put("Test:Chip", "U1", 90, 90), put("Test:Chip", "U2", 190, 100)]
                steps += [put(rnd.choice(["Device:R", "Device:C", "Device:D"]), f"X{i}", rnd.randrange(40, 250, 5),
                              rnd.randrange(30, 150, 5), rot=rnd.choice([0, 90])) for i in range(5)]
                ends = [f"X{i}.{k}" for i in range(5) for k in "12"] + ["U1.VDD", "U1.OUT", "U2.CFG", "U2.OUT"]
                rnd.shuffle(ends)
                steps += [{"do": "connect", "from": a, "to": b} for a, b in zip(ends[:10:2], ends[1:10:2])]
                steps += [{"do": "power", "name": rnd.choice(["GND", "+5V"]), "pin": e} for e in ends[10:]]
                draw_steps(self.ed.link, steps, pause_s=0)
                sheet = LiveSheet(self.ed.link, 0)
                nets, was = sheet.joined_pins(), squeeze.mess(sheet.state)
                squeeze.squeeze(sheet)
                self.assertEqual(sheet.joined_pins(), nets)
                self.assertLessEqual(squeeze.mess(sheet.state), was + 1)


if __name__ == "__main__":
    unittest.main()
