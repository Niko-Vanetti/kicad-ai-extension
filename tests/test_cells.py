# KiCad AI - asistente de diseño electrónico para KiCad
# SPDX-License-Identifier: GPL-3.0-or-later
"""Circuitos repetidos en su cuadro interior, patillas sin usar y los retoques de cables que pidió una revisión a mano."""

import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

from fakesheet import FakeEditor  # noqa: E402
from kicad_ai.draw import arrange, cells, squeeze, straight, tree  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet  # noqa: E402
from kicad_ai.draw.tools import draw_steps  # noqa: E402


class CellTests(unittest.TestCase):
    def setUp(self):
        self.ed = FakeEditor()

    def draw(self, *steps):
        return draw_steps(self.ed.link, list(steps), pause_s=0)

    def three(self):
        steps = []
        for i, (x, y) in enumerate(((60, 60), (110, 70), (160, 80)), 1):
            steps += [{"do": "place", "lib": "Device:R", "ref": f"R{i}", "x": x, "y": y, "value": "1k"},
                      {"do": "place", "lib": "Device:R", "ref": f"R{i + 10}", "x": x, "y": y + 15, "value": "10k"},
                      {"do": "connect", "from": f"R{i}.2", "to": f"R{i + 10}.1"},
                      {"do": "power", "name": "+5V", "pin": f"R{i}.1"}, {"do": "label", "pin": f"R{i + 10}.2", "text": f"N{i}"}]
        out = self.draw(*steps, {"do": "block", "title": "Botones", "refs": [f"R{i + k}" for i in (1, 2, 3) for k in (0, 10)]})
        self.assertNotIn("failed", out)
        arrange.settle(self.ed.link, 0)
        return LiveSheet(self.ed.link)

    def test_each_repeated_circuit_has_its_own_box(self):
        sheet = self.three()
        inner = [c["box"] for c in sheet.state["cells"]]
        self.assertEqual(len(inner), 3)
        self.assertEqual(len({(round(b[1], 2), round(b[3], 2)) for b in inner}), 1)     # a la misma altura
        self.assertEqual(len({sheet.symbols(f"R{i}")[0]["at"][1] for i in (1, 2, 3)}), 1)
        self.assertEqual(list(tree.titles_of(sheet.state)), ["Botones"])                # no cuentan como bloques
        arrange.settle(self.ed.link, 0)
        self.assertEqual([c["box"] for c in LiveSheet(self.ed.link).state["cells"]], inner)

    def test_circuits_tied_by_one_rail_end_apart_and_alike(self):
        steps = []
        for i, x in enumerate((60, 100, 140), 1):
            steps += [{"do": "place", "lib": "Device:R", "ref": f"R{i}", "x": x, "y": 60, "value": "1k"},
                      {"do": "place", "lib": "Device:R", "ref": f"R{i + 10}", "x": x + 5 * (i == 2), "y": 75 + 3 * i, "value": "10k"},
                      {"do": "connect", "from": f"R{i}.2", "to": f"R{i + 10}.1"}, {"do": "label", "pin": f"R{i + 10}.2", "text": f"N{i}"}]
        steps += [{"do": "power", "name": "+5V", "pin": "R1.1"}, {"do": "connect", "from": "R1.1", "to": "R2.1"},
                  {"do": "connect", "from": "R2.1", "to": "R3.1"},
                  {"do": "block", "title": "Canales", "refs": [f"R{i + k}" for i in (1, 2, 3) for k in (0, 10)]}]
        self.assertNotIn("failed", self.draw(*steps))
        nets = LiveSheet.pins_joined(self.ed.state())
        arrange.settle(self.ed.link, 0)
        sheet = LiveSheet(self.ed.link)
        some = cells.repeated(sheet, [f"R{i + k}" for i in (1, 2, 3) for k in (0, 10)])
        self.assertEqual(cells.shared(sheet, some), [])
        self.assertTrue(cells.alike(sheet, some))
        self.assertEqual(len(sheet.state["cells"]), 3)
        self.assertEqual(LiveSheet.pins_joined(sheet.state), nets)

    def test_no_inner_box_is_left_behind(self):
        self.three()
        self.draw({"do": "clear"})
        self.assertEqual([o for o in self.ed.state()["others"] if o["kind"] == "frame"], [])
        sheet = self.three()
        sheet.block("Botones", ["R1", "R11"])
        self.assertEqual(len([o for o in self.ed.state()["others"] if o["kind"] == "frame"]), 1)

    def test_a_lone_block_goes_next_to_the_subsheets(self):
        boxes = [(20, 20, 60, 50), (20, 70, 60, 90)]
        [by] = arrange.beside((230, 150, 260, 180), (297, 210), boxes)
        new = 230 + by[0], 150 + by[1], 260 + by[0], 180 + by[1]
        self.assertLess(new[0], 80)
        self.assertIsNone(arrange.beside(new, (297, 210), boxes))

    def test_unused_pin(self):
        self.draw({"do": "place", "lib": "Device:R", "ref": "R1", "x": 60, "y": 60, "value": "1k"},
                  {"do": "label", "pin": "R1.1", "text": "A"})
        self.assertNotIn("failed", self.draw({"do": "nc", "pins": ["R1.2"]}))
        self.assertTrue(LiveSheet(self.ed.link).pin("R1.2")[1].get("nc"))
        self.assertIn("failed", self.draw({"do": "nc", "pins": ["R1.1"]}))


def part(i, ref, pins, body, power=False):
    return {"id": i, "ref": ref, "value": "", "lib": "x", "power": power, "at": [(body[0] + body[2]) / 2, (body[1] + body[3]) / 2], "rot": 0,
            "mirror": "", "body": list(body), "texts": [], "pins": [{"num": str(k), "name": str(k), "at": list(p)} for k, p in enumerate(pins, 1)]}


class WireTests(unittest.TestCase):
    def state(self, wires, symbols):
        return {"symbols": symbols, "labels": [], "junctions": [], "others": [], "page": [297, 210], "taken": set(), "invented": set(),
                "wires": [{"id": f"w{k}", "net": "", "a": list(a), "b": list(b)} for k, (a, b) in enumerate(wires)]}

    def test_a_loose_tail_goes(self):
        g = 1.27
        r = [part("a", "R1", [(0, 0), (-6 * g, 0)], (-5 * g, -1, -g, 1)), part("b", "R2", [(8 * g, 0), (14 * g, 0)], (9 * g, -1, 13 * g, 1))]
        s = squeeze._joints(self.state([((0, 0), (4 * g, 0)), ((4 * g, 0), (8 * g, 0)), ((4 * g, 0), (4 * g, -2 * g))], r))
        new = squeeze._dead(s)
        self.assertFalse(any(-2 * g in (w["a"][1], w["b"][1]) for w in new["wires"]))
        self.assertEqual(LiveSheet.pins_joined(new), LiveSheet.pins_joined(s))

    def test_a_pull_up_lines_up_with_what_it_feeds(self):
        g = 1.27
        r = part("r", "R1", [(0, 0), (0, -6 * g)], (-1, -5 * g, 1, -g))
        r["pins"].reverse()
        rail = part("p", "#PWR1", [(0, -8 * g)], (-1, -10 * g, 1, -8 * g), True) | {"lib": "power:+5V", "value": "+5V"}
        q = part("q", "Q1", [(2 * g, 4 * g), (2 * g, 12 * g)], (0, 5 * g, 4 * g, 11 * g))
        s = squeeze._joints(self.state([((0, -8 * g), (0, -6 * g)), ((0, 0), (0, 2 * g)), ((0, 2 * g), (2 * g, 2 * g)), ((2 * g, 2 * g), (2 * g, 4 * g))], [r, rail, q]))
        s = squeeze._shift(s, {i["id"] for k in ("symbols", "wires") for i in s[k]}, (80 * g, 60 * g))      # dentro de la hoja
        new = straight.plumb(s)
        self.assertEqual({w["a"][0] == w["b"][0] for w in new["wires"]}, {True})
        self.assertEqual(LiveSheet.pins_joined(new), LiveSheet.pins_joined(s))

    def test_a_pin_leaves_straight_before_the_elbow(self):
        g = 1.27
        d = part("d", "D1", [(0, 0), (0, -4 * g)], (-1, -3 * g, 1, -g))
        z = part("z", "BZ1", [(3 * g, 0), (3 * g, -4 * g)], (4 * g, -5 * g, 8 * g, g))
        q = part("q", "Q1", [(2 * g, 2 * g)], (0, 3 * g, 4 * g, 7 * g))
        s = squeeze._joints(self.state([((0, 0), (2 * g, 0)), ((2 * g, 0), (3 * g, 0)), ((2 * g, 0), (2 * g, 2 * g))], [d, z, q]))
        new = straight.elbows(s)
        at = [w for w in new["wires"] if [0, 0] in (w["a"], w["b"])]
        self.assertEqual(len(at), 1)
        self.assertEqual(at[0]["a"][0], at[0]["b"][0])
        self.assertEqual(LiveSheet.pins_joined(new), LiveSheet.pins_joined(s))



class FlushTests(unittest.TestCase):
    def test_two_branches_of_a_wire_leave_at_the_same_height(self):
        g = 1.27
        parts = [part("a", "R1", [(20 * g, 30 * g), (20 * g, 24 * g)], (19 * g, 25 * g, 21 * g, 29 * g)),
                 part("t", "TP1", [(25 * g, 28 * g)], (24 * g, 25 * g, 26 * g, 27 * g)),
                 part("j", "J1", [(22 * g, 20 * g)], (21 * g, 18 * g, 23 * g, 20 * g))]
        wires = (22, 20, 22, 30), (22, 30, 22, 31), (20, 30, 20, 31), (20, 31, 22, 31), (22, 30, 25, 30), (25, 30, 25, 28)
        state = WireTests().state([((a * g, b * g), (c * g, d * g)) for a, b, c, d in wires], parts)
        new = straight.flush(squeeze._joints(state))
        self.assertEqual({round(w["a"][1] / g) for w in new["wires"] if w["a"][1] == w["b"][1]}, {31})


if __name__ == "__main__":
    unittest.main()
