"""La IA dibuja en el esquema abierto: cables, colocación y pasos."""

from __future__ import annotations

import random
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from fakesheet import LIBS, FakeEditor  # noqa: E402
from kicad_ai.draw import compact, wiring  # noqa: E402
from kicad_ai.draw.link import EditorError, EditorLink  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet, SheetError  # noqa: E402
from kicad_ai.draw.tools import (describe, draw_steps, layout_report,  # noqa: E402
                                  register_draw_tools, snapshot, tidiness_report)


def draw(ed, *steps):
    return draw_steps(ed.link, list(steps), pause_s=0)


RECTIFIER = [
    {"do": "place", "lib": "Simulation_SPICE:VSIN", "ref": "V1", "x": 100, "y": 100},
    {"do": "place", "lib": "Device:R", "ref": "R1", "value": "1k", "x": 115, "y": 85, "rot": 90},
    {"do": "place", "lib": "Device:D", "ref": "D1", "value": "1N4148", "x": 130, "y": 85, "rot": 180},
    {"do": "place", "lib": "Device:C", "ref": "C1", "value": "100n", "x": 145, "y": 100},
    {"do": "place", "lib": "Device:R", "ref": "R2", "value": "100k", "x": 158, "y": 100},
    {"do": "connect", "from": "V1.1", "to": "R1.1"},
    {"do": "connect", "from": "R1.2", "to": "D1.A"},
    {"do": "connect", "from": "D1.K", "to": "C1.1"},
    {"do": "connect", "from": "C1.1", "to": "R2.1"},
    {"do": "connect", "from": "V1.2", "to": "C1.2"},
    {"do": "connect", "from": "C1.2", "to": "R2.2"},
    {"do": "power", "name": "GND", "pin": "V1.2"},
]


class DrawTests(unittest.TestCase):
    def same(self, ed, *pins):
        nets = ed.nets()
        real = [p for p in nets[pins[0]] if not p.startswith("#")]
        self.assertEqual(sorted(real), sorted(pins))

    def test_a_whole_circuit_joins_exactly_what_was_asked(self):
        ed = FakeEditor()
        out = draw(ed, *RECTIFIER)
        self.assertNotIn("failed", out)
        self.assertNotIn("unconnected_pins", out)
        self.same(ed, "V1.1", "R1.1")
        self.same(ed, "R1.2", "D1.2")
        self.same(ed, "D1.1", "C1.1", "R2.1")
        self.same(ed, "V1.2", "C1.2", "R2.2")
        self.assertIn("#PWR1.1", ed.nets()["V1.2"])

    def test_wires_are_straight_and_never_cross_a_part(self):
        ed = FakeEditor()
        draw(ed, *RECTIFIER)
        bodies = [s["body"] for s in ed.state()["symbols"]]
        for w in ed.wires.values():
            (ax, ay), (bx, by) = w["a"], w["b"]
            self.assertTrue(ax == bx or ay == by, w)
            for x0, y0, x1, y1 in bodies:
                inside = min(ax, bx) < x1 - .1 and max(ax, bx) > x0 + .1 \
                    and min(ay, by) < y1 - .1 and max(ay, by) > y0 + .1
                self.assertFalse(inside, (w, (x0, y0, x1, y1)))

    def test_half_wave_becomes_a_bridge_on_the_same_sheet(self):
        """El encargo real: pasar el rectificador de media onda a puente de cuatro diodos."""
        ed = FakeEditor()
        draw(ed, *RECTIFIER)
        out = draw(ed,
                   {"do": "disconnect", "pins": ["V1.2", "D1.A", "D1.K"]},
                   {"do": "set", "ref": "V1", "fields": {"Sim.Params": "dc=0 ampl=5 f=1k"}},
                   {"do": "place", "lib": "Device:D", "ref": "D2", "value": "1N4148", "x": 130, "y": 65, "rot": 180},
                   {"do": "place", "lib": "Device:D", "ref": "D3", "value": "1N4148", "x": 130, "y": 120, "rot": 180},
                   {"do": "place", "lib": "Device:D", "ref": "D4", "value": "1N4148", "x": 130, "y": 135, "rot": 180},
                   {"do": "connect", "from": "R1.2", "to": "D1.A"},
                   {"do": "connect", "from": "D1.A", "to": "D3.K"},
                   {"do": "connect", "from": "V1.2", "to": "D2.A"},
                   {"do": "connect", "from": "D2.A", "to": "D4.K"},
                   {"do": "connect", "from": "D1.K", "to": "C1.1"},
                   {"do": "connect", "from": "D2.K", "to": "D1.K"},
                   {"do": "connect", "from": "D3.A", "to": "C1.2"},
                   {"do": "connect", "from": "D4.A", "to": "D3.A"})
        self.assertNotIn("failed", out)
        self.same(ed, "R1.2", "D1.2", "D3.1")
        self.same(ed, "V1.2", "D2.2", "D4.1")
        self.same(ed, "D1.1", "D2.1", "C1.1", "R2.1")
        self.same(ed, "D3.2", "D4.2", "C1.2", "R2.2")
        self.assertIn("#PWR1.1", ed.nets()["C1.2"])
        self.assertEqual(ed.items[ed.state()["symbols"][0]["id"]]["fields"]["Sim.Params"],
                         "dc=0 ampl=5 f=1k")

    def test_a_part_on_top_of_another_moves_to_a_free_spot(self):
        ed = FakeEditor()
        out = draw(ed, {"do": "place", "lib": "Device:R", "x": 100, "y": 100},
                   {"do": "place", "lib": "Device:R", "x": 100, "y": 100})
        self.assertIn("hueco", out["placed"][1]["note"])
        a, b = ed.state()["symbols"]
        self.assertNotEqual(a["at"], b["at"])

    def test_moving_a_part_keeps_its_nets(self):
        ed = FakeEditor()
        draw(ed, *RECTIFIER)
        out = draw(ed, {"do": "move", "ref": "C1", "x": 145, "y": 115})
        self.assertNotIn("failed", out)
        self.same(ed, "D1.1", "C1.1", "R2.1")
        self.same(ed, "V1.2", "C1.2", "R2.2")

    def test_moving_a_part_keeps_its_wire_to_a_sheet(self):
        """El cable va de la pieza al pin de un cuadro de hoja, sin otra pieza en medio."""
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 101.6, "y": 100.33})
        ed.do({"op": "sheet", "name": "Placa", "x": 50.8, "y": 88.9, "w": 25.4, "h": 20.32,
               "pins": [{"name": "SDA", "type": "output", "side": "right", "y": 96.52}]})
        [r] = ed.state()["symbols"]
        ed.do({"op": "wire", "points": [r["pins"][0]["at"], [76.2, 96.52]]})
        draw(ed, {"do": "move", "ref": "R1", "x": 114.3, "y": 106.68})
        net = wiring.cluster_at(ed.state(), wiring.cell([76.2, 96.52]))
        self.assertEqual([(s["ref"], p["num"]) for s, p in net.pins], [("R1", "1")])

    def test_the_ai_knows_its_parts_after_reopening(self):
        ed = FakeEditor()
        with tempfile.TemporaryDirectory() as home, mock.patch.dict("os.environ", KICAD_AI_HOME=home):
            draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 101.6, "y": 100.33})
            [r] = ed.state()["symbols"]
            later = EditorLink()
            later.recall()
            self.assertEqual(later.ours.get(r["id"]), tuple(r["at"]))

    def label_in_the_middle(self):
        """La persona pone SDA en medio del cable R1-R2: KiCad no lo parte ahí."""
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100},
             {"do": "place", "lib": "Device:R", "ref": "R2", "x": 130, "y": 100},
             {"do": "place", "lib": "Device:R", "ref": "R3", "x": 160, "y": 140},
             {"do": "connect", "from": "R1.1", "to": "R2.1"},
             {"do": "label", "pin": "R3.1", "text": "SDA"})
        w = max(ed.wires.values(), key=lambda w: abs(w["a"][0] - w["b"][0]))
        x, y = wiring.mm(wiring.cell(((w["a"][0] + w["b"][0]) / 2, w["a"][1])))
        ed.do({"op": "label", "text": "SDA", "kind": "local", "x": x, "y": y})
        self.same(ed, "R1.1", "R2.1", "R3.1")
        return ed

    def test_a_label_in_the_middle_of_a_wire_keeps_its_net(self):
        ed = self.label_in_the_middle()
        draw(ed, {"do": "move", "ref": "R1", "x": 100, "y": 115})
        self.same(ed, "R1.1", "R2.1", "R3.1")
        ed = self.label_in_the_middle()
        draw(ed, {"do": "delete", "refs": ["R2"]})
        self.same(ed, "R1.1", "R3.1")

    def test_pins_of_one_part_joined_together_move_together(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100},
             {"do": "place", "lib": "Device:C", "ref": "C1", "x": 130, "y": 100},
             {"do": "connect", "from": "R1.1", "to": "R1.2"},
             {"do": "connect", "from": "R1.2", "to": "C1.1"},
             {"do": "move", "ref": "R1", "x": 100, "y": 125})
        self.same(ed, "R1.1", "R1.2", "C1.1")

    def test_labels_instead_of_wires_never_join_two_nets(self):
        double = ((-2.54, -2.54, 2.54, 2.54), {"1": ("IN", -5.08, -1.27), "2": ("IN", -5.08, 1.27)}, "U")
        with mock.patch.dict(LIBS, {"Test:DOBLE": double}), \
                mock.patch.object(wiring, "find_path", return_value=None):
            ed = FakeEditor()
            out = draw(ed, {"do": "place", "lib": "Test:DOBLE", "ref": "U1", "x": 100, "y": 100},
                       {"do": "place", "lib": "Device:R", "ref": "R1", "x": 70, "y": 80},
                       {"do": "place", "lib": "Device:R", "ref": "R2", "x": 70, "y": 120},
                       {"do": "connect", "from": "U1.1", "to": "R1.1"},
                       {"do": "connect", "from": "U1.2", "to": "R2.1"},
                       {"do": "connect", "from": "U1.IN", "to": "R2.2"})
            self.same(ed, "U1.1", "R1.1")
            self.same(ed, "U1.2", "R2.1")
        self.assertIn("varios pines IN (1, 2)", out["failed"][0]["error"])

    def test_power_without_room_uses_a_label(self):
        ed = FakeEditor()
        with mock.patch("kicad_ai.draw.spots.power_spots", return_value=[]):
            draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100},
                 {"do": "power", "name": "GND", "pin": "R1.2"})
        self.assertEqual([la["text"] for la in ed.labels.values()], ["GND"])
        self.assertFalse([i for i in ed.items.values() if i["lib"].startswith("power:")])

    def test_a_wire_that_leads_nowhere_is_loose(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100})
        x, y = ed.state()["symbols"][0]["pins"][0]["at"]
        ed.do({"op": "wire", "points": [[x, y], [x, y - 5.08]]})
        self.assertEqual(describe(ed.state())["unconnected_pins"], ["R1.1", "R1.2"])

    def rectifier_with_label(self):
        """El caso real: la etiqueta local rect_out en medio del cable de salida."""
        ed = FakeEditor()
        draw(ed, *RECTIFIER)
        st = ed.state()
        net = wiring.cluster_at(st, wiring.cell(next(
            p["at"] for s in st["symbols"] if s["ref"] == "C1" for p in s["pins"] if p["num"] == "1")))
        cells = next(c for w in net.wires
                     for c in [wiring.between(wiring.cell(w["a"]), wiring.cell(w["b"]))] if len(c) > 2)
        x, y = wiring.mm(cells[len(cells) // 2])
        ed.do({"op": "label", "text": "rect_out", "kind": "local", "x": x, "y": y})
        self.same(ed, "D1.1", "C1.1", "R2.1")
        return ed

    def loose(self, ed):
        st = ed.state()
        out = []
        for kind, items, at in (("label", st["labels"], lambda i: i["at"]),
                                ("wire", st["wires"], lambda i: i["a"]),
                                ("power", [s for s in st["symbols"] if s["power"]],
                                 lambda i: i["pins"][0]["at"])):
            for item in items:
                net = wiring.cluster_at(st, wiring.cell(at(item)))
                if not [s for s, _p in net.pins if not s["power"]]:
                    out.append((kind, item.get("text") or item.get("ref") or item["id"]))
        return out

    def test_a_label_left_alone_by_our_steps_goes_back_to_its_net(self):
        ed = self.rectifier_with_label()
        out = draw(ed, {"do": "disconnect", "pins": ["D1.K", "C1.1", "R2.1"]},
                   {"do": "move", "ref": "C1", "x": 150, "y": 115},
                   {"do": "move", "ref": "R2", "x": 165, "y": 115},
                   {"do": "connect", "from": "D1.K", "to": "C1.1"},
                   {"do": "connect", "from": "C1.1", "to": "R2.1"})
        self.assertNotIn("failed", out)
        self.assertEqual(self.loose(ed), [])
        self.same(ed, "D1.1", "C1.1", "R2.1")
        [label] = ed.state()["labels"]
        self.assertEqual(label["text"], "rect_out")
        net = wiring.cluster_at(ed.state(), wiring.cell(label["at"]))
        self.assertIn("C1.1", {f"{s['ref']}.{p['num']}" for s, p in net.pins})
        self.assertTrue(any("rect_out" in n for n in out["notes"]))

    def test_a_label_whose_net_is_gone_is_removed(self):
        ed = self.rectifier_with_label()
        out = draw(ed, {"do": "disconnect", "pins": ["D1.K", "C1.1", "R2.1"]},
                   {"do": "delete", "refs": ["C1", "R2"]})
        # D1.K sigue en la hoja: la etiqueta vuelve con ella.
        self.assertEqual(self.loose(ed), [])
        self.assertEqual([la["text"] for la in ed.labels.values()], ["rect_out"])
        draw(ed, {"do": "delete", "refs": ["D1"]})
        self.assertEqual(self.loose(ed), [])
        self.assertEqual(list(ed.labels.values()), [])
        self.assertTrue(out.get("notes"))

    def test_what_the_person_left_loose_stays(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100})
        ed.do({"op": "wire", "points": [[50.8, 50.8], [60.96, 50.8]]})
        ed.do({"op": "label", "text": "viejo", "kind": "local", "x": 60.96, "y": 50.8})
        ed.do({"op": "symbol", "lib": "power:GND", "x": 40.64, "y": 40.64})
        before = sorted(self.loose(ed))
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R2", "x": 130, "y": 100},
             {"do": "connect", "from": "R1.1", "to": "R2.1"})
        self.assertEqual(sorted(self.loose(ed)), before)

    def test_a_power_symbol_left_alone_is_removed(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100},
             {"do": "power", "name": "GND", "pin": "R1.2"})
        out = draw(ed, {"do": "delete", "refs": ["R1"]})
        self.assertEqual(self.loose(ed), [])
        self.assertFalse([i for i in ed.items.values() if i["lib"].startswith("power:")])
        self.assertTrue(any("alimentación" in n for n in out["notes"]))

    def two_resistors(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 101.6, "y": 101.6, "rot": 90},
             {"do": "place", "lib": "Device:R", "ref": "R2", "x": 127, "y": 101.6, "rot": 90})
        pins = {f"{s['ref']}.{p['num']}": p["at"] for s in ed.state()["symbols"] for p in s["pins"]}
        return ed, pins

    def test_layout_counts_extra_corners(self):
        ed, pins = self.two_resistors()
        (ax, ay), (bx, by) = pins["R1.2"], pins["R2.1"]
        self.assertEqual(ay, by)
        # Recto, sin vueltas: nada que decir.
        ed.do({"op": "wire", "points": [[ax, ay], [bx, by]]})
        self.assertEqual(layout_report(ed.state()), {})
        # La misma unión dando una vuelta en U: dos esquinas de más.
        ed.wires.clear()
        ed.do({"op": "wire", "points": [[ax, ay], [ax, ay - 5.08], [bx, by - 5.08], [bx, by]]})
        [(name, found)] = layout_report(ed.state()).items()
        self.assertEqual(found, {"cruces": 0, "esquinas_de_mas": 2})

    def test_layout_counts_crossings_once_per_pair(self):
        ed, pins = self.two_resistors()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R3", "x": 114.3, "y": 88.9},
             {"do": "place", "lib": "Device:R", "ref": "R4", "x": 114.3, "y": 127})
        pins = {f"{s['ref']}.{p['num']}": p["at"] for s in ed.state()["symbols"] for p in s["pins"]}
        ed.do({"op": "wire", "points": [pins["R1.2"], pins["R2.1"]]})
        ed.do({"op": "wire", "points": [pins["R3.2"], pins["R4.1"]]})
        found = layout_report(ed.state())
        self.assertEqual(sorted(v["cruces"] for v in found.values()), [1, 1])
        out = draw(ed, {"do": "set", "ref": "R1", "value": "2k"})
        self.assertEqual(out["layout"]["cruces"], 1)

    def loads(self, y1, y2):
        """Dos cargas a masa, como las de un relé: la primera a la izquierda."""
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 101.6, "y": y1},
             {"do": "place", "lib": "Device:R", "ref": "R2", "x": 116.84, "y": y2},
             {"do": "power", "name": "GND", "pin": "R1.2"}, {"do": "power", "name": "GND", "pin": "R2.2"})
        return ed

    def test_twin_loads_out_of_line_are_told(self):
        self.assertEqual(tidiness_report(self.loads(101.6, 101.6).state()), [])
        [said] = tidiness_report(self.loads(101.6, 109.22).state())
        self.assertIn("R1 y R2 van a GND y no están en la misma fila", said)
        # Muy lejos una de otra son de otro bloque.
        self.assertEqual(tidiness_report(self.loads(101.6, 152.4).state()), [])

    def test_a_name_or_a_wire_over_a_part_is_told(self):
        ed = self.loads(101.6, 101.6)
        ed.do({"op": "label", "x": 99.06, "y": 101.6, "text": "activo", "kind": "local", "side": "right"})
        self.assertIn("la etiqueta activo está encima de R1", tidiness_report(ed.state()))
        ed.labels.clear()
        ed.do({"op": "wire", "points": [[96.52, 101.6], [106.68, 101.6]]})
        self.assertEqual(tidiness_report(ed.state()), ["un cable atraviesa R1"])
        out = draw(ed, {"do": "set", "ref": "R1", "value": "2k"})
        self.assertIn("un cable atraviesa R1", out["estetica"]["arreglar"])

    def test_a_name_on_its_own_wire_is_fine(self):
        ed = self.loads(101.6, 101.6)
        ed.do({"op": "wire", "points": [[101.6, 97.79], [101.6, 91.44], [90.17, 91.44]]})
        ed.do({"op": "label", "x": 91.44, "y": 91.44, "text": "salida", "kind": "local", "side": "right"})
        self.assertEqual(tidiness_report(ed.state()), [])

    def test_a_clean_circuit_says_nothing_and_the_rules_are_told(self):
        ed = FakeEditor()
        out = draw(ed, *RECTIFIER)
        self.assertNotIn("layout", out)
        self.assertNotIn("estetica", out)
        tools = {}
        register_draw_tools(lambda name, desc, *a: (lambda f: tools.setdefault(name, desc)),
                            ed.link)
        rules = tools["sch_draw"]
        for rule in ("izquierda", "derecha", "masa abajo", "10 mm", "2x2", "layout", "misma fila", "estetica", "block", "cajetín"):
            self.assertIn(rule, rules)

    def test_the_copy_for_the_erc_finds_the_project_libraries(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, copy = Path(tmp) / "p", Path(tmp) / "c"
            project.mkdir()
            copy.mkdir()
            (project / "sym-lib-table").write_text('(uri "${KIPRJMOD}/mias.kicad_sym")', encoding="utf-8")
            (project / "diode.mod").write_text(".model D D", encoding="utf-8")
            link = mock.Mock(ready=True)
            link.do.return_value = {"source": str(project / "a.kicad_sch"), "path": str(copy / "a.kicad_sch")}
            self.assertEqual(snapshot(link, copy), str(copy / "a.kicad_sch"))
            self.assertIn(f"{project.as_posix()}/mias.kicad_sym",
                          (copy / "sym-lib-table").read_text(encoding="utf-8"))
            self.assertTrue((copy / "diode.mod").is_file())

    def test_a_part_keeps_its_texts_off_the_others(self):
        ed = FakeEditor()
        ed.others.append({"id": "t", "kind": "text", "box": [95, 90, 130, 95]})
        ed.texts = [-3, -8, 3, -4]      # referencia y valor encima del cuerpo
        for _ in range(3):
            draw(ed, {"do": "place", "lib": "Device:D", "x": 100, "y": 100})
        parts = ed.state()["symbols"]
        boxes = [t for s in parts for t in s["texts"]] + [[95, 90, 130, 95]]
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:] + [s["body"] for s in parts]:
                self.assertFalse(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3], (a, b))

    def test_random_edits_keep_exactly_the_nets_asked(self):
        for seed in range(40):
            rnd = random.Random(seed)
            ed, nets = FakeEditor(), {}
            for i in range(6):
                ref = f"R{i + 1}"
                draw(ed, {"do": "place", "lib": rnd.choice(["Device:R", "Device:C", "Device:D"]), "ref": ref,
                          "x": 60 + 30 * (i % 3), "y": 60 + 35 * (i // 3), "rot": rnd.choice([0, 90])})
                nets.update({f"{ref}.{n}": {f"{ref}.{n}"} for n in "12"})
            for _ in range(14):
                kind = rnd.choice(["connect"] * 4 + ["move"] * 3 + ["disconnect", "delete"])
                if kind == "connect":
                    a, b = rnd.sample(sorted(nets), 2)
                    step = {"do": kind, "from": a, "to": b}
                    if nets[a] is not nets[b]:
                        nets[a] |= nets[b]
                        for p in list(nets[b]):
                            nets[p] = nets[a]
                elif kind == "move":
                    step = {"do": kind, "ref": rnd.choice(sorted(nets))[:-2], "x": rnd.randrange(50, 150),
                            "y": rnd.randrange(50, 130)}
                elif kind == "disconnect":
                    a = rnd.choice(sorted(nets))
                    step = {"do": kind, "pins": [a]}
                    nets[a].discard(a)
                    nets[a] = {a}
                else:
                    ref = rnd.choice(sorted(nets))[:-2]
                    if len(nets) <= 6:
                        continue
                    step = {"do": kind, "refs": [ref]}
                    for p in (f"{ref}.1", f"{ref}.2"):
                        nets.pop(p).discard(p)
                out = draw(ed, step)
                real = {p: set(q) for p, q in ed.nets().items()}
                self.assertEqual(real, nets, (seed, step, out.get("failed")))

    def at(self, ed, ref):
        return next(s["at"] for s in ed.state()["symbols"] if s["ref"] == ref)

    def powers(self, ed):
        return [s for s in ed.state()["symbols"] if s["power"]]

    def test_a_button_and_its_pull_up_share_one_wire_and_one_name(self):
        """El caso real: IO0_BOOT dos veces a pocos mm, una encima de la resistencia."""
        ed = FakeEditor()
        out = draw(ed, {"do": "place", "lib": "Device:D", "ref": "D1", "x": 100, "y": 100, "rot": 180},
                   {"do": "place", "lib": "Device:R", "ref": "R4", "x": 113, "y": 97},
                   {"do": "power", "name": "+5V", "pin": "R4.1"},
                   {"do": "label", "pin": "D1.K", "text": "IO0_BOOT"},
                   {"do": "label", "pin": "R4.2", "text": "IO0_BOOT"})
        self.assertEqual([la["text"] for la in ed.labels.values()], ["IO0_BOOT"])
        self.same(ed, "D1.1", "R4.2")
        self.assertNotIn("estetica", out)
        [five] = self.powers(ed)
        self.assertEqual(five["at"][0], self.at(ed, "R4")[0])      # recto encima de la resistencia

    def test_two_far_names_stay_as_names(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 60, "y": 60},
             {"do": "place", "lib": "Device:R", "ref": "R2", "x": 150, "y": 60},
             {"do": "label", "pin": "R1.1", "text": "SDA"}, {"do": "label", "pin": "R2.1", "text": "SDA"})
        self.assertEqual(len(ed.labels), 2)
        self.same(ed, "R1.1", "R2.1")

    def test_names_and_power_never_land_on_something(self):
        ed = FakeEditor()
        ed.others.append({"id": "t", "kind": "text", "text": "nota", "box": [101, 104, 125, 108]})
        out = draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 101.6, "y": 95},
                   {"do": "label", "pin": "R1.2", "text": "SALIDA_LARGA"},
                   {"do": "power", "name": "+5V", "pin": "R1.1"})
        self.assertNotIn("estetica", out)

    def test_a_led_goes_straight_under_its_resistor_with_its_ground(self):
        led = ((-1.27, -1.27, 1.27, 5.0), {"1": ("K", 0, 3.81), "2": ("A", 0, -3.81)}, "D")
        with mock.patch.dict(LIBS, {"Test:LED": led}):
            ed = FakeEditor()
            draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 101.6, "y": 88.9},
                 {"do": "place", "lib": "Test:LED", "ref": "D1", "x": 106.68, "y": 109.22},
                 {"do": "power", "name": "GND", "pin": "D1.K"},
                 {"do": "connect", "from": "R1.2", "to": "D1.A"})
            self.assertEqual(self.at(ed, "R1")[0], self.at(ed, "D1")[0])
            [gnd] = self.powers(ed)
            self.assertEqual(gnd["at"][0], self.at(ed, "D1")[0])
            self.assertFalse(ed.labels)             # las flechas del LED no tapian su salida

    def test_what_the_person_moved_is_not_lined_up(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 101.6, "y": 88.9},
             {"do": "place", "lib": "Device:R", "ref": "R2", "x": 101.6, "y": 114.3})
        for i in ed.items.values():
            i["x"] += 2.54 if i["ref"] == "R2" else -1.27
        was = self.at(ed, "R1"), self.at(ed, "R2")
        draw(ed, {"do": "connect", "from": "R1.2", "to": "R2.1"})
        self.assertEqual((self.at(ed, "R1"), self.at(ed, "R2")), was)

    def test_one_power_symbol_per_line(self):
        ed = FakeEditor()
        draw(ed, *({"do": "place", "lib": "Device:C", "ref": f"C{i}", "x": 80 + 15.24 * i, "y": 100} for i in (1, 2, 3)),
             *({"do": "power", "name": "+5V", "pin": f"C{i}.1"} for i in (1, 2, 3)),
             {"do": "connect", "from": "C1.1", "to": "C2.1"}, {"do": "connect", "from": "C2.1", "to": "C3.1"})
        self.assertEqual(len(self.powers(ed)), 1)
        self.same(ed, "C1.1", "C2.1", "C3.1")

    def test_a_moved_part_takes_its_power_and_its_name(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 101.6, "y": 101.6},
             {"do": "power", "name": "GND", "pin": "R1.2"}, {"do": "label", "pin": "R1.1", "text": "SDA"})
        out = draw(ed, {"do": "move", "ref": "R1", "x": 152.4, "y": 76.2})
        [gnd], [name] = self.powers(ed), list(ed.labels.values())
        self.assertEqual(gnd["at"][0], self.at(ed, "R1")[0])
        self.assertLess(abs(name["at"][0] - self.at(ed, "R1")[0]), 5)
        self.assertNotIn("estetica", out)

    def test_nothing_goes_into_the_title_block(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 230, "y": 180},
             {"do": "power", "name": "GND", "pin": "R1.2"})
        self.assertFalse([t for t in tidiness_report(ed.state()) if "cajetín" in t])

    def blocks(self, *more):
        ed = FakeEditor()
        out = draw(ed, *({"do": "place", "lib": "Device:R", "ref": f"R{i}", "x": 80 + 12.7 * i, "y": 100} for i in range(1, 5)),
                   {"do": "connect", "from": "R1.1", "to": "R2.1"}, {"do": "power", "name": "GND", "pin": "R1.2"},
                   {"do": "label", "pin": "R3.1", "text": "SDA"}, *more,
                   {"do": "block", "title": "Uno", "refs": ["R1", "R2"]},
                   {"do": "block", "title": "Dos", "refs": ["R3", "R4"]})
        return ed, out, [o["box"] for o in ed.others if o["kind"] == "frame"]

    def test_each_block_gets_a_frame_and_none_overlap(self):
        ed, out, (a, b) = self.blocks()
        self.assertFalse(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3], (a, b))
        self.same(ed, "R1.1", "R2.1")
        self.same(ed, "R1.2")
        self.same(ed, "R3.1")
        self.assertNotIn("estetica", out)
        # El marco sigue a sus piezas; no se duplica.
        draw(ed, {"do": "move", "ref": "R2", "x": 60, "y": 60})
        self.assertEqual(sum(o["kind"] == "frame" for o in ed.others), 2)
        self.assertEqual([t for t in tidiness_report(ed.state()) if "marco" in t], [])

    def test_a_frame_the_person_removed_does_not_come_back(self):
        ed, _out, _frames = self.blocks()
        ed.others = [o for o in ed.others if o["kind"] != "frame"]
        draw(ed, {"do": "set", "ref": "R1", "value": "2k"})
        self.assertFalse([o for o in ed.others if o["kind"] == "frame"])

    def test_blocks_joined_by_a_wire_are_told_to_use_names(self):
        ed, out, _frames = self.blocks({"do": "connect", "from": "R2.2", "to": "R3.2"},
                                       {"do": "block", "title": "Tres", "refs": ["R1", "R4"]})
        self.same(ed, "R2.2", "R3.2")
        self.assertTrue(any("únelos con etiquetas" in n for n in out["notes"]))

    def test_random_names_power_and_blocks_keep_the_nets(self):
        for seed in range(25):
            rnd = random.Random(seed)
            ed, nets = FakeEditor(), {}
            for i in range(6):
                draw(ed, {"do": "place", "lib": rnd.choice(["Device:R", "Device:C", "Device:D"]), "ref": f"R{i + 1}",
                          "x": 60 + 18 * (i % 3), "y": 60 + 25 * (i // 3), "rot": rnd.choice([0, 90])})
                nets.update({f"R{i + 1}.{n}": {f"R{i + 1}.{n}"} for n in "12"})
            named: dict[str, str] = {}
            for _ in range(12):
                kind, pin = rnd.choice(["connect", "label", "power", "move", "block"]), rnd.choice(sorted(nets))
                joins = []
                if kind == "connect":
                    other = rnd.choice(sorted(nets))
                    step, joins = {"do": kind, "from": pin, "to": other}, [pin, other]
                elif kind == "move":
                    step = {"do": kind, "ref": pin[:2], "x": rnd.randrange(50, 150), "y": rnd.randrange(50, 130)}
                elif kind == "block":
                    a, b = rnd.sample(["R1", "R2", "R3", "R4"], 2)
                    step = {"do": kind, "title": rnd.choice(["A", "B"]), "refs": [a, b]}
                else:
                    name = rnd.choice(["SDA", "SCL"] if kind == "label" else ["GND", "+5V"])
                    step = {"do": kind, "pin": pin, "text": name, "name": name}
                    joins = [pin, named.setdefault(name, pin)]
                if joins and nets[joins[0]] is not nets[joins[1]]:
                    nets[joins[0]] |= nets[joins[1]]
                    for p in list(nets[joins[1]]):
                        nets[p] = nets[joins[0]]
                out = draw(ed, step)
                real = {p: {x for x in q if x[0] != "#"} for p, q in ed.nets().items() if p[0] != "#"}
                self.assertEqual(real, nets, (seed, step, out.get("notes"), out.get("failed")))

    def test_deleting_a_part_takes_its_own_wires(self):
        ed = FakeEditor()
        draw(ed, *RECTIFIER)
        draw(ed, {"do": "delete", "refs": ["R2"]})
        self.same(ed, "D1.1", "C1.1")
        ends = [tuple(p) for w in ed.wires.values() for p in (w["a"], w["b"])]
        pins = [tuple(p["at"]) for s in ed.state()["symbols"] for p in s["pins"]]
        self.assertFalse([e for e in ends if ends.count(e) == 1 and e not in pins])

    def test_the_small_symbol_is_used_when_the_library_has_it(self):
        from kicad_ai.draw.sheet import small
        for big, little in (("R", "R_Small"), ("C_Polarized", "C_Polarized_Small"), ("R_US", "R_Small_US"),
                            ("D_TVS", "D_TVS_Small"), ("Crystal_GND24", "Crystal_GND24_Small"),
                            ("Fuse", "Fuse_Small"), ("D_Schottky_Filled", "D_Schottky_Small_Filled"),
                            ("L_Coupled_1243", "L_Coupled_Small_1243"), ("R_Small", "R_Small"),
                            ("Q_NMOS", "Q_NMOS"), ("Rotary_Encoder", "Rotary_Encoder"), ("LED", "LED_Small")):
            self.assertEqual(small(f"Device:{big}"), f"Device:{little}")
        self.assertEqual(small("Driver_Motor:R"), "Driver_Motor:R")
        ed = FakeEditor()
        with mock.patch.dict(LIBS, {"Device:R_Small": ((-0.8, -1.3, 0.8, 1.3), {
                "1": ("", 0, -2.54), "2": ("", 0, 2.54)}, "R")}):
            draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100},
                 {"do": "place", "lib": "Device:D", "ref": "D1", "x": 120, "y": 100})
            self.assertEqual([i["lib"] for i in ed.items.values()], ["Device:R_Small", "Device:D"])

    def test_a_part_turns_to_leave_ground_down_and_power_up(self):
        def down_of(rot, *steps):
            ed = FakeEditor()
            out = draw(ed, {"do": "place", "lib": "Simulation_SPICE:VSIN", "ref": "V1", "x": 60, "y": 100},
                       {"do": "place", "lib": "Device:R", "ref": "R1", "x": 120, "y": 100, "rot": rot}, *steps)
            self.assertNotIn("failed", out)
            part = next(s for s in ed.state()["symbols"] if s["ref"] == "R1")
            (_, y1), (_, y2) = (p["at"] for p in part["pins"])
            return (y2 > y1) - (y2 < y1)
        for rot in (0, 90, 180, 270):
            self.assertEqual(down_of(rot, {"do": "power", "name": "GND", "pin": "R1.2"}), 1)
            self.assertEqual(down_of(rot, {"do": "power", "name": "GND", "pin": "R1.1"}), -1)
            self.assertEqual(down_of(rot, {"do": "power", "name": "+5V", "pin": "R1.2"}), -1)
            # La masa llega por otra pieza.
            self.assertEqual(down_of(rot, {"do": "connect", "from": "V1.2", "to": "R1.1"},
                                     {"do": "power", "name": "GND", "pin": "V1.2"}), -1)
        self.assertEqual(down_of(90), 0)        # sin saber qué se le une, se queda como la pidió

    def test_a_series_part_looks_at_both_neighbours(self):
        ed = FakeEditor()
        draw(ed, {"do": "place", "lib": "Device:C", "ref": "C1", "x": 60, "y": 100},
             {"do": "place", "lib": "Device:C", "ref": "C2", "x": 140, "y": 100},
             {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 90, "rot": 270},
             {"do": "connect", "from": "C1.1", "to": "R1.1"}, {"do": "connect", "from": "R1.2", "to": "C2.1"})
        [r] = [s for s in ed.state()["symbols"] if s["ref"] == "R1"]
        self.assertLess(r["pins"][0]["at"][0], r["pins"][1]["at"][0])

    def test_the_sheet_grows_when_it_gets_crowded(self):
        big = ((-25, -70, 25, 70), {"1": ("", -27.94, 0), "2": ("", 27.94, 0)}, "U")
        ed = FakeEditor()
        with mock.patch.dict(LIBS, {"KiCad_AI:P4": big}):
            out = draw(ed, *({"do": "place", "lib": "KiCad_AI:P4", "ref": f"U{k}", "x": 50 + 80 * k, "y": 100}
                             for k in (1, 2, 3)))
            self.assertGreater(ed.page[0], 297)
            self.assertIn("la hoja ahora es A", " ".join(out["notes"]))
            self.assertFalse([m for m in tidiness_report(ed.state()) if "se sale" in m])
            self.assertEqual(draw(ed, {"do": "page", "size": "A1"})["done"], 1)
            self.assertEqual(ed.page, [841, 594])

    def test_no_more_parts_until_what_is_drawn_is_framed(self):
        from kicad_ai.draw.sheet import SheetError
        ed = FakeEditor()
        ed.page = [594, 420]
        draw(ed, *({"do": "place", "lib": "Device:R", "ref": f"R{k}", "x": 40 + 20 * (k % 8),
                    "y": 50 + 25 * (k // 8)} for k in range(1, 17)))
        more = {"do": "place", "lib": "Device:R", "ref": "R30", "x": 300, "y": 300}
        with self.assertRaisesRegex(SheetError, "enmarca con block.*R16"):
            draw(ed, more)
        self.assertEqual(draw(ed, {"do": "set", "ref": "R1", "value": "1k"})["done"], 1)   # arreglar sí se puede
        frame = {"do": "block", "title": "Divisores", "refs": [f"R{k}" for k in range(1, 17)]}
        self.assertEqual(draw(ed, frame, more)["done"], 2)
        # Tras dos avisos seguidos no se queda atascada.
        ed.link.blocks.clear()
        for _ in range(2):
            with self.assertRaises(SheetError):
                draw(ed, {**more, "ref": "R31"})
        self.assertEqual(draw(ed, {**more, "ref": "R31"})["done"], 1)

    def test_an_error_is_told_and_the_rest_goes_on(self):
        ed = FakeEditor()
        out = draw(ed, {"do": "place", "lib": "No:Existe", "x": 50, "y": 50},
                   {"do": "place", "lib": "Device:R", "ref": "R1", "x": 50, "y": 50},
                   {"do": "connect", "from": "R1.7", "to": "R1.1"})
        self.assertEqual(out["done"], 1)
        self.assertIn("No está el símbolo", out["failed"][0]["error"])
        self.assertIn("Tiene: 1, 2", out["failed"][1]["error"])

    def test_wire_is_seen_growing(self):
        points = [(0, 0), (10, 0), (10, 10)]
        steps = wiring.grow(points, 4)
        self.assertEqual(steps[0], [(0, 0), (5, 0)])
        self.assertEqual(steps[-1], [(0, 0), (10, 0), (10, 5)])

    def test_progress_names_every_step(self):
        ed = FakeEditor()
        said = []
        ed.link.on_progress = said.append
        draw(ed, *RECTIFIER[:2])
        self.assertEqual(said, ["Poniendo V1 · 1 de 2", "Poniendo R1 1k · 2 de 2"])

    def test_look_lists_loose_pins(self):
        ed = FakeEditor()
        draw(ed, RECTIFIER[0], RECTIFIER[1], RECTIFIER[5])
        seen = describe(ed.state())
        self.assertEqual(seen["unconnected_pins"], ["V1.2", "R1.2"])

    def test_clear_empties_the_sheet(self):
        fake = FakeEditor()
        draw_steps(fake.link, RECTIFIER, 0)
        out = draw_steps(fake.link, [{"do": "clear"}], 0)
        self.assertEqual((out["done"], out.get("failed")), (1, None))
        self.assertFalse(fake.items or fake.wires or fake.labels)

    def test_a_silent_editor_is_asked_again_only_to_read(self):
        link, seen = EditorLink(), []
        link.attach(lambda call, order: seen.append(order["op"]) or (
            link.answer(call, {"ok": True}) if len(seen) == 2 else None))
        self.assertTrue(link.do("state", timeout=0.05)["ok"])
        seen.clear()
        with self.assertRaises(EditorError):
            link.do("wire", timeout=0.05)
        self.assertEqual(seen, ["wire"])

    def test_what_the_person_writes_wins_over_the_selector(self):
        link, tools = FakeEditor().link, {}
        link.layout = lambda: "bloques"
        register_draw_tools(lambda name, *_a: lambda f: tools.setdefault(name, f), link, lambda: "")
        order = {"inside": [], "outside": []}
        with self.assertRaisesRegex(SheetError, "requested"):
            tools["sch_hierarchy"](order)
        with self.assertRaisesRegex(SheetError, "qué cuadros"):
            tools["sch_hierarchy"]({**order, "requested": True})

    def test_finding_a_symbol_never_waits_for_the_editor(self):
        tools, link = {}, EditorLink()
        link.attach(lambda *_: self.fail("no hace falta el editor"))
        register_draw_tools(lambda name, *_a: lambda f: tools.setdefault(name, f), link, lambda: "")
        with mock.patch("kicad_ai.components.panel.search", return_value={"hits": []}):
            self.assertEqual(tools["sch_find_symbol"]({"query": "ESP32-S3"}), {"symbols": []})

    def test_works_elsewhere_while_the_person_edits_a_block(self):
        ed = FakeEditor()
        said = []
        ed.link.on_progress, ed.link.name = said.append, "Ana"
        draw_steps(ed.link, [{"do": "place", "lib": "Device:R", "x": 50.8, "y": 50.8, "ref": "R1"}], pause_s=0)
        ed.person = {"here": True, "wire": True, "sheet": "/", "box": [30, 30, 70, 70], "block": "USB"}
        out = draw_steps(ed.link, [
            {"do": "move", "ref": "R1", "x": 101.6, "y": 50.8},
            {"do": "place", "lib": "Device:R", "x": 55.88, "y": 60.96, "ref": "R2"},
            {"do": "place", "lib": "Device:R", "x": 152.4, "y": 101.6, "ref": "R3"},
            {"do": "letters"}], pause_s=0)
        self.assertEqual([f["step"] for f in out["failed"]], [1, 2, 4])
        self.assertIn("«USB»", out["failed"][0]["error"])
        self.assertEqual(out["done"], 1)
        self.assertEqual({s["ref"]: s["at"] for s in ed.state()["symbols"]}["R1"], [50.8, 50.8])
        self.assertTrue(any(s.startswith("Ana está trabajando en «USB» · Poniendo R3") for s in said))
        self.assertIn("«USB»", describe(ed.state())["persona"])
        self.assertNotIn("Ana", str(out))       # a la IA no le llega el nombre

    def test_the_sheet_the_person_is_in_is_left_for_the_end(self):
        for frees in (True, False):
            ed, said = FakeEditor(), []
            for title in ("USB", "Radio"):
                draw_steps(ed.link, [{"do": "open", "title": "/"}], pause_s=0)
                ed.link.do("sheet", name=title, x=50.8 if title == "USB" else 127.0, y=50.8, w=25.4, h=25.4, pins=[])
                draw_steps(ed.link, [{"do": "open", "title": title},
                                     {"do": "place", "lib": "Device:R", "x": 50.8, "y": 50.8}], pause_s=0)
            usb = next(p for p in ed.state()["sheets"] if "USB" in p)
            ed.person = {"sheet": usb, "wire": False}

            def progress(text):
                said.append(text)
                if frees and "Radio" in text:
                    ed.person = None
            ed.link.on_progress, ed.link.name = progress, "Ana"
            done, held, _bad = compact.tidy_all(LiveSheet(ed.link, 0), ["USB", "Radio"])
            self.assertEqual((done, held), (["«Radio»", "«USB»"], []) if frees else (["«Radio»"], ["«USB»"]))
            self.assertIn("Ana está trabajando en la hoja «USB» · Ordenando Radio", said)

    def test_first_order_of_a_turn_goes_to_the_sheet_in_view(self):
        ed = FakeEditor()
        ed.link.new_turn()
        ed.link.do("state")
        ed.link.do("state")
        self.assertIn("fresh", ed.log[0])
        self.assertNotIn("fresh", ed.log[1])

    def test_waits_while_the_person_is_busy(self):
        ed = FakeEditor()
        ed.busy = 1
        self.assertTrue(ed.link.do("finish")["ok"])

    def test_without_editor_says_what_to_do(self):
        with self.assertRaisesRegex(EditorError, "Abre el esquemático"):
            EditorLink().do("state")

    def test_answers_from_another_thread(self):
        link = EditorLink()
        link.attach(lambda call, order: threading.Timer(
            0.02, link.answer, (call, {"ok": True, "n": call})).start())
        self.assertEqual(link.do("state")["n"], 1)


if __name__ == "__main__":
    unittest.main()
