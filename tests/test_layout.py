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
from kicad_ai.layout.tools import layout_pages  # noqa: E402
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


def draw(x0, y0, x1, y1, layer):
    return f'(fp_line (start {x0} {y0}) (end {x1} {y1}) (layer "{layer}"))'


def usb(x, y, *extra):
    """USB-C como los de EasyEDA: en Fab solo la marca del pin 1. La boca mira a +Y."""
    pads = [pad(i, i - 2.5, -3, f"N{i}", "0.3 1") for i in range(1, 5)]
    pads += [pad(f"S{i}", sx, sy, "GND", "1 2", "thru_hole", "(drill 0.6)")
             for i, (sx, sy) in enumerate(((-4, -2), (4, -2), (-4, 2), (4, 2)))]
    return fp("J1", x, y, pads + [draw(-4, -3, -3.94, -3, "F.Fab"), *extra],
              "EasyEDA:USB-C-SMD_TYPE-C")


class PlacasReales(unittest.TestCase):
    """Falsas alarmas que salieron con placas ya fabricadas."""

    def usb_check(self, *extra, y=36):
        return next(f for f in evaluate(pcb(usb(25, y, *extra))) if f.id == "ds-borde-J1")

    def test_marca_del_pin_1_no_es_el_cuerpo(self):
        silk = draw(-4, 4, 4, 4, "F.SilkS")
        self.assertTrue(self.usb_check(silk).ok)
        middle = self.usb_check(silk, y=20)
        self.assertIs(middle.ok, False)
        self.assertEqual(middle.severity, "error")
        self.assertIn("16.0 mm", middle.measured)

    def test_poco_retranqueo_es_aviso_y_no_error(self):
        got = self.usb_check(draw(-4, 3.2, 4, 3.2, "F.SilkS"))
        self.assertEqual((got.ok, got.severity), (False, "senal"))

    def test_boca_sin_direccion_clara_queda_sin_comprobar(self):
        pads = [pad(i, i - 2.5, 0, f"N{i}") for i in range(1, 5)]
        got = evaluate(pcb(fp("J1", 25, 20, pads, "Connector_USB:USB_A_traces")))
        self.assertEqual([f.ok for f in got], [None])

    def test_antena_se_mide_desde_la_serigrafia_si_no_hay_fab(self):
        zone = ('(zone (net 0) (layer "F.Cu") (keepout (copperpour not_allowed)) (polygon (pts '
                "(xy 20 0.5) (xy 30 0.5) (xy 30 6) (xy 20 6))))")
        pads = [pad(i, sx, sy, f"N{i}") for i, (sx, sy) in
                enumerate(((-5, -4), (5, -4), (-5, 8), (5, 8)))]
        got = evaluate(pcb(fp("U1", 25, 12, [*pads, draw(-5, -11.5, 5, -11.5, "F.SilkS"), zone],
                              "RF_Module:ESP32-S3-WROOM-1")))
        self.assertEqual([(f.id, f.ok) for f in got], [("ds-antena-U1", True)])

    def test_vertice_del_contorno_cuenta_una_vez(self):
        """Dos tramos que se unen justo delante, dibujados en cualquier sentido."""
        for flip in (False, True):
            b = pcb()
            top = ((0.0, 0.0), (25.0, 0.0))
            b.edges = [top[::-1] if flip else top, ((25.0, 0.0), (50.0, 0.0)),
                       ((50.0, 0.0), (50.0, 40.0)), ((50.0, 40.0), (0.0, 40.0)),
                       ((0.0, 40.0), (0.0, 0.0))]
            self.assertEqual(R.edge_offset(b, (25.0, 10.0), (0, -1)), (10.0, False))
            self.assertEqual(R.edge_offset(b, (25.0, -3.0), (0, -1)), (-3.0, False))

    def test_contorno_dibujado_dentro_de_una_huella(self):
        b = Board.from_pcb_text(
            '(kicad_pcb (layers (0 "F.Cu" signal)) '
            + " ".join(f'(gr_line (start {a}) (end {c}) (layer "Edge.Cuts"))' for a, c in
                       (("0 0", "20 0"), ("30 0", "50 0"), ("50 0", "50 40"), ("50 40", "0 40"),
                        ("0 40", "0 0")))
            + fp("J1", 25, 2, [draw(5, 2, -5, 2, "Edge.Cuts")], angle=180) + ")")
        self.assertEqual(R.edge_offset(b, (25.0, 10.0), (0, -1)), (10.0, False))

    def test_conector_embutido_en_un_recorte(self):
        cut = [draw(-4, 0, -4, 6, "Edge.Cuts"), draw(-4, 6, 4, 6, "Edge.Cuts"),
               draw(4, 6, 4, 0, "Edge.Cuts")]
        mark = '(fp_text user "PCB Edge" (at 0 -1) (layer "Dwgs.User"))'
        pads = [pad(i, i - 2.5, 8, f"N{i}") for i in range(1, 5)]
        b = Board.from_pcb_text(
            '(kicad_pcb (layers (0 "F.Cu" signal)) '
            + " ".join(f'(gr_line (start {a}) (end {c}) (layer "Edge.Cuts"))' for a, c in
                       (("0 0", "21 0"), ("29 0", "50 0"), ("50 0", "50 40"), ("50 40", "0 40"),
                        ("0 40", "0 0")))
            + fp("J1", 25, 0, [*pads, *cut, mark, draw(-6, 0, 6, 0, "Dwgs.User")],
                 "Connector_USB:USB_C_Mid") + ")")
        self.assertEqual([(f.id, f.ok) for f in evaluate(b)], [("ds-borde-J1", True)])

    def test_lo_mas_cerca_posible_se_mide_sin_juzgar(self):
        rule = R.check_rule({"ref": "C1", "kind": "near", "to": "U1", "source": {
            "document": "DS", "quote": "as close to the VM pin as possible", "figure": True}, "value": None})
        got = one(pcb(fp("C1", 10, 10, [pad(1, 0, 0, "VM")]), fp("U1", 15, 10, [pad(2, 0, 0, "VM")])),
                  rule)
        self.assertIsNone(got.ok)
        self.assertIn("5.0 mm de U1.2", got.measured)
        self.assertIn("contado en la figura", got.source)
        with self.assertRaises(ValueError):
            R.check_rule({**rule, "kind": "far"})

    def test_pieza_justo_en_el_borde(self):
        got = one(pcb(fp("J9", 0, 20, [pad(1, 0, 0, "A")])), {"ref": "J9", "kind": "edge"})
        self.assertTrue(got.ok, got.measured)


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
        for change in ({"value": None, "kind": "far"}, {"source": {}}, {"kind": "bonito"}, {"to": ""}):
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

    def test_el_indice_no_cuenta_como_pagina_de_layout(self):
        index = "\n".join(f"8.{i} Layout Guidelines ........ {40 + i}" for i in range(6))
        doc = {"file": "x.pdf", "page_count": 2, "pages": [
            {"page": 1, "text": index}, {"page": 2, "text": "Layout Guidelines\nPlace the capacitor close."}]}
        with mock.patch("kicad_ai.layout.tools.read_pdf_text", return_value=doc):
            self.assertEqual([p["page"] for p in layout_pages("x.pdf")["pages"]], [2])


if __name__ == "__main__":
    unittest.main()
