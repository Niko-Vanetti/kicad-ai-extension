"""La corriente de cada pieza: resistencias, transistores e integrados (kicad_ai/sim/currents.py)."""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai.sim import live, panel  # noqa: E402
from kicad_ai.sim.circuit import Circuit  # noqa: E402
from kicad_ai.sim.currents import Meters, is_meter, part_name  # noqa: E402
from kicad_ai.sim.engine import find_library  # noqa: E402
from kicad_ai.sim.session import SimSession  # noqa: E402
from test_sim_live import wait_for  # noqa: E402

needs_library = unittest.skipUnless(find_library(), "falta la biblioteca de ngspice")

# Un regulador de juguete: 3 patas, dos de ellas en la misma salida, y un NMOS y un PNP al lado.
CHIP = """chip
.subckt REG in out1 out2 gnd nc
R1 in out1 100
R2 in out2 100
R3 out1 gnd 1k
R4 nc gnd 1k
.ends
.model MN NMOS(VTO=1 KP=1)
.model MP PMOS(VTO=-1 KP=1)
.model QP PNP(BF=100)
V1 VIN 0 DC 10
XU1 VIN /OUT /OUT 0 unconnected REG
R5 /OUT 0 50
MQ1 /D VIN 0 0 MN
R6 VIN /D 1k
MQ2 /P 0 VIN VIN MP
R7 /P 0 1k
Q3 /C /B VIN QP
R8 /B 0 10k
R9 /C 0 100
DLED1 VIN /K DL
.model DL D(IS=1e-15 N=1.5)
R10 /K 0 1k
.end
"""
REFS = ["V1", "U1", "R5", "Q1", "R6", "Q2", "R7", "Q3", "R8", "R9", "LED1", "R10"]


class NameTests(unittest.TestCase):
    def test_the_letter_added_by_kicad_goes_away(self):
        self.assertEqual([part_name(r) for r in ("XU1", "MQ2", "Q3", "R5", "X1", "DLED1", "RV1")],
                         ["U1", "Q2", "Q3", "R5", "X1", "LED1", "RV1"])
        self.assertEqual(part_name("RRV1", ["RV1"]), "RV1")
        self.assertEqual(part_name("XU1", ["XU1"]), "XU1")

    def test_only_what_ngspice_cannot_measure_gets_a_meter(self):
        circuit = Circuit.from_spice(CHIP)
        meters = Meters(circuit, REFS)
        deck = circuit.to_spice(".op", meters=meters)
        self.assertIn("i(u1|/out)", meters.currents)
        self.assertNotIn("i(u1|unconnected)", meters.currents)      # al aire no pasa nada
        self.assertIn("i(led1)", meters.currents)
        self.assertIn("R5 /OUT 0 50", deck)
        self.assertIn("XU1 kaisense_1 kaisense_2 kaisense_2 0 unconnected REG", deck)
        self.assertEqual(circuit.part("XU1").nodes[0], "VIN")       # el circuito no se toca


@needs_library
class MeasureTests(unittest.TestCase):
    def run_op(self, probes=None, analysis=".op"):
        session = SimSession(circuit=Circuit.from_spice(CHIP), analysis=analysis, refs=REFS)
        result = session.run()
        return result, panel.panel_result(result, analysis, probes, panel.node_names(session.circuit))

    def test_the_current_into_each_pin_adds_up(self):
        result, _ = self.run_op()

        def amps(name):
            return result.get(f"i({name})")[-1]

        out = result.get("v(/out)")[-1]
        self.assertAlmostEqual(amps("U1|/OUT"), -out / 50, places=6)        # sale hacia R5
        self.assertAlmostEqual(amps("U1|VIN") + amps("U1|/OUT") + amps("U1|0"), 0, places=6)
        self.assertAlmostEqual(amps("U1|0"), -out / 1e3, places=6)          # su «gnd» es la tierra general
        # Entra por el drenador del NMOS y sale por el del PMOS y por el colector del PNP.
        self.assertAlmostEqual(amps("Q1|/D"), amps("R6"), places=5)
        self.assertAlmostEqual(amps("Q2|/P"), -result.get("v(/p)")[-1] / 1e3, places=5)
        self.assertAlmostEqual(amps("Q3|/C"), -result.get("v(/c)")[-1] / 100, places=5)
        self.assertGreater(amps("LED1"), 0.005)
        self.assertFalse([k for k in result.names() if is_meter(k)])

    def test_probes_ask_with_the_names_of_the_schematic(self):
        _, out = self.run_op(["i(U1|/OUT)", "i(U1|GND)", "i(U1)", "i(LED1)", "i(R5)", "i(U9|/OUT)"],
                             ".tran 1u 10u")
        self.assertEqual([t["name"] for t in out["traces"]],
                         ["U1|/OUT", "U1|GND", "U1|VIN", "LED1", "R5"])
        self.assertEqual({t["unit"] for t in out["traces"]}, {"A"})
        self.assertEqual(out["missing"], ["i(U9|/OUT)"])

    def test_the_live_scope_draws_the_current_of_a_chip(self):
        session = SimSession(circuit=Circuit.from_spice(CHIP), refs=REFS)
        events = []
        sim = live.LiveSim(panel.Ready(session, CHIP, None, None, [], ["i(U1|/OUT)"], "", []),
                           events.append)
        thread = threading.Thread(target=sim.run, daemon=True)
        thread.start()
        try:
            self.assertTrue(wait_for(lambda: any(e["type"] == "sim_data" and e["t"] for e in events)))
        finally:
            sim.stop()
            thread.join(10)
        start = next(e for e in events if e["type"] == "sim_start")
        self.assertEqual(start["traces"], [{"name": "U1|/OUT", "unit": "A"}])
        self.assertIn("Q1|/D", start["currents"])
        self.assertFalse([n for n in start["nets"] if "kaisense" in n.lower()])
        data = next(e for e in events if e["type"] == "sim_data" and e["t"])
        self.assertLess(data["v"][0][-1], -0.01)


if __name__ == "__main__":
    unittest.main()
