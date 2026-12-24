"""Botones de «rutear a la vista» en ui/live.html y sus rutas HTTP."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from kicad_ai import server
from kicad_ai.agent import ChatController
from kicad_ai.live.route_play import DONE, PAUSED, RUNNING, WAITING
from kicad_ai.live.session import LiveSession

from test_route_play import fake_from_pcb
from test_route_steps import ROUTE_3V3, ROUTE_A, ROUTE_SW, VIA_A, pcb

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


class RouteUiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        src = self.dir / "placa.kicad_pcb"
        src.write_text(pcb(), encoding="utf-8")
        dest = self.dir / "ruteo"
        dest.mkdir()
        self.proposal = dest / "placa.kicad_pcb"
        self.proposal.write_text(pcb(ROUTE_A + ROUTE_SW + ROUTE_3V3, VIA_A), encoding="utf-8")
        (dest / "informe.json").write_text(json.dumps({"origen": str(src)}), encoding="utf-8")
        self.board = fake_from_pcb(src)
        self.session = LiveSession(self.board)
        self.session.refresh()

    def tearDown(self):
        if self.session.route:
            self.session.route.stop()
        self._tmp.cleanup()

    def load(self):
        return self.session.load_route(str(self.proposal), group_size=2, delay_s=0.0)

    # ---- rutas HTTP, con el servidor de verdad ----------------------------

    def serve(self):
        controller = ChatController(bridge=object(), live=self.session)
        httpd, url = server.create_server(controller=controller)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(httpd.shutdown)
        base, token = url.split("/?t=")

        def post(path, body=None, tok=token):
            req = urllib.request.Request(base + path, data=json.dumps(body or {}).encode(),
                                         headers={"X-Session-Token": tok,
                                                  "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as exc:
                return exc.code, json.load(exc)
        return post

    def test_http_routes_drive_the_route(self):
        post = self.serve()
        code, out = post("/api/live/route/start")
        self.assertEqual(code, 200)
        self.assertEqual(out["motivo"], "No hay ningún ruteo a la vista preparado.")
        code, out = post("/api/live/route/load", {"proposal": str(self.proposal), "group_size": 2})
        self.assertEqual((code, out["estado"]), (200, WAITING))
        player = self.session.route
        self.assertFalse(post("/api/live/route/start")[1]["ok"])        # sin aprobar
        self.assertEqual(post("/api/live/plan/approve", {"plan_id": player.plan_id})[0], 200)
        player.delay_s = 0.2
        self.assertTrue(post("/api/live/route/start")[1]["ok"])
        deadline = time.time() + 5
        while player.next < 1 and time.time() < deadline:     # al menos un grupo puesto
            time.sleep(0.01)
        self.assertEqual(post("/api/live/route/pause")[1]["ruteo"]["estado"], PAUSED)
        done = player.next
        self.assertGreater(done, 0)
        out = post("/api/live/route/back")[1]
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["ruteo"]["hechos"], done - 1)
        self.assertTrue(post("/api/live/route/resume")[1]["ok"])
        self.assertEqual(post("/api/live/route/stop")[1]["ruteo"]["estado"], "detenida")
        self.assertEqual(post("/api/live/route/volar")[0], 400)
        self.assertEqual(post("/api/live/route/stop", tok="mal")[0], 403)

    # ---- la ventana, con un DOM de mentira en Node --------------------------

    def page(self, state: dict, after: list[dict] | None = None, press: list[str] | None = None):
        data = self.dir / "estado.json"
        data.write_text(json.dumps({"state": state, "after": after or [], "press": press or []},
                                   default=str), encoding="utf-8")
        out = subprocess.run([NODE, str(ROOT / "tests" / "ui_live_harness.js"),
                              str(ROOT / "ui" / "live.html"), str(data)],
                             capture_output=True, encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    @unittest.skipUnless(NODE, "hace falta Node para probar la ventana")
    def test_buttons_follow_the_state(self):
        self.assertTrue(self.page(self.session.state())["cards"][0]["hidden"])
        player = self.load()
        waiting = self.session.state()
        got = self.page(waiting, press=["Aprobar y empezar"])
        first = got["cards"][0]
        self.assertFalse(first["hidden"])
        self.assertEqual(first["buttons"], ["Aprobar y empezar"])
        self.assertEqual(first["planCards"], 0)          # el plan del ruteo no se repite abajo
        self.assertIn("/SW", first["text"])
        self.assertEqual([c["path"] for c in got["calls"]],
                         ["/api/live/plan/approve", "/api/live/route/start"])
        self.assertEqual(got["calls"][0]["body"], {"plan_id": player.plan_id})

        self.session.approve_plan(player.plan_id)
        self.assertEqual(self.page(self.session.state())["cards"][0]["buttons"], ["Empezar"])

        self.assertTrue(player.step())
        player.state = RUNNING
        running = self.session.state()
        player.state = PAUSED
        paused = self.session.state()
        player.state = DONE
        done = self.session.state()
        got = self.page(running, after=[paused, running, paused],
                        press=["Pausa", "Seguir", "Atrás"])
        buttons = [c.get("buttons") for c in got["cards"]]
        self.assertEqual(buttons[0], ["Pausa", "Parar", "Atrás"])
        self.assertEqual(buttons[1], ["Seguir", "Parar", "Atrás"])
        self.assertEqual(buttons[2], ["Pausa", "Parar", "Atrás"])
        self.assertEqual([c["path"] for c in got["calls"]],
                         ["/api/live/route/pause", "/api/live/route/resume",
                          "/api/live/route/back"])
        self.assertIn("Paso 1 de", got["cards"][0]["text"])
        got = self.page(done, press=["Atrás"])
        self.assertEqual(got["cards"][0]["buttons"], ["Atrás"])
        got = self.page(running, press=["Parar"])
        self.assertEqual(got["calls"], [{"path": "/api/live/route/stop", "body": {}}])


if __name__ == "__main__":
    unittest.main()
