"""El motor usa el kicad-cli, el ngspice y las bibliotecas del KiCad AI que lo
contiene, aunque no haya otro KiCad instalado, y simula como KiCad."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai import install  # noqa: E402
from kicad_ai.fab import gerbers  # noqa: E402
from kicad_ai.modules import kicad_libs  # noqa: E402
from kicad_ai.sim import engine, esd, panel  # noqa: E402
from kicad_ai.sim.circuit import Circuit  # noqa: E402
from kicad_ai.sim.engine import SimulationError, find_library, simulate  # noqa: E402
from test_sim import needs_ngspice  # noqa: E402

needs_library = unittest.skipUnless(find_library(), "falta la biblioteca ngspice")
RC = "* rc\nV1 in 0 1\nR1 in out 1k\nC1 out 0 1n\n.tran 10n 5u uic\n.end\n"


class OwnInstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "KiCad AI"
        self.bin = self.root / "bin"
        self.engine = self.bin / "scripting/plugins/org.niko.kicad-ai/kicad_ai/install.py"
        self.engine.parent.mkdir(parents=True)
        (self.root / "share" / "kicad").mkdir(parents=True)
        for name in ("kicad-cli.exe", "ngspice.dll"):
            (self.bin / name).write_bytes(b"")

    def test_finds_the_kicad_that_contains_it(self):
        self.assertEqual(install.find_bin(self.engine), self.bin)

    def test_finds_bin_from_share_on_linux(self):
        start = self.root / "share/kicad/scripting/plugins/x/install.py"
        self.assertEqual(install.find_bin(start), self.bin)

    def test_own_files_go_first(self):
        with mock.patch.object(install, "own_bin", return_value=self.bin), \
                mock.patch.object(engine, "own_bin", return_value=self.bin), \
                mock.patch.dict("os.environ", {"KICAD_AI_NGSPICE": "", "KICAD_CLI": ""}):
            cli = str(self.bin / "kicad-cli.exe")
            self.assertEqual(gerbers.find_kicad_cli(), cli)
            self.assertEqual(panel.find_kicad_cli(), cli)
            self.assertEqual(kicad_libs._platform_share()[0], self.root / "share" / "kicad")
            self.assertEqual(engine._candidate_libraries()[0], str(self.bin / "ngspice.dll"))


class ProjectSettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sch = Path(tmp.name) / "p.kicad_sch"

    def write(self, ngspice: dict, book: dict | None = None):
        self.sch.with_suffix(".kicad_pro").write_text(
            json.dumps({"schematic": {"ngspice": ngspice}}), encoding="utf-8")
        if book is not None:
            (self.sch.parent / "p.wbk").write_text(json.dumps(book), encoding="utf-8")

    def test_model_mode(self):
        self.assertEqual(panel.model_mode(self.sch), "ltpsa")     # lo que usa KiCad por defecto
        for mode, expected in ((0, ""), (1, ""), (2, "psa"), (3, "lta"), (5, "hsa"),
                               (99, "ltpsa"), ("x", "ltpsa")):
            self.write({"model_mode": mode})
            self.assertEqual(panel.model_mode(self.sch), expected, mode)

    def test_workbook_analysis(self):
        self.assertIsNone(panel.workbook_analysis(self.sch))
        self.write({"workbook_filename": "p.wbk"}, {"tabs": [{"commands": [
            ".tran 200n 120m\n.option reltol=0.01\nshell algo", ".save all"]}]})
        self.assertEqual(panel.workbook_analysis(self.sch),
                         ".tran 200n 120m\n.option reltol=0.01")
        self.write({"workbook_filename": "p.wbk"}, {"tabs": []})
        self.assertIsNone(panel.workbook_analysis(self.sch))

    def test_control_block_is_not_part_of_the_circuit(self):
        c = Circuit.from_spice("t\n.control\nversion -s\nrusage time\n.endc\nR1 a 0 1k\n.end\n")
        self.assertEqual([p.ref for p in c.parts], ["R1"])
        self.assertEqual(c.directives, [])


class EngineTests(unittest.TestCase):
    @needs_library
    def test_pspice_models(self):
        deck = RC.replace("R1 in out 1k", "R1 in out {IF(1>0,1k,2k)}")
        self.assertGreater(simulate(deck, compat="ltpsa").get("v(out)")[-1], 0.9)

    @needs_library
    def test_recovers_after_a_fatal_error(self):
        with self.assertRaises(SimulationError):
            simulate(RC.replace("* rc\n", "* rc\n.include \"no_existe.lib\"\n"))
        self.assertGreater(simulate(RC).get("v(out)")[-1], 0.9)

    @needs_library
    def test_time_limit_keeps_what_was_simulated(self):
        self.assertFalse(simulate(RC, limit_s=30).partial)
        long = RC.replace(".tran 10n 5u uic", ".tran 1n 1000 0 1n uic")
        result = simulate(long, limit_s=0.3)
        self.assertTrue(result.partial)
        self.assertGreater(result.time[-1], 0)
        self.assertGreater(simulate(RC).get("v(out)")[-1], 0.9)

    @needs_ngspice
    def test_short_esd_run_matches_the_long_one(self):
        path = esd.EsdPath("J1", "A", "U1", 20.0)
        for tvs, k in ((None, None), (esd.Tvs(), 0), (esd.Tvs(), 4)):
            short = esd._run(path, 8, tvs, k, 8, 200e-9, "auto")
            full = esd._peaks(simulate(esd._deck(path, 8, tvs, k, 8, 200e-9)))
            self.assertAlmostEqual(short["pin_peak_a"] / full["pin_peak_a"], 1, delta=0.02)


if __name__ == "__main__":
    unittest.main()
