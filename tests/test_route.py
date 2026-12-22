"""Ruteo guiado: qué se le pide al enrutador y qué resultados se aceptan."""

from __future__ import annotations

import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_ai.route import engine, service  # noqa: E402
from kicad_ai.route.guide import (EXACT, GUIDED, MANUAL, Intent, build_guide,  # noqa: E402
                                  clearance_rules, guide_classes, guided_project, net_classes)
from kicad_ai.sim.board import Board  # noqa: E402

PROJECT = {"net_settings": {"classes": [
    {"name": "Default", "clearance": 0.15, "track_width": 0.2, "priority": 2147483647},
    {"name": "Motor", "clearance": 0.4, "track_width": 1.0, "priority": 0}],
    "netclass_patterns": [{"netclass": "Motor", "pattern": "M?_OUT"}], "netclass_assignments": {}}}


def seg(net, y, width=0.2, layer="F.Cu", x0=0, x1=20):
    return (f'(segment (start {x0} {y}) (end {x1} {y}) (width {width}) (layer "{layer}") '
            f'(net "{net}"))')


def board(*nets, extra=""):
    pads = " ".join(f'(pad "{i}" smd rect (at {i} 0) (size 1 1) (layers "F.Cu") (net "{n}"))'
                    for i, n in enumerate(nets))
    return Board.from_pcb_text(
        '(kicad_pcb (layers (0 "F.Cu" signal) (2 "B.Cu" signal)) (gr_rect (start 0 0) (end 50 40) '
        '(layer "Edge.Cuts")) (footprint "P:X" (layer "F.Cu") (at 10 30) (property "Reference" '
        f'"U1" (at 0 0) (layer "F.SilkS")) {pads}) {extra})')


def sep(*nets):
    return {"id": "sep-F.Cu-" + "-".join(nets), "nets": list(nets)}


class Guia(unittest.TestCase):
    def test_solo_las_senales_avisadas(self):
        b = board("SCL", "SDA", "LED", "+5V", "U1_FB",
                  extra=seg("SCL", 1) + seg("SDA", 2) + seg("+5V", 3))
        g = build_guide(b, [sep("SCL", "SDA"), sep("SDA", "+5V"), sep("SDA", "U1_FB")], PROJECT)
        self.assertEqual(g.reroute, {"SCL", "SDA"})
        self.assertIn("+5V", g.protected)
        self.assertIn("U1_FB", g.protected)

    def test_protege_pistas_anchas_y_pares(self):
        b = board("USB_D+", "USB_D-", "MOTOR", "A", extra=seg("MOTOR", 1, 1.5))
        self.assertEqual(set(build_guide(b, [], PROJECT).protected), {"USB_D+", "USB_D-", "MOTOR"})

    def test_la_ia_puede_proteger_y_reabrir(self):
        b = board("SCL", "SDA", "+5V", extra=seg("SCL", 1))
        g = build_guide(b, [sep("SCL", "SDA")], PROJECT, intents=[
            Intent(["SDA"], keep=True), Intent(["+5V"], reroute=True, width_mm=1.2)])
        self.assertEqual(g.reroute, {"SCL", "+5V"})
        self.assertEqual(g.width["+5V"], 1.2)

    def test_intencion_disparatada_se_rechaza(self):
        for d in ({"nets": []}, {"nets": ["A"], "width_mm": 100},
                  {"nets": ["A"], "keep": True, "reroute": True}):
            with self.assertRaises(ValueError):
                Intent.from_dict(d)

    def test_red_inexistente_se_avisa(self):
        g = build_guide(board("A"), [], PROJECT, intents=[Intent(["NADA"], width_mm=1)])
        self.assertIn("NADA", " ".join(g.notes))

    def test_completar_deja_a_mano_la_potencia_sin_ancho(self):
        b = board("SCL", "+5V", "VBUS")
        g = build_guide(b, [], PROJECT, mode="completar",
                        intents=[Intent(["VBUS"], width_mm=0.8)])
        self.assertEqual(set(g.manual), {"+5V"})

    def test_reglas_del_datasheet(self):
        b = board("CLK", "OUT", extra=seg("OUT", 1, 0.2))
        rules = [{"ref": "U1", "kind": "min_width", "nets": ["OUT"], "value": 0.5},
                 {"ref": "U1", "kind": "clearance", "nets": ["OUT"], "value": 0.3},
                 {"ref": "U1", "kind": "max_vias", "nets": ["CLK"], "value": 0}]
        g = build_guide(b, [sep("CLK", "OUT")], PROJECT, layout_rules=rules,
                        intents=[Intent(["OUT"], width_mm=0.3)])
        self.assertEqual((g.width["OUT"], g.clearance["OUT"]), (0.5, 0.3))
        self.assertEqual(g.reroute, {"OUT"})
        self.assertIn("datasheet", g.protected["CLK"])
        self.assertTrue(guide_classes(guided_project(PROJECT, g, 0.2), EXACT))
        full = build_guide(b, [], PROJECT, layout_rules=rules, mode="completar")
        self.assertIn("CLK", full.manual)


class Clases(unittest.TestCase):
    def test_no_cambia_el_proyecto_original(self):
        before = copy.deepcopy(PROJECT)
        g = build_guide(board("SCL", "SDA"), [sep("SCL", "SDA")], PROJECT)
        out = guided_project(PROJECT, g, 0.3)
        self.assertEqual(PROJECT, before)
        classes = {c["name"]: c for c in out["net_settings"]["classes"]}
        got = net_classes(out, ["SCL", "M1_OUT"])
        self.assertTrue(got["SCL"].startswith(GUIDED))
        self.assertEqual(classes[got["SCL"]]["clearance"], 0.3)
        self.assertEqual(got["M1_OUT"], "Motor")

    def test_hereda_la_clase_de_la_red(self):
        g = build_guide(board("M1_OUT", "A"), [sep("M1_OUT", "A")], PROJECT)
        out = guided_project(PROJECT, g, 0.2)
        name = net_classes(out, ["M1_OUT"])["M1_OUT"]
        cls = next(c for c in out["net_settings"]["classes"] if c["name"] == name)
        self.assertEqual((cls["clearance"], cls["track_width"]), (0.4, 1.0))

    def test_clases_manuales(self):
        g = build_guide(board("+5V", "A"), [], PROJECT, mode="completar")
        self.assertEqual(len(guide_classes(guided_project(PROJECT, g, 0.2), MANUAL)), 1)

    def test_reglas_dru(self):
        text = '''(version 1)
# (rule "comentada" (condition "A.NetName == 'A'") (constraint clearance (min 9mm)))
(rule "HV" (condition "A.NetName == 'VBAT' || A.NetName == 'SW*'") (constraint clearance (min 0.35mm)))
(rule "U8" (condition "A.memberOfFootprint('U8')") (constraint clearance (min 0.25mm)))
(rule "mil" (condition "A.NetClass == 'Motor'") (constraint clearance (min 20mil)))'''
        got, skipped = clearance_rules(text, {"VBAT", "SW1", "A", "M1_OUT"}, {"M1_OUT": "Motor"})
        self.assertEqual(got, {"VBAT": 0.35, "SW1": 0.35, "M1_OUT": 0.508})
        self.assertEqual(skipped, ["U8"])


def stats(opens=0, drc=None, error=0, senal=5, rules=()):
    return {"abiertas": opens, "drc": drc or {}, "reglas": list(rules), "vias": 1, "pista_mm": 1,
            "avisos": {"error": error, "senal": senal, "pieza": 0, "mejora": 0}}


class Juez(unittest.TestCase):
    def test_acepta_solo_lo_que_mejora(self):
        b = stats()
        self.assertEqual(service.reject_reason(b, stats(senal=2), "avisos", set()), "")
        for after, touched in ((stats(senal=5), set()), (stats(opens=1, senal=0), set()),
                               (stats(drc={"clearance": 1}, senal=0), set()),
                               (stats(error=1, senal=0), set()), (stats(senal=0), {"GND"}),
                               (stats(senal=0, rules=["ds-near-C1"]), set())):
            self.assertTrue(service.reject_reason(b, after, "avisos", touched))

    def test_completar_pide_menos_conexiones_abiertas(self):
        b = stats(opens=4)
        self.assertEqual(service.reject_reason(b, stats(opens=1, senal=9), "completar", set()), "")
        self.assertTrue(service.reject_reason(b, stats(opens=4), "completar", set()))

    def test_detecta_redes_tocadas(self):
        a = board("A", "B", extra=seg("A", 1) + seg("B", 2))
        same = board("A", "B", extra=seg("B", 2) + seg("A", 1, x0=20, x1=0))
        moved = board("A", "B", extra=seg("A", 1) + seg("B", 3))
        more = board("A", "B", extra=seg("A", 1) + seg("B", 2) + seg("B", 5))
        self.assertEqual(service.changed_nets(a, same), set())
        self.assertEqual(service.changed_nets(a, moved), {"B"})
        self.assertEqual(service.changed_nets(a, more), {"B"})
        self.assertEqual(service.changed_nets(a, more, only_added_ok=True), set())


class Flujo(unittest.TestCase):
    """propose() entero, con el enrutador y KiCad simulados."""

    TEXT = ('(kicad_pcb (layers (0 "F.Cu" signal) (2 "B.Cu" signal)) (gr_rect (start 0 0) '
            '(end 50 40) (layer "Edge.Cuts")) (footprint "P:X" (layer "F.Cu") (at 10 30) '
            '(property "Reference" "U1" (at 0 0) (layer "F.SilkS")) (pad "1" smd rect (at 0 0) '
            '(size 1 1) (layers "F.Cu") (net "A")) (pad "2" smd rect (at 2 0) (size 1 1) '
            '(layers "F.Cu") (net "B"))) %s %s)')

    def run_it(self, after, drc_after=None):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        src = Path(self.dir.name) / "p.kicad_pcb"
        src.write_text(self.TEXT % (seg("A", 5), seg("B", 5.3)), encoding="utf-8")
        src.with_suffix(".kicad_pro").write_text(json.dumps(PROJECT), encoding="utf-8")
        before = src.read_bytes()

        def route(python, script, b, *rest):
            b.write_text(self.TEXT % (seg("A", 5), after), encoding="utf-8")

        def measure(b):
            close = seg("B", 5.3) in b.read_text(encoding="utf-8")
            probs = [{**sep("A", "B"), "title": "t", "summary": "s", "place": "p"}] if close else []
            return {"problems": probs, "counts": {"error": 0, "senal": len(probs), "pieza": 0,
                                                  "mejora": 0}}

        def drc(b, out):
            changed = seg("B", 5.3) not in Path(b).read_text(encoding="utf-8")
            return {"unconnected": 0, "by_type": (drc_after or {}) if changed else {}}

        with mock.patch.multiple(engine, ensure_router=lambda: Path("r"), strip=mock.DEFAULT,
                                 find_pcb_python=lambda: "py", route=route, measure=measure), \
                mock.patch.object(service, "run_drc", drc):
            out = service.propose(str(src))
        self.assertEqual(src.read_bytes(), before)
        return out

    def test_propone_una_copia_y_no_toca_la_placa(self):
        out = self.run_it(seg("B", 9))
        self.assertTrue(Path(out["propuesta"]["archivo"]).is_file())
        self.assertIn("1 → 0", out["resumen"])

    def test_sin_mejora_no_propone(self):
        out = self.run_it(seg("B", 9), {"clearance": 2})
        self.assertIsNone(out["propuesta"])
        self.assertIn("empeora el DRC", out["intentos"][0]["descartado"])
        self.assertFalse((Path(self.dir.name) / ".kicad-ai").exists())

    def test_no_completa_una_placa_mal_colocada(self):
        bad = ROOT / "tests" / "fixtures" / "layout" / "mal.kicad_pcb"
        out = service.propose(str(bad), mode="completar")
        self.assertEqual({f["ref"] for f in out["colocacion_pendiente"]}, {"J1", "J2", "U1"})


class Descarga(unittest.TestCase):
    def test_huella_equivocada_no_se_instala(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, KICAD_AI_HOME=d):
            with self.assertRaisesRegex(RuntimeError, "huella"):
                engine.ensure_router(lambda url, timeout: io.BytesIO(b"otra cosa"))
            self.assertFalse(engine.tool_dir().exists())


if __name__ == "__main__":
    unittest.main()
