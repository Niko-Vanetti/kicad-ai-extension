"""Pruebas de la simulación del panel «Herramientas» (kicad_ai/sim/panel.py).

Las que corren ngspice se saltan si no está. En vez de kicad-cli se usa un
programa falso que escribe el netlist que kicad-cli daría para el ejemplo
rectifier de KiCad 10.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai.panel_bridge import PanelBridge  # noqa: E402
from kicad_ai.sim import panel  # noqa: E402
from kicad_ai.sim.circuit import Circuit  # noqa: E402
from kicad_ai.sim.engine import SimResult  # noqa: E402
from test_sim import needs_ngspice  # noqa: E402

# Salida de `kicad-cli sch export netlist --format spice` para el ejemplo
# demos/simulation/rectifier de KiCad 10.0.9, con el modelo del diodo dentro.
RECTIFIER = """.title KiCad schematic
.model 1N4148 D (IS=4.352E-9 N=1.906 BV=110 IBV=0.0001 RS=0.6458 CJO=7.048E-13 VJ=0.869 M=0.03 FC=0.5 TT=3.48E-9)
.tran 1u 10m

R1 /signal_in Net-_D1-A_ 1k
D1 Net-_D1-A_ /rect_out 1N4148
V1 /signal_in GND DC 0 SIN( 0 1 1k 0 0 0 ) AC 1
C1 /rect_out GND 100n
R2 /rect_out GND 100k
.end
"""

FAKE_CLI = """import sys
args = sys.argv[1:]
out = args[args.index("--output") + 1]
open(out, "w").write(open(%r).read())
"""


def fake_kicad_cli(folder: Path, netlist: str) -> str:
    """Un kicad-cli de mentira que escribe `netlist` donde se le pida."""
    src = folder / "netlist.cir"
    src.write_text(netlist)
    script = folder / "fake_cli.py"
    script.write_text(FAKE_CLI % str(src))
    if os.name == "nt":
        exe = folder / "kicad-cli.bat"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        exe = folder / "kicad-cli"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe)


class AnalysisChoiceTests(unittest.TestCase):
    def setUp(self):
        self.circuit = Circuit.from_spice(RECTIFIER)

    def test_reads_the_analysis_written_in_the_schematic(self):
        self.assertEqual(panel.analysis_in(RECTIFIER), ".tran 1u 10m")
        self.assertIsNone(panel.analysis_in("R1 a b 1k\n.end\n"))

    def test_auto_uses_the_schematic_then_the_bench(self):
        self.assertEqual(panel.choose_analysis("auto", ".tran 1u 10m", None, self.circuit),
                         ".tran 1u 10m")
        self.assertEqual(panel.choose_analysis("auto", ".tran 1u 10m", ".tran 1n 1u",
                                               self.circuit), ".tran 1n 1u")

    def test_without_analysis_the_transient_covers_five_periods(self):
        # La fuente es de 1 kHz: 5 periodos son 5 ms.
        self.assertEqual(panel.choose_analysis("auto", None, None, self.circuit),
                         ".tran 5e-06 0.005")
        self.assertEqual(panel.slowest_period(self.circuit), 1e-3)

    def test_a_chosen_analysis_wins_over_the_schematic(self):
        self.assertEqual(panel.choose_analysis("op", ".tran 1u 10m", None, self.circuit), ".op")
        self.assertEqual(panel.choose_analysis("ac", ".tran 1u 10m", None, self.circuit),
                         ".ac dec 20 1 1meg")
        self.assertEqual(panel.choose_analysis("ac", ".ac lin 10 1 100", None, self.circuit),
                         ".ac lin 10 1 100")
        with self.assertRaises(panel.PanelSimError):
            panel.choose_analysis("ruido", None, None, self.circuit)

    def test_spice_numbers(self):
        self.assertEqual(panel.spice_number("1k"), 1e3)
        self.assertEqual(panel.spice_number("2meg"), 2e6)
        self.assertAlmostEqual(panel.spice_number("10u"), 1e-5)
        self.assertIsNone(panel.spice_number("abc"))


class ResultTests(unittest.TestCase):
    def test_reduce_keeps_the_peaks(self):
        xs = list(range(10000))
        ys = [0.0] * 10000
        ys[4321] = 5.0
        ys[7777] = -3.0
        rx, ry = panel.reduce(xs, ys, limit=100)
        self.assertLessEqual(len(rx), 100)
        self.assertIn(5.0, ry)
        self.assertIn(-3.0, ry)
        self.assertEqual(rx, sorted(rx))

    def test_default_probes_skip_model_nodes_and_dead_nets(self):
        res = SimResult("ac", {"frequency": [1, 10], "v(/out)": [1.0, 0.1], "v(+3.3v)": [0.0, 0.0],
                               "v(xu1.10)": [1.0, 1.0], "v(d.xu1.d1)": [1.0, 1.0],
                               "v(q1#base)": [1.0, 1.0]})
        self.assertEqual(panel.default_probes(res), ["v(/out)"])
        res = SimResult("tran", {"time": [0, 1], "v(+3.3v)": [0.0, 3.3], "v(x1.a)": [1, 1]})
        self.assertEqual(panel.default_probes(res), ["v(+3.3v)"])

    def test_transient_traces_named_nets_first_without_ground(self):
        result = SimResult("tran", {"time": [0, 1, 2], "v(/out)": [0, 1, 2],
                                    "v(net-_r1-pad1_)": [3, 3, 3], "v(gnd)": [0, 0, 0],
                                    "i(v1)": [1, 1, 1]})
        out = panel.panel_result(result, ".tran 1 2", names={"/out": "/OUT",
                                                             "net-_r1-pad1_": "Net-_R1-Pad1_"})
        self.assertEqual([t["name"] for t in out["traces"]], ["/OUT", "Net-_R1-Pad1_"])
        self.assertEqual(out["x"], {"name": "tiempo", "unit": "s", "log": False})
        self.assertIn("V1", out["nets"])
        self.assertIn("V1", out["currents"])
        self.assertNotIn("/rect_out", out["currents"])
        self.assertNotIn("gnd", [n.lower() for n in out["nets"]])

    def test_probes_choose_the_traces_and_unknown_ones_are_reported(self):
        result = SimResult("tran", {"time": [0, 1], "v(/out)": [0, 1], "i(r1)": [2, 2]})
        out = panel.panel_result(result, ".tran 1 1", ["R1", "/nada"])
        self.assertEqual([(t["name"], t["unit"]) for t in out["traces"]], [("R1", "A")])
        self.assertEqual(out["missing"], ["/nada"])

    def test_nothing_is_probed_on_its_own_when_the_person_places_the_probes(self):
        result = SimResult("tran", {"time": [0, 1], "v(/out)": [0, 1]})
        out = panel.panel_result(result, ".tran 1 1", [], auto=False)
        self.assertEqual(out["traces"], [])
        self.assertEqual(out["nets"], ["/out"])

    def test_a_probe_finds_a_net_that_the_netlist_renamed(self):
        result = SimResult("tran", {"time": [0], "v(net-_u1-en_)": [3.3], "v(/_reset_a)": [1]})
        self.assertEqual(panel._probe_key(result, "Net-(U1-EN)"), "v(net-_u1-en_)")
        self.assertEqual(panel._probe_key(result, "/~{RESET} A"), "v(/_reset_a)")
        self.assertIsNone(panel._probe_key(result, "Net-(U1-IO0)"))

    def test_operating_point_lists_voltages_then_currents(self):
        result = SimResult("op", {"v(/out)": [2.5], "i(v1)": [-0.001], "v(0)": [0.0]})
        out = panel.panel_result(result, ".op")
        self.assertEqual(out["kind"], "op")
        self.assertEqual(out["values"], [{"name": "/out", "unit": "V", "value": 2.5},
                                         {"name": "V1", "unit": "A", "value": -0.001}])

    def test_ac_is_drawn_in_decibels_over_frequency(self):
        result = SimResult("ac", {"frequency": [1, 10], "v(/out)": [1.0, 0.1]})
        out = panel.panel_result(result, ".ac dec 1 1 10")
        self.assertEqual(out["x"]["unit"], "Hz")
        self.assertTrue(out["x"]["log"])
        self.assertEqual(out["traces"][0]["unit"], "dB")
        self.assertAlmostEqual(out["traces"][0]["y"][1], -20.0)


@needs_ngspice
class RealSimulationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.cli = fake_kicad_cli(self.folder, RECTIFIER)
        self.sch = self.folder / "rectificador.kicad_sch"
        self.sch.write_text("(kicad_sch)")

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_rectifier_charges_its_capacitor(self):
        out = panel.simulate_schematic(str(self.sch), "auto", kicad_cli=self.cli)
        self.assertEqual(out["analysis"], ".tran 1u 10m")
        self.assertEqual(out["title"], "rectificador")
        traces = {t["name"]: t for t in out["traces"]}
        self.assertIn("/rect_out", traces)
        self.assertIn("Net-_D1-A_", traces)
        self.assertAlmostEqual(max(traces["/signal_in"]["y"]), 1.0, places=2)
        # El diodo se come casi medio voltio: la salida no llega a 0,6 V.
        self.assertGreater(max(traces["/rect_out"]["y"]), 0.2)
        self.assertLess(max(traces["/rect_out"]["y"]), 0.6)
        self.assertLessEqual(len(traces["/rect_out"]["x"]), panel.MAX_POINTS)

    def test_operating_point_and_ac(self):
        op = panel.simulate_schematic(str(self.sch), "op", kicad_cli=self.cli)
        self.assertEqual(op["analysis"], ".op")
        self.assertIn("/rect_out", [v["name"] for v in op["values"]])
        ac = panel.simulate_schematic(str(self.sch), "ac", kicad_cli=self.cli)
        self.assertEqual(ac["kind"], "ac")
        signal = next(t for t in ac["traces"] if t["name"] == "/signal_in")
        # La fuente tiene AC 1: 0 dB en todo el barrido.
        self.assertAlmostEqual(signal["y"][0], 0.0, places=3)

    def test_a_clean_schematic_simulates_and_says_what_it_assumed(self):
        clean = "\n".join("V1 /signal_in GND SIN( )" if line.startswith("V1") else line
                          for line in RECTIFIER.splitlines() if not line.startswith((".tran", ".ac")))
        out = panel.simulate_schematic(str(self.sch), "auto",
                                       kicad_cli=fake_kicad_cli(self.folder, clean))
        self.assertEqual(out["kind"], "tran")
        self.assertEqual(out["analysis"], "5 ms · puse V1: seno de 1 V a 1 kHz")
        traces = {t["name"]: t for t in out["traces"]}
        self.assertGreater(max(traces["/rect_out"]["y"]), 0.2)

    def test_a_bench_next_to_the_schematic_sets_the_analysis_and_probes(self):
        bench = {"format": "kicad-ai-sim", "version": 1,
                 "analysis": {"type": "tran", "step": "10u", "stop": "2m"},
                 "probes": ["/rect_out"]}
        (self.folder / "rectificador.sim.json").write_text(json.dumps(bench))
        out = panel.simulate_schematic(str(self.sch), "auto", kicad_cli=self.cli)
        self.assertEqual(out["analysis"], ".tran 10u 2m")
        self.assertEqual([t["name"] for t in out["traces"]], ["/rect_out"])
        self.assertEqual(out["bench"], "rectificador.sim.json")

    def test_the_bridge_answers_simulate_in_the_background(self):
        events = []
        bridge = PanelBridge(events.append)
        bridge.handle({"id": 4, "cmd": "simulate", "schematic": str(self.sch),
                       "analysis": "tran", "kicad_cli": self.cli})
        bridge.wait(60)
        [event] = events
        self.assertEqual(event["id"], 4)
        self.assertEqual(event["type"], "simulation", event.get("text"))
        self.assertTrue(event["traces"])


class ErrorTests(unittest.TestCase):
    def test_without_a_saved_schematic_the_panel_says_so(self):
        with self.assertRaises(panel.PanelSimError) as ctx:
            panel.simulate_schematic("", "auto")
        self.assertIn("guarda el proyecto", str(ctx.exception))

    def test_parts_without_a_model_are_named(self):
        netlist = "* t\nR1 a b 1k\nJ1 __J1\nTP1 __TP1\nD2 __D2\nU8 __U8\nX1 a b __X1\n.end\n"
        refs = panel.parts_without_model(netlist)
        self.assertEqual(refs, ["U8", "D2", "J1"])
        text = panel.no_model_message(refs * 2)
        self.assertIn("6 piezas: U8, D2, J1, U8 y 2 más", text)
        self.assertIn("1 pieza: U8.", panel.no_model_message(["U8"]))

    def test_the_bridge_reports_errors_as_events(self):
        events = []
        bridge = PanelBridge(events.append)
        bridge.handle({"id": 5, "cmd": "simulate", "schematic": "/no/existe.kicad_sch"})
        bridge.wait(10)
        self.assertEqual(events[0]["type"], "error")
        self.assertIn("No hay esquemático", events[0]["text"])



def test_copy_keeps_the_models_of_the_project(tmp_path):
    """La hoja sin guardar se simula desde una copia: sus modelos siguen siendo los del proyecto."""
    from kicad_ai.sim.circuit import models_from
    from kicad_ai.sim.panel import copy_companions
    project, copy = tmp_path / "proyecto", tmp_path / "copia"
    project.mkdir()
    copy.mkdir()
    (project / "a.kicad_sch").write_text("", encoding="utf-8")
    (project / "kicad-ai-models.lib").write_text("* modelo", encoding="utf-8")
    copy_companions(project / "a.kicad_sch", copy / "a.kicad_sch")
    assert (copy / "kicad-ai-models.lib").read_text(encoding="utf-8") == "* modelo"

    line = '.title x\n.include "{}"\nR1 a 0 1k\n'
    netlist = line.format((copy / "kicad-ai-models.lib").as_posix())
    want = line.format((project / "kicad-ai-models.lib").resolve().as_posix())
    assert models_from(netlist, copy / "a.kicad_sch", project / "a.kicad_sch") == want
    other = line.format((tmp_path / "otra.lib").as_posix())
    assert models_from(other, copy / "a.kicad_sch", project / "a.kicad_sch") == other


class PeopleValues(unittest.TestCase):
    """Los valores como los escribe la gente, no como los quiere ngspice."""

    def test_quantity(self):
        from kicad_ai.sim.values import quantity
        for text, value in (("100nF/50V", 1e-7), ("0805 4k7 1%", 4700), ("1F", 1), ("4,7uF 16V", 4.7e-6),
                            ("10K", 1e4), ("2M2", 2.2e6), ("1meg", 1e6), ("33R", 33), ("10 k", 10),
                            ("10uF_X7R", 1e-5), (".1u", 1e-7), ("1e3", 1000)):
            self.assertAlmostEqual(quantity(text) / value, 1, 6, text)
        for text in ("", "R", "abc", "5%", "∞", "NaN", "uF", "BC547"):
            self.assertIsNone(quantity(text), text)

    def _tidy(self, line, value):
        from types import SimpleNamespace
        from kicad_ai.sim.values import tidy_values
        circuit = Circuit.from_spice(f"x\n.param rx=5\n{line}\nV1 a 0 5\n")
        return circuit, *tidy_values(circuit, {line.split()[0]: SimpleNamespace(value=value)})

    def test_what_is_understood_is_fixed(self):
        circuit, done, wrong = self._tidy("C1 a 0 1F", "1F")     # para ngspice, un femtofaradio
        self.assertEqual((circuit.part("C1").rest, done, wrong), ("1", [], []))
        circuit, done, wrong = self._tidy("R1 a 0 DNP", "DNP")
        self.assertEqual(([p.ref for p in circuit.parts], done), (["V1"], ["R1 sin montar"]))
        for rest in ("rx", "{rx}", "4.7k", "10Meg"):             # esto ya lo lee bien ngspice
            circuit, done, wrong = self._tidy(f"R1 a 0 {rest}", rest)
            self.assertEqual((circuit.part("R1").rest, wrong), (rest, []))

    def test_the_rest_names_the_part(self):
        from kicad_ai.sim.values import wrong_values
        for rest, said in (("R", "R1 (pone «R»)"), ("", "R1 (vacío)"), ("-10k", "en negativo")):
            _circuit, _done, wrong = self._tidy(f"R1 a 0 {rest}", rest or "~")
            self.assertIn(said, wrong_values(wrong))

    def test_no_ground(self):
        from kicad_ai.sim.values import without_ground
        self.assertTrue(without_ground(Circuit.from_spice("x\nR1 a b 1k\nV1 a b 5\n")))
        for node in ("0", "GND", "/GND", "VSS"):
            self.assertFalse(without_ground(Circuit.from_spice(f"x\nR1 a {node} 1k\n")), node)

    def test_load_errors_say_what_to_do(self):
        from kicad_ai.sim.panel import load_error
        self.assertIn("«diode.mod»", load_error(
            "Error loading simulation model: could not find base model '1N4148' in library 'diode.mod'"))
        self.assertIn("dañado", load_error("Failed to load schematic"))

if __name__ == "__main__":
    unittest.main()
