"""Lista ordenada de pistas y vías a partir de la copia ruteada (kicad_ai/route/steps.py)."""

from __future__ import annotations

import os
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from kicad_ai.route.steps import (POWER, SENSITIVE, SIGNAL, copper_keys, net_priority,
                                  route_plan, snapshot_key)
from kicad_ai.sim.board import Board


def pcb(segments: str = "", vias: str = "") -> str:
    """Dos resistencias en /A (R1.1 a 10,10; R2.1 a 20,15), un regulador con su
    conmutación en /SW y un pad de +3V3."""
    def fp(ref, x, y, pads):
        body = "".join(f'(pad "{n}" smd rect (at {px} {py}) (size 0.6 0.6) (layers "F.Cu") '
                       f'(net "{net}"))' for n, px, py, net in pads)
        return (f'(footprint "R" (layer "F.Cu") (at {x} {y}) '
                f'(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS")) {body})')
    parts = "\n".join([
        fp("R1", 10, 10, [("1", 0, 0, "/A"), ("2", 1, 0, "+3V3")]),
        fp("R2", 20, 15, [("1", 0, 0, "/A"), ("2", 1, 0, "/SW")]),
        fp("U1", 30, 10, [("1", 0, 0, "/SW"), ("2", 0, 2, "+3V3")]),
    ])
    return f"""(kicad_pcb (version 20250901) (generator "pcbnew")
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))
  {parts}
  {segments}
  {vias}
)
"""


def seg(a, b, net, layer="F.Cu", w=0.25):
    return (f'(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {w}) '
            f'(layer "{layer}") (net "{net}"))\n')


def via(x, y, net):
    return f'(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "{net}"))\n'


# Ruta de /A: R2.1 -> esquina -> vía -> por abajo hasta R1.1. Está escrita en el
# archivo de atrás hacia adelante a propósito: el orden debe salir de los pads.
ROUTE_A = (seg((14, 12), (10, 10), "/A", "B.Cu") + seg((15, 12), (14, 12), "/A", "B.Cu")
           + seg((20, 15), (17, 15), "/A") + seg((17, 15), (15, 13), "/A"))
VIA_A = via(15, 13, "/A") + via(15, 12, "/A")
ROUTE_SW = seg((21, 15), (30, 10), "/SW", w=0.5)
ROUTE_3V3 = seg((11, 10), (30, 12), "+3V3", w=0.5)


def apply_plan(before: Board, plan: dict) -> Counter:
    """Hace a mano lo que haría la sesión en vivo con cada operación."""
    cu = copper_keys(before)
    for group in plan["grupos"]:
        for op in group["ops"]:
            a = op["args"]
            if op["op"] == "delete_copper":
                for item in a["items"]:
                    key = snapshot_key(item)
                    assert cu[key] > 0, key
                    cu[key] -= 1
            elif op["op"] == "add_track":
                for p0, p1 in zip(a["points"], a["points"][1:]):
                    cu[snapshot_key({"type": "track", "net": a["net"], "layer": a["layer"],
                                     "start": p0, "end": p1, "width_mm": a["width_mm"]})] += 1
            elif op["op"] == "add_arc":
                cu[snapshot_key({"type": "arc", **a})] += 1
            elif op["op"] == "add_via":
                cu[snapshot_key({"type": "via", **a})] += 1
    return +cu


class RouteStepsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def files(self, before: str, after: str) -> tuple[Path, Path]:
        b, a = self.dir / "antes.kicad_pcb", self.dir / "despues.kicad_pcb"
        b.write_text(before, encoding="utf-8")
        a.write_text(after, encoding="utf-8")
        return b, a

    def test_priority_names(self):
        self.assertEqual(net_priority("/SW", 0.2), SENSITIVE)
        self.assertEqual(net_priority("+3V3", 0.2), POWER)
        self.assertEqual(net_priority("/DATA", 0.5), POWER)     # ancho de potencia
        self.assertEqual(net_priority("/DATA", 0.2), SIGNAL)

    def test_complete_routes_in_order(self):
        b, a = self.files(pcb(), pcb(ROUTE_A + ROUTE_SW + ROUTE_3V3, VIA_A))
        plan = route_plan(str(b), str(a))
        self.assertEqual([r["red"] for r in plan["redes"]], ["/SW", "+3V3", "/A"])
        self.assertEqual(apply_plan(Board.from_pcb_file(str(b)), plan),
                         copper_keys(Board.from_pcb_file(str(a))))
        ops = [op for g in plan["grupos"] if g["red"] == "/A" for op in g["ops"]]
        # Desde el pad: primero la pista de arriba (dos tramos juntos), luego vías y abajo.
        self.assertEqual(ops[0]["op"], "add_track")
        first = ops[0]["args"]["points"]
        self.assertIn([10.0, 10.0], [first[0], first[-1]])
        self.assertTrue(all(op["op"] != "delete_copper" for op in ops))
        self.assertEqual(sum(1 for op in ops if op["op"] == "add_via"), 2)
        top = [op for op in ops if op["op"] == "add_track" and op["args"]["layer"] == "F.Cu"]
        self.assertEqual(len(top), 1)
        self.assertEqual(len(top[0]["args"]["points"]), 3)
        # Cada operación sale de algo ya puesto o de un pad.
        reached = {(10.0, 10.0), (20.0, 15.0)}
        for op in ops:
            pts = ([tuple(p) for p in op["args"]["points"]] if op["op"] == "add_track"
                   else [(op["args"]["x_mm"], op["args"]["y_mm"])])
            self.assertTrue(set(pts) & reached, op)
            reached.update(pts)

    def test_reroute_removes_old_first(self):
        old = seg((20, 15), (10, 10), "/A")
        b, a = self.files(pcb(old + ROUTE_SW), pcb(ROUTE_A + ROUTE_SW, VIA_A))
        plan = route_plan(str(b), str(a))
        self.assertEqual([r["red"] for r in plan["redes"]], ["/A"])
        self.assertEqual(plan["grupos"][0]["ops"][0]["op"], "delete_copper")
        gone = plan["grupos"][0]["ops"][0]["args"]["items"]
        self.assertEqual(gone, [{"type": "track", "net": "/A", "layer": "F.Cu",
                                 "start": [10.0, 10.0], "end": [20.0, 15.0], "width_mm": 0.25}])
        self.assertEqual(apply_plan(Board.from_pcb_file(str(b)), plan),
                         copper_keys(Board.from_pcb_file(str(a))))

    def test_groups_are_small_and_single_net(self):
        b, a = self.files(pcb(), pcb(ROUTE_A + ROUTE_SW + ROUTE_3V3, VIA_A))
        plan = route_plan(str(b), str(a), group_size=1)
        self.assertTrue(all(len(g["ops"]) == 1 for g in plan["grupos"]))
        self.assertTrue(all(len({op["args"].get("net") for op in g["ops"]}) == 1
                            for g in plan["grupos"]))
        self.assertIn("(1/", plan["grupos"][2]["titulo"])

    def test_nothing_changes(self):
        b, a = self.files(pcb(ROUTE_SW), pcb(ROUTE_SW))
        plan = route_plan(str(b), str(a))
        self.assertEqual(plan["grupos"], [])

    @unittest.skipUnless((Path(os.environ.get("KICAD_DEMOS", "/nonexistent"))
                          / "multichannel/multichannel_mixer.kicad_pcb").is_file(),
                         "sin las placas de ejemplo de KiCad (KICAD_DEMOS)")
    def test_kicad_demo_unrouted_to_routed(self):
        d = Path(os.environ["KICAD_DEMOS"]) / "multichannel"
        b, a = d / "multichannel_mixer-unrouted.kicad_pcb", d / "multichannel_mixer.kicad_pcb"
        plan = route_plan(str(b), str(a))
        self.assertEqual(apply_plan(Board.from_pcb_file(str(b)), plan),
                         copper_keys(Board.from_pcb_file(str(a))))


if __name__ == "__main__":
    unittest.main()
