"""Pruebas de los módulos acoplados (kicad_ai/modules).

Usan símbolos y footprints reales de KiCad 10.0.9 (tests/fixtures/kicad10),
objetos reales de kipy en una placa de prueba y ngspice si está instalado.
"""

import copy
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from kicad_ai.modules import fab, sexpr  # noqa: E402
from kicad_ai.modules.geometry import (Pad, Placement, fit_footprint, pad_on_board,  # noqa: E402
                                       placement_for_center, rotate)
from kicad_ai.modules.kicad_libs import LibIndex, load_symbol  # noqa: E402
from kicad_ai.modules.mating import plan as make_plan  # noqa: E402
from kicad_ai.modules.schematic import (SchematicError, add_module_sheet,  # noqa: E402
                                        load_records, lock_file)
from kicad_ai.modules.sim import (add_to_circuit, build_subckt, logic_check,  # noqa: E402
                                  models_for_record, supply_check, write_project_models)
from kicad_ai.modules.spec import EXAMPLE, parse_spec  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "kicad10"
VARS = {"KICAD10_SYMBOL_DIR": str(FIX / "symbols"), "KICAD10_FOOTPRINT_DIR": str(FIX / "footprints")}

try:
    import kipy  # noqa: F401
    HAVE_KIPY = True
except ImportError:
    HAVE_KIPY = False
HAVE_NGSPICE = shutil.which("ngspice") is not None

ROOT_SCH = """(kicad_sch
\t(version 20260306)
\t(generator "eeschema")
\t(generator_version "10.0")
\t(uuid "6f3e6b7c-1111-4c2d-9a55-0123456789ab")
\t(paper "A4")
\t(lib_symbols)
\t(sheet_instances
\t\t(path "/"
\t\t\t(page "1")
\t\t)
\t)
\t(embedded_fonts no)
)
"""


def full_spec():
    """El ejemplo con un agujero unido a tierra."""
    d = copy.deepcopy(EXAMPLE)
    d["mounting_holes"][0]["signal"] = "GND"
    return d


def new_project(tmp: Path) -> Path:
    (tmp / "demo.kicad_pro").write_text("{}", encoding="utf-8")
    (tmp / "demo.kicad_sch").write_text(ROOT_SCH, encoding="utf-8")
    return tmp


# ------------------------------------------------------------------ spec --

class SpecTest(unittest.TestCase):
    def test_example_is_valid(self):
        spec, errors, warnings = parse_spec(EXAMPLE)
        self.assertEqual(errors, [])
        self.assertEqual(spec.id, "modulo/ejemplo/esc4in1-demo")
        self.assertEqual(spec.connectors[0].pins[7].x, 21.5)

    def test_drawing_frames(self):
        d = copy.deepcopy(EXAMPLE)
        d["drawing"] = {"view": "bottom", "y_axis": "up"}
        spec, errors, _ = parse_spec(d)
        # vista inferior y eje y hacia arriba: x e y cambian de signo
        self.assertEqual((spec.holes[1].x, spec.holes[1].y), (-33.25, -2.75))
        self.assertEqual(errors, [])

    def test_errors_are_reported(self):
        d = copy.deepcopy(EXAMPLE)
        d["mounting_holes"][0]["x"] = 50
        del d["sources"]["signals.CURR"]
        d["connectors"][0]["pins"][2]["signal"] = "NO_EXISTE"
        _, errors, _ = parse_spec(d)
        text = " | ".join(errors)
        self.assertIn("MH1 queda fuera del contorno", text)
        self.assertIn("signals.CURR", text)
        self.assertIn("NO_EXISTE", text)

    def test_pitch_mismatch(self):
        d = full_spec()
        c = d["connectors"][1]
        # posiciones sueltas copiadas mal del dibujo: la fila mide 2.0 y no 2.54
        c["pins"] = [{"number": p["number"], "signal": p["signal"],
                      "x": 10 + (i % 2) * 2.54, "y": 10 + (i // 2) * 2.0}
                     for i, p in enumerate(c["pins"])]
        _, errors, _ = parse_spec(d)
        self.assertTrue(any("2.000 mm y el paso es 2.54" in e for e in errors), errors)

    def test_near_common_pattern_warns(self):
        d = copy.deepcopy(EXAMPLE)
        d["mounting_holes"][1]["x"] = 33.05
        d["mounting_holes"][2]["x"] = 33.05
        _, errors, warnings = parse_spec(d)
        self.assertEqual(errors, [])
        self.assertTrue(any("30.5" in w for w in warnings))


# -------------------------------------------------------------- geometry --

class GeometryTest(unittest.TestCase):
    def test_rotate_matches_kicad(self):
        # KiCad: +90° lleva (1, 0) a (0, -1) con y hacia abajo
        x, y = rotate((1.0, 0.0), 90)
        self.assertAlmostEqual(x, 0, 9)
        self.assertAlmostEqual(y, -1, 9)

    def test_socket_under_header(self):
        socket = [Pad(str(n), 0 if n % 2 else -2.54, ((n - 1) // 2) * 2.54) for n in range(1, 9)]
        header = {str(n): (10 if n % 2 else 12.54, 10 + ((n - 1) // 2) * 2.54) for n in range(1, 9)}
        pl = Placement(50, 40, 30)
        targets = {k: pl.to_board(v) for k, v in header.items()}
        f = fit_footprint(socket, targets, 30)
        self.assertEqual(f.residual, 0.0)
        # el zócalo es la imagen espejada del macho: el pad 1 toca el pin 2
        self.assertEqual(f.mapping["1"], "2")
        for p in socket:
            b = pad_on_board((p.x, p.y), f.x, f.y, f.orientation)
            t = targets[f.mapping[p.number]]
            self.assertAlmostEqual(b[0], t[0], 4)
            self.assertAlmostEqual(b[1], t[1], 4)

    def test_required_mapping_rejects_other_turns(self):
        pads = [Pad(str(n), (n - 1) * 2.54, 0) for n in range(1, 5)]
        targets = {str(n): ((n - 1) * 2.54, 0.0) for n in range(1, 5)}
        reversed_map = {str(n): str(5 - n) for n in range(1, 5)}
        f = fit_footprint(pads, targets, require_mapping=reversed_map)
        self.assertEqual(f.mapping, reversed_map)
        self.assertEqual(abs(f.orientation), 180)
        self.assertTrue(f.residual <= 0.01)

    def test_center_placement(self):
        spec, _, _ = parse_spec(EXAMPLE)
        pl = placement_for_center(spec, 100, 50, 45)
        c = pl.to_board((18, 18))
        self.assertAlmostEqual(c[0], 100, 6)
        self.assertAlmostEqual(c[1], 50, 6)


# ------------------------------------------------------------------- fab --

class FabTest(unittest.TestCase):
    def test_jlcpcb_numbers(self):
        self.assertEqual(fab.JLCPCB.pth_hole_tol, (0.13, 0.08))
        self.assertEqual(fab.JLCPCB.hole_position_tol, 0.075)

    def test_m3_worst_case(self):
        r = fab.screw_fit(3.0, 3.2, False, 3.2, 0.05, 0.1, fab.JLCPCB)
        self.assertFalse(r["ok"])
        self.assertAlmostEqual(r["margin_mm"], -0.04, 6)
        self.assertIn("note", r)  # JLCPCB no publica la de sin metalizar
        r = fab.screw_fit(3.0, 3.3, False, 3.2, 0.05, 0.1, fab.JLCPCB)
        self.assertTrue(r["ok"])

    def test_pin_fit_needs_data(self):
        r = fab.pin_fit(1.0, None, 0.1, None, fab.JLCPCB)
        self.assertIsNone(r["ok"])
        self.assertEqual(len(r["missing"]), 2)
        r = fab.pin_fit(1.0, 0.64 * math.sqrt(2), 0.1, 0.3, fab.JLCPCB)
        self.assertTrue(r["ok"])


# ------------------------------------------------------------- libraries --

class LibTest(unittest.TestCase):
    def test_reads_kicad10_libraries(self):
        ix = LibIndex(None, VARS, use_global=False)
        fp = ix.footprint("Connector_JST:JST_SH_SM08B-SRSS-TB_1x08-1MP_P1.00mm_Horizontal")
        self.assertEqual([p["number"] for p in fp.pads][:3], ["1", "2", "3"])
        self.assertTrue(fp.smd)
        self.assertTrue(fp.models[0].startswith("${KICAD10_3DMODEL_DIR}"))
        sym = ix.symbol("Connector_Generic_MountingPin:Conn_01x08_MountingPin")
        self.assertEqual(len(sym.pins), 9)
        self.assertEqual(ix.symbol("power:GND").pins[0]["angle"], 270)

    def test_project_table_and_variables(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "mio.pretty").mkdir()
            shutil.copy(FIX / "footprints/MountingHole.pretty/MountingHole_3.2mm_M3.kicad_mod",
                        tmp / "mio.pretty/Agujero.kicad_mod")
            (tmp / "fp-lib-table").write_text(
                '(fp_lib_table\n\t(version 7)\n\t(lib (name "Mio")(type "KiCad")'
                '(uri "${KIPRJMOD}/mio.pretty")(options "")(descr ""))\n)\n')
            ix = LibIndex(tmp, VARS, use_global=False)
            self.assertIsNotNone(ix.footprint("Mio:Agujero"))

    def test_derived_symbol_is_flattened(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "Lib.kicad_symdir"
            d.mkdir()
            base = (FIX / "symbols/Mechanical.kicad_symdir/MountingHole_Pad.kicad_sym").read_text()
            (d / "MountingHole_Pad.kicad_sym").write_text(base)
            (d / "Derivado.kicad_sym").write_text(
                '(kicad_symbol_lib (version 20251024) (generator "x")\n'
                ' (symbol "Derivado" (extends "MountingHole_Pad")\n'
                '  (property "Value" "Derivado" (at 0 0 0))))\n')
            node = load_symbol(d, "Derivado")
            self.assertIsNone(sexpr.value(node, "extends"))
            self.assertEqual(sexpr.prop(node, "Value"), "Derivado")
            units = [str(u[1]) for u in sexpr.children(node, "symbol")]
            self.assertTrue(all(u.startswith("Derivado_") for u in units))


# ---------------------------------------------------------------- mating --

class MatingTest(unittest.TestCase):
    def setUp(self):
        self.ix = LibIndex(None, VARS, use_global=False)

    def test_plan_uses_existing_parts(self):
        spec, errors, _ = parse_spec(full_spec())
        self.assertEqual(errors, [])
        p = make_plan(spec, self.ix)
        self.assertEqual(p.problems, [])
        parts = {x.key: x for x in p.parts}
        self.assertEqual(parts["J1"].footprint,
                         "Connector_JST:JST_SH_SM08B-SRSS-TB_1x08-1MP_P1.00mm_Horizontal")
        self.assertEqual(parts["J1"].pad_signal["MP"], "GND")
        self.assertEqual(parts["J2"].footprint,
                         "Connector_PinSocket_2.54mm:PinSocket_2x04_P2.54mm_Vertical")
        self.assertEqual(parts["J2"].symbol, "Connector_Generic:Conn_02x04_Odd_Even")
        self.assertEqual(parts["J2"].pad_signal["1"], "BEC5V")  # pad 1 bajo el pin 2
        self.assertEqual(parts["MH1"].footprint, "MountingHole:MountingHole_3.2mm_M3_Pad_Via")
        self.assertEqual(parts["MH2"].checks["board_drill"], 3.3)

    def test_missing_footprint_is_not_invented(self):
        d = full_spec()
        d["connectors"][1]["count"] = 10
        d["connectors"][1]["pins"] += [{"number": "9", "signal": "GND"},
                                       {"number": "10", "signal": "GND"}]
        spec, errors, _ = parse_spec(d)
        self.assertEqual(errors, [])
        p = make_plan(spec, self.ix)
        self.assertTrue(any("PinSocket_2x05" in x and "no encuentro" in x for x in p.problems))

    def test_reversed_cable(self):
        d = copy.deepcopy(EXAMPLE)
        d["connectors"][0]["cable"] = "invertido"
        spec, _, _ = parse_spec(d)
        part = make_plan(spec, self.ix).parts[0]
        self.assertEqual(part.pad_signal["1"], "M4")


# ------------------------------------------------------------- schematic --

class SchematicTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        new_project(self.tmp)
        self.ix = LibIndex(self.tmp, VARS, use_global=False)
        self.spec, _, _ = parse_spec(full_spec())
        self.plan = make_plan(self.spec, self.ix)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_sheet_is_complete_and_consistent(self):
        before = (self.tmp / "demo.kicad_sch").read_text()
        r = add_module_sheet(self.tmp, self.spec, self.plan, self.ix,
                             connections={"VBAT": "+BATT", "M1": "MOTOR1"})
        child = sexpr.parse((self.tmp / r.file).read_text())
        parent_text = (self.tmp / "demo.kicad_sch").read_text()
        parent = sexpr.parse(parent_text)
        self.assertEqual(sexpr.value(child, "version"), "20260306")
        self.assertEqual(sexpr.value(child, "generator_version"), "10.0")
        # el resto del archivo padre no cambia
        self.assertTrue(parent_text.startswith(before[:before.index("\t(sheet_instances")]))
        self.assertTrue(parent_text.rstrip().endswith("(embedded_fonts no)\n)"))
        sheet = next(sexpr.children(parent, "sheet"))
        pins = {str(p[1]): p[2] for p in sexpr.children(sheet, "pin")}
        labels = {str(h[1]): sexpr.value(h, "shape") for h in sexpr.children(child, "hierarchical_label")}
        self.assertEqual(pins, labels)  # cada pin del bloque con su etiqueta y la misma forma
        self.assertNotIn("GND", pins)  # la tierra va con su símbolo global
        # referencias únicas y rutas de instancia bajo la raíz y la hoja nueva
        refs, paths = [], set()
        for s in sexpr.children(child, "symbol"):
            inst = sexpr.child(sexpr.child(sexpr.child(s, "instances"), "project"), "path")
            paths.add(str(inst[1]))
            refs.append(str(sexpr.value(inst, "reference")))
        self.assertEqual(len(refs), len(set(refs)))
        self.assertEqual(paths, {f"/6f3e6b7c-1111-4c2d-9a55-0123456789ab/{r.sheet_uuid}"})
        # todas las patas terminan en cable, en una X o en tierra
        ends = set()
        for w in sexpr.children(child, "wire"):
            for xy in sexpr.children(sexpr.child(w, "pts"), "xy"):
                ends.add((float(xy[1]), float(xy[2])))
        for nc in sexpr.children(child, "no_connect"):
            at = sexpr.child(nc, "at")
            ends.add((float(at[1]), float(at[2])))
        for s in sexpr.children(child, "symbol"):
            if str(sexpr.value(s, "lib_id")) == "power:GND":
                at = sexpr.child(s, "at")
                ends.add((float(at[1]), float(at[2])))
        lib = {str(x[1]): x for x in sexpr.children(sexpr.child(child, "lib_symbols"), "symbol")}
        from kicad_ai.modules.kicad_libs import symbol_pins
        for s in sexpr.children(child, "symbol"):
            lib_id = str(sexpr.value(s, "lib_id"))
            if lib_id == "power:GND":
                continue
            at = sexpr.child(s, "at")
            for pin in symbol_pins(lib[lib_id]):
                pt = (round(float(at[1]) + pin["x"], 4), round(float(at[2]) - pin["y"], 4))
                self.assertIn(pt, ends, f"{lib_id} pin {pin['number']} sin conectar")
        # campos para la PCB y el simulador
        txt = (self.tmp / r.file).read_text()
        self.assertIn('(property "KAI.Module" "%s"' % r.instance, txt)
        self.assertIn('"1=VBAT 2=GND 3=CURR 4=TLM 5=M1 6=M2 7=M3 8=M4"', txt)
        for s in sexpr.children(child, "symbol"):  # ki_* solo vive en lib_symbols
            self.assertFalse(any(str(q[1]).startswith("ki_") for q in sexpr.children(s, "property")))
        self.assertEqual(r.connected, {"VBAT": "+BATT", "M1": "MOTOR1"})
        self.assertTrue((self.tmp / r.backup / "demo.kicad_sch").exists())
        self.assertEqual(len(load_records(self.tmp)), 1)

    def test_refuses_open_schematic(self):
        lock_file(self.tmp / "demo.kicad_sch").write_text("")
        with self.assertRaises(SchematicError):
            add_module_sheet(self.tmp, self.spec, self.plan, self.ix)
        self.assertEqual(list(self.tmp.glob("modulo-*")), [])

    def test_next_free_references_and_page(self):
        text = ROOT_SCH.replace("(lib_symbols)", '(lib_symbols)\n\t(symbol (lib_id "x:y") '
                                '(property "Reference" "J1" (at 0 0 0)) (instances (project "demo" '
                                '(path "/6f3e6b7c-1111-4c2d-9a55-0123456789ab" (reference "J1") (unit 1)))))')
        (self.tmp / "demo.kicad_sch").write_text(text)
        r = add_module_sheet(self.tmp, self.spec, self.plan, self.ix)
        self.assertEqual(r.refs["J1"], "J2")
        self.assertEqual(r.refs["J2"], "J3")
        self.assertEqual(r.page, "2")


# ------------------------------------------------------------------- pcb --

@unittest.skipUnless(HAVE_KIPY, "falta kicad-python (kipy)")
class PcbTest(unittest.TestCase):
    def setUp(self):
        from fakeboard import FakeBoard, make_footprint
        self.tmp = Path(tempfile.mkdtemp())
        new_project(self.tmp)
        ix = LibIndex(self.tmp, VARS, use_global=False)
        spec, _, _ = parse_spec(full_spec())
        p = make_plan(spec, ix)
        self.sheet = add_module_sheet(self.tmp, spec, p, ix)
        self.rec = load_records(self.tmp)[0]
        fps = []
        for i, part in enumerate(self.rec["plan"]["parts"]):
            info = ix.footprint(part["footprint"])
            pads = [(q["number"], q["x"], q["y"], q["drill"]) for q in info.pads]
            fps.append(make_footprint(pads, self.sheet.refs[part["key"]],
                                      {"KAI.Module": self.sheet.instance, "KAI.Part": part["key"]},
                                      10 + 7 * i, 5 + 3 * i))
        self.board = FakeBoard(fps)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_places_on_both_sides(self):
        from kicad_ai.modules.pcb import place_module
        for side in ("top", "bottom"):
            res = place_module(self.board, self.rec, 100, 80, 30, side=side, project_dir=self.tmp)
            self.assertTrue(res.ok, res.verify)
            self.assertEqual(res.verify["J2"]["worst_mm"], 0.0)
        self.assertEqual(len(self.board.commits), 4)  # colocar y agrupar, en cada cara
        self.assertEqual(len(self.board.groups), 1)  # se reemplaza, no se duplica
        # El grupo guarda los 6 footprints y el contorno (en KiCad, si se creara en el
        # mismo paso que el movimiento se quedaría vacío).
        self.assertEqual(len(self.board.groups[0].items), len(self.rec["plan"]["parts"]) + 9)
        self.assertEqual(len(self.board.shapes), 9)  # 4+4 tramos del contorno y el texto
        self.assertTrue(any(p.suffix == ".wrl" for p in (self.tmp / "kicad-ai" / "3d").iterdir()))

    def test_board_drill_follows_fab(self):
        from kicad_ai.modules.pcb import find_module_footprints, place_module
        place_module(self.board, self.rec, 50, 50, 0, project_dir=self.tmp)
        fps = find_module_footprints(self.board, self.sheet.instance)
        pad = fps["MH2"].definition.pads[0]
        self.assertEqual(pad.padstack.drill.diameter.x, 3_300_000)

    def test_model_is_attached_once(self):
        from kicad_ai.modules.pcb import find_module_footprints, place_module
        place_module(self.board, self.rec, 50, 50, 0, project_dir=self.tmp)
        place_module(self.board, self.rec, 60, 50, 0, project_dir=self.tmp)
        fp = find_module_footprints(self.board, self.sheet.instance)["J2"]
        self.assertEqual(len(fp.definition.models), 1)
        self.assertTrue(fp.definition.models[0].filename.startswith("${KIPRJMOD}/kicad-ai/3d/"))

    def test_asks_for_update_from_schematic(self):
        from fakeboard import FakeBoard
        from kicad_ai.modules.pcb import PcbError, place_module
        with self.assertRaisesRegex(PcbError, "F8"):
            place_module(FakeBoard([]), self.rec, 0, 0)


# ------------------------------------------------------------------- sim --

class SimTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        new_project(self.tmp)
        ix = LibIndex(self.tmp, VARS, use_global=False)
        spec, _, _ = parse_spec(full_spec())
        add_module_sheet(self.tmp, spec, make_plan(spec, ix), ix)
        self.rec = load_records(self.tmp)[0]
        self.lib = write_project_models(self.tmp, [self.rec])
        self.spec = spec

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_models_and_missing_data(self):
        models = {m["part"]: m for m in models_for_record(self.rec)}
        self.assertEqual(models["J1"]["pins"], ["VBAT", "GND", "CURR", "TLM", "M1", "M2", "M3", "M4"])
        self.assertIn(".subckt KAI_MOD_ESC4IN1_DEMO_J1 ", models["J1"]["text"])
        self.assertTrue(any("otro conector" in m for m in models["J2"]["missing"]))
        self.assertNotRegex(self.lib.read_text(), r"(?im)^\s*\.(include|control)")

    def test_add_to_circuit(self):
        from kicad_ai.sim.circuit import Circuit  # el del simulador (PR #2)
        c = Circuit()
        added = add_to_circuit(c, self.rec, {"VBAT": "+BATT"})
        self.assertEqual(added, ["XJ1", "XJ2"])
        x1 = c.part("XJ1")
        self.assertEqual(x1.nodes[1], "0")  # GND del módulo = tierra
        self.assertIn("BATT", x1.nodes[0].upper())
        net = c.to_spice(".op")
        self.assertIn(".subckt KAI_MOD_ESC4IN1_DEMO_J1", net)
        self.assertRegex(net, r"(?m)^XJ2 .* KAI_MOD_ESC4IN1_DEMO_J2$")

    def test_level_checks(self):
        self.assertTrue(logic_check(self.spec, "M1", 3.3)["ok"])
        self.assertFalse(logic_check(self.spec, "M1", 1.8)["high_ok"])
        self.assertFalse(supply_check(self.spec, "VBAT", 30)["ok"])

    @unittest.skipUnless(HAVE_NGSPICE, "falta ngspice")
    def test_ngspice_behaviour(self):
        def run(bec_load):
            cir = self.tmp / "t.cir"
            cir.write_text(f"""* prueba
.include {self.lib}
VB vbat 0 16
VP pwm 0 3.3
RPWM m1 pwm 1k
XJ1 vbat 0 curr tlm m1 0 0 0 KAI_MOD_ESC4IN1_DEMO_J1
XJ2 bec 0 scl sda led KAI_MOD_ESC4IN1_DEMO_J2
RBEC bec 0 {bec_load}
RSCL scl 0 1meg
RSDA sda 0 1meg
RLED led 0 1meg
.control
op
print i(vb) v(curr) v(bec) v(tlm) v(m1)
.endc
.end
""")
            out = subprocess.run(["ngspice", "-b", str(cir)], capture_output=True, text=True,
                                 timeout=60).stdout
            vals = dict(re.findall(r"^(\S+) = (\S+)", out, re.M))
            return {k: float(v) for k, v in vals.items()}

        v = run(10)
        self.assertAlmostEqual(v["i(vb)"], -0.03, 6)           # reposo del datasheet
        self.assertAlmostEqual(v["v(curr)"], 0.0003, 6)        # 10 mV/A x 30 mA
        self.assertAlmostEqual(v["v(bec)"], 5 * 10 / 10.05, 4)  # 5 V con 50 mΩ
        self.assertAlmostEqual(v["v(tlm)"], 3.3, 6)
        self.assertAlmostEqual(v["v(m1)"], 3.3 * 10000 / 11000, 4)
        v = run(1)  # pediría 5 A: el límite de 2 A lo corta
        self.assertLess(v["v(bec)"] / 1, 2.2)


# ----------------------------------------------------------------- tools --

class ToolsTest(unittest.TestCase):
    def test_registered_and_check_works(self):
        from kicad_ai.tools import build_tools

        class NoKiCad:
            def _board(self):
                raise RuntimeError("sin KiCad")

        specs, execute = build_tools(NoKiCad())
        names = {s.name for s in specs}
        for n in ("module_schema", "module_check", "module_add_to_schematic",
                  "module_place_on_pcb", "module_sim_model"):
            self.assertIn(n, names)
        out = execute("module_check", {"spec": EXAMPLE})
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["fab"]["name"], "JLCPCB")
        json.dumps(out)  # todo se puede mandar al modelo


if __name__ == "__main__":
    unittest.main()
