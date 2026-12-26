"""Colocación de piezas: sin solapes, dentro del borde, desacoplo, antena, taladros y slot_in."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.pcb.model import BOX, turn_box  # noqa: E402
from kicad_ai.pcb.place import RIM, plan_board, slot_in  # noqa: E402
from pcb_boards import chip, layout_of, mounting_hole, radio_module, smd_2pin  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
