# KiCad AI - asistente de diseño electrónico para KiCad
# SPDX-License-Identifier: GPL-3.0-or-later
"""Figuras de libro y espejo: simetría exacta, y ninguna polaridad del revés."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

import fakesheet  # noqa: E402
from fakesheet import FakeEditor  # noqa: E402
from kicad_ai.draw import arrange, cells, figures, mirror  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet  # noqa: E402
from kicad_ai.draw.tools import describe, draw_steps  # noqa: E402

Q = (-3.81, -2.79, 1.52, 2.79)
MORE = {        # con las medidas de los símbolos de KiCad
    "Test:Q_NMOS": (Q, {"1": ("G", -7.62, 0), "2": ("S", 0, 5.08), "3": ("D", 0, -5.08)}, "Q"),
    "Test:Q_PMOS": (Q, {"1": ("G", -7.62, 0), "2": ("S", 0, 5.08), "3": ("D", 0, -5.08)}, "Q"),
    "Test:Q_NPN": (Q, {"1": ("C", 0, -5.08), "2": ("B", -7.62, 0), "3": ("E", 0, 5.08)}, "Q"),
    "Test:Q_PNP": (Q, {"1": ("C", 0, -5.08), "2": ("B", -7.62, 0), "3": ("E", 0, 5.08)}, "Q"),
    "Test:Raro": (Q, {"1": ("G", -7.62, 0), "2": ("S", 0, 5.08), "3": ("D", 0, -5.08)}, "Q"),
    "Test:D": ((-0.76, -1.02, 0.76, 1.02), {"1": ("K", -2.54, 0), "2": ("A", 2.54, 0)}, "D"),
    "Test:R": ((-0.76, -1.78, 0.76, 1.78), {"1": ("", 0, -2.54), "2": ("", 0, 2.54)}, "R"),
    "Test:CP": ((-1.52, -1.2, 1.52, 0.7), {"1": ("", 0, -2.54), "2": ("", 0, 2.54)}, "C"),
    "Test:Motor": ((-2.54, -2.54, 2.54, 5.08), {"1": ("+", 0, -5.08), "2": ("-", 0, 7.62)}, "M"),
    "Test:Opamp": ((-5.08, -5.08, 5.08, 5.08), {"1": ("", 7.62, 0), "2": ("-", -7.62, 2.54), "3": ("+", -7.62, -2.54)}, "U"),
    "Test:Opto": ((-5.08, -3.81, 5.08, 3.81), {"1": ("A", -7.62, -2.54), "2": ("K", -7.62, 2.54), "3": ("E", 7.62, 2.54), "4": ("C", 7.62, -2.54)}, "U"),
    "Test:Ldo": ((-5.08, -1.9, 5.08, 5.08), {"1": ("GND", 0, 7.62), "2": ("VO", 7.62, 0), "3": ("VI", -7.62, 0)}, "U"),
    "Test:Boost": ((-5.08, -5.08, 5.08, 5.08), {"1": ("SW", 7.62, -2.54), "2": ("GND", 0, 7.62), "3": ("FB", 7.62, 0), "4": ("EN", -7.62, 0),
                                               "5": ("VIN", -7.62, -2.54)}, "U"),
    "Test:Y": ((-1.4, -1.5, 1.4, 1.5), {"1": ("1", -2.54, 0), "2": ("2", 2.54, 0)}, "Y"),
    "power:+12V": ((-1.27, -2.54, 1.27, 0), {"1": ("", 0, 0)}, "#PWR"),
    "power:+3V3": ((-1.27, -2.54, 1.27, 0), {"1": ("", 0, 0)}, "#PWR"),
    "power:VCC": ((-1.27, -2.54, 1.27, 0), {"1": ("", 0, 0)}, "#PWR"),
}


def part(role, lib, ref, twin="", **more):
    return {"role": role, "lib": f"Test:{lib}", "ref": ref, **({"twin": twin} if twin else {}), **more}


def bridge(high="Q_PMOS", low="Q_NMOS", *more):
    return {"do": "figure", "name": "puente_h", "x": 140, "y": 90, "nets": {"vcc": "+12V", "in_alto": ["A", "C"], "in_bajo": ["B", "D"]}, "parts": [
        part("alto", high, "Q1", "Q3", value="ALTO"), part("bajo", low, "Q2", "Q4", value="BAJO"), part("d_alto", "D", "D1", "D3", value="SS14"),
        part("d_bajo", "D", "D2", "D4", value="SS14"), part("r_alto", "R", "R1", "R3", value="1k"), part("r_bajo", "R", "R2", "R4", value="1k"),
        part("carga", "Motor", "M1", value="Motor"), *more]}


class FigureTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(fakesheet.LIBS, MORE)
        patch.start()
        self.addCleanup(patch.stop)
        self.ed = FakeEditor()

    def draw(self, *steps):
        return draw_steps(self.ed.link, list(steps), pause_s=0)

    def good(self, *steps):
        out = self.draw(*steps)
        self.assertNotIn("failed", out)
        return out

    def net(self, pin):
        return sorted(p for p in self.ed.nets()[pin] if not p.startswith("#"))

    def part(self, ref):
        return next(s for s in self.ed.state()["symbols"] if s["ref"] == ref)

    def picture(self):
        """Todo lo que se ve en la hoja, sin los números internos, que cambian al reponer algo."""
        s = self.ed.state()
        return (sorted((o["lib"], "" if o["power"] else o["ref"], tuple(o["at"]), o["rot"], o["mirror"], o["value"]) for o in s["symbols"]),
                sorted((la["text"], tuple(la["at"])) for la in s["labels"]),
                sorted(tuple(sorted((tuple(w["a"]), tuple(w["b"])))) for w in s["wires"]))

    def symmetric(self):
        """Cada pieza de la izquierda y cada una de sus patillas, frente a su gemela sobre el mismo eje."""
        two = {(a["at"][0] + b["at"][0]) / 2 for a, b in ((self.part(f"{k}{i}"), self.part(f"{k}{i + 2}")) for k in "QDR" for i in (1, 2))}
        self.assertEqual(len({round(v, 2) for v in two}), 1)
        middle = two.pop()
        for k in "QDR":
            for i in (1, 2):
                a, b = self.part(f"{k}{i}"), self.part(f"{k}{i + 2}")
                here = {p["num"]: (round(2 * middle - p["at"][0], 2), round(p["at"][1], 2)) for p in a["pins"]}
                self.assertEqual(here, {p["num"]: (round(p["at"][0], 2), round(p["at"][1], 2)) for p in b["pins"]})

    # ---- puente H ----

    def test_h_bridge_is_the_one_in_the_books(self):
        out = self.good(bridge())
        self.assertNotIn("estetica", out)
        self.assertNotIn("layout", out)
        self.symmetric()
        self.assertEqual(self.net("Q1.2"), ["D1.1", "D3.1", "Q1.2", "Q3.2"])        # S de los P y cátodos, a la alimentación
        self.assertEqual(self.net("Q2.2"), ["D2.2", "D4.2", "Q2.2", "Q4.2"])        # S de los N y ánodos, a masa
        self.assertEqual(self.net("M1.1"), ["D1.2", "D2.1", "M1.1", "Q1.3", "Q2.3"])
        self.assertEqual(self.net("M1.2"), ["D3.2", "D4.1", "M1.2", "Q3.3", "Q4.3"])
        state = self.ed.state()
        power = {s["lib"]: s for s in state["symbols"] if s["power"]}
        self.assertEqual(len([s for s in state["symbols"] if s["power"]]), 2)       # un riel arriba y otro abajo
        self.assertLess(power["power:+12V"]["at"][1], self.part("Q1")["body"][1])
        self.assertGreater(power["power:GND"]["at"][1], self.part("Q2")["body"][3])
        self.assertEqual({p["at"][1] for p in self.part("M1")["pins"]}, {(self.part("Q1")["at"][1] + self.part("Q2")["at"][1]) / 2})
        side = {la["text"]: la["at"][0] < self.part("M1")["at"][0] for la in state["labels"]}
        self.assertEqual(side, {"A": True, "B": True, "C": False, "D": False})
        self.assertLess(self.part("Q1")["at"][0], self.part("D1")["at"][0])         # diodos hacia dentro
        self.assertLess(self.part("R1")["at"][0], self.part("Q1")["at"][0])         # resistencias hacia fuera

    def test_bipolar_and_four_n_bridges(self):
        for high, low, top, load in (("Q_PNP", "Q_NPN", "3", "1"), ("Q_NPN", "Q_NPN", "1", "3"), ("Q_NMOS", "Q_NMOS", "3", "2")):
            with self.subTest(high=high):
                self.ed = FakeEditor()
                self.good(bridge(high, low))
                self.symmetric()
                self.assertIn("D1.1", self.net(f"Q1.{top}"))
                self.assertIn("M1.1", self.net(f"Q1.{load}"))

    def test_an_unknown_transistor_is_never_guessed(self):
        out = self.draw(bridge("Raro"))
        self.assertIn("canal", out["failed"][0]["error"])
        self.assertEqual(self.ed.items, {})
        step = bridge("Raro")
        step["parts"][0]["canal"] = "P"
        self.good(step)
        self.assertIn("D1.1", self.net("Q1.2"))

    def test_the_tidier_leaves_the_bridge_alone(self):
        step = bridge("Q_PMOS", "Q_NMOS", part("c", "CP", "C1", value="100uF"))
        self.good({**step, "title": "Puente H"})
        nets = LiveSheet.pins_joined(self.ed.state())

        def shape():
            x, y = self.part("Q1")["at"]
            return {s["ref"]: (round(s["at"][0] - x, 2), round(s["at"][1] - y, 2), s["rot"], s["mirror"]) for s in self.ed.state()["symbols"]}

        before = shape()
        for figures_known in (True, False):         # también sin recordar que la dibujó, por su simetría
            if not figures_known:
                self.ed.link.figures = []
            self.ed.link.dirty.add("/")
            arrange.settle(self.ed.link, 0)
            self.good({"do": "compact"})
            now = shape()
            kept = before if figures_known else {k: v for k, v in before.items() if k[0] in "QDR"}
            self.assertEqual({k: now[k] for k in kept}, kept)
            self.symmetric()
        self.assertEqual(LiveSheet.pins_joined(self.ed.state()), nets)
        self.assertEqual(LiveSheet(self.ed.link).state["cells"], [])                # ni dos cuadros, uno por rama

    def test_halves_without_a_motor_are_not_two_channels(self):
        step = bridge()
        step["parts"] = [p for p in step["parts"] if p["role"] != "carga"]
        step["nets"]["salida"] = ["OUT_A", "OUT_B"]
        self.good({**step, "title": "Puente H"})
        sheet = LiveSheet(self.ed.link)
        self.assertEqual(cells.repeated(sheet, [s["ref"] for s in sheet.state["symbols"] if not s["power"]]), [])
        self.symmetric()

    # ---- rehacer uno ya dibujado ----

    def messy(self, flipped=False):
        """Un puente ya cableado a mano, sin simetría; con `flipped`, un diodo está puesto del revés."""
        a, k = ("1", "2") if flipped else ("2", "1")
        steps = []
        for n, x in ((1, 80), (3, 150)):
            steps += [{"do": "place", "lib": "Test:Q_PMOS", "ref": f"Q{n}", "x": x, "y": 60 + n, "mirror": "x"},
                      {"do": "place", "lib": "Test:Q_NMOS", "ref": f"Q{n + 1}", "x": x, "y": 82 + n},
                      {"do": "place", "lib": "Test:D", "ref": f"D{n}", "x": x + 15, "y": 62, "rot": 270},
                      {"do": "place", "lib": "Test:D", "ref": f"D{n + 1}", "x": x + 15, "y": 84, "rot": 270}]
        steps += [s for n in (1, 3) for s in (
            {"do": "power", "name": "+12V", "pin": f"Q{n}.S"}, {"do": "power", "name": "GND", "pin": f"Q{n + 1}.S"},
            {"do": "connect", "from": f"Q{n}.D", "to": f"Q{n + 1}.D"}, {"do": "label", "pin": f"Q{n}.D", "text": f"OUT_{n}"},
            {"do": "power", "name": "+12V", "pin": f"D{n}.{k if n == 3 else 1}"}, {"do": "label", "pin": f"D{n}.{a if n == 3 else 2}", "text": f"OUT_{n}"},
            {"do": "label", "pin": f"D{n + 1}.1", "text": f"OUT_{n}"}, {"do": "power", "name": "GND", "pin": f"D{n + 1}.2"},
            {"do": "label", "pin": f"Q{n}.G", "text": f"GH{n}"}, {"do": "label", "pin": f"Q{n + 1}.G", "text": f"GL{n}"})]
        self.good(*steps)
        return {"do": "figure", "name": "puente_h", "parts": [{"role": r, "ref": a, "twin": b} for r, a, b in (
            ("alto", "Q1", "Q3"), ("bajo", "Q2", "Q4"), ("d_alto", "D1", "D3"), ("d_bajo", "D2", "D4"))]}

    def test_redrawing_keeps_every_connection_and_name(self):
        step = self.messy()
        nets = LiveSheet.pins_joined(self.ed.state())
        self.good(step)
        self.assertEqual(LiveSheet.pins_joined(self.ed.state()), nets)
        self.assertEqual(self.part("Q1")["at"][1], self.part("Q3")["at"][1])
        self.assertEqual({la["text"] for la in self.ed.state()["labels"]}, {"OUT_1", "OUT_3", "GH1", "GL1", "GH3", "GL3"})

    def test_a_reversed_diode_is_refused_and_nothing_moves(self):
        step = self.messy(flipped=True)
        before = self.picture()
        out = self.draw(step)
        self.assertRegex(out["failed"][0]["error"], r"D3\.[AK]|uniría")
        self.assertEqual(self.picture(), before)

    # ---- espejo ----

    def half(self):
        self.good({"do": "figure", "name": "medio_puente", "x": 90, "y": 90, "nets": {"vcc": "+12V", "in_alto": "HA", "in_bajo": "LA", "salida": "OUT_A"},
                   "parts": [part("alto", "Q_PMOS", "Q1"), part("bajo", "Q_NMOS", "Q2"), part("d_alto", "D", "D1"), part("d_bajo", "D", "D2"),
                             part("c", "CP", "C1")]})
        return {"do": "mirror", "refs": ["Q1", "Q2", "D1", "D2", "C1"], "map": {"Q1": "Q3", "Q2": "Q4", "D1": "D3", "D2": "D4", "C1": "C2"},
                "nets": {"HA": "HB", "LA": "LB", "OUT_A": "OUT_B"}}

    def test_mirror_makes_the_exact_twin(self):
        self.good(self.half())
        a = {s["ref"]: s for s in self.ed.state()["symbols"]}
        line = (a["Q1"]["at"][0] + a["Q3"]["at"][0]) / 2
        for one, two in (("Q1", "Q3"), ("Q2", "Q4"), ("D1", "D3"), ("D2", "D4"), ("C1", "C2")):
            for p, q in zip(a[one]["pins"], a[two]["pins"]):
                self.assertAlmostEqual(2 * line - p["at"][0], q["at"][0], 2)
                self.assertAlmostEqual(p["at"][1], q["at"][1], 2)
        self.assertEqual(self.net("Q3.2"), ["C1.1", "C2.1", "D1.1", "D3.1", "Q1.2", "Q3.2"])
        self.assertEqual(self.net("D3.2"), ["D3.2", "D4.1", "Q3.3", "Q4.3"])
        self.assertTrue(all(not s["mirror"] and s["rot"] == 0 for s in a.values() if s["power"]))       # símbolos derechos
        sides = {la["text"]: la["side"] for la in self.ed.state()["labels"]}
        self.assertEqual((sides["OUT_A"], sides["OUT_B"], sides["HA"], sides["HB"]), ("right", "left", "left", "right"))

    def test_mirror_refuses_reversed_polarity(self):
        for ref, wrong in (("D3", ("2", "1")), ("C2", ("2", "1"))):
            with self.subTest(ref=ref):
                self.ed = FakeEditor()
                step = self.half()
                plus, minus = wrong                 # la gemela ya estaba puesta, y al revés
                self.good({"do": "place", "lib": "Test:D" if ref == "D3" else "Test:CP", "ref": ref, "x": 220, "y": 60},
                          {"do": "power", "name": "+12V", "pin": f"{ref}.{plus}"},
                          {"do": "label", "pin": f"{ref}.{minus}", "text": "OUT_B"} if ref == "D3" else {"do": "power", "name": "GND", "pin": f"{ref}.{minus}"})
                before = self.picture()
                out = self.draw(step)
                self.assertIn("failed", out)
                self.assertRegex(out["failed"][0]["error"], f"{ref}|uniría")
                self.assertEqual(self.picture(), before)

    def test_a_drawing_that_came_out_wrong_is_undone(self):
        """Aunque el fallo esté en el propio dibujo (una patilla en el sitio de otra), no se queda en la hoja."""
        step = self.half()
        before = self.picture()
        real = mirror.reflected
        with mock.patch.object(mirror, "_near", lambda a, b, by=0.02: True), \
                mock.patch.object(mirror, "reflected", lambda s, axis: ((s["rot"] + 180) % 360, "") if s["ref"] == "D1" else real(s, axis)):
            out = self.draw(step)
        self.assertRegex(out["failed"][0]["error"], "deshice")
        self.assertEqual(self.picture(), before)

    def test_kicad_has_the_last_word(self):
        """Si KiCad dice que dos patillas están en redes distintas, no se da por bueno."""
        self.half()
        state = LiveSheet(self.ed.link).state
        want, ids = LiveSheet.pins_joined(state), {s["id"] for s in state["symbols"]}
        self.assertEqual(mirror.wrong(state, want, ids), "")
        next(p for s in state["symbols"] if s["ref"] == "D1" for p in s["pins"] if p["num"] == "1")["net"] = "otra"
        self.assertIn("KiCad separa", mirror.wrong(state, want, ids))

    def test_mirror_asks_for_the_name_of_each_net(self):
        out = self.draw({**self.half(), "nets": {"HA": "HB"}})
        self.assertIn("Di en nets", out["failed"][0]["error"])
        self.assertEqual(len([s for s in self.ed.state()["symbols"] if not s["power"]]), 5)

    def test_ground_never_ends_on_top(self):
        out = self.draw({**self.half(), "mirror": "x"})
        self.assertIn("eje y", out["failed"][0]["error"])

    def test_mirror_in_place_keeps_outside_wires(self):
        self.half()
        self.good({"do": "place", "lib": "Test:R", "ref": "R9", "x": 150, "y": 90}, {"do": "connect", "from": "R9.1", "to": "Q2.G"})
        nets = LiveSheet.pins_joined(self.ed.state())
        side = self.part("Q1")["pins"][0]["at"][0] < self.part("Q1")["at"][0]
        self.good({"do": "mirror", "refs": ["Q1", "Q2", "D1", "D2", "C1"]})
        self.assertEqual(LiveSheet.pins_joined(self.ed.state()), nets)
        self.assertNotEqual(self.part("Q1")["pins"][0]["at"][0] < self.part("Q1")["at"][0], side)

    def test_every_pose_and_its_reflection(self):
        s = {"lib": "Test:Q_NMOS", "ref": "Q1", "power": False, "at": [0, 0], "rot": 0, "mirror": "", "body": [-3, -2, 1, 2],
             "pins": [{"num": "1", "at": [-7, 1]}, {"num": "2", "at": [2, 5]}]}
        for rot, flip in [(r, f) for r in (0, 90, 180, 270) for f in ("", "x", "y")]:
            for axis in "xy":
                a = mirror.posed(s, rot, flip)
                b = mirror.posed(s, *mirror.reflected(a, axis))
                self.assertEqual([mirror.flat(p["at"], axis) for p in a["pins"]], [tuple(p["at"]) for p in b["pins"]])
                self.assertEqual([p["at"] for p in mirror.posed(b, 0, "")["pins"]], [p["at"] for p in s["pins"]])

    # ---- las demás ----

    def test_the_other_figures(self):
        cases = [
            ("divisor", {"vcc": "+12V", "salida": "ADC"}, [part("r1", "R", "R1"), part("r2", "R", "R2"), part("c", "R", "C1")],
             {"R1.2": ["C1.1", "R1.2", "R2.1"], "R2.2": ["C1.2", "R2.2"]}),
            ("inversor", {"in": "IN", "salida": "OUT"}, [part("op", "Opamp", "U1"), part("rin", "R", "R1"), part("rf", "R", "R2")],
             {"U1.2": ["R1.1", "R2.1", "U1.2"], "U1.1": ["R2.2", "U1.1"], "U1.3": ["U1.3"]}),
            ("no_inversor", {"in": "IN", "salida": "OUT"}, [part("op", "Opamp", "U1"), part("rg", "R", "R1"), part("rf", "R", "R2")],
             {"U1.2": ["R1.1", "R2.1", "U1.2"], "U1.1": ["R2.2", "U1.1"]}),
            ("cristal", {"xin": "XIN", "xout": "XOUT"}, [part("y", "Y", "Y1"), part("c1", "R", "C1"), part("c2", "R", "C2")],
             {"Y1.1": ["C1.1", "Y1.1"], "Y1.2": ["C2.1", "Y1.2"], "C1.2": ["C1.2", "C2.2"]}),
            ("optoacoplador", {"in": "IN", "salida": "OUT", "vcc": "+3V3"}, [part("u", "Opto", "U1"), part("r_in", "R", "R1"), part("r_out", "R", "R2")],
             {"U1.1": ["R1.1", "U1.1"], "U1.4": ["R2.1", "U1.4"]}),
            ("low_side", {"vcc": "+12V", "in": "PWM"}, [part("q", "Q_NMOS", "Q1"), part("carga", "Motor", "M1"), part("d", "D", "D1"),
                                                        part("r_g", "R", "R1"), part("r_gnd", "R", "R2")],
             {"D1.1": ["D1.1", "M1.1"], "D1.2": ["D1.2", "M1.2", "Q1.3"], "Q1.1": ["Q1.1", "R1.1", "R2.1"], "Q1.2": ["Q1.2", "R2.2"]}),
            ("ldo", {"vin": "+12V", "vout": "+3V3"}, [part("u", "Ldo", "U1"), part("cin", "CP", "C1"), part("cout", "CP", "C2"), part("cout", "R", "C3")],
             {"U1.3": ["C1.1", "U1.3"], "U1.2": ["C2.1", "C3.1", "U1.2"], "U1.1": ["C1.2", "C2.2", "C3.2", "U1.1"]}),
            ("buck", {"vin": "+12V", "vout": "+3V3", "in": "PWM"}, [part("q", "Q_PMOS", "Q1"), part("l", "R", "L1"), part("d", "D", "D1"),
                                                                    part("cin", "CP", "C1"), part("cout", "CP", "C2")],
             {"Q1.2": ["C1.1", "Q1.2"], "Q1.3": ["D1.1", "L1.1", "Q1.3"], "L1.2": ["C2.1", "L1.2"], "D1.2": ["C1.2", "C2.2", "D1.2"]}),
            ("boost", {"vin": "+3V3", "vout": "+12V"}, [part("u", "Boost", "U1"), part("l", "R", "L1"), part("d", "D", "D1"), part("cin", "CP", "C1"),
                                                        part("cout", "CP", "C2"), part("r1", "R", "R1"), part("r2", "R", "R2")],
             {"U1.5": ["C1.1", "L1.1", "U1.5"], "U1.1": ["D1.2", "L1.2", "U1.1"], "D1.1": ["C2.1", "D1.1", "R1.1"], "U1.3": ["R1.2", "R2.1", "U1.3"]}),
        ]
        self.assertEqual({c[0] for c in cases} | {"puente_h", "medio_puente"}, set(figures.FIGURES))
        for name, nets, parts, want in cases:
            with self.subTest(name=name):
                self.ed = FakeEditor()
                self.good({"do": "figure", "name": name, "x": 140, "y": 90, "nets": nets, "parts": parts})
                self.assertEqual({p: self.net(p) for p in want}, want)
                for s in self.ed.state()["symbols"]:
                    if s["power"] and s["rot"] == 0:        # la masa cuelga y la alimentación sube: nunca al revés
                        [w] = [w for w in self.ed.wires.values() if s["at"] in (w["a"], w["b"])]
                        far = w["a"] if w["b"] == s["at"] else w["b"]
                        self.assertEqual(far[1] < s["at"][1], s["lib"] == "power:GND", s["lib"])

    def test_bad_requests_leave_nothing_behind(self):
        for change, words in (({"name": "triángulo"}, "No conozco"), ({"parts": bridge()["parts"][1:]}, "falta"),
                              ({"parts": [{**p, "twin": ""} for p in bridge()["parts"]]}, "twin"), ({"nets": {"vcc": "+12V", "tierra": "GND"}}, "no hay red"),
                              ({"nets": {}}, "alimentación"), ({"nets": {"vcc": "+12V", "in_alto": ["A", "A"]}}, "distintos")):
            with self.subTest(words=words):
                self.ed = FakeEditor()
                out = self.draw({**bridge(), **change})
                self.assertIn(words, out["failed"][0]["error"])
                self.assertEqual((self.ed.items, self.ed.wires), ({}, {}))

    def test_what_the_person_placed_is_respected(self):
        step = self.messy()
        self.ed.person_moves("Q1", 0, 2.54)
        self.assertIn("a mano", self.draw(step)["failed"][0]["error"])

    def test_the_figure_lands_where_there_is_room(self):
        self.good(bridge())
        second = bridge()
        second["parts"] = [{**p, "ref": p["ref"] + "0", **({"twin": p["twin"] + "0"} if p.get("twin") else {})} for p in second["parts"]]
        second["nets"].update(in_alto=["E", "G"], in_bajo=["F", "H"])
        out = self.good(second)
        self.assertNotIn("estetica", out)
        self.assertEqual(len(describe(self.ed.state())["parts"]), 26)


if __name__ == "__main__":
    unittest.main()
