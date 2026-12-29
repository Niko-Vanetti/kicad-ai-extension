"""Pruebas de fabricación (kicad_ai/fab) sin red, sin KiCad y sin kicad-cli.

Ejecutar desde la carpeta del plugin:  python -m unittest discover tests
"""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai.fab import assembly, drc_rules, service  # noqa: E402
from kicad_ai.fab import http as fab_http  # noqa: E402
from kicad_ai.fab.gerbers import export_gerbers, gerber_commands, run_drc  # noqa: E402
from kicad_ai.fab.impedance import line_parameters, microstrip, width_for_impedance  # noqa: E402
from kicad_ai.fab.pcbfile import parse_board  # noqa: E402
from kicad_ai.fab.profile import FabOptions, available_fabs, load_fab  # noqa: E402
from kicad_ai.fab.project import FabProject  # noqa: E402
from kicad_ai.fab.simlink import apply_to_line, corner_set  # noqa: E402
from kicad_ai.fab.stock import JlcSearchSource, LocalCatalogSource, check_stock, parse_prices  # noqa: E402
from kicad_ai.fab.substitutes import compare, find_substitutes, parse_specs  # noqa: E402

# Placa mínima con la forma que guarda KiCad 10 (expresiones S, campos "property").
PCB = r'''(kicad_pcb (version 20250926) (generator "pcbnew") (generator_version "10.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (9 "F.Adhes" user "F.Adhesive") (25 "Edge.Cuts" user))
  (setup (pad_to_mask_clearance 0) (aux_axis_origin 100 100))
  (net 0 "") (net 1 "GND")
  (segment (start 110 95) (end 112 95) (width 0.35) (layer "F.Cu") (net "GND") (uuid "s1"))
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "a1")
    (at 110 95 90)
    (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "10k" (at 0 0 0) (layer "F.Fab"))
    (property "LCSC" "C25804" (at 0 0 0) (layer "F.Fab") (hide yes))
    (attr smd))
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "a2")
    (at 112 95)
    (property "Reference" "R2" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "10k" (at 0 0 0) (layer "F.Fab"))
    (property "LCSC Part #" "C25804" (at 0 0 0) (layer "F.Fab"))
    (attr smd))
  (footprint "Capacitor_SMD:C_0402_1005Metric" (layer "F.Cu") (uuid "a3")
    (at 120.5 90.25 180)
    (property "Reference" "C1" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "100n" (at 0 0 0) (layer "F.Fab"))
    (property "JLCPCB Part #" "C1525" (at 0 0 0) (layer "F.Fab"))
    (attr smd))
  (footprint "Package_TO_SOT_SMD:SOT-23" (layer "B.Cu") (uuid "a4")
    (at 105 98 30)
    (property "Reference" "Q1" (at 0 0 0) (layer "B.SilkS"))
    (property "Value" "AO3400A" (at 0 0 0) (layer "B.Fab"))
    (property "LCSC" "C20917" (at 0 0 0) (layer "B.Fab"))
    (attr smd))
  (footprint "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical" (layer "F.Cu") (uuid "a5")
    (at 130 100)
    (property "Reference" "J1" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "Conn \"UART\"" (at 0 0 0) (layer "F.Fab"))
    (attr through_hole))
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "a6")
    (at 140 100)
    (property "Reference" "R3" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "0R" (at 0 0 0) (layer "F.Fab"))
    (property "LCSC" "C21189" (at 0 0 0) (layer "F.Fab"))
    (attr smd dnp))
  (footprint "MountingHole:MountingHole_3.2mm_M3" (layer "F.Cu") (uuid "a7")
    (at 101 101)
    (property "Reference" "H1" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "MountingHole" (at 0 0 0) (layer "F.Fab"))
    (attr exclude_from_pos_files exclude_from_bom))
)
'''

# Catálogo de prueba con la forma de jlcsearch (valores inventados para la prueba).
CATALOG = [
    {"lcsc": 25804, "mfr": "0603WAF1002T5E", "package": "0603",
     "description": "100mW 10kΩ 75V Thick Film Resistor ±1% ±100ppm/℃ 0603",
     "stock": 0, "price": "1-999:0.0052,1000-4999:0.0043", "category": "Resistors",
     "subcategory": "Chip Resistor - Surface Mount", "is_basic": True, "is_preferred": False},
    {"lcsc": 98220, "mfr": "RC0603FR-0710KL", "package": "0603",
     "description": "100mW 10kΩ 75V Thick Film Resistor ±1% ±100ppm/℃ 0603",
     "stock": 500000, "price": "1-999:0.004", "category": "Resistors",
     "subcategory": "Chip Resistor - Surface Mount", "is_basic": False, "is_preferred": True},
    {"lcsc": 99999, "mfr": "CHEAP10K", "package": "0603",
     "description": "62.5mW 10kΩ 50V Thick Film Resistor ±5% 0603",
     "stock": 900000, "price": "1-999:0.001", "category": "Resistors",
     "subcategory": "Chip Resistor - Surface Mount", "is_basic": True, "is_preferred": False},
    {"lcsc": 1525, "mfr": "CL05B104KO5NNNC", "package": "0402",
     "description": "16V 100nF X7R ±10% 0402 Multilayer Ceramic Capacitors MLCC - SMD/SMT",
     "stock": 5, "price": "1-999:0.001", "category": "Capacitors",
     "subcategory": "Multilayer Ceramic Capacitors MLCC - SMD/SMT", "is_basic": True},
    {"lcsc": 307331, "mfr": "0402B104K500NT", "package": "0402",
     "description": "50V 100nF X7R ±10% 0402 Multilayer Ceramic Capacitors MLCC - SMD/SMT",
     "stock": 80000, "price": "1-999:0.0012", "category": "Capacitors",
     "subcategory": "Multilayer Ceramic Capacitors MLCC - SMD/SMT", "is_basic": False},
    {"lcsc": 400001, "mfr": "Y5V100N", "package": "0402",
     "description": "50V 100nF Y5V +80%/-20% 0402 Multilayer Ceramic Capacitors MLCC - SMD/SMT",
     "stock": 90000, "price": "1-999:0.0005", "category": "Capacitors",
     "subcategory": "Multilayer Ceramic Capacitors MLCC - SMD/SMT", "is_basic": True},
    {"lcsc": 20917, "mfr": "AO3400A", "package": "SOT-23",
     "description": "30V 5.7A 1.4W 26.5mΩ@10V,5.7A N Channel MOSFET", "stock": None,
     "price": "1-999:0.03", "category": "Transistors", "subcategory": "MOSFETs", "is_basic": True},
    {"lcsc": 344010, "mfr": "AO3400ALT", "package": "SOT-23",
     "description": "30V 5.8A 1.4W 28mΩ@10V N Channel MOSFET", "stock": 3000,
     "price": "1-999:0.02", "category": "Transistors", "subcategory": "MOSFETs", "is_basic": False},
]


class FakeRunner:
    """Hace de kicad-cli: escribe los archivos que el comando produciría."""

    def __init__(self, drc=None):
        self.calls = []
        self.drc = drc or {"violations": [], "unconnected_items": []}

    def __call__(self, cmd):
        self.calls.append(cmd)
        out = Path(cmd[cmd.index("-o") + 1])
        if cmd[1:4] == ["pcb", "export", "gerbers"]:
            for name in ("placa-F_Cu.gtl", "placa-B_Cu.gbl", "placa-Edge_Cuts.gm1"):
                (out / name).write_text("G04 prueba*\n")
        elif cmd[1:4] == ["pcb", "export", "drill"]:
            (out / "placa-PTH.drl").write_text("M48\n")
            (out / "placa-NPTH.drl").write_text("M48\n")
        elif cmd[1:3] == ["pcb", "drc"]:
            out.write_text(json.dumps(self.drc))
            return subprocess.CompletedProcess(cmd, 5 if self.drc["violations"] else 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")


class ProfileTests(unittest.TestCase):
    def test_jlcpcb_listed(self):
        self.assertIn("jlcpcb", [f["id"] for f in available_fabs()])

    def test_rules_depend_on_options(self):
        fab = load_fab("jlcpcb")
        two = fab.rules(FabOptions(layers=2))
        four = fab.rules(FabOptions(layers=4))
        heavy = fab.rules(FabOptions(layers=2, copper_oz=2))
        self.assertEqual(two["track_width"], 0.10)
        self.assertEqual(four["track_width"], 0.09)
        self.assertEqual(heavy["clearance"], 0.16)
        self.assertEqual(two["via_hole"], 0.15)
        thin = fab.rules(FabOptions(layers=2, board_thickness=0.8, surface="ENIG"))
        self.assertEqual(thin["via_hole"], 0.10)
        self.assertEqual(fab.rules(FabOptions(mask_color="black"))["mask_dam"], 0.13)

    def test_tolerances(self):
        fab = load_fab("jlcpcb")
        tol = fab.tolerances(FabOptions(board_thickness=1.6))
        self.assertEqual(tol["track_width_pct"], 20)
        self.assertEqual(tol["board_thickness"], [1.44, 1.76])
        self.assertIsNone(tol["impedance_pct"])
        self.assertEqual(fab.tolerances(FabOptions(impedance_control=True))["impedance_pct"], 10)
        self.assertEqual(fab.tolerances(FabOptions(board_thickness=0.8))["board_thickness"], [0.7, 0.9])

    def test_stackups(self):
        fab = load_fab("jlcpcb")
        st = fab.stackup(FabOptions(layers=4))
        self.assertEqual(st["name"], "JLC7628")
        self.assertEqual([d["thickness"] for d in st["dielectrics"]], [0.2, 1.065, 0.2])
        self.assertTrue(st["dielectrics"][1]["assumed"])
        two = fab.stackup(FabOptions(layers=2))
        self.assertAlmostEqual(two["dielectrics"][0]["thickness"], 1.53)
        self.assertIn("Stackup", fab.check_options(FabOptions(layers=4, stackup="X"))[0])
        self.assertTrue(fab.check_options(FabOptions(layers=2, stackup="JLC7628")))

    def test_unknown_fab(self):
        with self.assertRaises(ValueError):
            load_fab("nadie")


class DrcRulesTests(unittest.TestCase):
    def test_render_and_merge(self):
        fab, opts = load_fab(), FabOptions(layers=4)
        block = drc_rules.render_rules(fab, opts)
        self.assertTrue(drc_rules.check_balanced(block))
        self.assertIn("(constraint track_width (min 0.09mm))", block)
        self.assertIn("(constraint hole_size (min 0.15mm))", block)
        user = '(version 1)\n(rule "mía"\n  (constraint clearance (min 0.3mm))\n  (condition "A.NetClass == \'HV\'"))\n'
        merged = drc_rules.merge_into(user, block)
        self.assertEqual(merged.count("(version 1)"), 1)
        self.assertIn('(rule "mía"', merged)
        # la regla de la persona queda debajo y por eso gana en KiCad
        self.assertGreater(merged.index('(rule "mía"'), merged.index(drc_rules.END))
        again = drc_rules.merge_into(merged, drc_rules.render_rules(fab, FabOptions(layers=2)))
        self.assertEqual(again.count(drc_rules.BEGIN), 1)
        self.assertIn("track_width (min 0.1mm)", again)
        self.assertTrue(drc_rules.check_balanced(again))

    def test_las_reglas_de_una_version_anterior_se_ponen_al_dia(self):
        with tempfile.TemporaryDirectory() as d:
            board = Path(d) / "placa.kicad_pcb"
            board.write_text("(kicad_pcb)", encoding="utf-8")
            rules = board.with_suffix(".kicad_dru")
            self.assertFalse(service.refresh_rules(str(board)))
            rules.write_text("(version 1)\n(rule mia (constraint clearance (min 0.3mm)))\n", encoding="utf-8")
            self.assertFalse(service.refresh_rules(str(board)))         # sin bloque nuestro no se escribe nada
            service.setup(str(board), "jlcpcb", FabOptions())
            good = rules.read_text(encoding="utf-8")
            rules.write_text(good.replace("A.Parent != B.Parent", "A.Parent == A.Parent"), encoding="utf-8")
            self.assertTrue(service.refresh_rules(str(board)))
            self.assertEqual(rules.read_text(encoding="utf-8"), good)
            self.assertIn("(rule mia", good)
            self.assertFalse(service.refresh_rules(str(board)))

    def test_write_file(self):
        with tempfile.TemporaryDirectory() as d:
            res = drc_rules.write_rules(d, "placa", load_fab(), FabOptions())
            text = Path(res["path"]).read_text()
            self.assertTrue(text.startswith("(version 1)"))


class ImpedanceTests(unittest.TestCase):
    def test_microstrip_reference(self):
        # Valor de libro: w/h = 1.9 en FR-4 (4.4) da unos 50 ohm.
        z, eeff = microstrip(2.9, 1.53, 0.035, 4.5)
        self.assertAlmostEqual(z, 50, delta=2.5)
        self.assertTrue(3.0 < eeff < 3.8)

    def test_jlc7628_50_ohm(self):
        fab = load_fab()
        res = width_for_impedance(fab, FabOptions(layers=4), "F.Cu", 50)
        # JLCPCB indica unos 0.35 mm para 50 ohm en JLC7628 exterior.
        self.assertAlmostEqual(res["width_mm"], 0.35, delta=0.03)

    def test_worst_case_band(self):
        fab = load_fab()
        p = line_parameters(fab, FabOptions(layers=4), "F.Cu", 0.35)
        lo, hi = p["z0_range_ohm"]
        self.assertLess(lo, p["nominal"]["z0_ohm"])
        self.assertGreater(hi, p["nominal"]["z0_ohm"])
        self.assertEqual(p["worst_case"]["min_z"]["width_mm"], 0.42)
        self.assertIsNone(p["impedance_guarantee_pct"])
        guaranteed = line_parameters(fab, FabOptions(layers=4, impedance_control=True), "F.Cu", 0.35)
        g = guaranteed["fab_guaranteed_z0_ohm"]
        self.assertAlmostEqual(g[1] / g[0], 1.1 / 0.9, places=2)

    def test_inner_and_diff(self):
        fab = load_fab()
        inner = line_parameters(fab, FabOptions(layers=6), "In2.Cu", 0.1)
        self.assertEqual(inner["kind"], "stripline")
        self.assertTrue(any("supone" in w for w in inner["warnings"]))
        usb = width_for_impedance(fab, FabOptions(layers=4), "F.Cu", 90, gap_mm=0.15)
        self.assertAlmostEqual(usb["nominal"]["zdiff_ohm"], 90, delta=0.5)
        with self.assertRaises(ValueError):
            line_parameters(fab, FabOptions(layers=2), "In1.Cu", 0.2)

    def test_simlink(self):
        class Line:
            z0_ohm, delay_ps_per_mm, source = 50.0, 6.0, "pcb"
        line = Line()
        fab = load_fab()
        vals = apply_to_line(line, fab, FabOptions(layers=4), "F.Cu", 0.35, "max_z")
        self.assertEqual(line.z0_ohm, vals["z0_ohm"])
        self.assertIn("jlcpcb:max_z", line.source)
        corners = corner_set(fab, FabOptions(layers=4), "F.Cu", 0.35)
        self.assertEqual([c["corner"] for c in corners], ["nominal", "min_z", "max_z"])
        with self.assertRaises(ValueError):
            apply_to_line(line, fab, FabOptions(layers=4), "F.Cu", 0.35, "montecarlo")


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        self.board = parse_board(PCB)
        self.fab = load_fab()

    def test_parse(self):
        refs = {f.ref: f for f in self.board.footprints}
        self.assertEqual(self.board.copper_layers, 2)
        self.assertEqual(self.board.aux_origin, (100.0, 100.0))
        self.assertEqual(refs["J1"].value, 'Conn "UART"')
        self.assertTrue(refs["R3"].dnp)
        self.assertTrue(refs["Q1"].bottom)
        self.assertEqual(refs["R1"].rotation, 90)
        self.assertTrue(refs["H1"].exclude_from_bom and refs["H1"].exclude_from_pos)

    def test_bom(self):
        rows, report = assembly.build_bom(self.board, self.fab)
        by_part = {r.part: r for r in rows}
        self.assertEqual(by_part["C25804"].designators, ["R1", "R2"])  # dos nombres de campo
        self.assertEqual(report["missing_part_number"], ["J1"])
        self.assertIn("R3", report["excluded"])
        self.assertEqual(report["through_hole"], ["J1"])
        text = assembly.bom_csv(rows, self.fab)
        parsed = list(csv.reader(io.StringIO(text)))
        self.assertEqual(parsed[0], ["Comment", "Designator", "Footprint", "JLCPCB Part #"])
        self.assertIn(["10k", "R1,R2", "R_0603_1608Metric", "C25804"], parsed)
        # el valor con comillas sale bien en CSV
        self.assertIn('Conn "UART"', [p[0] for p in parsed])

    def test_overrides(self):
        rows, report = assembly.build_bom(self.board, self.fab, {"R1": "C98220"})
        parts = {tuple(r.designators): r.part for r in rows}
        self.assertEqual(parts[("R1",)], "C98220")
        self.assertEqual(parts[("R2",)], "C25804")
        self.assertEqual(report["overrides_used"], {"R1": "C98220"})

    def test_cpl(self):
        rows, warnings = assembly.build_cpl(self.board, self.fab)
        by = {r.designator: r for r in rows}
        self.assertNotIn("H1", by)
        self.assertNotIn("R3", by)
        self.assertEqual((by["R1"].mid_x, by["R1"].mid_y), (110.0, -95.0))
        self.assertEqual(by["R1"].rotation, 90)
        self.assertEqual(by["Q1"].layer, "Bottom")
        # SOT-23 lleva +180 de la tabla; abajo se refleja: 180 - (30 + 180) = -30 -> 330
        self.assertEqual(by["Q1"].rotation, 330)
        self.assertTrue(any("inferior" in w for w in warnings))
        aux, _ = assembly.build_cpl(self.board, self.fab, use_aux_origin=True)
        r1 = {r.designator: r for r in aux}["R1"]
        self.assertEqual((r1.mid_x, r1.mid_y), (10.0, 5.0))
        text = assembly.cpl_csv(rows, self.fab)
        self.assertTrue(text.startswith("Designator,Mid X,Mid Y,Layer,Rotation\n"))

    def test_rotation_field_wins(self):
        board = parse_board(PCB.replace('(property "LCSC" "C20917"',
                                        '(property "JLCPCB Rotation Offset" "90" (at 0 0 0))\n'
                                        '    (property "LCSC" "C20917"'))
        rows, _ = assembly.build_cpl(board, self.fab)
        q1 = {r.designator: r for r in rows}["Q1"]
        self.assertEqual(q1.rotation, 60)   # 180 - (30 + 90)

    def test_invalid_number(self):
        board = parse_board(PCB.replace('"C1525"', '"1525x"'))
        _, report = assembly.build_bom(board, self.fab)
        self.assertEqual(report["invalid_part_number"][0]["ref"], "C1")


class StockTests(unittest.TestCase):
    def setUp(self):
        self.source = LocalCatalogSource(items=CATALOG)
        self.board = parse_board(PCB)
        self.fab = load_fab()

    def test_prices(self):
        self.assertEqual(parse_prices("1-999:0.0052,1000-:0.004"), [(1, 0.0052), (1000, 0.004)])
        self.assertEqual(parse_prices(2.31), [(1, 2.31)])
        self.assertEqual(parse_prices(None), [])
        part = self.source.get("C25804")
        self.assertEqual(part.unit_price(2000), 0.0043)
        self.assertEqual(part.library_type, "basic")

    def test_check_stock(self):
        rows, _ = assembly.build_bom(self.board, self.fab)
        res = check_stock(rows, self.source, boards=5)
        status = {tuple(l["designators"]): l["status"] for l in res["lines"]}
        self.assertEqual(status[("R1", "R2")], "agotado")
        self.assertEqual(status[("C1",)], "poco")
        self.assertEqual(status[("Q1",)], "desconocido")   # stock null en la fuente
        self.assertEqual(status[("J1",)], "sin_numero")
        needed = {tuple(l["designators"]): l["needed"] for l in res["lines"]}
        self.assertEqual(needed[("R1", "R2")], 13)   # 2·5·1.1 + 2

    def test_jlcsearch_parsing(self):
        urls = []

        def fetch(url):
            urls.append(url)
            if "/components/list.json" in url:
                return {"components": [CATALOG[0]]}
            return {"components": CATALOG[:3]}
        src = JlcSearchSource(fetch=fetch)
        part = src.get("C25804")
        self.assertEqual(part.stock, 0)
        self.assertIn("search=C25804", urls[0])
        src.get("C25804")
        self.assertEqual(len(urls), 1)                # caché
        found = src.search("10kΩ resistor", package="0603")
        self.assertEqual(len(found), 3)
        self.assertIn("package=0603", urls[-1])

    def test_source_error(self):
        class Broken:
            name = "rota"

            def get(self, lcsc):
                raise OSError("sin red")
        rows, _ = assembly.build_bom(self.board, self.fab)
        res = check_stock(rows, Broken())
        self.assertTrue(all(l["status"] in ("desconocido", "sin_numero") for l in res["lines"]))


class SubstituteTests(unittest.TestCase):
    def setUp(self):
        self.source = LocalCatalogSource(items=CATALOG)

    def test_specs(self):
        self.assertEqual(parse_specs("50V 100nF X7R ±10% 0402")["dielectric"], "X7R")
        self.assertNotIn("resistance", parse_specs("50V 100nF X7R ±10% 0402"))
        self.assertEqual(parse_specs("1/4W 4.7kΩ")["power"], 0.25)

    def test_resistor(self):
        orig = self.source.get("C25804")
        cands = find_substitutes(orig, _Searchable(self.source), needed=100)
        self.assertEqual([c["part"]["lcsc"] for c in cands], ["C98220"])  # el de ±5 % no vale
        bad = compare(orig, self.source.get("C99999"))
        self.assertFalse(bad.equivalent)
        failed = {c["check"] for c in bad.checks if c["ok"] is False}
        self.assertEqual(failed, {"tolerancia", "potencia", "tensión máxima"})

    def test_capacitor_dielectric(self):
        orig = self.source.get("C1525")
        cands = find_substitutes(orig, _Searchable(self.source), needed=100)
        self.assertEqual([c["part"]["lcsc"] for c in cands], ["C307331"])  # Y5V no vale

    def test_semiconductor_needs_review(self):
        orig = self.source.get("C20917")
        cands = find_substitutes(orig, _Searchable(self.source), needed=100)
        self.assertEqual(cands[0]["part"]["lcsc"], "C344010")
        self.assertTrue(cands[0]["needs_datasheet_review"])


class _Searchable:
    """El catálogo local filtra por palabras; aquí devolvemos todo el encapsulado."""

    def __init__(self, src):
        self.src = src

    def get(self, lcsc):
        return self.src.get(lcsc)

    def search(self, query, package=None, limit=50):
        return [p for p in self.src.parts if not package or p.package == package][:limit]


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.pcb = Path(self.dir) / "placa.kicad_pcb"
        self.pcb.write_text(PCB, encoding="utf-8")
        service.set_stock_source(_Searchable(LocalCatalogSource(items=CATALOG)))

    def tearDown(self):
        service.set_stock_source(None)
        shutil.rmtree(self.dir)

    def test_setup_and_files(self):
        res = service.setup(str(self.pcb), "jlcpcb", FabOptions(layers=2))
        self.assertTrue(res["ok"])
        self.assertTrue((Path(self.dir) / "placa.kicad_dru").is_file())
        self.assertTrue((Path(self.dir) / "placa.kicad_fab").is_file())
        bad = service.setup(str(self.pcb), "jlcpcb", FabOptions(layers=4, stackup="JLC6L2313"))
        self.assertFalse(bad["ok"])
        out = service.bom_and_cpl(str(self.pcb))
        self.assertTrue(Path(out["files"]["bom"]).is_file())
        self.assertIn("fabricacion", out["files"]["cpl"])

    def test_layer_mismatch_warning(self):
        service.setup(str(self.pcb), "jlcpcb", FabOptions(layers=4))
        out = service.bom_and_cpl(str(self.pcb), write=False)
        self.assertTrue(any("2 capas" in w for w in out["warnings"]))

    def test_propose_and_approve(self):
        service.setup(str(self.pcb), "jlcpcb", FabOptions())
        with self.assertRaises(ValueError):
            service.propose(str(self.pcb), "C25804", "C99999")       # no equivalente
        with self.assertRaises(ValueError):
            service.propose(str(self.pcb), "C20917", "C344010")      # falta revisar datasheet
        res = service.propose(str(self.pcb), "C25804", "C98220", reason="sin stock")
        self.assertEqual(res["refs"], ["R1", "R2"])
        # hasta aprobar, la BOM no cambia
        self.assertIn("C25804", [r["part"] for r in service.bom_and_cpl(str(self.pcb), write=False)["bom"]])
        code, _ = fab_http.handle_post("/api/fab/approve", {"pcb": str(self.pcb), "proposal": res["proposal"]},
                                       lambda n, a: None, None)
        self.assertEqual(code, 200)
        parts = [r["part"] for r in service.bom_and_cpl(str(self.pcb), write=False)["bom"]]
        self.assertIn("C98220", parts)
        self.assertNotIn("C25804", parts)
        code, _ = fab_http.handle_post("/api/fab/approve", {"pcb": str(self.pcb), "proposal": res["proposal"]},
                                       lambda n, a: None, None)
        self.assertEqual(code, 400)                                  # ya decidida
        fab_http.handle_post("/api/fab/revert", {"pcb": str(self.pcb), "ref": "R1"}, lambda n, a: None, None)
        self.assertEqual(FabProject(self.pcb).overrides(), {"R2": "C98220"})

    def test_semiconductor_with_review(self):
        service.setup(str(self.pcb), "jlcpcb", FabOptions())
        res = service.propose(str(self.pcb), "C20917", "C344010",
                              review_notes="Mismo pinout SOT-23 GSD, Vds 30 V, Vgs(th) y Rds(on) comparables.")
        prop = FabProject(self.pcb).pending()[res["proposal"]]
        self.assertTrue(prop["needs_datasheet_review"])

    def test_http_only_fab_tools(self):
        code, body = fab_http.handle_post("/api/fab/tool", {"name": "kicad_list_nets"}, lambda n, a: 1, None)
        self.assertEqual(code, 400)
        code, body = fab_http.handle_get("/api/fab/state", {"pcb": [str(self.pcb)]}, None)
        self.assertEqual(code, 200)
        self.assertEqual(body["fab"]["fab"], "jlcpcb")

    def test_export_all(self):
        service.setup(str(self.pcb), "jlcpcb", FabOptions())
        runner = FakeRunner()
        res = service.export_all(str(self.pcb), boards=2, runner=runner, cli="kicad-cli")
        z = zipfile.ZipFile(res["gerbers"]["zip"])
        self.assertIn("placa-PTH.drl", z.namelist())
        self.assertEqual(res["drc"]["violations"], 0)
        self.assertIn("lines", res["stock"])
        gcmd = runner.calls[1]
        self.assertIn("--no-x2", gcmd)
        self.assertIn("--subtract-soldermask", gcmd)
        self.assertIn("F.Cu,B.Cu,F.SilkS", ",".join(gcmd))
        dcmd = runner.calls[2]
        self.assertIn("--excellon-separate-th", dcmd)
        self.assertEqual(dcmd[dcmd.index("--drill-origin") + 1], "absolute")

    def test_drc_violations(self):
        runner = FakeRunner({"violations": [{"type": "silk_overlap", "severity": "warning"},
                                            {"type": "track_width", "description": "x", "severity": "error"}],
                             "unconnected_items": []})
        res = run_drc(str(self.pcb), self.dir, runner=runner, cli="kicad-cli")
        self.assertEqual(res["by_type"], {"track_width": 1, "silk_overlap": 1})
        self.assertEqual((res["violations"], res["errors"]), (2, 1))
        self.assertEqual(res["first"][0]["type"], "track_width")

    def test_gerber_layers_4(self):
        cmds = gerber_commands("kicad-cli", "p.kicad_pcb", "out", 4, load_fab(), use_aux_origin=True)
        layers = cmds[0][cmds[0].index("-l") + 1].split(",")
        self.assertEqual(layers[:4], ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])
        self.assertIn("--use-drill-file-origin", cmds[0])
        self.assertEqual(cmds[1][cmds[1].index("--drill-origin") + 1], "plot")

    def test_no_cli(self):
        from unittest import mock
        # sin depender de si esta computadora tiene KiCad instalado
        with mock.patch("kicad_ai.fab.gerbers.find_kicad_cli", return_value=None):
            with self.assertRaises(FileNotFoundError):
                export_gerbers(str(self.pcb), self.dir, 2, load_fab())


class SimulatorLinkTests(unittest.TestCase):
    """Con el simulador real de main: las reglas de la fábrica entran por board_fab_rules."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.pcb = Path(self.dir) / "placa.kicad_pcb"
        self.pcb.write_text(PCB, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_sim_rules_format(self):
        from kicad_ai.fab.simlink import sim_rules
        r = sim_rules(load_fab(), FabOptions(layers=4))
        self.assertEqual(r["width_tol_pct"], 20)
        self.assertEqual(r["layers"]["F.Cu"]["er"], 4.5)     # centro de 4.4–4.6
        self.assertEqual(r["er_tol"], 0.1)                   # no sale del rango publicado
        self.assertEqual(r["dielectric_tol_pct"], 0)          # no publicado
        self.assertIn("b_mm", r["layers"]["In1.Cu"])
        self.assertTrue(any("supuesta" in n for n in r["notes"]))

    def test_to_simulator(self):
        from kicad_ai.tools import build_tools

        class Bridge:
            pass
        _, execute = build_tools(Bridge())
        execute("board_load", {"path": str(self.pcb)})
        before = execute("board_parasitics", {"net": "GND"})
        self.assertNotIn("fab", before["segments"][0])
        service.setup(str(self.pcb), "jlcpcb", FabOptions(layers=2))
        code, body = fab_http.handle_post("/api/fab/to_sim", {"pcb": str(self.pcb)}, execute, Bridge())
        self.assertEqual(code, 200, body)
        self.assertEqual(body["result"]["fab"], "JLCPCB 2L")
        seg = execute("board_parasitics", {"net": "GND"})["segments"][0]
        lo, hi = seg["fab"]["z0_ohm"]
        self.assertLess(lo, seg["z0_ohm"])
        self.assertGreater(hi, seg["z0_ohm"])
        res = execute("fab_sim_rules", {"pcb_path": str(self.pcb)})
        self.assertEqual(res["rules"]["stackup"], "2L")


class AgentToolTests(unittest.TestCase):
    def test_registered(self):
        from kicad_ai.tools import build_tools

        class Bridge:
            pass
        specs, execute = build_tools(Bridge())
        names = {s.name for s in specs}
        for n in ("fab_rules", "fab_setup", "fab_bom_cpl", "fab_check_stock", "fab_find_substitutes",
                  "fab_propose_substitute", "fab_export", "fab_line_impedance", "fab_width_for_impedance"):
            self.assertIn(n, names)
        self.assertFalse(any("approve" in n for n in names))   # el agente no aprueba
        res = execute("fab_rules", {"layers": 4})
        self.assertEqual(res["stackup"]["name"], "JLC7628")
        w = execute("fab_width_for_impedance", {"layer": "F.Cu", "target_ohm": 50})
        self.assertGreater(w["width_mm"], 2)   # sin placa: 2 capas por defecto


if __name__ == "__main__":
    unittest.main()
