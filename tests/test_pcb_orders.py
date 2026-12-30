"""Órdenes al editor de placas: pares diferenciales, place_orders y finish_orders."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from unittest import mock

from kicad_ai.pcb import orders  # noqa: E402
from kicad_ai.pcb.copper import copper_for  # noqa: E402
from kicad_ai.pcb.orders import copper_orders, finish_orders, pairs_of, place_orders, route  # noqa: E402
from kicad_ai.pcb.place import Plan  # noqa: E402
from kicad_ai.sim.board import Board, Seg, Via  # noqa: E402
from pcb_boards import board_of, connector, layout_of, smd_2pin  # noqa: E402


class OrdersTests(unittest.TestCase):
    def test_pairs_of_reconoce_pares_diferenciales(self):
        nets = ["USB_D+", "USB_D-", "CAN_P", "CAN_N", "ETH_DP", "ETH_DN",
                "HS_DP", "HS_DM", "CANH", "CANL", "SDA", "SCL", "SOLO+", "A +", "A -"]
        self.assertEqual(
            pairs_of(nets),
            [("CANH", "CANL"), ("CAN_P", "CAN_N"), ("ETH_DP", "ETH_DN"),
             ("HS_DP", "HS_DM"), ("USB_D+", "USB_D-")],
        )
        # Pares Net-(...) sin etiqueta y descarte de falsos positivos de potencia/control o con tab/salto.
        mix = ["Net-(J1-D+)", "Net-(J1-D-)", "V+", "V-", "BAT+", "BAT-", "STEP_P", "STEP_N", "A\t+", "A\t-"]
        self.assertEqual(pairs_of(mix), [("Net-(J1-D+)", "Net-(J1-D-)")])

    def test_las_esquinas_de_90_se_cortan_si_hay_sitio(self):
        from kicad_ai.pcb.copper import bevel

        def corner(*more):
            board = Board(segs=[Seg("SIG", "F.Cu", (0.0, 0.0), (5.0, 0.0), 0.25, 5.0), Seg("SIG", "F.Cu", (5.0, 5.0), (5.0, 0.0), 0.25, 5.0), *more])
            bevel(board, 0.2)
            return [s for s in board.segs if s.net == "SIG"]
        segs = corner()
        self.assertEqual(len(segs), 3)
        self.assertEqual({segs[2].a, segs[2].b}, {(4.4, 0.0), (5.0, 0.6)})
        self.assertEqual({segs[0].b, segs[1].b}, {(4.4, 0.0), (5.0, 0.6)})
        self.assertEqual(len(corner(Seg("OTRA", "F.Cu", (4.7, 0.4), (3.0, 3.0), 0.2, 3.0))), 2)     # cualquier corte la rozaría
        near = Seg("OTRA", "F.Cu", (4.55, 0.45), (3.0, 3.0), 0.2, 3.0)
        cut = next(s for s in corner(near) if s.a[0] != s.b[0] and s.a[1] != s.b[1])                 # uno menor sí cabe
        self.assertAlmostEqual(abs(cut.a[0] - cut.b[0]), 0.25)
        cross = [Seg("SIG", "F.Cu", (5.0, 0.0), tip, 0.25, 4.0) for tip in ((9.0, 0.0), (5.0, -4.0))]
        self.assertEqual(len(corner(*cross)), 4)        # un cruce no es una esquina

    def test_rutear_de_cero_quita_antes_las_pistas_viejas(self):
        import tempfile
        from unittest import mock
        from kicad_ai.pcb import orders
        for keep, flag in ((False, "--clear"), (True, "--keep-existing")):
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(orders.engine, "ensure_router", return_value="r"), \
                    mock.patch.object(orders.engine, "find_pcb_python", return_value="p"), \
                    mock.patch.object(orders.engine, "run", return_value=mock.Mock(returncode=0, stdout="", stderr="")) as run:
                board = Path(folder) / "a.kicad_pcb"
                board.write_text("(kicad_pcb)", encoding="utf-8")
                orders.route(board, orders.Copper({}, {}, {}), keep=keep)
            self.assertIn(flag, run.call_args.args[0])

    def test_copper_orders_conserva_arcos_mid(self):
        routed = Board(segs=[Seg(net="SIG", layer="F.Cu", a=(0.0, 0.0), b=(2.0, 2.0),
                                 width_mm=0.25, length_mm=3.14, mid=(0.5, 1.5))])
        [order] = copper_orders(routed)
        self.assertEqual(order["tracks"][0]["mid"], [0.5, 1.5])

    def test_place_orders_4_capas_y_sin_borrar_cobre(self):
        layout = layout_of(smd_2pin("R1", "10k", "+5V", "GND", x=110.0, y=110.0))
        plan = Plan(at={"R1": (110.0, 110.0, 0.0)}, outline=(100.0, 100.0, 130.0, 120.0), blocks={"B1": ["R1"]})
        copper = copper_for(layout, {"+5V": 1.0})

        cuatro = place_orders(layout, plan, copper, layers=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), fresh=True)
        self.assertIn("In1.Cu", cuatro[-1]["zones"][0]["layers"])

        sin_rutear = place_orders(layout, plan, copper, fresh=False, clear_copper=False)
        self.assertNotIn("clear", sin_rutear[0])
        self.assertFalse(any("zones" in o for o in sin_rutear))

    def test_finish_orders_exige_contorno(self):
        layout = layout_of(smd_2pin("R1", "10k", "+5V", "GND"))
        with self.assertRaises(ValueError):
            finish_orders(layout, board_of((0.0, 0.0, 10.0, 10.0)), copper_for(layout), None)

    def test_route_usa_diff_pair_gap_y_no_miente_cero_si_falla(self):
        import json
        import tempfile
        from types import SimpleNamespace

        pcb = (
            '(kicad_pcb (version 20240108)\n'
            '  (gr_rect (start 0 0) (end 30 30) (layer "Edge.Cuts"))\n'
            '  (footprint "Resistor_SMD:R_0603" (layer "F.Cu") (uuid "u1") (at 10 10 0)\n'
            '    (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))\n'
            '    (pad "1" smd roundrect (at -0.8 0) (size 0.8 0.9) (net 1 "USB_D+"))\n'
            '    (pad "2" smd roundrect (at 0.8 0) (size 0.8 0.9) (net 2 "USB_D-"))\n'
            '  )\n)\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            bpath = Path(tmp) / "t.kicad_pcb"
            bpath.write_text(pcb, encoding="utf-8")
            bpath.with_suffix(".kicad_pro").write_text(
                json.dumps({"net_settings": {"classes": [{"name": "Default", "diff_pair_gap": 0.35}]}}),
                encoding="utf-8",
            )
            seen = {}

            def fake_run(cmd, _timeout):
                pair_arg = next(a for a in cmd if a.startswith("--pairs="))
                seen["pairs"] = Path(pair_arg.split("=", 1)[1]).read_text(encoding="utf-8")
                return SimpleNamespace(returncode=1, stdout="fallo sin resumen", stderr="")

            with mock.patch("kicad_ai.pcb.orders.engine.ensure_router", return_value=Path("r.py")), \
                    mock.patch("kicad_ai.pcb.orders.engine.find_pcb_python", return_value="python"), \
                    mock.patch("kicad_ai.pcb.orders.engine.run", side_effect=fake_run), \
                    mock.patch("kicad_ai.pcb.orders.Board.from_pcb_file", return_value=Board()):
                _board, left = route(bpath, copper_for(layout_of()), tries=1)
        self.assertIn("gap=0.35", seen["pairs"])
        self.assertGreater(left, 0)

    def test_place_orders_devuelve_ordenes_bien_formadas(self):
        r1 = smd_2pin("R1", "10k", "+12V", "GND", x=105.0, y=105.0)
        r2 = smd_2pin("R2", "1k", "SIG", "GND", x=115.0, y=105.0)
        layout = layout_of(r1, r2)
        outline = (100.0, 100.0, 130.0, 120.0)
        plan = Plan(
            at={"R1": (108.0, 108.0, 0.0), "R2": (118.0, 108.0, 90.0)},
            outline=outline,
            blocks={"Potencia": ["R1"], "Señal": ["R2"]},
            clear=True,
        )
        copper = copper_for(layout, {"+12V": 2.0})

        orders = place_orders(layout, plan, copper, fresh=True)
        head = orders[0]
        self.assertEqual(head["clear"], ["copper", "zones", "edge"])
        self.assertEqual(len(head["edge"]), 8)
        self.assertIn("rules", head)
        self.assertEqual(head["signal"], ["F.Cu", "B.Cu"])
        self.assertIn("classes", head)

        blocks = [o for o in orders if "block" in o]
        self.assertEqual([b["block"] for b in blocks], ["Potencia", "Señal"])
        self.assertEqual(blocks[0]["move"], [{"id": r1.id, "x": 108.0, "y": 108.0, "rot": 0.0}])
        self.assertEqual(blocks[1]["move"], [{"id": r2.id, "x": 118.0, "y": 108.0, "rot": 90.0}])

        zone_order = orders[-1]
        self.assertEqual(zone_order["zones"][0]["net"], "GND")
        self.assertEqual(zone_order["zones"][0]["layers"], ["F.Cu", "B.Cu"])
        self.assertEqual(len(zone_order["zones"][0]["poly"]), 4)
        self.assertIn("solid", zone_order)

        conserva = place_orders(layout, plan, copper, fresh=False)
        self.assertEqual(conserva[0]["clear"], ["copper", "zones"])
        self.assertNotIn("edge", conserva[0])

    def test_finish_orders_devuelve_ordenes_bien_formadas(self):
        r1 = smd_2pin("R1", "0R", "+12V", "GND", x=108.0, y=108.0)
        j1 = connector("J1", "PWR", ["+12V", "GND"], mouth=(0, 1), x=118.0, y=120.0)
        layout = layout_of(r1, j1)
        outline = (100.0, 100.0, 130.0, 122.0)
        routed = board_of(
            outline,
            segs=[Seg(net="+12V", layer="F.Cu", a=(108.0, 108.0), b=(118.0, 120.0), width_mm=0.8, length_mm=15.0)],
            vias=[Via(net="+12V", x=114.0, y=114.0, drill_mm=0.4, size_mm=0.8)],
        )
        copper = copper_for(layout, {"+12V": 6.0})
        self.assertIn("+12V", copper.pours)

        orders = finish_orders(layout, routed, copper, outline, clearance=0.2)
        self.assertEqual(orders[-1], {"fill": True})

        pour_order = next(o for o in orders if "zones" in o)
        self.assertEqual(pour_order["zones"][0]["net"], "+12V")
        self.assertTrue(pour_order["zones"][0]["solid"])
        self.assertIn("vias", pour_order)

        silk_order = next(o for o in orders if "refs" in o)
        self.assertEqual({r["id"] for r in silk_order["refs"]}, {r1.id, j1.id})
        for r in silk_order["refs"]:
            self.assertTrue({"id", "x", "y", "size", "width", "rot"} <= set(r))
        self.assertIn("texts", silk_order)
        self.assertEqual(len(silk_order["texts"]), 2)


class OneFaceTests(unittest.TestCase):
    """Una placa casera: todo el cobre en una cara."""

    def layout(self, **kw):
        return layout_of(smd_2pin("R1", "1k", "+12V", "GND", x=108, y=108, **kw), connector("J1", "PWR", ["+12V", "GND"], x=118, y=118))

    def test_copper_goes_under_the_through_hole_parts(self):
        self.assertEqual(orders.one_face(self.layout()), ("B.Cu", ["R1"]))
        self.assertEqual(orders.one_face(self.layout(bottom=True)), ("B.Cu", []))
        self.assertEqual(orders.one_face(layout_of(smd_2pin("R1", "1k", "A", "GND"))), ("F.Cu", []))

    def test_no_track_is_thinner_than_the_acid_allows(self):
        copper = orders.for_home(self.layout(), copper_for(self.layout()))
        self.assertTrue(copper.home)
        self.assertGreaterEqual(min(copper.widths.values()), orders.HOME_TRACK)

    def test_closing_a_face_keeps_the_rest_of_the_board(self):
        text = '(kicad_pcb\n\t(zone (net 1) (layer "F.Cu") (name "a)b"))\n\t(zone (net 1) (layer "B.Cu"))\n)\n'
        shut = orders._closed(text, ["F.Cu"], (0, 0, 10, 10))
        self.assertNotIn("a)b", shut)
        self.assertIn('(zone (net 1) (layer "B.Cu"))', shut)
        self.assertEqual(shut.count("(keepout"), 1)
        self.assertNotIn("keepout", orders._without(shut, lambda z: orders._SHUT in z))

    def test_each_run_on_the_other_face_is_one_bridge(self):
        def seg(net, layer, a, b):
            return Seg(net=net, layer=layer, a=a, b=b, width_mm=0.4, length_mm=1)
        routed = board_of((0, 0, 20, 20), segs=[seg("A", "F.Cu", (1, 1), (2, 1)), seg("A", "F.Cu", (2, 1), (3, 1)),
                                                seg("B", "F.Cu", (5, 5), (6, 5)), seg("B", "B.Cu", (6, 5), (9, 5))])
        self.assertEqual(orders.bridges(routed, "B.Cu"), 2)

    def test_the_end_has_copper_on_that_face_only(self):
        layout = self.layout(bottom=True)
        routed = board_of((100, 100, 130, 122), segs=[Seg(net="+12V", layer="B.Cu", a=(107.2, 108), b=(116.7, 118), width_mm=0.8, length_mm=14)])
        done = finish_orders(layout, routed, orders.for_home(layout, copper_for(layout, {"+12V": 6.0})), (100, 100, 130, 122), clearance=0.2, face="B.Cu")
        zones = [z for o in done for z in o.get("zones", [])]
        self.assertTrue(zones)
        self.assertEqual({tuple(z["layers"]) for z in zones}, {("B.Cu",)})


class StoutTests(unittest.TestCase):
    def test_slivers_get_a_width_that_can_be_made(self):
        def seg(a, b, w):
            return Seg(net="A", layer="F.Cu", a=a, b=b, width_mm=w, length_mm=0.1)
        old = seg((9, 9), (9, 8), 0.1)
        routed = board_of((0, 0, 20, 20), segs=[seg((1, 1), (1.1, 1), 0.01), seg((1.1, 1), (1, 1), 0.03), seg((1.1, 1), (5, 1), 0.3), old])
        orders.stout(routed, 0.2, board_of((0, 0, 20, 20), segs=[seg((9, 9), (9, 8), 0.1)]))
        self.assertEqual([s.width_mm for s in routed.segs], [0.2, 0.3, 0.1])


if __name__ == "__main__":
    unittest.main()
