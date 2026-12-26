"""Cobre: vías de potencia según corriente y cosido de masa sin invadir otras redes."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.pcb.copper import _seg_gap, copper_for, power_vias, stitch  # noqa: E402
from kicad_ai.pcb.model import BOX, turn_box  # noqa: E402
from kicad_ai.sim.board import Seg, Via  # noqa: E402
from pcb_boards import board_of, layout_of, radio_module, smd_2pin  # noqa: E402


def _box_gap(px: float, py: float, b: BOX) -> float:
    return math.hypot(max(b[0] - px, 0.0, px - b[2]), max(b[1] - py, 0.0, py - b[3]))


class CopperTests(unittest.TestCase):
    def test_power_vias_pone_mas_vias_con_mas_corriente(self):
        outline = (100.0, 100.0, 130.0, 130.0)
        layout = layout_of(smd_2pin("R1", "0R", "+12V", "GND", x=105.0, y=105.0))
        board = board_of(outline, vias=[Via(net="+12V", x=115.0, y=115.0, drill_mm=0.4, size_mm=0.8)])

        # Con 1 oz y 20 °C de subida, un vertido empieza por encima de ~4,35 A (1,5 mm).
        baja = copper_for(layout, {"+12V": 5.0})
        alta = copper_for(layout, {"+12V": 10.0})
        self.assertIn("+12V", baja.pours)
        self.assertIn("+12V", alta.pours)

        vias_baja = power_vias(layout, board, baja, outline)
        vias_alta = power_vias(layout, board, alta, outline)
        self.assertGreater(len(vias_baja), 0)
        self.assertGreater(len(vias_alta), len(vias_baja))
        self.assertTrue(all(v["net"] == "+12V" for v in vias_alta))

    def test_power_vias_respeta_separacion_con_pad_de_gnd(self):
        outline = (100.0, 100.0, 130.0, 130.0)
        clearance = 0.3
        layout = layout_of(smd_2pin("R1", "0R", "+12V", "GND", x=115.0, y=115.0))
        board = board_of(outline, vias=[Via(net="+12V", x=114.2, y=115.0, drill_mm=0.4, size_mm=0.8)])
        copper = copper_for(layout, {"+12V": 6.0})
        vias = power_vias(layout, board, copper, outline, clearance=clearance)
        gnd_pad = layout.parts["R1"].pads[1]
        tb = turn_box(gnd_pad.box, 0.0)
        gnd_box = (tb[0] + 115.0, tb[1] + 115.0, tb[2] + 115.0, tb[3] + 115.0)
        for v in vias:
            self.assertGreaterEqual(_box_gap(v["x"], v["y"], gnd_box), v["size"] / 2 + max(0.2, clearance) - 1e-6, v)

    def test_stitch_no_toca_otra_masa_ni_viola_borde_ni_antena(self):
        outline = (100.0, 100.0, 128.0, 128.0)
        clearance = 0.3
        edge_clearance = 2.0
        rf = radio_module("U1", x=120.0, y=112.0)
        layout = layout_of(rf, smd_2pin("R1", "10k", "AGND", "GND", x=112.0, y=114.0))
        segs = [Seg(net="AGND", layer="F.Cu", a=(102.0, 114.0), b=(126.0, 114.0), width_mm=0.4, length_mm=24.0)]
        board = board_of(outline, segs=segs)
        vias = stitch(layout, board, outline, "GND", clearance=clearance, edge_clearance=edge_clearance)
        self.assertTrue(vias)
        ant_tb = turn_box(rf.antenna, rf.rot)
        ant_box = (ant_tb[0] + rf.x, ant_tb[1] + rf.y, ant_tb[2] + rf.x, ant_tb[3] + rf.y)
        for v in vias:
            r = v["size"] / 2
            self.assertGreaterEqual(_seg_gap(v["x"], v["y"], segs[0].a, segs[0].b), r + 0.2 + clearance - 1e-6, v)
            self.assertGreaterEqual(_box_gap(v["x"], v["y"], ant_box), r + clearance - 1e-6, v)
            self.assertGreaterEqual(min(v["x"] - outline[0], outline[2] - v["x"],
                                        v["y"] - outline[1], outline[3] - v["y"]),
                                    edge_clearance + r - 1e-6, v)

    def test_copper_for_en_capa_interna_pide_mas_ancho(self):
        layout = layout_of(smd_2pin("R1", "0R", "+12V", "GND"))
        ext = copper_for(layout, {"+12V": 2.0}, inner=False)
        inn = copper_for(layout, {"+12V": 2.0}, inner=True)
        self.assertGreater(inn.widths["+12V"], ext.widths["+12V"])

    def test_stitch_no_toca_cobre_de_otra_red(self):
        outline = (100.0, 100.0, 128.0, 128.0)
        clearance = 0.25
        rf = radio_module("U1", x=120.0, y=112.0)
        layout = layout_of(
            smd_2pin("C1", "100nF", "VCC", "GND", x=108.0, y=108.0),
            smd_2pin("C2", "100nF", "SIG", "GND", x=116.0, y=120.0),
            smd_2pin("R1", "10k", "VCC", "SIG", x=110.0, y=116.0),
            rf,
        )
        segs = [
            Seg(net="SIG", layer="F.Cu", a=(102.0, 114.0), b=(126.0, 114.0), width_mm=0.4, length_mm=24.0),
            Seg(net="VCC", layer="B.Cu", a=(112.0, 102.0), b=(112.0, 126.0), width_mm=0.6, length_mm=24.0),
        ]
        taken = [{"net": "VCC", "x": 105.0, "y": 105.0, "size": 0.8, "drill": 0.4}]
        board = board_of(outline, segs=segs, vias=[Via(net="SIG", x=108.0, y=120.0, drill_mm=0.3, size_mm=0.6)])

        vias = stitch(layout, board, outline, "GND", clearance=clearance, taken=taken)
        self.assertTrue(vias, "Debería colocar al menos una vía de cosido.")
        ant_tb = turn_box(rf.antenna, rf.rot)
        ant_box = (ant_tb[0] + rf.x, ant_tb[1] + rf.y, ant_tb[2] + rf.x, ant_tb[3] + rf.y)
        for v in vias:
            self.assertEqual(v["net"], "GND")
            r = v["size"] / 2
            self.assertGreaterEqual(_box_gap(v["x"], v["y"], ant_box), r - 1e-6, (v, ant_box))
            for s in segs:
                gap = _seg_gap(v["x"], v["y"], s.a, s.b)
                self.assertGreaterEqual(gap, r + s.width_mm / 2 + clearance - 1e-6, (v, s, gap))
            for other in board.vias:
                dist = math.hypot(v["x"] - other.x, v["y"] - other.y)
                self.assertGreaterEqual(dist, r + other.size_mm / 2 + 0.25 - 1e-6, (v, other, dist))
            for t in taken:
                dist = math.hypot(v["x"] - t["x"], v["y"] - t["y"])
                self.assertGreaterEqual(dist, r + t["size"] / 2 + 0.25 - 1e-6, (v, t, dist))
            for p in layout.parts.values():
                for q in p.pads:
                    if q.net != "GND":
                        tb = turn_box(q.box, p.rot)
                        b = (tb[0] + p.x, tb[1] + p.y, tb[2] + p.x, tb[3] + p.y)
                        self.assertGreaterEqual(_box_gap(v["x"], v["y"], b), r + max(0.2, clearance) - 1e-6, (v, p.ref, q.n))


if __name__ == "__main__":
    unittest.main()
