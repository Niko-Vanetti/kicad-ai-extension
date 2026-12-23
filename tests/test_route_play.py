"""Rutear a la vista en la placa abierta, con el KiCad de mentira (kicad_ai/live/fake.py)."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path

from kicad_ai.live import http
from kicad_ai.live.fake import FakeBoard
from kicad_ai.live.model import APPROVED, DISMISSED, Operation, recommendation_from_dict
from kicad_ai.live.route_play import (BUSY, CONFLICT, DONE, PAUSED, STOPPED, WAITING,
                                      origin_of)
from kicad_ai.live.session import LiveSession
from kicad_ai.route.steps import copper_keys, snapshot_key
from kicad_ai.sim.board import Board

from test_route_steps import ROUTE_3V3, ROUTE_A, ROUTE_SW, VIA_A, pcb, seg


def fake_from_pcb(path: Path) -> FakeBoard:
    """La placa guardada, cargada en el KiCad de mentira."""
    b = Board.from_pcb_file(str(path))
    items: dict[str, dict] = {}
    n = 0

    def add(item):
        nonlocal n
        n += 1
        items[f"00000000-0000-0000-0000-{n:012d}"] = item

    for ref, part in b.parts.items():
        add({"type": "footprint", "ref": ref, "value": part.value, "x_mm": part.x,
             "y_mm": part.y, "rot_deg": 0.0, "layer": part.layer, "locked": False,
             "pads": [{"number": p.pad, "net": p.net, "x_mm": p.x, "y_mm": p.y}
                      for p in b.pads if p.ref == ref]})
    for s in b.segs:
        item = {"type": "arc" if s.mid else "track", "net": s.net, "layer": s.layer,
                "start": list(s.a), "end": list(s.b), "width_mm": s.width_mm}
        if s.mid:
            item["mid"] = list(s.mid)
        add(item)
    for v in b.vias:
        add({"type": "via", "net": v.net, "x_mm": v.x, "y_mm": v.y, "diameter_mm": v.size_mm,
             "drill_mm": v.drill_mm})
    return FakeBoard(items, outline=[(0, 0), (40, 0), (40, 30), (0, 30)])


def fake_copper(board: FakeBoard) -> Counter:
    return Counter(k for k in (snapshot_key(i) for i in board.items.values()) if k)


class RoutePlayTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        if getattr(self, "session", None) and self.session.route:
            self.session.route.stop()
        self._tmp.cleanup()

    def prepare(self, before: str, after: str, group_size: int = 2):
        src = self.dir / "placa.kicad_pcb"
        src.write_text(before, encoding="utf-8")
        dest = self.dir / ".kicad-ai" / "ruteo" / "1"
        dest.mkdir(parents=True)
        proposal = dest / "placa.kicad_pcb"
        proposal.write_text(after, encoding="utf-8")
        (dest / "informe.json").write_text(json.dumps({"origen": str(src)}), encoding="utf-8")
        self.board = fake_from_pcb(src)
        self.session = LiveSession(self.board)
        self.session.refresh()
        player = self.session.load_route(str(proposal), group_size=group_size, delay_s=0.0)
        return player, copper_keys(Board.from_pcb_file(str(proposal)))

    def approve(self, player):
        self.session.approve_plan(player.plan_id)

    def test_origin_from_report(self):
        player, _ = self.prepare(pcb(), pcb(ROUTE_SW))
        self.assertEqual(origin_of(Path(player.plan["ruta"])), self.dir / "placa.kicad_pcb")

    def test_needs_approval_then_routes_everything(self):
        player, target = self.prepare(pcb(), pcb(ROUTE_A + ROUTE_SW + ROUTE_3V3, VIA_A))
        self.assertEqual(player.state, WAITING)
        self.assertFalse(player.start()["ok"])
        self.assertFalse(player.step())
        self.assertEqual(fake_copper(self.board), Counter())
        self.approve(player)
        while player.step():
            pass
        self.assertEqual(player.state, DONE)
        self.assertEqual(fake_copper(self.board), target)
        ai_steps = [m for m in self.board.undo_stack if m.startswith("IA: rutear")]
        self.assertEqual(len(ai_steps), len(player.groups))
        self.assertTrue(ai_steps[0].startswith("IA: rutear /SW"))   # lo delicado primero
        self.assertEqual(self.session.plans[player.plan_id].status, "terminada")

    def test_thread_runs_to_the_end(self):
        player, target = self.prepare(pcb(), pcb(ROUTE_A + ROUTE_SW + ROUTE_3V3, VIA_A))
        self.approve(player)
        self.assertTrue(player.start()["ok"])
        deadline = time.time() + 5
        while player.state != DONE and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(player.state, DONE)
        self.assertEqual(fake_copper(self.board), target)

    def test_back_undoes_last_group_and_replays(self):
        player, target = self.prepare(pcb(), pcb(ROUTE_A + ROUTE_SW + ROUTE_3V3, VIA_A), 1)
        self.approve(player)
        self.assertTrue(player.step())
        self.assertTrue(player.step())
        after_two = fake_copper(self.board)
        result = self.session.route_control("back")
        self.assertTrue(result["ok"], result)
        self.assertEqual(player.state, PAUSED)
        self.assertEqual(player.next, 1)
        self.assertLess(sum(fake_copper(self.board).values()), sum(after_two.values()))
        self.assertTrue(player.step())
        self.assertEqual(fake_copper(self.board), after_two)
        while player.step():
            pass
        self.assertEqual(fake_copper(self.board), target)

    def test_reroute_removes_old_copper(self):
        old = seg((20, 15), (10, 10), "/A")
        player, target = self.prepare(pcb(old + ROUTE_SW), pcb(ROUTE_A + ROUTE_SW, VIA_A))
        self.approve(player)
        self.assertTrue(player.step())
        self.assertNotIn(snapshot_key({"type": "track", "net": "/A", "layer": "F.Cu",
                                       "start": [10, 10], "end": [20, 15], "width_mm": 0.25}),
                         fake_copper(self.board))
        while player.step():
            pass
        self.assertEqual(fake_copper(self.board), target)
        # «Atrás» hasta el principio devuelve la ruta vieja.
        while player.applied:
            self.assertTrue(player.back()["ok"])
        self.assertEqual(fake_copper(self.board),
                         copper_keys(Board.from_pcb_file(str(self.dir / "placa.kicad_pcb"))))

    def test_board_changed_before_start(self):
        old = seg((20, 15), (10, 10), "/A")
        player, _ = self.prepare(pcb(old), pcb(ROUTE_A, VIA_A))
        self.approve(player)
        track = next(i for i, it in self.board.items.items() if it.get("type") == "track")
        self.board.items.pop(track)                  # la persona borra la pista vieja
        self.assertFalse(player.step())
        self.assertEqual(player.state, CONFLICT)
        self.assertIn("/A", player.note)
        self.assertFalse(player.resume()["ok"])

    def test_board_changed_midway(self):
        old = seg((20, 15), (10, 10), "/A")
        player, _ = self.prepare(pcb(old), pcb(ROUTE_A + ROUTE_SW, VIA_A))
        self.approve(player)
        self.assertTrue(player.step())               # /SW primero
        track = next(i for i, it in self.board.items.items()
                     if it.get("type") == "track" and it["net"] == "/A")
        self.board.items.pop(track)
        self.assertFalse(player.step())
        self.assertEqual(player.state, CONFLICT)
        self.assertIn("ruta vieja de /A", player.note)

    def test_busy_waits_without_advancing(self):
        player, target = self.prepare(pcb(), pcb(ROUTE_SW + ROUTE_3V3))
        self.approve(player)
        self.board.busy = True
        self.assertFalse(player.step())
        self.assertEqual(player.state, BUSY)
        self.assertEqual(player.next, 0)
        self.board.busy = False
        while player.step():
            pass
        self.assertEqual(fake_copper(self.board), target)

    def test_stop_keeps_what_is_placed(self):
        player, _ = self.prepare(pcb(), pcb(ROUTE_A + ROUTE_SW + ROUTE_3V3, VIA_A), 1)
        self.approve(player)
        self.assertTrue(player.step())
        placed = fake_copper(self.board)
        self.assertEqual(self.session.route_control("stop")["estado"], STOPPED)
        self.assertEqual(self.session.plans[player.plan_id].status, DISMISSED)
        self.assertFalse(player.start()["ok"])
        self.assertEqual(fake_copper(self.board), placed)
        self.assertTrue(player.back()["ok"])
        self.assertEqual(fake_copper(self.board), Counter())

    def test_route_plan_does_not_cover_other_changes(self):
        player, _ = self.prepare(pcb(), pcb(ROUTE_SW))
        self.approve(player)
        self.assertEqual(self.session.plans[player.plan_id].status, APPROVED)
        rec = recommendation_from_dict({"kind": "via", "title": "Vía", "reason": "Prueba",
                                        "anchor": {"x_mm": 1, "y_mm": 1}})
        ops = [Operation("add_track", {"net": "/A", "layer": "F.Cu", "points": [[0, 0], [1, 1]],
                                       "width_mm": 0.2})]
        self.assertIsNone(self.session.approval_for(rec, ops))

    def test_http_and_state(self):
        src = self.dir / "placa.kicad_pcb"
        player, target = self.prepare(pcb(), pcb(ROUTE_SW + ROUTE_3V3))
        code, body = http.handle_post("/api/live/route/start", {}, self.session)
        self.assertEqual(code, 200)
        self.assertFalse(body["ok"])
        self.assertEqual(body["ruteo"]["estado"], WAITING)
        http.handle_post("/api/live/plan/approve", {"plan_id": player.plan_id}, self.session)
        code, body = http.handle_post("/api/live/route/pause", {}, self.session)
        self.assertEqual(body["ruteo"]["estado"], PAUSED)
        self.assertEqual(self.session.state()["route"]["pasos"], len(player.groups))
        self.assertIn("ruteo_a_la_vista", self.session.context_for_ai())
        # Un segundo ruteo sin terminar el primero no se acepta.
        code, body = http.handle_post("/api/live/route/load",
                                      {"proposal": player.plan["ruta"], "origin": str(src)},
                                      self.session)
        self.assertEqual(code, 400)

    def test_between_groups_only_copper_is_read(self):
        player, target = self.prepare(pcb(), pcb(ROUTE_A + ROUTE_SW + ROUTE_3V3, VIA_A), 1)
        self.approve(player)
        calls = Counter()
        for name in ("snapshot", "copper", "items_by_id"):
            real = getattr(self.board, name)

            def counted(*a, _real=real, _name=name, **k):
                calls[_name] += 1
                return _real(*a, **k)
            setattr(self.board, name, counted)
        while player.step():
            pass
        self.assertEqual(fake_copper(self.board), target)
        self.assertEqual(calls["snapshot"], 0)
        self.assertEqual(calls["copper"], len(player.groups))
        self.assertEqual(calls["items_by_id"], len(player.groups))
        # «Atrás» sigue sabiendo si la persona tocó lo que puso la IA.
        last = player.applied[-1][1]
        action = next(a for a in self.session.actions if a.id == last)
        moved = next(iter(action.after))
        field = "diameter_mm" if self.board.items[moved]["type"] == "via" else "width_mm"
        self.board.items[moved][field] = 1.0
        self.assertFalse(player.back()["ok"])
        self.assertTrue(player.back(force=True)["ok"])

    def test_nothing_is_placed_after_pause_returns(self):
        player, _ = self.prepare(pcb(), pcb(ROUTE_A + ROUTE_SW + ROUTE_3V3, VIA_A), 1)
        self.approve(player)
        real_step = player.step

        def slow_step():                    # abre la rendija entre mirar la pausa y poner
            time.sleep(0.004)
            return real_step()
        player.step = slow_step
        player.resume()
        time.sleep(0.002)                   # el hilo ya miró la pausa y va a poner un grupo
        player.pause()
        done = player.next
        time.sleep(0.02)
        self.assertEqual(player.next, done)
        self.assertEqual(player.state, PAUSED)

    def test_fake_board_arc(self):
        board = FakeBoard()
        created, _b, _m = board.apply([Operation("add_arc", {
            "net": "/A", "layer": "F.Cu", "start": [0, 0], "mid": [1, 1], "end": [2, 0],
            "width_mm": 0.2})], "arco")
        self.assertEqual(board.items[created[0]]["mid"], [1, 1])


if __name__ == "__main__":
    unittest.main()
