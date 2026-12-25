# KiCad AI - asistente de diseño electrónico para KiCad
# SPDX-License-Identifier: GPL-3.0-or-later
"""La hoja principal con el cuadro «Placa» y los de fuera."""

import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

from fakesheet import FakeEditor  # noqa: E402
from kicad_ai.draw import spots, tree  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet, SheetError  # noqa: E402
from kicad_ai.draw.tools import describe, draw_steps  # noqa: E402
from kicad_ai.draw.wiring import cell, cluster_at  # noqa: E402


def sig(way, *names):
    return [{"name": n, "way": way} for n in names]


CAR = [{"title": "Alimentación 12 V", "signals": sig("entra", "+12V")},
       {"title": "USB Full Speed", "signals": sig("ambos", "USB_DP", "USB_DM") + sig("entra", "VBUS")},
       {"title": "Motores", "signals": sig("sale", *(f"M{i}_{s}" for i in range(1, 5) for s in "AB"))}]


def box(s):
    return s["x"], s["y"], s["x"] + s["w"], s["y"] + s["h"]


class Arrange(unittest.TestCase):
    def test_straight_wires_from_pin_to_pin(self):
        plan = tree.arrange(tree._ask(CAR)[0])
        ends = {(round(x, 4), y) for s in plan["sheets"] for p in s["pins"]
                for x, y in [(s["x"] + (s["w"] if p["side"] == "right" else 0), p["y"])]}
        self.assertEqual(len(plan["wires"]), 12)
        for a, b in plan["wires"]:
            self.assertEqual(a[1], b[1])
            self.assertTrue({(round(a[0], 4), a[1]), (round(b[0], 4), b[1])} <= ends)

    def test_small_apart_and_with_room_for_the_names(self):
        plan = tree.arrange(tree._ask(CAR)[0])
        sheets = plan["sheets"]
        for i, a in enumerate(sheets):
            self.assertGreaterEqual(a["w"], len(a["name"]) * spots.CHAR)
            for b in sheets[i + 1:]:
                self.assertFalse(spots.touch(spots.grow(box(a), 2), spots.grow(box(b), 2)))
        main = sheets[-1]
        self.assertEqual(main["name"], "Placa")
        self.assertLessEqual(main["h"], 9 * tree.P)             # lo justo para los ocho cables de motores
        self.assertLess(main["w"], 45)
        self.assertEqual({s["name"]: s["x"] < main["x"] for s in sheets[:-1]},
                         {"Alimentación 12 V": True, "USB Full Speed": True, "Motores": False})

    def test_types_face_each_other(self):
        sheets = {s["name"]: {p["name"]: p["type"] for p in s["pins"]}
                  for s in tree.arrange(tree._ask(CAR)[0])["sheets"]}
        self.assertEqual((sheets["Motores"]["M1_A"], sheets["Placa"]["M1_A"]), ("input", "output"))
        self.assertEqual((sheets["Alimentación 12 V"]["+12V"], sheets["Placa"]["+12V"]), ("output", "input"))

    def test_the_columns_are_balanced(self):
        many = [{"title": f"Bornera {i}", "signals": sig("entra", f"IN{i}")} for i in range(6)]
        left, right = tree._sides(tree._ask(many)[0])
        self.assertEqual((len(left), len(right)), (3, 3))

    def test_what_is_wrong_is_said(self):
        for bad in ([], [{"title": "Placa", "signals": []}], [{"title": "", "signals": []}],
                    [{"title": "A", "signals": sig("entra", "X")}, {"title": "B", "signals": sig("sale", "X")}]):
            with self.assertRaises(SheetError):
                tree._ask(bad)
        boxes, notes = tree._ask([{"title": "A", "signals": sig("entra", "GND", "+5V")},
                                  {"title": "B", "signals": sig("entra", "+5V")}])
        self.assertEqual([len(b["signals"]) for b in boxes], [1, 0])
        self.assertEqual(len(notes), 2)


class Build(unittest.TestCase):
    def setUp(self):
        self.ed = FakeEditor()

    def draw(self, *steps):
        return draw_steps(self.ed.link, list(steps), pause_s=0)

    def build(self, boxes):
        return tree.build(LiveSheet(self.ed.link, 0), boxes)

    def test_empty_sheet_and_draw_inside(self):
        out = self.build(CAR)
        self.assertEqual(out["page"], "A4")
        self.assertEqual(len(self.ed.wires), 12)
        for b in self.ed.boxes.values():
            self.assertTrue(spots.on_page(b["box"], self.ed.page))
        out = self.draw({"do": "place", "lib": "Device:R", "x": 50, "y": 50})
        self.assertIn("solo lleva cuadros", out["failed"][0]["error"])
        out = self.draw({"do": "open", "title": "Alimentación 12 V"},
                        {"do": "place", "lib": "Device:R", "ref": "R1", "x": 50.8, "y": 50.8},
                        {"do": "label", "pin": "R1.1", "text": "+12V", "kind": "hier"},
                        {"do": "open", "title": "Motores"},
                        {"do": "place", "lib": "Device:R", "ref": "R2", "x": 50.8, "y": 50.8})
        self.assertNotIn("failed", out)
        self.assertEqual(out["sheet"], "/Motores/")
        self.assertEqual(len(out["faltan_etiquetas_hier"]), 8)
        self.draw({"do": "open", "title": "Alimentación 12 V"})
        self.assertNotIn("faltan_etiquetas_hier", describe(self.ed.state()))
        self.assertEqual([i["ref"] for i in self.ed.items.values()], ["R1"])
        self.draw({"do": "open", "title": "/"})
        self.assertEqual(len(self.ed.wires), 12)            # salir y entrar no borra los de fuera

    def test_a_sheet_that_does_not_exist_stops_the_rest(self):
        self.build(CAR)
        out = self.draw({"do": "open", "title": "Nada"}, {"do": "place", "lib": "Device:R", "x": 50, "y": 50})
        self.assertEqual((out["done"], len(out["failed"]), len(self.ed.items)), (0, 1, 0))

    def flat(self):
        self.draw({"do": "place", "lib": "Device:R", "ref": "R1", "x": 50.8, "y": 50.8},
                  {"do": "label", "pin": "R1.1", "text": "VBAT"},
                  {"do": "power", "name": "GND", "pin": "R1.2"},
                  {"do": "block", "title": "Entrada", "refs": ["R1"]},
                  {"do": "place", "lib": "Device:R", "ref": "R2", "x": 152.4, "y": 101.6},
                  {"do": "label", "pin": "R2.1", "text": "VBAT"},
                  {"do": "power", "name": "GND", "pin": "R2.2"},
                  {"do": "block", "title": "Carga", "refs": ["R2"]})

    def test_a_flat_drawing_moves_inside(self):
        self.flat()
        self.assertEqual(describe(self.ed.state())["marcos"], {"Entrada": ["R1"], "Carga": ["R2"]})
        with self.assertRaisesRegex(SheetError, "«Entrada», «Carga»"):
            self.build([{"title": "Alimentación", "signals": [], "block": "Batería"}])
        out = self.build([{"title": "Alimentación", "signals": [], "block": "entra"}])
        self.assertEqual(out["sheets"], {"Alimentación": ["VBAT"], "Placa": ["VBAT"]})
        self.assertEqual((len(self.ed.items), len(self.ed.others), len(self.ed.wires)), (0, 0, 1))
        for title, ref in (("Alimentación", "R1"), ("Placa", "R2")):
            self.draw({"do": "open", "title": title})
            self.assertEqual([i["ref"] for i in self.ed.items.values() if i["ref"][0] == "R"], [ref])
            self.assertEqual([la["kind"] for la in self.ed.labels.values()], ["hier"])
            self.assertEqual(len(self.ed.link.blocks), 1)       # el marco sigue siendo suyo
            self.assertNotIn("faltan_etiquetas_hier", describe(self.ed.state()))

    def test_only_the_terminal_goes_outside(self):
        self.draw({"do": "place", "lib": "Device:C_Small", "ref": "J1", "x": 50.8, "y": 50.8},
                  {"do": "place", "lib": "Device:C_Small", "ref": "R1", "x": 76.2, "y": 50.8},
                  {"do": "connect", "from": "J1.1", "to": "R1.1"}, {"do": "power", "name": "GND", "pin": "J1.2"},
                  {"do": "power", "name": "GND", "pin": "R1.2"}, {"do": "block", "title": "Entrada", "refs": ["J1", "R1"]})
        with self.assertRaisesRegex(SheetError, "J1.1 se une a R1.1"):
            self.build([{"title": "Alimentación", "signals": [], "refs": ["J1"]}])
        out = self.build([{"title": "Alimentación", "refs": ["J1"], "signals": [{"name": "VBAT", "way": "entra", "pin": "J1.1"}]}])
        self.assertEqual(out["sheets"], {"Alimentación": ["VBAT"], "Placa": ["VBAT"]})
        for title, ref in (("Alimentación", "J1"), ("Placa", "R1")):
            self.draw({"do": "open", "title": title})
            self.assertEqual([i["ref"] for i in self.ed.items.values() if i["ref"][0] != "#"], [ref])
            self.assertEqual([(la["text"], la["kind"]) for la in self.ed.labels.values()], [("VBAT", "hier")])
            self.assertTrue(any(i["lib"] == "power:GND" for i in self.ed.items.values()))
            self.assertNotIn("faltan_etiquetas_hier", describe(self.ed.state()))

    TERMINAL = "Connector:Screw_Terminal_01x02"

    def check_plugs(self):
        """Batería a la izquierda y motor a la derecha, unidos a la placa y con la masa abajo."""
        state = self.ed.state()
        self.assertEqual({o["text"] for o in state["others"]}, {"Placa"})
        board = state["others"][0]
        gates = {p["name"]: tuple(p["at"]) for p in board["pins"]}
        parts = {s["ref"]: s for s in state["symbols"] if not s["power"]}
        self.assertEqual(set(parts), {"J1", "J3"})
        for ref, num, name in (("J1", "1", "BAT_IN"), ("J3", "1", "M1_A"), ("J3", "2", "M1_B")):
            at = next(p["at"] for p in parts[ref]["pins"] if p["num"] == num)
            self.assertEqual(at[1], gates[name][1])         # cable recto
            self.assertIn(cell(gates[name]), cluster_at(state, cell(at)).cells)
        [gnd] = [s for s in state["symbols"] if s["power"]]
        low = next(p["at"] for p in parts["J1"]["pins"] if p["num"] == "2")
        self.assertIn(gnd["id"], {s["id"] for s, _p in cluster_at(state, cell(low)).pins})
        self.assertGreater(gnd["at"][1], low[1])
        self.assertLess(parts["J1"]["at"][0], board["box"][0])
        self.assertGreater(parts["J3"]["at"][0], board["box"][2])

    OUT = [{"title": "Batería", "refs": ["J1"], "signals": [{"name": "BAT_IN", "way": "entra", "pin": "J1.1"}]},
           {"title": "Motor 1", "refs": ["J3"], "signals": [{"name": "M1_A", "way": "sale", "pin": "J3.1"},
                                                            {"name": "M1_B", "way": "sale", "pin": "J3.2"}]}]

    def test_terminals_go_bare_in_the_main_sheet(self):
        steps = [{"do": "place", "lib": self.TERMINAL, "ref": r, "x": x, "y": 50.8} for r, x in (("J1", 50.8), ("J3", 101.6))]
        steps += [{"do": "place", "lib": "Device:R", "ref": f"R{i}", "x": 50.8 * i, "y": 101.6} for i in (1, 2, 3)]
        self.draw(*steps, {"do": "connect", "from": "J1.1", "to": "R1.1"}, {"do": "power", "name": "GND", "pin": "J1.2"},
                  {"do": "connect", "from": "J3.1", "to": "R2.1"}, {"do": "connect", "from": "J3.2", "to": "R3.1"})
        out = self.build(self.OUT)
        self.assertEqual(out["sheets"], {"Placa": ["BAT_IN", "M1_A", "M1_B"]})
        self.check_plugs()
        self.build(self.OUT)                    # pedirlo otra vez no lo cambia
        self.check_plugs()
        self.draw({"do": "open", "title": "Placa"})
        self.assertNotIn("faltan_etiquetas_hier", describe(self.ed.state()))
        self.assertEqual({s["ref"] for s in self.ed.state()["symbols"] if not s["power"]}, {"R1", "R2", "R3"})

    def test_new_terminals_and_the_ones_shut_in_a_box(self):
        new = [{**b, "refs": [], "part": {"lib": self.TERMINAL, "ref": b["refs"][0], "value": b["title"]}} for b in self.OUT]
        new[0]["signals"] = [*new[0]["signals"], {"name": "GND", "pin": "2"}]
        self.build(new)
        self.check_plugs()
        self.ed = FakeEditor()                  # como quedaba antes: un cuadro con solo la bornera
        self.build([{**b, "refs": []} for b in self.OUT])
        for b in self.OUT:
            ref = b["refs"][0]
            self.draw({"do": "open", "title": b["title"]}, {"do": "place", "lib": self.TERMINAL, "ref": ref, "x": 50.8, "y": 50.8},
                      *({"do": "label", "pin": s["pin"], "text": s["name"], "kind": "hier"} for s in b["signals"]),
                      *([{"do": "power", "name": "GND", "pin": "J1.2"}] if ref == "J1" else []))
        self.build(self.OUT)
        self.check_plugs()

    def test_boxes_inside_the_board(self):
        self.flat()
        self.build([{"title": "Motores", "signals": sig("sale", "M1")}])
        out = tree.inside(LiveSheet(self.ed.link, 0), [{"title": "Protección", "block": "Entrada"},
                                                       {"title": "Drivers", "block": "Carga", "signals": sig("sale", "M1")}])
        self.assertEqual(out["sheets"], {"Protección": ["VBAT"], "Drivers": ["M1", "VBAT"]})
        self.assertNotIn("faltan_etiquetas_hier", out)
        state = self.ed.state()
        self.assertEqual(state["sheet"], "/Placa/")
        self.assertEqual((len(self.ed.items), len(state["labels"]), len(self.ed.others)), (0, 3, 0))
        boxes = [o["box"] for o in state["others"]]
        self.assertFalse(spots.touch(*boxes))
        self.assertEqual({(la["text"], la["kind"]) for la in state["labels"]}, {("VBAT", "local"), ("M1", "hier")})
        self.draw({"do": "open", "title": "Protección"})
        self.assertEqual(self.ed.here, "/Placa/Protección/")
        self.assertEqual([i["ref"] for i in self.ed.items.values() if i["ref"][0] == "R"], ["R1"])
        again = tree.inside(LiveSheet(self.ed.link, 0), [{"title": "Drivers"}, {"title": "Sensor", "signals": ["SDA"]}])
        self.assertEqual(again["sheets"], {"Sensor": ["SDA"]})

    def test_again_with_one_more_box(self):
        self.build(CAR)
        with self.assertRaisesRegex(SheetError, "no los nombraste"):
            self.build(CAR[:2])
        self.build([*CAR, {"title": "Botones", "signals": sig("entra", "START")}])
        self.assertEqual((len(self.ed.boxes), len(self.ed.wires)), (5, 13))


if __name__ == "__main__":
    unittest.main()
