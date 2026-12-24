"""Pruebas de la edición en vivo con una placa en memoria (sin KiCad).

Ejecutar desde la carpeta del plugin:  python -m unittest discover tests
Lo que necesita KiCad 10 abierto (kipy_board.py) no se prueba aquí.
"""

from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai import server  # noqa: E402
from kicad_ai.activity import summarize  # noqa: E402
from kicad_ai.agent import ChatController  # noqa: E402
from kicad_ai.live import http as live_http  # noqa: E402
from kicad_ai.live.fake import demo_board, seed_demo  # noqa: E402
from kicad_ai.live.model import (APPLIED, APPROVED, CONFLICT, NEEDS_SCHEMATIC,  # noqa: E402
                                 UNDONE, from_esd_result)
from kicad_ai.live.overlay import primitives_for  # noqa: E402
from kicad_ai.live.session import LiveSession, NotApproved  # noqa: E402
from kicad_ai.tools import build_tools  # noqa: E402


def cap_rec(**extra):
    rec = {"kind": "capacitor", "severity": "critical",
           "title": "Condensador de entrada junto a U1", "reason": "Pico de corriente.",
           "anchor": {"x_mm": 27.5, "y_mm": 26.0, "net": "VBUS", "to_net": "GND",
                      "near_ref": "U1", "near_pad": "1"},
           "part": {"value": "10uF", "symbol_lib_id": "Device:C"}}
    rec.update(extra)
    return rec


def ref_xy(board, ref):
    item = next(i for i in board.items.values() if i.get("ref") == ref)
    return item["x_mm"], item["y_mm"]


class LiveSessionTests(unittest.TestCase):
    def setUp(self):
        self.board = demo_board()
        self.s = LiveSession(self.board)
        self.s.refresh()

    def test_user_and_ai_changes_are_told_apart(self):
        self.board.user_move("U2", 56, 26)
        events = self.s.refresh()
        self.assertEqual([(e.origin, e.kind, e.label.split()[0]) for e in events],
                         [("persona", "modificado", "U2")])
        rec = self.s.add_recommendation(cap_rec())
        self.s.approve(rec.id)
        self.s.apply(rec.id)
        ctx = self.s.context_for_ai()
        self.assertTrue(any(line.startswith("La persona cambió U2") for line in
                            ctx["ultimos_cambios"]))
        self.assertTrue(any(line.startswith("Tú cambiaste C5") for line in
                            ctx["ultimos_cambios"]))
        # Las marcas de la IA no cuentan como cambios de nadie
        self.assertFalse(any("shape" in line or "grupo" in line for line in
                             ctx["ultimos_cambios"]))

    def test_recommend_approve_apply_undo(self):
        rec = self.s.add_recommendation(cap_rec())
        self.assertEqual(len(self.board.markers), 1)        # crítica: marcador DRC nativo
        with self.assertRaises(NotApproved):
            self.s.apply(rec.id)
        self.assertEqual(ref_xy(self.board, "C5"), (80, 60))  # nada cambió sin aprobación
        self.s.approve(rec.id)
        result = self.s.apply(rec.id)
        self.assertTrue(result["ok"], result)
        self.assertEqual(rec.status, APPLIED)
        x, y = ref_xy(self.board, "C5")
        self.assertLess(abs(x - 27.5) + abs(y - 26.0), 6)    # cerca del punto marcado
        self.assertEqual(len(self.board.markers), 0)        # el marcador se quita al aplicar
        commits = [m for m in self.board.undo_stack if m.startswith("IA:")]
        self.assertEqual(len(commits), 1)                   # un solo Ctrl+Z
        undo = self.s.undo(result["cambio"])
        self.assertTrue(undo["ok"], undo)
        self.assertEqual(ref_xy(self.board, "C5"), (80, 60))
        self.assertEqual(rec.status, UNDONE)

    def test_undo_refuses_when_person_touched_it_after(self):
        rec = self.s.add_recommendation(cap_rec())
        self.s.approve(rec.id)
        change = self.s.apply(rec.id)["cambio"]
        self.board.user_move("C5", 26, 30)
        self.s.refresh()
        self.assertFalse(self.s.undo(change)["ok"])
        self.assertEqual(ref_xy(self.board, "C5"), (26, 30))
        self.assertTrue(self.s.undo(change, force=True)["ok"])

    def test_conflict_when_board_changed_since_recommendation(self):
        rec = self.s.add_recommendation(cap_rec())
        self.board.user_move("U1", 32, 30)
        self.s.refresh()
        self.assertEqual(rec.status, CONFLICT)
        self.s.approve(rec.id)          # la persona la vuelve a aprobar viendo la placa nueva
        self.assertEqual(rec.status, APPROVED)
        self.assertTrue(self.s.apply(rec.id)["ok"])

    def test_part_missing_waits_for_schematic_then_places_itself(self):
        rec = self.s.add_recommendation(cap_rec(
            title="TVS en la entrada USB", kind="tvs",
            anchor={"x_mm": 12, "y_mm": 27, "net": "VBUS", "near_ref": "J1"},
            part={"value": "SMF5.0A", "symbol_lib_id": "Device:D_TVS"}))
        self.s.approve(rec.id)
        result = self.s.apply(rec.id)
        self.assertEqual(result["estado"], NEEDS_SCHEMATIC)
        self.assertIn("Device:D_TVS", json.dumps(result["esquematico"]))
        # La persona añade el símbolo y pulsa F8: la huella llega fuera de la placa
        self.board.user_add_footprint({
            "type": "footprint", "ref": "D1", "value": "SMF5.0A", "x_mm": 90, "y_mm": 70,
            "rot_deg": 0.0, "layer": "F.Cu", "bbox_mm": [89, 69.5, 91, 70.5],
            "pads": [{"number": "1", "net": "VBUS", "x_mm": 89, "y_mm": 70},
                     {"number": "2", "net": "GND", "x_mm": 91, "y_mm": 70}]})
        self.s.refresh()
        self.assertEqual(rec.status, APPLIED)
        x, y = ref_xy(self.board, "D1")
        self.assertLess(abs(x - 12) + abs(y - 27), 6)

    def test_plan_covers_only_what_it_names(self):
        rec = self.s.add_recommendation(cap_rec())
        plan = self.s.propose_plan("Colocar la alimentación", ["Mover C5 junto a U1"],
                                   ["move_footprint"], ["C5"])
        with self.assertRaises(NotApproved):
            self.s.apply(rec.id)        # plan propuesto, todavía no aprobado
        self.s.approve_plan(plan.id)
        result = self.s.apply(rec.id)
        self.assertEqual(result["autorizado_por"], plan.id)
        other = self.s.add_recommendation(cap_rec(target_ref="U2", kind="move",
                                                  title="Mover U2"))
        with self.assertRaises(NotApproved):
            self.s.apply(other.id)      # U2 no está en el plan

    def test_busy_kicad_is_not_an_error(self):
        self.board.busy = True
        self.assertEqual(self.s.refresh(), [])
        self.assertTrue(self.s.busy)
        self.board.busy = False
        self.s.refresh()
        self.assertFalse(self.s.busy)

    def test_failed_commit_leaves_board_untouched(self):
        rec = self.s.add_recommendation(cap_rec())
        self.s.approve(rec.id)
        self.board.fail_next = True
        result = self.s.apply(rec.id)
        self.assertFalse(result["ok"])
        self.assertEqual(ref_xy(self.board, "C5"), (80, 60))
        self.assertEqual(rec.status, APPROVED)      # se puede reintentar

    def test_marks_are_drawn_and_cleared(self):
        self.s.add_recommendation(cap_rec(severity="warning"))
        self.s.set_marks([{"x_mm": 30, "y_mm": 24, "text": "VBUS 4,62 V"}])
        groups = [i for i in self.board.items.values() if i.get("type") == "group"]
        self.assertEqual(len(groups), 1)
        texts = [i.get("text") for i in self.board.items.values() if i.get("type") == "text"]
        self.assertIn("VBUS 4,62 V", texts)
        self.s.clear_marks()
        self.assertFalse([i for i in self.board.items.values()
                          if i.get("type") in ("group", "shape", "text")])


class AdapterTests(unittest.TestCase):
    def test_esd_result_becomes_tvs_recommendation(self):
        result = {"entry": "J1 (VBUS)", "victim": "U1", "kv": 8,
                  "without_tvs": {"ok": False, "pin_peak_a": 22.0},
                  "recommendation": {"xy_mm": [12.0, 27.0], "position_mm_from_entry": 4,
                                     "tvs": "SMF5.0A", "part": "TVS unidireccional 5 V",
                                     "protected": True, "pin_peak_a": 0.8}}
        rec = from_esd_result(result)
        self.assertEqual(rec.kind, "tvs")
        self.assertEqual((rec.anchor.x_mm, rec.anchor.y_mm), (12.0, 27.0))

    def test_overlay_primitives(self):
        s = LiveSession(demo_board())
        s.refresh()
        rec = s.add_recommendation(cap_rec())
        prims = primitives_for([rec], s._pad_xy, "Cmts.User", [])
        shapes = {p.shape for p in prims}
        self.assertTrue({"circle", "text"} <= shapes)
        self.assertTrue(all(p.layer == "Cmts.User" for p in prims))


class ToolAndHttpTests(unittest.TestCase):
    def test_ai_tools_cannot_approve(self):
        s = LiveSession(demo_board())
        specs, execute = build_tools(object(), lambda: s)
        names = {spec.name for spec in specs}
        self.assertIn("live_recommend", names)
        self.assertFalse([n for n in names if "approve" in n or "aprobar" in n])
        rec = execute("live_recommend", cap_rec())
        out = execute("live_apply", {"id": rec["id"]})
        self.assertEqual(out["estado"], "espera_aprobacion")

    def test_http_routes(self):
        s = LiveSession(demo_board())
        seed_demo(s)
        code, state = live_http.handle_get("/api/live/state", s)
        self.assertEqual(code, 200)
        self.assertEqual(len(state["recommendations"]), 2)
        rec_id = state["recommendations"][0]["id"]
        code, out = live_http.handle_post("/api/live/approve", {"id": rec_id, "apply": True}, s)
        self.assertTrue(out["ok"], out)
        code, out = live_http.handle_post("/api/live/undo", {"action_id": out["cambio"]}, s)
        self.assertTrue(out["ok"])
        self.assertEqual(live_http.handle_post("/api/live/approve", {"id": "R999"}, s)[0], 404)

    def test_chat_message_carries_live_context(self):
        board = demo_board()
        s = LiveSession(board)
        s.refresh()
        board.selection = [next(i for i, it in board.items.items() if it.get("ref") == "U1")]
        board.user_move("C5", 20, 20)
        s.refresh()
        text = ChatController(bridge=object(), live=s)._with_live_context("¿voy bien?")
        self.assertIn("[Contexto en vivo de KiCad]", text)
        self.assertIn("U1", text)
        self.assertIn("La persona cambió C5", text)

    def test_no_board_open_is_an_answer_not_a_failure(self):
        """Con solo el esquema abierto nadie atiende la placa: la IA lo sabe y sigue."""
        from kipy.errors import ApiError

        from kicad_ai.kicad_bridge import KiCadBridge
        from kicad_ai.live.kipy_board import KipyBoard

        class OnlySchematic:
            def get_board(self):
                raise ApiError("KiCad returned error: no handler available for request of type "
                               "kiapi.common.commands.GetOpenDocuments")

        with mock.patch("kipy.KiCad") as kicad:
            kicad.return_value.get_version.side_effect = ApiError("no handler available: GetVersion")
            kicad.return_value.ping.side_effect = ApiError("no handler available: Ping")
            fresh = ChatController(bridge=KiCadBridge(), live=LiveSession(KipyBoard()))
            for name in ("live_context", "kicad_board_summary"):
                self.assertIn("la placa no está abierta",
                              summarize(name, {}, fresh._execute(name, {})))

            # La IA adivina la ruta de una placa que aún no se ha hecho.
            for name in ("audit_board", "layout_check"):
                missing = fresh._execute(name, {"pcb_path": "C:/nada/nada.kicad_pcb"})
                self.assertEqual(summarize(name, {}, missing), "todavía no hay placa")
            with self.assertRaises(FileNotFoundError):
                fresh._execute("sim_load_schematic", {"path": "C:/nada/nada.kicad_sch"})

        bridge, board = KiCadBridge(), KipyBoard()
        bridge._kicad = board._kicad = OnlySchematic()
        controller = ChatController(bridge=bridge, live=LiveSession(board))
        for name in ("kicad_board_summary", "live_context", "kicad_list_nets", "audit_board"):
            controller.narrator.begin()
            controller.narrator.follow({"type": "tool_call", "name": name, "input": {}})
            result = controller._execute(name, {})
            step = controller.narrator.follow({"type": "tool_result", "name": name, "ok": True})
            self.assertEqual(step["summary"], "la placa no está abierta", name)
            self.assertNotIn("handler", json.dumps(result, ensure_ascii=False))

    def test_server_live_page_needs_token(self):
        s = LiveSession(demo_board())
        controller = ChatController(bridge=object(), live=s)
        httpd, url = server.create_server(controller=controller)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(httpd.shutdown)
        base, token = url.split("/?t=")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(base + "/live?t=mal")
        self.assertEqual(ctx.exception.code, 403)
        with urllib.request.urlopen(f"{base}/live?t={token}") as r:
            self.assertIn(b"copiloto", r.read().lower())
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(base + "/api/live/state")
        self.assertEqual(ctx.exception.code, 403)
        req = urllib.request.Request(base + "/api/live/state",
                                     headers={"X-Session-Token": token})
        with urllib.request.urlopen(req) as r:
            self.assertIn("recommendations", json.load(r))


if __name__ == "__main__":
    unittest.main()
