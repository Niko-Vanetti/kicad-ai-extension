"""Colocación de piezas: sin solapes, dentro del borde, desacoplo, antena, taladros y slot_in."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.pcb.model import BOX, turn_box  # noqa: E402
from kicad_ai.pcb.place import RIM, Item, Table, cells_of, lay_block, plan_board, slot_in, ties_of  # noqa: E402
from pcb_boards import chip, connector, layout_of, mounting_hole, pad, radio_module, smd_2pin  # noqa: E402


def _moved(b: BOX, x: float, y: float, rot: float) -> BOX:
    r = turn_box(b, rot)
    return r[0] + x, r[1] + y, r[2] + x, r[3] + y


def _overlaps(a: BOX, b: BOX, tol: float = 1e-3) -> bool:
    return a[0] < b[2] - tol and b[0] < a[2] - tol and a[1] < b[3] - tol and b[1] < a[3] - tol


class PlaceTests(unittest.TestCase):
    def _small_board(self):
        return layout_of(
            chip("U1", "MCU", ["+3V3", "GND", "SIG1", "SIG2", "SIG3", "SIG4"]),
            smd_2pin("C1", "100nF", "+3V3", "GND", lib="Capacitor_SMD:C_0603_1608Metric"),
            smd_2pin("R1", "10k", "SIG1", "SIG2"),
            smd_2pin("R2", "10k", "SIG3", "SIG4"),
            smd_2pin("R3", "4k7", "SIG2", "GND"),
        )

    def test_ninguna_pieza_se_encima_ni_sale_del_contorno(self):
        layout = self._small_board()
        plan = plan_board(layout, effort=0.5)
        self.assertTrue(plan.clear)
        o = plan.outline
        boxes = {}
        for ref, (x, y, rot) in plan.at.items():
            b = _moved(layout.parts[ref].court, x, y, rot)
            boxes[ref] = b
            self.assertGreaterEqual(b[0], o[0] + RIM - 0.05, (ref, b, o))
            self.assertGreaterEqual(b[1], o[1] + RIM - 0.05, (ref, b, o))
            self.assertLessEqual(b[2], o[2] - RIM + 0.05, (ref, b, o))
            self.assertLessEqual(b[3], o[3] - RIM + 0.05, (ref, b, o))
        refs = sorted(boxes)
        for i, ra in enumerate(refs):
            for rb in refs[i + 1:]:
                self.assertFalse(_overlaps(boxes[ra], boxes[rb]), (ra, rb, boxes[ra], boxes[rb]))

    def _keys(self, count: int = 6):
        parts = [chip("U1", "MCU", ["+3V3", "GND", *(f"BTN{k}" for k in range(count))])]
        for k in range(count):
            parts += [smd_2pin(f"SW{k + 1}", ["KEY", "BORRAR", "MODO"][k % 3], "GND", f"SW_{k}", lib="Button:SW"),
                      smd_2pin(f"R{k + 1}", "1k", f"SW_{k}", f"BTN{k}"), smd_2pin(f"R{k + 11}", "10k", "+3V3", f"BTN{k}"),
                      smd_2pin(f"C{k + 1}", "100nF", f"BTN{k}", "GND")]
        return layout_of(*parts)

    def test_los_pulsadores_repetidos_salen_con_el_mismo_dibujo_y_en_filas(self):
        layout = self._keys()
        found = cells_of(list(layout.parts.values()))
        self.assertEqual([len(c) for c in found], [6])
        plan = plan_board(layout, effort=0.4)
        self.assertTrue(plan.clear)

        def seen(k: int) -> list:
            x, y, rot = plan.at[f"SW{k}"]
            return [rot] + [tuple(round(v, 2) for v in (plan.at[r][0] - x, plan.at[r][1] - y, plan.at[r][2]))
                            for r in (f"R{k}", f"R{k + 10}", f"C{k}")]

        self.assertEqual([seen(k) for k in range(2, 7)], [seen(1)] * 5)
        spots = [plan.at[f"SW{k}"] for k in range(1, 7)]
        self.assertLess(len({round(s[0], 2) for s in spots}) * len({round(s[1], 2) for s in spots}), 7)     # una rejilla sin huecos

    def test_lo_que_el_datasheet_pide_cerca_no_se_monta_en_el_integrado(self):
        parts = [chip("U1", "MCU", ["S1", "+3V3", "GND", "S2", "S3", "S4", "S5", "S6"]),
                 *(smd_2pin(f"C{k}", "100nF", "+3V3", "GND") for k in range(1, 5))]
        layout = layout_of(*parts)
        rules = [{"kind": "near", "ref": f"C{k}", "to": "U1", "to_pad": "2"} for k in range(1, 5)]
        at = lay_block("U1", parts, rules, 0.4).at
        boxes = {r: _moved(layout.parts[r].court, *v) for r, v in at.items()}
        for a in boxes:
            for b in boxes:
                self.assertFalse(a < b and _overlaps(boxes[a], boxes[b]), (a, b))

    def test_no_son_repetidos_si_comparten_piezas(self):
        layout = layout_of(smd_2pin("SW1", "A", "GND", "X"), smd_2pin("SW2", "B", "GND", "Y"), smd_2pin("R1", "1k", "X", "Y"))
        self.assertEqual(cells_of(list(layout.parts.values())), [])

    def test_desacoplo_queda_junto_a_su_pin(self):
        layout = layout_of(
            chip("U1", "MCU", ["+3V3", "S1", "S2", "S3", "GND", "S4", "S5", "S6"]),
            smd_2pin("C1", "100nF", "+3V3", "GND", lib="Capacitor_SMD:C_0603_1608Metric"),
            smd_2pin("R1", "10k", "S4", "S5"),
            smd_2pin("R2", "10k", "S5", "S6"),
            smd_2pin("R3", "10k", "S1", "S2"),
        )
        plan = plan_board(layout, effort=0.8)
        self.assertTrue(plan.clear)

        def pad_xy(ref: str, num: str) -> tuple[float, float]:
            p = layout.parts[ref]
            x, y, rot = plan.at[ref]
            q = next(q for q in p.pads if q.n == num)
            px, py = _moved((q.x, q.y, q.x, q.y), x, y, rot)[:2]
            return px, py

        d_vcc = math.dist(pad_xy("C1", "1"), pad_xy("U1", "1"))
        # El condensador de desacoplo debe quedar pegado al pin +3V3 de U1.
        self.assertLess(d_vcc, 6.0, f"C1.1 quedó a {d_vcc:.2f} mm de U1.1")

    def test_keep_no_mueve_lo_ya_colocado_y_exige_contorno(self):
        u1 = chip("U1", "MCU", ["+3V3", "GND", "S1", "S2", "S3", "S4"], x=110.0, y=110.0, rot=0.0)
        r1 = smd_2pin("R1", "10k", "S1", "S2")
        r2 = smd_2pin("R2", "10k", "S2", "S3")
        layout = layout_of(u1, r1, r2)
        with self.assertRaises(ValueError):
            plan_board(layout, keep={"U1"}, effort=0.4)
        size = (100.0, 100.0, 130.0, 125.0)
        plan = plan_board(layout, keep={"U1"}, size=size, effort=0.5)
        self.assertTrue(plan.clear)
        self.assertNotIn("U1", plan.at)
        u_box = _moved(u1.court, u1.x, u1.y, u1.rot)
        for ref in ("R1", "R2"):
            x, y, rot = plan.at[ref]
            self.assertFalse(_overlaps(_moved(layout.parts[ref].court, x, y, rot), u_box))

    def test_size_respeta_el_contorno_y_clear_avisa_si_no_cabe(self):
        layout = layout_of(
            chip("U1", "MCU", ["A", "B", "C", "D", "E", "F"]),
            chip("U2", "MCU", ["A", "B", "C", "D", "E", "F"]),
            smd_2pin("R1", "10k", "A", "B"),
        )
        grande = (100.0, 100.0, 140.0, 130.0)
        ok = plan_board(layout, size=grande, effort=0.5)
        self.assertEqual(ok.outline, grande)
        self.assertTrue(ok.clear)

        chico = (100.0, 100.0, 108.0, 108.0)
        no_cabe = plan_board(layout, size=chico, effort=0.2)
        self.assertEqual(no_cabe.outline, chico)
        self.assertFalse(no_cabe.clear)

    def test_zona_libre_de_antena_queda_vacia(self):
        rf = radio_module("U1")
        layout = layout_of(
            rf,
            smd_2pin("R1", "10k", "TX", "RX"),
            smd_2pin("R2", "10k", "IO1", "IO2"),
            smd_2pin("C1", "100nF", "+3V3", "GND", lib="Capacitor_SMD:C_0603_1608Metric"),
        )
        plan = plan_board(layout, size=(100.0, 100.0, 140.0, 135.0), effort=0.6)
        self.assertTrue(plan.clear)
        ux, uy, urot = plan.at["U1"]
        keepout = _moved(rf.away, ux, uy, urot)
        for ref in ("R1", "R2", "C1"):
            x, y, rot = plan.at[ref]
            box = _moved(layout.parts[ref].court, x, y, rot)
            self.assertFalse(_overlaps(box, keepout), (ref, box, keepout))

    def test_taladros_van_a_las_esquinas(self):
        holes = [mounting_hole(f"H{i}") for i in range(1, 5)]
        layout = layout_of(
            chip("U1", "MCU", ["A", "B", "C", "D", "E", "F"]),
            smd_2pin("R1", "10k", "A", "B"),
            *holes,
        )
        size = (100.0, 100.0, 140.0, 130.0)
        plan = plan_board(layout, size=size, effort=0.4)
        self.assertTrue(plan.clear)
        x0, y0, x1, y1 = size
        corners = {(x0, y0), (x1, y0), (x0, y1), (x1, y1)}
        matched = set()
        for h in holes:
            hx, hy, _ = plan.at[h.ref]
            closest = min(corners, key=lambda c: math.dist((hx, hy), c))
            self.assertLess(math.dist((hx, hy), closest), 5.0, (h.ref, (hx, hy), closest))
            matched.add(closest)
        self.assertEqual(len(matched), 4)

    def test_slot_in_coloca_pieza_nueva_junto_a_lo_que_se_une(self):
        u1 = chip("U1", "A", ["N1", "N2", "N3", "GND", "VCC", "X1"], x=110.0, y=115.0)
        u2 = chip("U2", "B", ["M1", "M2", "M3", "GND", "VCC", "Y1"], x=145.0, y=115.0)
        r_new = smd_2pin("R9", "10k", "N1", "N2")
        layout = layout_of(u1, u2, r_new)
        size = (100.0, 100.0, 155.0, 130.0)
        plan = slot_in(layout, {"U1", "U2"}, size, effort=0.6)
        self.assertTrue(plan.clear)
        self.assertEqual(set(plan.at), {"R9"})
        rx, ry, rrot = plan.at["R9"]
        r_box = _moved(r_new.court, rx, ry, rrot)
        for fixed in (u1, u2):
            self.assertFalse(_overlaps(r_box, _moved(fixed.court, fixed.x, fixed.y, fixed.rot)))
        self.assertLess(math.dist((rx, ry), (u1.x, u1.y)), math.dist((rx, ry), (u2.x, u2.y)))

    def test_keep_no_invade_la_zona_de_antena_fija(self):
        rf = radio_module("U1", x=120.0, y=112.0, rot=0.0)
        r1 = smd_2pin("R1", "10k", "TX", "RX")
        r2 = smd_2pin("R2", "10k", "IO1", "IO2")
        layout = layout_of(rf, r1, r2)
        size = (100.0, 100.0, 140.0, 130.0)
        plan = plan_board(layout, keep={"U1"}, size=size, effort=0.5)
        self.assertTrue(plan.clear)
        keepout = _moved(rf.away, rf.x, rf.y, rf.rot)
        for ref in ("R1", "R2"):
            x, y, rot = plan.at[ref]
            self.assertFalse(_overlaps(_moved(layout.parts[ref].court, x, y, rot), keepout), (ref, keepout))

    def test_placa_vacia_no_divide_por_cero(self):
        plan = plan_board(layout_of(), effort=0.2)
        self.assertEqual(plan.at, {})
        self.assertTrue(plan.clear)

    def test_slot_in_evita_pieza_tht_en_cara_inferior(self):
        j_bot = connector("J1", "HDR", ["A", "B"], drill=1.0, x=112.0, y=112.0)
        j_bot.bottom = True
        r_new = smd_2pin("R1", "10k", "A", "B")
        plan = slot_in(layout_of(j_bot, r_new), {"J1"}, (100.0, 100.0, 130.0, 125.0), effort=0.5)
        self.assertTrue(plan.clear)
        rx, ry, rrot = plan.at["R1"]
        self.assertFalse(_overlaps(_moved(r_new.court, rx, ry, rrot), _moved(j_bot.court, j_bot.x, j_bot.y, j_bot.rot)))

    def test_taladro_sobre_pieza_fija_no_marca_clear(self):
        h1 = mounting_hole("H1")
        # En la esquina superior izquierda (100 + RIM, 100 + RIM).
        r_fixed = smd_2pin("R1", "10k", "A", "B", x=102.5, y=102.5, locked=True)
        plan = plan_board(layout_of(h1, r_fixed), size=(100.0, 100.0, 120.0, 120.0), effort=0.2)
        self.assertFalse(plan.clear)

    def test_table_total_coincide_con_own_en_rims(self):
        j1 = Item("J1", (-2, -2, 2, 2), [("A", 0, 0)], rim=2.0, x=0.0, y=0.0)
        j2 = Item("J2", (-2, -2, 2, 2), [("B", 0, 0)], rim=2.0, x=10.0, y=3.0)
        t = Table([j1, j2], {}, rim_y=True)
        base = t.total()
        before = t.own(j2)
        j2.y = 0.0
        delta_own = t.own(j2) - before
        self.assertAlmostEqual(t.total() - base, delta_own, places=6)

    def test_ties_of_incluye_regulador_pequeno_pero_no_mosfet(self):
        ldo = chip("U1", "AMS1117", ["GND", "+3V3", "+5V"])
        ldo.pads = [pad("1", "GND", -2, 0), pad("2", "+3V3", 0, 0), pad("3", "+5V", 2, 0)]
        c1 = smd_2pin("C1", "100nF", "+3V3", "GND", lib="Capacitor_SMD:C_0603_1608Metric")
        self.assertTrue(any(t.a[0] == "C1" and t.b[0] == "U1" for t in ties_of([ldo, c1])))

        mos = chip("Q1", "2N7002", ["G", "+3V3", "GND"])
        mos.pads = [pad("1", "G", -2, 0), pad("2", "+3V3", 0, 0), pad("3", "GND", 2, 0)]
        self.assertFalse(any(t.b[0] == "Q1" for t in ties_of([mos, c1])))

    def test_mas_de_cuatro_taladros_van_al_borde(self):
        holes = [mounting_hole(f"H{i}") for i in range(1, 7)]
        size = (100.0, 100.0, 160.0, 125.0)
        plan = plan_board(layout_of(*holes), size=size, effort=0.2)
        self.assertTrue(plan.clear)
        self.assertEqual(set(plan.blocks["Fijación"]), {h.ref for h in holes})
        for h in holes[4:]:
            hx, hy, _ = plan.at[h.ref]
            # Los taladros extra quedan pegados al borde superior o inferior.
            self.assertTrue(abs(hy - (size[1] + RIM + 2.1)) < 1.0 or abs(hy - (size[3] - RIM - 2.1)) < 1.0, (h.ref, hx, hy))


if __name__ == "__main__":
    unittest.main()
