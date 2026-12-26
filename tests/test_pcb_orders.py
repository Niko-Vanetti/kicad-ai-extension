"""Órdenes al editor de placas: pares diferenciales, place_orders y finish_orders."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.pcb.copper import copper_for  # noqa: E402
from kicad_ai.pcb.orders import finish_orders, pairs_of, place_orders  # noqa: E402
from kicad_ai.pcb.place import Plan  # noqa: E402
from kicad_ai.sim.board import Seg, Via  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
