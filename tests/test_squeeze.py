# KiCad AI - asistente de diseño electrónico para KiCad
# SPDX-License-Identifier: GPL-3.0-or-later
"""Apretar un bloque: menos hueco, mismas conexiones y nada encima de las letras."""

import random
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

from fakesheet import FakeEditor  # noqa: E402
from kicad_ai.draw import compact, names, spots, squeeze  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet, SheetError  # noqa: E402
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

    def test_a_t_in_the_middle_of_a_wire_stays_joined(self):
        self.draw(put("Test:Chip", "U1", 60, 80), put("Device:R", "R1", 150, 60), put("Device:R", "R2", 150, 110))
        state = self.ed.state()
        a, b = (next(p["at"] for s in state["symbols"] if s["ref"] == r for p in s["pins"] if p["num"] == n)
                for r, n in (("R1", "2"), ("R2", "1")))
        middle = [a[0], squeeze.mm(squeeze.cell([a[0], (a[1] + b[1]) / 2]))[1]]
        out = next(p["at"] for s in state["symbols"] if s["ref"] == "U1" for p in s["pins"] if p["name"] == "OUT")
        for points in ([a, b], [middle, [out[0] + 25.4, middle[1]], [out[0] + 25.4, out[1]], out]):
            self.ed.link.do("wire", points=points)
        nets = LiveSheet.pins_joined(self.ed.state())
        self.assertTrue(any(len(g) == 3 for g in nets))
        state = self.ed.state()
        for axis in (0, 1):
            state = squeeze._tight(state, axis)
            self.assertEqual(LiveSheet.pins_joined(state), nets)

    def test_neighbour_test_points_stand_in_a_row(self):
        for nums in (("A5", "B5"), ("A7", "B7")):
            self.ed = FakeEditor()
            self.draw(put("Test:Usb", "J1", 60, 80))
            legs = {p["num"]: p["at"] for s in self.ed.state()["symbols"] for p in s["pins"]}
            for i, num in enumerate(nums, start=1):
                at = legs[num]
                x = squeeze.mm(squeeze.cell((at[0] + 5.08 * i, 0)))[0]
                self.ed.link.do("symbol", lib="Connector:TestPoint", ref=f"TP{i}", x=x, y=at[1] - 1.27 * (2 - i), value=f"UART_{i}X")
                self.ed.link.do("wire", points=[at, [x, at[1]], [x, at[1] - 1.27 * (2 - i)]] if i == 1 else [at, [x, at[1]]])
            nets = LiveSheet.pins_joined(self.ed.state())
            self.assertEqual(sum(len(g) == 2 for g in nets), 2)
            self.draw({"do": "compact"})
            state = self.ed.state()
            a, b = (next(s for s in state["symbols"] if s["ref"] == r) for r in ("TP1", "TP2"))
            self.assertEqual(LiveSheet.pins_joined(state), nets)
            self.assertEqual(a["at"][1], b["at"][1])
            self.assertLess(a["at"][0], b["at"][0])
            self.assertEqual(tidiness_report(state), [])

    def test_a_staircase_of_capacitors_becomes_level(self):
        steps = [put("Test:Chip", "U1", 100, 120), {"do": "power", "name": "+5V", "pin": "U1.VM"}]
        for i, y in enumerate((60, 65, 70), start=1):
            steps += [put("Device:C", f"C{i}", 150 + 15 * i, y), {"do": "power", "name": "+5V", "pin": f"C{i}.1"},
                      {"do": "power", "name": "GND", "pin": f"C{i}.2"}]
        self.draw(*steps)
        nets = LiveSheet.pins_joined(self.ed.state())
        self.draw({"do": "compact"})
        state = self.ed.state()
        self.assertEqual(LiveSheet.pins_joined(state), nets)
        self.assertEqual(len({s["at"][1] for s in state["symbols"] if s["ref"].startswith("C")}), 1)

    def test_empty_frames_go_away(self):
        self.draw(put("Device:R", "R1", 100, 100), {"do": "power", "name": "GND", "pin": "R1.2"},
                  {"do": "power", "name": "+5V", "pin": "R1.1"}, {"do": "block", "title": "Lleno", "refs": ["R1"]})
        self.ed.link.do("block", x0=20, y0=150, x1=60, y1=180, text="Vacío")
        self.assertIn("Vacío", [o.get("text") for o in self.ed.state()["others"]])
        self.draw({"do": "compact"})
        self.assertEqual([o["text"] for o in self.ed.state()["others"] if o["kind"] == "text"], ["Lleno"])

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

    def test_wires_leave_the_pin_straight_before_turning(self):
        self.draw(put("Test:Chip", "U1", 60, 80), put("Device:C_Small", "C1", 90, 95), put("Device:C_Small", "C2", 97, 95),
                  {"do": "connect", "from": "C1.1", "to": "C2.1"}, {"do": "connect", "from": "C1.2", "to": "C2.2"},
                  {"do": "connect", "from": "U1.OUT", "to": "C1.1"}, {"do": "power", "name": "GND", "pin": "C2.2"},
                  {"do": "power", "name": "GND", "pin": "U1.GND"})
        nets = LiveSheet.pins_joined(self.ed.state())
        self.draw({"do": "compact"})
        state = self.ed.state()
        self.assertEqual(LiveSheet.pins_joined(state), nets)
        self.assertEqual(squeeze._roots(state, state["wires"]), 0)

    def test_compacting_twice_changes_nothing(self):
        self.draw(put("Test:Chip", "U1", 60, 80), put("Device:C_Small", "C1", 100, 95), put("Device:C_Small", "C2", 120, 95),
                  {"do": "connect", "from": "U1.VDD", "to": "C1.1"}, {"do": "connect", "from": "C1.1", "to": "C2.1"},
                  {"do": "power", "name": "+5V", "pin": "U1.VDD"}, {"do": "power", "name": "GND", "pin": "C1.2"},
                  {"do": "power", "name": "GND", "pin": "C2.2"}, {"do": "compact"})
        there = {s["ref"]: s["at"] for s in self.ed.state()["symbols"] if not s["power"]}
        self.draw({"do": "compact"})
        self.assertEqual({s["ref"]: s["at"] for s in self.ed.state()["symbols"] if not s["power"]}, there)

    def test_twin_groups_hang_at_the_same_height(self):
        self.draw(put("Device:R", "R1", 60, 60), put("Device:C_Small", "C1", 60, 80), put("Device:R", "R2", 85, 67), put("Device:C_Small", "C2", 85, 87),
                  *({"do": "connect", "from": f"R{i}.2", "to": f"C{i}.1"} for i in (1, 2)),
                  *({"do": "power", "name": "+5V", "pin": f"R{i}.1"} for i in (1, 2)),
                  *({"do": "power", "name": "GND", "pin": f"C{i}.2"} for i in (1, 2)))
        state = {**self.ed.state(), "others": []}
        self.assertEqual(squeeze._stairs(state), 1)
        new = squeeze.better(state)[0]
        y = {s["ref"]: s["at"][1] for s in new["symbols"]}
        self.assertEqual(y["R1"], y["R2"])
        self.assertEqual(LiveSheet.pins_joined(new), LiveSheet.pins_joined(state))

    def test_letters_go_back_when_the_way_is_clear(self):
        self.draw(put("Device:C_Small", "C1", 100, 80, rot=90), put("Device:C_Small", "C2", 100, 84, rot=90))
        state = {**self.ed.state(), "others": []}
        for s in state["symbols"]:          # como si las dos hubieran acabado arriba
            up = 6 if s["ref"] == "C1" else 7
            s["texts"] = [[s["at"][0] - 2, s["at"][1] - up - k, s["at"][0] + 2, s["at"][1] - up - k + 0.9] for k in (1.2, 0)]
        one, two = sorted(squeeze._letters(state, True)["symbols"], key=lambda s: s["ref"])
        self.assertTrue(all(b[3] < one["at"][1] for b in one["texts"]))
        self.assertTrue(all(b[1] > two["at"][1] for b in two["texts"]))
        self.assertLess(one["at"][1] - max(b[3] for b in one["texts"]), 3)

    def test_neighbours_on_the_same_rail_share_one_symbol(self):
        self.draw(put("Device:R", "R1", 60, 80, rot=90), put("Device:C", "C1", 72, 90), put("Device:C", "C2", 82, 90),
                  {"do": "power", "name": "+5V", "pin": "R1.2"}, {"do": "connect", "from": "C1.1", "to": "C2.1"},
                  {"do": "power", "name": "+5V", "pin": "C2.1"},
                  {"do": "power", "name": "GND", "pin": "C1.2"}, {"do": "power", "name": "GND", "pin": "C2.2"})
        nets = LiveSheet.pins_joined(self.ed.state())
        self.draw({"do": "compact"})
        state = self.ed.state()
        self.assertEqual(LiveSheet.pins_joined(state), nets)
        self.assertEqual(sum(squeeze.spots.net_name(s) == "+5V" for s in state["symbols"]), 1)

    def test_nothing_strikes_a_label(self):
        self.draw(put("Test:Chip", "U1", 60, 80), put("Device:R", "R1", 100, 60), {"do": "label", "pin": "U1.OUT", "text": "SALIDA"})
        state = {**self.ed.state(), "others": []}
        [la], x = state["labels"], 0
        box, r = la["box"], next(s for s in state["symbols"] if s["ref"] == "R1")
        x = squeeze.mm(squeeze.cell(((box[0] + box[2]) / 2, 0)))[0]
        state["symbols"] = [squeeze._moved(s, (x - r["at"][0], box[3] + 2 - r["pins"][0]["at"][1])) if s is r else s for s in state["symbols"]]
        top = min(next(s for s in state["symbols"] if s["ref"] == "R1")["pins"], key=lambda p: p["at"][1])["at"]
        state["wires"] = [*state["wires"], {"id": "w", "net": "", "a": list(top), "b": [top[0], top[1] - 12.7]}]
        self.assertTrue(squeeze._struck(state))
        self.assertTrue(any("tacha la etiqueta SALIDA" in m for m in tidiness_report(state)))
        new = squeeze._clear(state)
        self.assertFalse(squeeze._struck(new))
        self.assertEqual(LiveSheet.pins_joined(new), LiveSheet.pins_joined(state))

    def test_a_label_goes_back_in_front_of_its_pin(self):
        self.draw(put("Test:Chip", "U1", 60, 80), {"do": "label", "pin": "U1.OUT", "text": "SALIDA"})
        state = {**self.ed.state(), "others": []}
        pin = next(p for s in state["symbols"] for p in s["pins"] if p["name"] == "OUT")["at"]
        far, low = pin[0] + 5.08, pin[1] + 10.16
        [la] = state["labels"]
        state["labels"] = [{**la, "at": [far, low], "box": [far, low - 1.4, far + 6, low]}]
        state["wires"] = [{"id": "a", "net": "", "a": pin, "b": [far, pin[1]]}, {"id": "b", "net": "", "a": [far, pin[1]], "b": [far, low]}]
        new = squeeze._tags(state)
        self.assertEqual(new["labels"][0]["at"][1], pin[1])
        self.assertEqual(LiveSheet.pins_joined(new), LiveSheet.pins_joined(state))

    def test_no_label_is_glued_to_a_pin_a_corner_or_another_wire(self):
        """Corrección de una persona: «las etiquetas no pueden ir pegadas nunca, siempre un cable corto»."""
        self.draw(put("Test:Chip", "U1", 60, 80), put("Device:R", "R1", 100, 60), put("Device:R", "R2", 100, 110),
                  {"do": "connect", "from": "U1.OUT", "to": "R1.2"},
                  {"do": "label", "pin": "U1.OUT", "text": "SALIDA"}, {"do": "label", "pin": "U1.VM", "text": "MOTOR", "kind": "hier"},
                  {"do": "label", "pin": "U1.CFG", "text": "MODO"}, {"do": "label", "pin": "R2.1", "text": "MODO"})
        for _again in range(2):
            state = self.ed.state()
            self.assertEqual([la["text"] for la in state["labels"] if spots.stuck(state, la)], [])
            self.draw({"do": "compact"})

    def test_glued_labels_get_their_own_wire(self):
        self.draw(put("Test:Chip", "U1", 60, 80), put("Device:R", "R1", 100, 60))
        state = {**self.ed.state(), "others": []}
        pin = {s["ref"] + p["num"]: p["at"] for s in state["symbols"] for p in s["pins"]}
        (x, y), (u, v) = pin["U14"], pin["R12"]
        one = {"id": "l", "text": "SALIDA", "kind": "hier", "side": "right"}
        wires = [{"id": "a", "net": "", "a": [x, y], "b": [u, y]}, {"id": "b", "net": "", "a": [u, y], "b": [u, v]}]
        for at in ([x, y], [u, y], [x + 5.08, y], [u, y - 2.54]):       # pin, codo y en medio de los dos cables
            with self.subTest(at=at):
                before = {**state, "wires": wires, "labels": [{**one, "at": at, "box": list(spots.label_box(at, "SALIDA", "hier", "right"))}]}
                self.assertTrue(spots.stuck(before, before["labels"][0]))
                after = squeeze._tabs(before)
                self.assertFalse(spots.stuck(after, after["labels"][0]))
                self.assertEqual(LiveSheet.pins_joined(after), LiveSheet.pins_joined(before))
                self.assertTrue(spots.Occupied(after, {"l", *(w["id"] for w in after["wires"])}).free(names.grow(after["labels"][0]["box"], -0.1)))

    def test_a_name_never_sits_on_the_wire_of_another_net(self):
        """El texto de una etiqueta apoyado en otro cable parece el nombre de ese cable."""
        self.draw(put("Device:R", "R1", 60, 60), put("Device:R", "R2", 80, 60), {"do": "label", "pin": "R2.2", "text": "IO8_STR"})
        state = {**self.ed.state(), "others": []}
        x, y = next(p["at"] for s in state["symbols"] if s["ref"] == "R2" for p in s["pins"] if p["num"] == "2")
        low, tip = y + 2.54, [x - 1.27, y + 2.54]
        [la] = state["labels"]
        state["labels"] = [{**la, "at": tip, "side": "left", "box": list(spots.label_box(tip, "IO8_STR", "local", "left"))}]
        state["wires"] = [{"id": "a", "net": "", "a": [x, y], "b": [x, low]}, {"id": "b", "net": "", "a": [x, low], "b": tip},
                          {"id": "c", "net": "", "a": [x - 20.32, low], "b": [x - 2.54, low]}]
        self.assertTrue(spots.misread(state, state["labels"][0]))
        new = squeeze._tabs(state)
        self.assertFalse(any(f(new, la) for la in new["labels"] for f in (spots.misread, spots.stuck)))
        self.assertEqual(LiveSheet.pins_joined(new), LiveSheet.pins_joined(state))

    def test_crossed_wires_count_and_joined_ones_do_not(self):
        flat = {"a": [0, 12.7], "b": [25.4, 12.7]}
        self.assertEqual(squeeze._crossed({"wires": [flat, {"a": [12.7, 0], "b": [12.7, 25.4]}]}), 1)
        self.assertEqual(squeeze._crossed({"wires": [flat, {"a": [12.7, 0], "b": [12.7, 12.7]}]}), 0)

    def test_what_the_editor_forgets_on_undo_comes_back(self):
        """KiCad une tramos entre paso y paso, y al deshacer se pierde algún cable."""
        self.draw(put("Test:Chip", "U1", 60, 80), put("Device:R", "R1", 90, 80), {"do": "connect", "from": "U1.OUT", "to": "R1.1"},
                  {"do": "power", "name": "GND", "pin": "R1.2"}, {"do": "label", "pin": "U1.CFG", "text": "MODO"})
        sheet = LiveSheet(self.ed.link, 0)
        nets, real = sheet.joined_pins(), self.ed.link.do

        def forgetful(op, **o):
            out = real(op, **o)
            if op == "undo":
                self.ed.wires.clear()
                self.ed.labels.clear()
                self.ed.items = {k: i for k, i in self.ed.items.items() if not i["lib"].startswith("power:")}
                next(i for i in self.ed.items.values() if i["ref"] == "R1").update(x=100, rot=90)
            return out
        sheet.link.do = forgetful
        with self.assertRaises(SheetError) as caught:
            sheet.keeping_nets(lambda: sheet.link.do("wire", points=[(60, 50), (70, 50)]), lambda: False)
        self.assertNotIn("sch_check", str(caught.exception))
        self.assertEqual(sheet.joined_pins(), nets)

    def test_undoing_a_touch_up_stops_where_it_began(self):
        self.draw(put("Device:R", "R1", 60, 80), put("Device:R", "R2", 90, 80))
        sheet = LiveSheet(self.ed.link, 0)
        before, steps = sheet.state, len(self.ed.past)

        def change():
            sheet.link.do("wire", points=[(60, 60), (70, 60)])
            sheet.link.do("wire", points=[(60, 50), (70, 50)])
        for touch_up in (change, lambda: None):
            with self.assertRaises(SheetError):
                sheet.keeping_nets(touch_up, lambda: False)
            self.assertEqual(len(self.ed.past), steps)
            self.assertEqual(sheet.state, before)

    def test_what_cannot_get_closer_is_not_asked_again(self):
        """Tras ordenar, la IA no recibe otra vez el encargo que compact ya vio que no cabe."""
        draw_steps(self.ed.link, [put("Test:Chip", "U1", 90, 90)], pause_s=0)
        far = "C1 es el desacoplo de U1 y está lejos: júntalo con compact"
        other = "una patilla de R1 tacha la etiqueta X"
        with mock.patch("kicad_ai.draw.tools.tidiness_report", lambda state: [far, other]):
            asked = lambda x: draw_steps(self.ed.link, [put("Device:R", f"R{x}", x, 40)], pause_s=0)["estetica"]["arreglar"]
            self.assertEqual(asked(50), [far, other])
            compact.tidy(LiveSheet(self.ed.link, 0))
            self.assertEqual(asked(150), [other])

    def test_the_label_goes_at_the_end_of_a_straight_wire(self):
        """La tensión del conector va recta hasta encima de la patilla y baja; su etiqueta, en la punta."""
        self.draw(put("Test:Usb", "J1", 60.96, 81.28), put("Test:Esd", "U1", 111.76, 81.28),
                  put("Device:R", "R1", 88.9, 76.2), put("Device:R", "R2", 83.82, 73.66, rot=90),
                  *({"do": "connect", "from": a, "to": b} for a, b in (
                      ("J1.A5", "R1.1"), ("J1.B5", "R2.1"), ("J1.A7", "J1.B7"), ("J1.A6", "J1.B6"), ("J1.B7", "U1.1"),
                      ("J1.A6", "U1.3"), ("J1.A1", "J1.SH"), ("R2.2", "R1.2"))),
                  *({"do": "power", "name": "GND", "pin": p} for p in ("J1.A1", "R1.2", "U1.2")),
                  *({"do": "label", "text": t, "pin": p, "kind": "hier"} for t, p in (
                      ("USB_DM", "U1.6"), ("USB_DP", "U1.4"))))
        up, top = ([p["at"] for s in self.ed.state()["symbols"] if s["ref"] == r for p in s["pins"] if p["num"] == n][0]
                   for r, n in (("J1", "A4"), ("U1", "5")))
        low = top[1] - 2.54
        self.ed.link.do("wire", points=[up, [top[0] - 5.08, up[1]], [top[0] - 5.08, low], [top[0], low], top])
        self.ed.link.do("label", x=top[0] - 5.08, y=low, text="VBUS", kind="hier", side="left")
        nets = LiveSheet.pins_joined(self.ed.state())
        self.draw({"do": "compact"})
        state = self.ed.state()
        self.assertEqual(LiveSheet.pins_joined(state), nets)
        label = next(la for la in state["labels"] if la["text"] == "VBUS")
        up, top = ([p["at"] for s in state["symbols"] if s["ref"] == r for p in s["pins"] if p["num"] == n][0]
                   for r, n in (("J1", "A4"), ("U1", "5")))
        self.assertEqual((label["at"][1], label.get("side", "right")), (up[1], "right"))
        self.assertGreater(label["at"][0], top[0])
        self.assertIn([top[0], up[1]], [j["at"] for j in state["junctions"]])
        # Las dos CC, gemelas: una sobre otra, unidas por fuera y con su única masa acostada en medio.
        one, two = (next(s for s in state["symbols"] if s["ref"] == r) for r in ("R1", "R2"))
        self.assertEqual(one["at"][0], two["at"][0])
        self.assertEqual({s["at"][1] for s in (one, two)}, {self.pin("J1", n)[1] for n in ("A5", "B5")})
        lying = [s for s in state["symbols"] if s["power"] and s["rot"] in (90, 270)]
        self.assertEqual([s["at"][1] for s in lying], [(one["at"][1] + two["at"][1]) / 2])
        self.assertLess(max(t[3] for t in one["texts"]), one["body"][1])
        self.assertGreater(min(t[1] for t in two["texts"]), two["body"][3])

    def pin(self, ref, num):
        return next(p["at"] for s in self.ed.state()["symbols"] if s["ref"] == ref for p in s["pins"] if p["num"] == num)

    def test_side_pins_read_in_their_own_line(self):
        """Lo que va a masa por un lado del chip: cada patilla con su símbolo acostado, la resistencia en su
        línea y, en vez de un cable que rodea el chip, el mismo nombre en las dos patillas."""
        self.draw(put("Test:Driver", "U8", 120, 90), put("Device:R", "R19", 88.9, 88.9), put("Device:C_Small", "C12", 105, 60, rot=90),
                  {"do": "connect", "from": "C12.2", "to": "U8.1"}, {"do": "power", "name": "GND", "pin": "C12.1"},
                  {"do": "power", "name": "GND", "pin": "U8.24"}, {"do": "power", "name": "GND", "pin": "U8.5"},
                  {"do": "connect", "from": "U8.3", "to": "U8.5"}, {"do": "connect", "from": "U8.4", "to": "R19.1"},
                  {"do": "power", "name": "GND", "pin": "R19.2"}, {"do": "power", "name": "GND", "pin": "U8.9"},
                  {"do": "connect", "from": "U8.6", "to": "U8.1"},
                  *({"do": "label", "text": t, "pin": f"U8.{n}", "kind": "hier"} for t, n in (("M2_EN", 7), ("M2_PH", 8), ("SLEEP", 11))))
        nets = self.ed.nets()
        self.draw({"do": "compact"})
        state = self.ed.state()
        now = self.ed.nets()
        parts = lambda ns, k: {q for q in ns[k] if not q.startswith("#")}
        for key in (k for k in nets if not k.startswith("#")):
            self.assertEqual(parts(now, key), parts(nets, key), key)
        lying = {s["at"][1] for s in state["symbols"] if s["power"] and s["rot"] in (90, 270)}
        for num in ("3", "5", "9", "4"):
            self.assertIn(self.pin("U8", num)[1], lying, num)
        self.assertEqual(self.pin("R19", "1")[1], self.pin("U8", "4")[1])
        self.assertEqual(self.pin("R19", "2")[1], self.pin("U8", "4")[1])
        self.assertEqual([la["text"] for la in state["labels"]].count("DVDD"), 2)
        self.assertEqual(squeeze._crossed(state), 0)
        self.assertEqual(tidiness_report(state), [])

    def test_a_series_part_goes_in_the_row_it_feeds(self):
        """El segundo fusible, en la línea que alimenta: su cable no cruza la del primero."""
        self.draw(put("Device:D", "F1", 80.01, 101.6), put("Device:D", "F2", 80.01, 106.68), put("Test:Chip", "U9", 130, 110),
                  put("Test:Chip", "U10", 180, 90), {"do": "connect", "from": "F1.1", "to": "F2.1"},
                  {"do": "label", "text": "VBAT", "pin": "F1.1", "kind": "hier"},
                  {"do": "power", "name": "GND", "pin": "U9.3"}, {"do": "power", "name": "GND", "pin": "U10.3"})
        a, b = self.pin("F1", "2"), self.pin("U9", "5")
        self.ed.link.do("wire", points=[a, [b[0], a[1]], b] if a[1] < b[1] else [a, [a[0] + 30.48, a[1]], [a[0] + 30.48, b[1] - 5.08], [b[0], b[1] - 5.08], b])
        a, b, x = self.pin("F2", "2"), self.pin("U10", "5"), self.pin("F2", "2")[0] + 7.62
        self.ed.link.do("wire", points=[a, [x, a[1]], [x, b[1] - 5.08], [b[0], b[1] - 5.08], b])
        nets = self.ed.nets()
        self.assertEqual(squeeze._crossed(self.ed.state()), 1)
        self.draw({"do": "compact"})
        self.assertEqual(self.ed.nets(), nets)
        state = self.ed.state()
        self.assertEqual(squeeze._crossed(state), 0)
        self.assertLess(self.pin("F2", "2")[1], self.pin("F1", "2")[1])

    def test_the_letters_leave_the_pin_number_alone(self):
        """Con los nombres de patilla fuera, el número va al otro lado: ahí tampoco se escribe."""
        self.ed.texts = [1.27, -6, 6, -5]
        self.draw(put("Test:Esd", "U4", 100, 100), {"do": "power", "name": "+5V", "pin": "U4.5"}, {"do": "power", "name": "GND", "pin": "U4.2"})
        chip = next(s for s in self.ed.state()["symbols"] if s["ref"] == "U4")
        top = self.pin("U4", "5")
        self.assertTrue(chip["texts"])
        for t in chip["texts"]:
            self.assertFalse(names.touch(t, (top[0] - 1.6, top[1], top[0] + 1.6, chip["body"][1])), t)

    def test_the_frame_holds_labels_that_moved(self):
        self.draw(put("Test:Esd", "U4", 100, 100), {"do": "block", "title": "ESD", "refs": ["U4"]})
        self.ed.person = {"here": True, "box": [250, 150, 260, 160], "block": ""}      # en la hoja, lejos: no se repasa nada más
        self.draw({"do": "label", "text": "ENC1_A_MCU_LARGA", "pin": "U4.1", "kind": "hier"})
        state = self.ed.state()
        frame = next(o["box"] for o in state["others"] if o["kind"] == "frame")
        box = state["labels"][0]["box"]
        self.assertLess(frame[0], box[0])
        self.assertEqual([m for m in tidiness_report(state) if "marco" in m], [])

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
