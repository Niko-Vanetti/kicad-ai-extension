"""Reglas de layout de los datasheets, con huellas oficiales de KiCad (fixtures/layout):
un USB-C que marca «PCB Edge», otro que no la marca y un ESP32-S3-WROOM-1 con antena."""

from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_ai.layout import evaluate, load_rules, save_rules  # noqa: E402
from kicad_ai.layout import rules as R  # noqa: E402
from kicad_ai.problems import board_problems  # noqa: E402
from kicad_ai.sim.board import Board  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "layout"
SRC = {"document": "Hoja de prueba", "quote": "Place the capacitor within 2 mm"}


def pad(num, x, y, net, size="1 1", kind="smd", drill=""):
    return (f'(pad "{num}" {kind} rect (at {x} {y}) (size {size}) {drill} (layers "F.Cu") '
            f'(net "{net}"))')


def fp(ref, x, y, pads, lib="Package:X", layer="F.Cu", angle=0):
    return (f'(footprint "{lib}" (layer "{layer}") (at {x} {y} {angle}) '
            f'(property "Reference" "{ref}" (at 0 0) (layer "F.SilkS")) '
            f'(property "Value" "v") {" ".join(pads)})')


def pcb(*items):
    return Board.from_pcb_text('(kicad_pcb (layers (0 "F.Cu" signal) (2 "B.Cu" signal)) '
                               '(gr_rect (start 0 0) (end 50 40) (layer "Edge.Cuts")) '
                               + " ".join(items) + ")")


def one(board, rule):
    return next(f for f in evaluate(board, [{"source": SRC, **rule}])
                if not f.id.startswith(("ds-borde", "ds-antena")))


class HuellasOficiales(unittest.TestCase):
    def check(self, name):
        return {f.id: f for f in evaluate(Board.from_pcb_file(str(FIX / f"{name}.kicad_pcb")))}

    def test_en_el_centro_fallan(self):
        got = self.check("mal")
        self.assertEqual({k: f.ok for k, f in got.items()},
                         {"ds-borde-J1": False, "ds-borde-J2": False, "ds-antena-U1": False})
        self.assertIn("PCB Edge", got["ds-borde-J1"].source)
        self.assertIn("no marca el borde", got["ds-borde-J2"].source)

    def test_en_el_borde_cumplen_en_los_cuatro_giros(self):
        for name in ("bien", "giros"):
            with self.subTest(name):
                self.assertTrue(all(f.ok for f in self.check(name).values()))

    def test_el_sitio_sugerido_arregla_la_pieza(self):
        """Se mueve y gira la pieza a donde dice la sugerencia y tiene que cumplir."""
        for fid, ref in (("ds-borde-J1", "J1"), ("ds-borde-J2", "J2"), ("ds-antena-U1", "U1")):
            with self.subTest(ref):
                board = Board.from_pcb_file(str(FIX / "mal.kicad_pcb"))
                spot = self.check("mal")[fid].suggestion
                for node in R._kids(board.tree, "footprint"):
                    if any(p[1:3] == ["Reference", ref] for p in R._kids(node, "property")):
                        at = R._kid(node, "at")
                        old = (float(at[1]), float(at[2]))
                        turn = spot["rotation_deg"] - (float(at[3]) if len(at) > 3 else 0.0)
                        # las zonas de una huella van en coordenadas de placa
                        for z in R._kids(node, "zone"):
                            for q in R._kids(R._kid(R._kid(z, "polygon"), "pts"), "xy"):
                                dx, dy = R._rot(float(q[1]) - old[0], float(q[2]) - old[1], turn)
                                q[1], q[2] = str(spot["x_mm"] + dx), str(spot["y_mm"] + dy)
                        at[1:] = [str(spot["x_mm"]), str(spot["y_mm"]), str(spot["rotation_deg"])]
                after = {f.id: f for f in evaluate(board)}[fid]
                self.assertTrue(after.ok, after.measured)

    def test_salen_en_el_panel_de_avisos(self):
        board = Board.from_pcb_file(str(FIX / "mal.kicad_pcb"))
        got = {p["id"]: p for p in board_problems(board, checks=["datasheet"])["problems"]}
        self.assertEqual(got["ds-borde-J1"]["category"], "error")
        self.assertEqual(got["ds-antena-U1"]["category"], "senal")
        self.assertIn("Sitio sugerido", got["ds-borde-J1"]["detail"])

    def test_hueco_interior_no_vale_como_borde(self):
        """Espressif prohíbe el módulo en el centro con la placa vaciada alrededor."""
        text = (FIX / "mal.kicad_pcb").read_text(encoding="utf-8").rstrip()
        self.assertTrue(text.endswith(")"))
        slot = '(gr_rect (start 10 5) (end 27.6 35) (layer "Edge.Cuts"))'
        board = Board.from_pcb_text(text[:-1] + slot + ")")
        got = next(f for f in evaluate(board) if f.id == "ds-antena-U1")
        self.assertFalse(got.ok)
        self.assertIn("hueco", got.measured)

    def test_modulo_sin_zona_de_antena_no_se_da_por_bueno(self):
        b = pcb(fp("U1", 25, 20, [pad(1, 0, 0, "A")], lib="Mia:ESP32_S3_DevKit"))
        self.assertIsNone(next(f for f in evaluate(b) if f.id == "ds-antena-U1").ok)


class ReglasGuardadas(unittest.TestCase):
    def test_cerca_usa_el_pin_de_la_misma_red(self):
        def b(x):
            return pcb(fp("U1", 10, 10, [pad(1, 0, 0, "GND"), pad(2, 3, 0, "VIN")]),
                       fp("C1", x, 10, [pad(1, 0, 0, "VIN"), pad(2, 1, 0, "GND")]))
        rule = {"ref": "C1", "kind": "near", "to": "U1", "to_pad": "2", "value": 2.0}
        self.assertTrue(one(b(14.5), rule).ok)
        bad = one(b(20), rule)
        self.assertFalse(bad.ok)
        self.assertEqual(bad.suggestion["near_pad"], "2")

    def test_lejos_misma_cara_y_pieza_que_falta(self):
        b = pcb(fp("L1", 10, 10, [pad(1, 0, 0, "A")]),
                fp("U1", 14, 10, [pad(1, 0, 0, "B")], layer="B.Cu"))
        self.assertFalse(one(b, {"ref": "L1", "kind": "far", "to": "U1", "value": 5}).ok)
        self.assertTrue(one(b, {"ref": "L1", "kind": "far", "to": "U1", "value": 3}).ok)
        self.assertFalse(one(b, {"ref": "L1", "kind": "same_side", "to": "U1"}).ok)
        self.assertIsNone(one(b, {"ref": "L9", "kind": "same_side", "to": "U1"}).ok)

    def test_vias_termicas_con_la_pieza_girada(self):
        def b(n, angle):
            vias = []
            for i in range(n):
                dx, dy = R._rot(-1.5 + i, 0, angle)
                vias.append(f'(via (at {20 + dx} {20 + dy}) (size 0.5) (drill 0.3) '
                            '(layers "F.Cu" "B.Cu") (net "GND"))')
            return pcb(fp("U1", 20, 20, [pad(9, 0, 0, "GND", "4 1")], angle=angle), *vias)
        rule = {"ref": "U1", "kind": "thermal_vias", "pad": "9", "value": 4}
        for angle in (0, 90):
            self.assertTrue(one(b(4, angle), rule).ok)
            self.assertFalse(one(b(3, angle), rule).ok)

    def test_reglas_de_ruteo(self):
        seg = ('(segment (start 0 5) (end 10 5) (width 0.2) (layer "F.Cu") (net "CLK"))'
               '(segment (start 10 5) (end 10 9) (width 0.3) (layer "B.Cu") (net "CLK"))'
               '(via (at 10 5) (size 0.5) (drill 0.3) (layers "F.Cu" "B.Cu") (net "CLK"))')
        b = pcb(fp("U1", 5, 20, [pad(1, 0, 0, "CLK")]), seg)
        for kind, ok, bad in (("min_width", 0.2, 0.25), ("max_length", 14, 13),
                              ("max_vias", 1, 0)):
            base = {"ref": "U1", "kind": kind, "nets": ["CLK"]}
            self.assertTrue(one(b, {**base, "value": ok}).ok, kind)
            self.assertFalse(one(b, {**base, "value": bad}).ok, kind)
        base = {"ref": "U1", "kind": "layer", "nets": ["CLK"]}
        self.assertFalse(one(b, {**base, "layers": ["F.Cu"]}).ok)
        self.assertTrue(one(b, {**base, "layers": ["F.Cu", "B.Cu"]}).ok)
        self.assertIsNone(one(b, {**base, "nets": ["NADA"], "layers": ["F.Cu"]}).ok)


class Fuentes(unittest.TestCase):
    RULE = {"ref": "C1", "kind": "near", "to": "U1", "value": 2, "source": SRC}

    def test_sin_numero_o_sin_cita_se_rechaza(self):
        for change in ({"value": None}, {"source": {}}, {"kind": "bonito"}, {"to": ""}):
            with self.subTest(change), self.assertRaises(ValueError):
                R.check_rule({**self.RULE, **change})

    def test_la_cita_se_busca_en_su_pagina(self):
        page = {"pages": [{"page": 7, "text": "Place the\ncapacitor within  2 mm of VIN."}]}
        rule = {**self.RULE, "source": {**SRC, "pdf": "x.pdf", "page": 7}}
        with mock.patch("kicad_ai.components.datasheet.read_pdf_text", return_value=page):
            self.assertTrue(R.check_rule(rule)["verified"])
            rule["source"]["quote"] = "within 5 mm of VOUT"
            with self.assertRaisesRegex(ValueError, "no está en la página 7"):
                R.check_rule(rule)

    def test_la_ia_no_puede_declararse_verificada(self):
        self.assertFalse(R.check_rule({**self.RULE, "verified": True})["verified"])

    def test_guardar_reemplaza_la_misma_regla(self):
        with tempfile.TemporaryDirectory() as d:
            board = Path(d) / "p.kicad_pcb"
            save_rules(board, [self.RULE])
            out = save_rules(board, [{**self.RULE, "value": 3}])
            self.assertEqual((out["total"], load_rules(board)[0]["value"]), (1, 3.0))
            json.loads((Path(d) / "p.layout.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
