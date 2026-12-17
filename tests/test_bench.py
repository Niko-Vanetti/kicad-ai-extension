"""Pruebas del banco de simulación (kicad_ai/sim/bench.py)."""

import json
import tempfile
import unittest
from pathlib import Path

from kicad_ai.sim.bench import (Bench, BenchError, analysis_line, certified_error_bound,
                                main, parse_analysis)
from kicad_ai.sim.engine import SimResult, find_library, simulate
from kicad_ai.sim.session import demo_clock_skew

DIVIDER = {
    "format": "kicad-ai-sim",
    "version": 1,
    "title": "divisor",
    "parts": [
        {"ref": "V1", "nodes": ["IN", "GND"], "value": "DC 10"},
        {"ref": "R1", "nodes": ["IN", "OUT"], "value": "1k"},
        {"ref": "R2", "nodes": ["OUT", "GND"], "value": "3k"},
    ],
    "analysis": {"type": "op"},
}


class FormatTests(unittest.TestCase):
    def test_analysis_lines(self):
        self.assertEqual(analysis_line({"type": "op"}), ".op")
        self.assertEqual(analysis_line({"type": "tran", "step": "1n", "stop": "1u"}),
                         ".tran 1n 1u")
        self.assertEqual(analysis_line({"type": "tran", "step": "1n", "stop": "1u",
                                        "max_step": "0.1n"}), ".tran 1n 1u 0 0.1n")
        self.assertEqual(analysis_line({"type": "ac", "points": 10, "start": 1,
                                        "stop": "1meg"}), ".ac dec 10 1 1meg")
        self.assertEqual(analysis_line({"type": "dc", "source": "V1", "start": 0,
                                        "stop": 5, "step": 0.1}), ".dc V1 0 5 0.1")
        self.assertEqual(analysis_line(".tran 1n 2u"), ".tran 1n 2u")

    def test_analysis_round_trip(self):
        for line in (".op", ".tran 1n 1u", ".tran 1n 1u 0 0.1n", ".ac dec 10 1 1meg",
                     ".dc V1 0 5 0.1"):
            self.assertEqual(analysis_line(parse_analysis(line)), line)
        # lo que no reconoce se guarda tal cual
        self.assertEqual(parse_analysis(".noise v(out) V1 dec 10 1 1k"),
                         ".noise v(out) V1 dec 10 1 1k")

    def test_bad_files_explain_what_is_wrong(self):
        with self.assertRaisesRegex(BenchError, "le falta: stop"):
            Bench.from_dict({"analysis": {"type": "tran", "step": "1n"}})
        with self.assertRaisesRegex(BenchError, "versión 9"):
            Bench.from_dict({"version": 9})
        with self.assertRaisesRegex(BenchError, "solo una fuente"):
            Bench.from_dict({"schematic": "a.kicad_sch", "netlist": "a.cir"})
        with self.assertRaisesRegex(BenchError, "no dice de dónde"):
            Bench.from_dict({}).circuit()
        with self.assertRaisesRegex(BenchError, "V... o I..."):
            Bench.from_dict({**DIVIDER, "sources": [{"name": "X1", "net": "IN",
                                                     "wave": "DC 1"}]}).circuit()

    def test_save_and_load_keep_everything(self):
        data = {**DIVIDER,
                "nets": {"OUT": {"driver": "R1", "length_mm": 15, "z0_ohm": 50}},
                "probes": [{"mode": "multimetro", "probe": "OUT"}],
                "fab": {"name": "JLCPCB"},
                "futuro": {"lo": "pone una versión más nueva"}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Bench.from_dict(data).save(Path(tmp) / "p.sim.json")
            again = json.loads(path.read_text(encoding="utf-8"))
        for key in data:
            self.assertEqual(again[key], data[key], key)

    def test_netlist_is_plain_spice(self):
        deck = Bench.from_dict(DIVIDER).to_spice()
        self.assertIn("R1 IN OUT 1k", deck)
        self.assertIn("R2 OUT 0 3k", deck)           # GND pasa a ser el nodo 0
        self.assertTrue(deck.rstrip().endswith(".op\n.end".replace("\n", "\n")))

    def test_generators_and_net_lengths_do_not_touch_the_circuit(self):
        data = {**DIVIDER,
                "sources": [{"name": "VGEN", "net": "AUX",
                             "wave": "PULSE(0 1 0 1n 1n 5n 10n)"}],
                "nets": {"OUT": {"driver": "R1", "length_mm": 20, "er": 4.3}},
                "spice": [".options reltol=1e-4"]}
        bench = Bench.from_dict(data)
        deck = bench.to_spice()
        self.assertIn("VGEN AUX 0 PULSE(0 1 0 1n 1n 5n 10n)", deck)
        self.assertRegex(deck, r"(?m)^T\S* ")        # la línea de transmisión
        lines = deck.splitlines()
        self.assertLess(lines.index(".options reltol=1e-4"), lines.index(".op"))
        self.assertEqual(len(bench.parts), 3)        # el banco no se modificó

    def test_session_round_trip(self):
        session = demo_clock_skew(15.0, 16.0)
        bench = Bench.from_session(session, title="skew")
        self.assertEqual(bench.analysis, parse_analysis(session.analysis))
        self.assertEqual(set(bench.nets), set(session.lines))
        self.assertEqual(bench.mcu["outputs"], {"GPIO4": "CLK", "GPIO5": "DATA"})
        again = Bench.from_dict(bench.to_dict()).session(circuit=session.circuit,
                                                         mcu_pins=session.mcu[1])
        self.assertEqual(again.deck(), session.deck())

    def test_command_line_writes_the_netlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "p.sim.json"
            src.write_text(json.dumps(DIVIDER), encoding="utf-8")
            out = Path(tmp) / "p.cir"
            self.assertEqual(main([str(src), "-o", str(out)]), 0)
            self.assertIn("R2 OUT 0 3k", out.read_text())
            src.write_text("{ roto", encoding="utf-8")
            self.assertEqual(main([str(src)]), 1)

    def test_netlist_source_is_read_from_its_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "c.cir").write_text("* c\nV1 a 0 DC 2\nR1 a 0 1k\n.op\n.end\n")
            deck = Bench.from_dict({"netlist": "c.cir", "analysis": {"type": "op"}}
                                   ).to_spice(tmp)
        self.assertIn("R1 a 0 1k", deck)
        self.assertEqual(deck.splitlines().count(".op"), 1)


class BoundTests(unittest.TestCase):
    def test_reads_the_ultraspice_bound(self):
        result = SimResult("op", log=[
            "UltraSPICE: cota de error certificada maxima = 5.103e-17 V (nodo n300)",
            "UltraSPICE: cota de error certificada maxima = 2.0e-16 V (nodo out)"])
        self.assertEqual(certified_error_bound(result), {"volts": 2.0e-16, "node": "out"})
        self.assertIsNone(certified_error_bound(SimResult("op", log=["Circuit: x"])))


@unittest.skipUnless(find_library(), "sin libngspice")
class NgspiceTests(unittest.TestCase):
    def test_divider_simulates(self):
        result = simulate(Bench.from_dict(DIVIDER).to_spice(), prefer="shared")
        self.assertAlmostEqual(result.get("OUT")[0], 7.5, places=6)


if __name__ == "__main__":
    unittest.main()
