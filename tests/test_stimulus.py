# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""El esquemático va limpio: las fuentes que no se detallan se deducen solas."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kicad_ai.sim import tools  # noqa: E402
from kicad_ai.sim.circuit import Circuit  # noqa: E402
from kicad_ai.sim.stimulus import fill_stimulus, supply_volts  # noqa: E402


def circuit(*lines: str) -> Circuit:
    return Circuit.from_spice("\n".join(["prueba", *lines, ".end"]))


def sources(c: Circuit) -> dict[str, str]:
    return {p.nodes[0]: p.rest for p in c.parts if p.ref.startswith("Vauto")}


class StimulusTests(unittest.TestCase):
    def test_reads_the_voltage_in_the_name_of_the_net(self):
        for net, volts in {"+5V": 5, "/hoja/+3V3": 3.3, "3.3V": 3.3, "-12V": -12, "+1V8": 1.8,
                           "+5V_USB": 5, "VBUS": 5, "VDD": 3.3}.items():
            self.assertEqual(supply_volts(net), volts, net)
        for net in ("/signal_in", "VOUT", "Net-(D1-A)", "5VA_x1", "GND"):
            self.assertIsNone(supply_volts(net), net)

    def test_an_empty_source_gets_a_signal_and_a_written_one_is_respected(self):
        c = circuit("V1 /in GND SIN( )", "V2 /b GND DC 9", "V3 /clk GND PULSE( )", "V4 +5V GND",
                    "V5 /c GND 0", "R1 /in /b 1k")
        said = fill_stimulus(c)
        self.assertIn("SIN(0 1 1k)", c.part("V1").rest)
        self.assertIn("PULSE(0 3.3", c.part("V3").rest)
        self.assertEqual(c.part("V2").rest, "DC 9")
        self.assertEqual(c.part("V4").rest, "DC 5")
        self.assertEqual(c.part("V5").rest, "0")
        self.assertEqual(len(said), 3)

    def test_supplies_without_a_source_are_powered(self):
        c = circuit("R1 +5V /led 330", "D1 /led GND LED")
        self.assertEqual(fill_stimulus(c), ["+5V: 5 V"])
        self.assertEqual(sources(c), {"+5V": "DC 5"})
        self.assertEqual(fill_stimulus(c), [])

    def test_what_a_regulator_makes_is_not_forced(self):
        c = circuit("XU1 +12V GND +5V REG", "XU2 +5V GND +3V3 REG", "XU3 /in /out +3V3 GND OPA")
        fill_stimulus(c)
        self.assertEqual(sources(c), {"+12V": "DC 12"})

    def test_the_ai_sets_a_source_without_touching_the_schematic(self):
        handlers = {}

        def tool(name, *_):
            return lambda fn: handlers.setdefault(name, fn)

        tools.register_sim_tools(tool, None)
        before = tools.SESSION.circuit
        self.addCleanup(setattr, tools.SESSION, "circuit", before)
        tools.SESSION.circuit = circuit("V1 /in GND DC 0", "R1 /in /out 1k", "C1 /out GND 1u")
        handlers["sim_set_source"]({"ref": "V1", "value": "SIN(0 2 60)"})
        self.assertEqual(tools.SESSION.circuit.part("V1").rest, "SIN(0 2 60)")
        added = handlers["sim_set_source"]({"net": "/out", "value": "DC 1"})
        self.assertEqual(added["nodes"], ["/out", "0"])
        for bad in ({"ref": "R1", "value": "1"}, {"net": "/nada", "value": "1"},
                    {"ref": "V1", "value": "1\n.shell dir"}):
            with self.assertRaises((ValueError, KeyError)):
                handlers["sim_set_source"](bad)


if __name__ == "__main__":
    unittest.main()
