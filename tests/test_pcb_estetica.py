"""Lo que se ve de la placa: cuadros de etapa, orden de lectura, puntos, esquinas y vías de vuelta."""

from __future__ import annotations

import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.fab.pcbfile import parse_sexpr  # noqa: E402
from kicad_ai.pcb.copper import Copper, bevel, copper_for, power_vias, stitch  # noqa: E402
from kicad_ai.pcb.maker import saved_frames  # noqa: E402
from kicad_ai.pcb.model import Layout, _aim, turn_box  # noqa: E402
from kicad_ai.pcb.orders import finish_orders  # noqa: E402
from kicad_ai.pcb.place import groups_of, in_order, plan_board  # noqa: E402
from kicad_ai.pcb.silk import _short, function_of, labels, our_marks, stage_frames, text_box  # noqa: E402
from kicad_ai.sim.board import Board, Seg, Via  # noqa: E402
from pcb_boards import board_of, chip, layout_of, mounting_hole, pad, smd_2pin  # noqa: E402

OUTLINE = (100.0, 100.0, 150.0, 130.0)


def _hit(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _probe(ref: str, net: str, **kw):
    part = smd_2pin(ref, "TestPoint", net, "", lib="TestPoint:TestPoint_Pad_D1.5mm", **kw)
    part.pads = [pad("1", net, 0.0, 0.0, 1.5, 1.5)]
    return part


def _two_stages():
    layout = layout_of(chip("U1", "LDO", ["VIN", "GND", "EN", "+3V3", "FB", "NC"], x=112.0, y=115.0), smd_2pin("C1", "1uF", "+3V3", "GND", x=119.0, y=115.0),
                       chip("U2", "MCU", ["+3V3", "GND", "TX", "RX", "A", "B"], x=134.0, y=115.0), smd_2pin("R1", "10k", "A", "+3V3", x=142.0, y=115.0))
    return layout, {"Alimentación 3,3 V": ["U1", "C1"], "Micro": ["U2", "R1"]}


class EsteticaTests(unittest.TestCase):
    def test_cada_etapa_lleva_su_cuadro_y_su_titulo_sin_pisar_nada(self):
        layout, stages = _two_stages()
        lines, titles, taken = stage_frames(layout, stages, OUTLINE)
        self.assertEqual([t["text"] for t in titles], ["Alimentación", "Micro"])     # entero no cabe
        pads = [(b[0] + p.x, b[1] + p.y, b[2] + p.x, b[3] + p.y) for p in layout.parts.values() for q in p.pads for b in [turn_box(q.box, p.rot)]]
        self.assertFalse(any(_hit(t, p) for t in taken for p in pads))
        missing: list[str] = []
        at = {r: (p.x, p.y, p.rot) for r, p in layout.parts.items()}
        refs, _ = labels(layout, at, OUTLINE, missing=missing, taken=taken)
        self.assertEqual(missing, [])
        self.assertFalse(any(_hit(t, text_box(r["ref"], r["size"], r["x"], r["y"], r["rot"])) for t in taken for r in refs))
        for line in lines:                      # sin esquinas de 90°: o recta, o a 45°
            dx, dy = abs(line["a"][0] - line["b"][0]), abs(line["a"][1] - line["b"][1])
            self.assertTrue(min(dx, dy) < 1e-6 or abs(dx - dy) < 1e-3, line)

    def test_unas_etapas_revueltas_no_llevan_cuadro(self):
        layout, _ = _two_stages()
        self.assertEqual(stage_frames(layout, {"Una": ["U1", "U2"], "Otra": ["C1", "R1"]}, OUTLINE)[1], [])

    def test_el_titulo_se_acorta_por_donde_se_entiende(self):
        self.assertEqual(_short("Alimentación 3,3 V (AMS1117)"), ["Alimentación 3,3 V", "Alimentación"])
        self.assertEqual(_short("Driver Motor 1")[-1], "Motor 1")
        self.assertIn("Puente H", _short("Puente H discreto SMD"))
        self.assertNotIn("Buzzer y", _short("Buzzer y LED"))

    def test_al_repetir_se_quita_lo_que_rotulo_antes_y_nada_de_la_persona(self):
        text = '(gr_text "{}" (at 1 1) (layer "F.SilkS") (uuid "{}") (effects (font (size 0.8 0.8) (thickness {}))))'
        line = '(gr_line (start 0 0) (end 5 0) (stroke (width {}) (type solid)) (layer "F.SilkS") (uuid "{}"))'
        tree = parse_sexpr("(kicad_pcb " + text.format("VIEJO", "a", 0.121) + text.format("Título", "b", 0.161) + text.format("RESET", "c", 0.12)
                           + text.format("Hecho en casa", "suyo", 0.12) + line.format(0.151, "d") + line.format(0.15, "suya") + ")")
        layout = Layout({"SW1": smd_2pin("SW1", "RESET", "GND", "EN")}, tree)
        self.assertEqual(our_marks(layout), (["a", "b", "c", "d"], True))

    def test_finish_orders_borra_lo_viejo_en_su_propia_orden(self):
        layout, stages = _two_stages()
        layout.tree = parse_sexpr('(kicad_pcb (gr_text "X" (at 1 1) (layer "F.SilkS") (uuid "a") (effects (font (size 0.8 0.8) (thickness 0.121)))))')
        orders = finish_orders(layout, board_of(OUTLINE), copper_for(layout, {}), OUTLINE, stages=stages)
        self.assertEqual([o for o in orders if "drop" in o], [{"drop": ["a"]}])
        silk = next(o for o in orders if "silk" in o)
        self.assertIn("Micro", [t["text"] for t in silk["texts"]])
        self.assertTrue(silk["silk"])

    def test_los_repetidos_se_numeran_como_se_lee(self):
        at = {"SW1": (10, 20, 0), "SW2": (0, 20, 0), "SW3": (10, 0, 0), "SW4": (0, 0.4, 0)}
        in_order(at, [["SW1"], ["SW2"], ["SW3"], ["SW4"]])
        self.assertEqual([at[f"SW{k}"][:2] for k in range(1, 5)], [(0, 0.4), (10, 0), (0, 20), (10, 20)])

    def test_los_puntos_de_prueba_dicen_su_red_y_van_con_una_etapa(self):
        self.assertEqual(function_of(_probe("TP1", "/Placa/I2C_SDA")), "I2C_SDA")
        self.assertEqual(function_of(_probe("TP1", "Net-(U1-FB)")), "")
        layout = layout_of(chip("U1", "LDO", ["VIN", "GND", "EN", "+3V3", "FB", "NC"], sheet="/Fuente/"),
                           chip("U2", "MCU", ["VCC", "GND", "TX", "RX", "A", "B"], sheet="/Micro/"),
                           _probe("TP1", "+3V3", sheet="/Placa/"), _probe("TP2", "GND", sheet="/Placa/"), mounting_hole("MH1"))
        groups = groups_of(layout)
        self.assertEqual({"TP1", "TP2"} - set(groups["Fuente"]), set())

    def test_una_señal_que_cambia_de_cara_tiene_masa_al_lado(self):
        board = board_of(OUTLINE, vias=[Via("SIG", 125.0, 112.0, 0.3, 0.6)])
        ink = [(125.2, 110.0, 128.0, 114.0)]
        vias = stitch(layout_of(), board, OUTLINE, "GND", ink=ink)
        self.assertLess(min(math.dist((v["x"], v["y"]), (125.0, 112.0)) for v in vias), 2.0)
        self.assertFalse(any(_hit((v["x"] - 0.3, v["y"] - 0.3, v["x"] + 0.3, v["y"] + 0.3), ink[0]) for v in vias))

    def test_ninguna_via_de_masa_cae_en_un_vertido_de_potencia(self):
        board = board_of(OUTLINE, segs=[Seg("+12V", "F.Cu", (105.0, 115.0), (145.0, 115.0), 1.5, 40.0)])
        vias = stitch(layout_of(), board, OUTLINE, "GND", pours={"+12V": 8.0})
        self.assertTrue(vias)
        self.assertGreater(min(abs(v["y"] - 115.0) for v in vias), 4.3)

    def test_acabar_dos_veces_no_pone_mas_vias_de_potencia(self):
        layout = layout_of()
        copper = Copper({"+12V": 9.0}, {"+12V": 1.5}, {"+12V": 6.0})
        board = board_of(OUTLINE, vias=[Via("+12V", 125.0, 115.0, 0.4, 0.8)])
        extra = power_vias(layout, board, copper, OUTLINE)
        self.assertEqual(len(extra), 5)
        board.vias += [Via("+12V", v["x"], v["y"], v["drill"], v["size"]) for v in extra]
        self.assertEqual(power_vias(layout, board, copper, OUTLINE), [])

    def test_un_ramal_entra_a_45_y_sigue_unido(self):
        board = Board(segs=[Seg("S", "F.Cu", (0.0, 0.0), (5.0, 0.0), 0.3, 5.0), Seg("S", "F.Cu", (5.0, 0.0), (9.0, 0.0), 0.3, 4.0),
                            Seg("S", "F.Cu", (5.0, 0.0), (5.0, 4.0), 0.25, 4.0)])
        bevel(board, 0.2)
        self.assertEqual({s.width_mm for s in board.segs}, {0.3, 0.25})
        ends: dict = {}
        for s in board.segs:
            for p in (s.a, s.b):
                ends[p] = ends.get(p, 0) + 1
        self.assertEqual({p for p, n in ends.items() if n == 1}, {(0.0, 0.0), (9.0, 0.0), (5.0, 4.0)})
        diagonal = [s for s in board.segs if s.a[0] != s.b[0] and s.a[1] != s.b[1]]
        self.assertEqual([s.width_mm for s in diagonal], [0.25])

    def test_un_modulo_sin_zona_de_antena_en_su_huella_tambien_va_al_borde(self):
        def module(top: float):
            part = chip("U1", "ESP32-C6-WROOM-1", ["+3V3", "GND", "IO1", "IO2", "IO3", "IO4"], lib="KiCad_AI:ESP32-C6-WROOM-1")
            part.body = (-4.0, top, 4.0, 3.0)
            _aim(part, ["footprint"])
            return part
        part = module(-9.0)
        self.assertEqual(part.mouth, (0, -1))
        self.assertLess(part.lip, 3.0)                  # el borde pasa por donde acaban los pads: la antena queda fuera
        self.assertIsNotNone(part.away)
        self.assertIsNone(module(-3.0).antenna)         # con conector de antena no hay punta sin patillas
        plan = plan_board(layout_of(part, smd_2pin("R1", "10k", "IO1", "+3V3")), effort=0.3)
        x, y, rot = plan.at["U1"]
        tip = turn_box((-4.0, -9.0, 4.0, -part.lip), rot)
        o = plan.outline
        self.assertTrue(x + tip[2] <= o[0] + 0.1 or x + tip[0] >= o[2] - 0.1 or y + tip[3] <= o[1] + 0.1 or y + tip[1] >= o[3] - 0.1)

    def test_los_marcos_guardados_en_las_hojas_son_los_bloques(self):
        part = '(symbol (at {} 20 0) (property "Reference" "{}"))'
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "a.kicad_sch").write_text('(kicad_sch (sheet (at 0 0) (property "Sheetfile" "b.kicad_sch")))', encoding="utf-8")
            Path(folder, "b.kicad_sch").write_text(
                '(kicad_sch (rectangle (start 10 10) (end 50 50)) (text "Fuente" (at 11 11 0))'
                + part.format(20, "U1") + part.format(30, "#PWR1") + part.format(90, "R9") + ")", encoding="utf-8")
            self.assertEqual(saved_frames(Path(folder, "a.kicad_sch")), {"Fuente": ["U1"]})
        self.assertEqual(saved_frames(Path("no-existe.kicad_sch")), {})


if __name__ == "__main__":
    unittest.main()
