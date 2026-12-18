"""Pruebas de la lista de problemas del asistente (kicad_ai/problems.py)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_ai.problems import (CATEGORIES, board_problems, check_edge,  # noqa: E402
                               check_spacing, coupling, from_recommendation)
from kicad_ai.sim.board import Board  # noqa: E402


def seg(net, a, b, w=0.2, layer="F.Cu"):
    length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
    return {"net": net, "layer": layer, "start": a, "end": b, "width_mm": w, "length_mm": length}


def board(segments, outline=(0, 50, 0, 40), parts=()):
    return Board.from_dict({
        "outline": list(outline), "segments": segments,
        "footprints": [{"ref": r, "x_mm": x, "y_mm": y} for r, x, y in parts],
        "stackup": [{"name": "F.Cu", "type": "copper", "thickness_mm": 0.035},
                    {"name": "core", "type": "core", "thickness_mm": 1.51, "epsilon_r": 4.5},
                    {"name": "B.Cu", "type": "copper", "thickness_mm": 0.035}],
    })


class Coupling(unittest.TestCase):
    def test_close_lines_couple_more(self):
        self.assertGreater(coupling(0.3, 1.5), coupling(3.0, 1.5))
        self.assertAlmostEqual(coupling(1.5, 1.5), 0.5)


class Spacing(unittest.TestCase):
    def test_parallel_signals_report_crosstalk(self):
        b = board([seg("/SDA", (5, 10), (25, 10)), seg("/SCL", (5, 10.5), (25, 10.5))],
                  parts=[("U1", 4, 10)])
        out = check_spacing(b)
        self.assertEqual(len(out), 1)
        p = out[0].to_dict()
        self.assertEqual(p["category"], "senal")
        self.assertEqual(p["color"], CATEGORIES["senal"]["color"])
        self.assertEqual(sorted(p["nets"]), ["/SCL", "/SDA"])
        ev = {e["key"]: e["value"] for e in p["evidence"]}
        self.assertAlmostEqual(ev["gap_mm"], 0.3, places=3)
        self.assertAlmostEqual(ev["parallel_mm"], 20.0, places=1)
        self.assertGreater(ev["mutual_pf"], 0.0)
        self.assertGreater(ev["crosstalk_pct"], 5.0)
        # La zona cubre las dos pistas.
        a = p["area"]
        self.assertLess(a["x0"], 5)
        self.assertGreater(a["x1"], 25)
        self.assertLess(a["y0"], 10)
        self.assertGreater(a["y1"], 10.5)

    def test_gap_under_fab_minimum_is_an_error(self):
        b = board([seg("/A", (5, 10), (10, 10)), seg("/B", (5, 10.3), (10, 10.3))])
        out = check_spacing(b)
        self.assertEqual([p.category for p in out], ["error"])
        self.assertIn("Mínimo de la fábrica", [e["label"] for e in out[0].evidence])

    def test_ground_next_to_signal_is_not_crosstalk(self):
        b = board([seg("/CLK", (5, 10), (25, 10)), seg("GND", (5, 10.6), (25, 10.6))])
        self.assertEqual(check_spacing(b), [])

    def test_far_or_crossing_tracks_are_fine(self):
        far = board([seg("/A", (5, 10), (25, 10)), seg("/B", (5, 15), (25, 15))])
        self.assertEqual(check_spacing(far), [])
        cross = board([seg("/A", (5, 10), (25, 10)), seg("/B", (15, 5), (15, 15))])
        self.assertEqual(check_spacing(cross), [])

    def test_other_layer_does_not_count(self):
        b = board([seg("/A", (5, 10), (25, 10)), seg("/B", (5, 10.4), (25, 10.4), layer="B.Cu")])
        self.assertEqual(check_spacing(b), [])

    def test_segments_of_one_pair_add_up(self):
        b = board([seg("/A", (5, 10), (15, 10)), seg("/A", (15, 10), (25, 10)),
                   seg("/B", (5, 10.5), (25, 10.5))])
        out = check_spacing(b)
        self.assertEqual(len(out), 1)
        ev = {e["key"]: e["value"] for e in out[0].evidence}
        self.assertAlmostEqual(ev["parallel_mm"], 20.0, places=1)


class Edge(unittest.TestCase):
    def test_copper_near_edge(self):
        b = board([seg("/A", (0.2, 10), (10, 10))])
        out = check_edge(b)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].category, "error")
        self.assertEqual(out[0].nets, ["/A"])

    def test_inside_is_fine(self):
        self.assertEqual(check_edge(board([seg("/A", (5, 10), (10, 10))])), [])


class Recommendations(unittest.TestCase):
    def test_missing_tvs_is_green_with_search(self):
        p = from_recommendation({
            "id": "esd-J1-USB_D+", "check": "esd", "kind": "tvs", "severity": "rojo",
            "net": "/USB_D+", "x_mm": 3, "y_mm": 4, "layer": "F.Cu",
            "message": "Diodo TVS en USB_D+", "reason": "La descarga llega a 900 V al pin.",
            "near": {"ref": "J1", "pad": "3"}, "part": {"type": "tvs", "value": "5 V"},
            "evidence": {"source": "simulación ngspice", "kv": 8, "hbm_v": 2000}})
        d = p.to_dict()
        self.assertEqual(d["category"], "pieza")
        self.assertEqual(d["title"], "Diodo TVS")
        self.assertIn("bibliotecas", d["search"])
        self.assertIn("no lo coloques", d["search"])
        self.assertEqual({e["key"] for e in d["evidence"]}, {"kv", "hbm_v"})

    def test_pair_skew_is_signal(self):
        p = from_recommendation({"id": "pair-x", "check": "longitud", "kind": "pista",
                                 "severity": "info", "net": "/D+ / /D-", "message": "Par"})
        self.assertEqual(p.category, "senal")
        self.assertEqual(p.nets, ["/D+", "/D-"])


class Whole(unittest.TestCase):
    def test_empty_board_says_so(self):
        out = board_problems(board([]))
        self.assertEqual(out["problems"], [])
        self.assertTrue(out["board_state"])

    def test_sorted_by_category_with_place(self):
        b = board([seg("/SDA", (5, 10), (25, 10)), seg("/SCL", (5, 10.5), (25, 10.5)),
                   seg("/X", (0.1, 30), (10, 30))], parts=[("U1", 6, 11)])
        out = board_problems(b, checks=["separacion", "borde"])
        cats = [p["category"] for p in out["problems"]]
        self.assertEqual(cats, ["error", "senal"])
        self.assertEqual(out["counts"]["senal"], 1)
        self.assertIn("U1", out["problems"][1]["place"])


if __name__ == "__main__":
    unittest.main()
