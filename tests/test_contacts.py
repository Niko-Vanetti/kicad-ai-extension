# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Los contactos y el movimiento salen del dibujo del símbolo."""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai.sim.circuit import Circuit  # noqa: E402
from kicad_ai.sim.contacts import drawings, read_symbol  # noqa: E402
from kicad_ai.sim.controls import Contact, Relay, Switch  # noqa: E402
from kicad_ai.sim.engine import find_library  # noqa: E402
from kicad_ai.sim.panel import PanelSimError  # noqa: E402
from kicad_ai.sim.schematic import Component, Pin, parse_sexpr  # noqa: E402
from kicad_ai.sim.session import SimSession  # noqa: E402


def line(*points):
    return "(polyline (pts " + " ".join(f"(xy {x} {y})" for x, y in points) + "))"


def circle(x, y, r=0.508):
    return f"(circle (center {x} {y}) (radius {r}))"


def pin(number, x, y, angle):
    return f'(pin passive line (at {x} {y} {angle}) (length 2.54) (name "") (number "{number}"))'


def box(x0, y0, x1, y1, fill="none"):
    return f"(rectangle (start {x0} {y0}) (end {x1} {y1}) (fill (type {fill})))"


def symbol(name, *items):
    return f'(symbol "{name}" (symbol "{name}_0_1" {" ".join(items)}))'


SIDES = [pin(1, -5.08, 0, 0), pin(2, 5.08, 0, 180), circle(-2.032, 0), circle(2.032, 0)]
PUSH = symbol("SW_Push", line((0, 1.27), (0, 3.048)), line((2.54, 1.27), (-2.54, 1.27)), *SIDES)
PUSH_OPEN = symbol("SW_Push_Open", line((-2.54, -0.635), (2.54, -0.635)),
                   line((0, -0.635), (0, 1.27)), *SIDES)
SPST = symbol("SW_SPST", line((-1.524, 0.254), (1.524, 1.778)), *SIDES)
SPDT = symbol("SW_SPDT", circle(-2.032, 0, 0.4572), line((-1.651, 0.254), (1.651, 2.286)),
              circle(2.032, 2.54, 0.4572), circle(2.032, -2.54, 0.4572),
              pin(1, 5.08, 2.54, 180), pin(2, -5.08, 0, 0), pin(3, 5.08, -2.54, 180))
RELAY = symbol("Relay_SPDT", box(-10.16, 5.08, 10.16, -5.08, "background"),
               box(-8.255, 1.905, -1.905, -1.905), line((-7.62, -1.905), (-2.54, 1.905)),
               line((-5.08, 5.08), (-5.08, 1.905)), line((-5.08, -5.08), (-5.08, -1.905)),
               line((2.54, 5.08), (2.54, 2.54), (3.175, 3.175), (2.54, 3.81)),
               line((7.62, 5.08), (7.62, 2.54), (6.985, 3.175), (7.62, 3.81)),
               line((5.08, -2.54), (3.175, 3.81)), line((5.08, -2.54), (5.08, -5.08)),
               pin("11", 5.08, -7.62, 90), pin("12", 2.54, 7.62, 270), pin("14", 7.62, 7.62, 270),
               pin("A1", -5.08, 7.62, 270), pin("A2", -5.08, -7.62, 90))


def read(text):
    return read_symbol(parse_sexpr(text))


def moved(drawing):
    return [(s.points, s.to) for s in drawing.strokes if s.to]


def relay_part(nets, value="Relay_SPDT", part="Relay_SPDT"):
    return Component("K1", value, part=part,
                     pins={n: Pin(n, "", "passive", net) for n, net in nets.items()})


class DrawingTests(unittest.TestCase):
    def test_a_push_button_goes_down_until_its_bar_touches_both_contacts(self):
        d = read(PUSH)
        self.assertEqual([(p.com, p.nc, p.no) for p in d.poles], [(["1"], [], ["2"])])
        for before, after in moved(d):
            for (x, y), (x2, y2) in zip(before, after):
                self.assertAlmostEqual(x, x2)
                self.assertAlmostEqual(y - y2, 1.27 - 0.508)
        self.assertEqual(len(moved(d)), 2)                      # la barra y el vástago

    def test_a_normally_closed_button_lifts_off_when_pressed(self):
        d = read(PUSH_OPEN)
        self.assertEqual([(p.com, p.nc, p.no) for p in d.poles], [(["1"], ["2"], [])])
        self.assertTrue(all(b[1] < a[1] for before, after in moved(d)
                            for a, b in zip(before, after)))

    def test_levers_land_on_the_other_contact(self):
        (_before, after), = moved(read(SPST))
        self.assertAlmostEqual(after[1][0], 2.032 - 0.508)
        self.assertAlmostEqual(after[1][1], 0)
        d = read(SPDT)
        self.assertEqual([(p.com, p.nc, p.no) for p in d.poles], [(["2"], ["1"], ["3"])])
        self.assertLess(moved(d)[0][1][1][1], -2)

    def test_a_relay_has_a_coil_and_its_armature_reaches_the_other_tip(self):
        d = read(RELAY)
        self.assertEqual(d.coil, [["A1"], ["A2"]])
        self.assertEqual([(p.com, p.nc, p.no) for p in d.poles], [(["11"], ["12"], ["14"])])
        (_before, after), = moved(d)
        self.assertEqual(after[0], (5.08, -2.54))
        self.assertGreater(after[1][0], 6.9)
        self.assertTrue(d.to_dict()["filled"])

    def test_what_is_not_understood_does_not_move(self):
        self.assertEqual(read(symbol("X", box(-5, 5, 5, -5), *SIDES[:2])).poles, [])

    def test_parts_are_found_in_every_sheet(self):
        placed = '(symbol (lib_id "Switch:SW_Push") (unit 1) (property "Reference" "SW1"))'
        with tempfile.TemporaryDirectory() as tmp:
            child = Path(tmp) / "hija.kicad_sch"
            lib = PUSH.replace('"SW_Push"', '"Switch:SW_Push"', 1)
            child.write_text(f"(kicad_sch (lib_symbols {lib}) {placed})")
            top = Path(tmp) / "top.kicad_sch"
            top.write_text('(kicad_sch (sheet (property "Sheetfile" "hija.kicad_sch")))')
            self.assertEqual(list(drawings(top, {"SW1", "SW9"})), ["SW1"])


class CircuitTests(unittest.TestCase):
    NETS = {"A1": "/coil", "A2": "GND", "11": "/com", "12": "/nc", "14": "/no"}

    def test_the_coil_voltage_comes_from_the_value_the_symbol_or_the_net(self):
        for value, part, net, volts in (("SRD-12VDC-SL-C", "SANYOU_SRD_Form_C", "+5V", 12),
                                        ("DR-24V", "DR-24V", "/x", 24),
                                        ("Relay_SPDT", "Relay_SPDT", "+3V3", 3.3),
                                        ("Relay_SPDT", "Relay_SPDT", "/x", 5)):
            self.assertEqual(Relay.rated(relay_part({}, value, part), [net, "0"]), volts)

    def test_an_unknown_relay_is_explained(self):
        with self.assertRaisesRegex(PanelSimError, "K1"):
            Relay.from_component(relay_part(self.NETS), {})

    @unittest.skipUnless(find_library(), "hace falta ngspice")
    def test_the_relay_changes_over_with_hysteresis(self):
        relay = Relay.from_component(relay_part(self.NETS), {1: read(RELAY)})
        # Sube despacio hasta 5 V y vuelve a bajar en dos segundos.
        circuit = Circuit.from_spice("t\nV1 /coil 0 PULSE(0 5 0 1 1 1u 3)\nV2 /com 0 9\n"
                                     "R1 /nc 0 1k\nR2 /no 0 1k\n.end")
        relay.add_to(circuit)
        out = SimSession(circuit=circuit, analysis=".tran 1m 2").run()

        def at(net, t):
            i = min(range(len(out.time)), key=lambda n: abs(out.time[n] - t))
            return out.vectors[f"v({net})"][i]
        self.assertGreater(at("/nc", 0.6), 8.9)          # 3 V: aún no atrae
        self.assertGreater(at("/no", 0.8), 8.9)          # 4 V: ya cambió
        self.assertLess(at("/nc", 0.8), 0.1)
        self.assertGreater(at("/no", 1.8), 8.9)          # 1 V: sigue atraído
        self.assertGreater(at("/nc", 1.97), 8.9)         # 0,15 V: lo suelta
        self.assertFalse(relay.pulled(3, False))
        self.assertTrue(relay.pulled(3, True))

    def test_four_legs_of_a_tact_switch_are_two_contacts(self):
        circuit = Circuit()
        Switch("SW1", [], contacts=[Contact(["/a", "/a2"], [], ["/b"])]).add_to(circuit, live=False)
        self.assertEqual([(p.kind, p.nodes[:2]) for p in circuit.parts if p.kind in "sr"],
                         [("s", ["/a", "/b"]), ("r", ["/a", "/a2"])])


if __name__ == "__main__":
    unittest.main()
