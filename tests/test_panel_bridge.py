"""Pruebas del puente entre el panel nativo de KiCad AI y el motor."""

from __future__ import annotations

import atexit
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai.panel_bridge import PanelBridge, serve  # noqa: E402
from providers import ProviderError  # noqa: E402


os.environ["KICAD_AI_REGISTRO"] = tempfile.mkdtemp(prefix="kicad_ai_reg_")
atexit.register(shutil.rmtree, os.environ["KICAD_AI_REGISTRO"], ignore_errors=True)


class FakeController:
    def __init__(self, events=None, fail=None):
        self.provider_id = None
        self.configured = None
        self.events = events or [{"type": "text", "text": "Hola"}, {"type": "done"}]
        self.fail = fail
        self.resets = 0

    def configure(self, provider, model=None, api_key=None):
        if provider == "nadie":
            raise ProviderError("Proveedor desconocido: nadie")
        self.provider_id = provider
        self.configured = (provider, model, api_key)

    def set_open_files(self, board="", schematic=""):
        self.open_files = (board, schematic)

    def send(self, text):
        if self.fail:
            raise self.fail
        for event in self.events:
            yield event

    def reset(self):
        self.resets += 1


def run(requests, controller=None):
    out = io.StringIO()
    holder = {}

    def factory(write):
        bridge = PanelBridge(write, controller=controller or FakeController(),
                             kicad_status=lambda: {"connected": False, "detail": "sin KiCad"})
        holder["bridge"] = bridge
        return bridge

    class Lines:
        """Espera a que termine cada envío antes de leer la siguiente línea,
        para que el orden de la salida sea fijo en la prueba."""

        def __iter__(self):
            for request in requests:
                if "bridge" in holder:
                    holder["bridge"].wait(5)
                yield request if isinstance(request, str) else json.dumps(request)
            if "bridge" in holder:
                holder["bridge"].wait(5)

    serve(Lines(), out, bridge_factory=factory)
    return [json.loads(line) for line in out.getvalue().splitlines()]


class PanelBridgeTests(unittest.TestCase):
    def test_the_model_draws_through_the_panel(self):
        """La herramienta pide un cambio, el panel contesta y la herramienta sigue."""
        from kicad_ai.draw.link import EditorLink
        controller = FakeController()
        controller.editor = EditorLink()
        got = []

        def send(text):
            got.append(controller.editor.do("undo", steps=1))
            yield {"type": "text", "text": "listo"}
        controller.send = send
        events = []

        def write(event):
            events.append(event)
            if event["type"] == "canvas":
                bridge.handle({"cmd": "canvas_result", "call": event["call"],
                               "result": {"ok": True, "undone": 1}})
        bridge = PanelBridge(write, controller=controller)
        bridge.handle({"id": 4, "cmd": "send", "text": "deshaz", "canvas": True})
        bridge.wait(5)
        self.assertEqual(got, [{"ok": True, "undone": 1}])
        self.assertEqual([e["type"] for e in events], ["canvas", "text", "done"])
        self.assertEqual({k: v for k, v in events[0]["order"].items() if k != "fresh"}, {"op": "undo", "editor": "eeschema", "steps": 1})
        self.assertGreaterEqual(events[0]["order"]["fresh"], 0)     # la primera orden de la respuesta lo dice

    def _stopped_chat(self, session, wait):
        """Un chat real parado cuando `wait` dice que ya está a medias. Devuelve lo que salió."""
        from kicad_ai.agent import ChatController
        controller = ChatController(bridge=object())
        controller._session = session(controller)
        events = []
        bridge = PanelBridge(events.append, controller=controller)
        bridge.handle({"id": 1, "cmd": "send", "text": "dibuja", "canvas": True})
        worker = bridge._worker
        self.assertTrue(wait.wait(5))
        bridge.handle({"id": 2, "cmd": "stop"})
        return bridge, controller, worker, events

    def test_stop_ends_at_once_and_the_chat_goes_on(self):
        """Parar no espera a la red, no deja llamadas sin resultado y se puede seguir hablando."""
        from providers.openai_compat import OpenAICompatSession
        asked, net, sent = threading.Event(), threading.Event(), []

        def transport(_url, _key, payload):
            sent.append(json.loads(json.dumps(payload["messages"])))
            if len(sent) == 1:
                return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "a", "function": {"name": "nada", "arguments": "{}"}}]}}]}
            if len(sent) == 2:
                asked.set()
                net.wait(5)
                return {"choices": [{"message": {"role": "assistant", "content": "tarde"}}]}
            return {"choices": [{"message": {"role": "assistant", "content": "sigo"}}]}

        bridge, controller, worker, events = self._stopped_chat(
            lambda c: OpenAICompatSession("s", [], c._execute, "http://x", "m", transport=transport),
            asked)
        self.assertEqual([(e["id"], e["type"]) for e in events[-2:]], [(1, "done"), (2, "ok")])
        bridge.handle({"id": 3, "cmd": "send", "text": "otra cosa"})
        bridge.wait(5)
        net.set()
        worker.join(5)
        self.assertEqual([e["type"] for e in events if e["id"] == 1].count("done"), 1)
        self.assertNotIn("tarde", str(events))
        self.assertEqual([e.get("text") for e in events if e["id"] == 3], ["sigo", None])
        self.assertEqual([m["role"] for m in sent[2]], ["system", "user", "assistant", "tool", "user"])
        self.assertIn("otra cosa", sent[2][-1]["content"])

    def test_stop_while_drawing_answers_the_open_call(self):
        """Parada a mitad de una orden al editor: nada más se dibuja y la llamada queda contestada."""
        from providers.base import ToolSpec
        from providers.openai_compat import OpenAICompatSession
        drawing, calls = threading.Event(), {"id": "a", "function": {"name": "sch_x", "arguments": "{}"}}

        def make(c):
            def tool(_name, _args):
                drawing.set()
                return c.editor.do("symbol", lib="Device:R")
            c._run = tool
            return OpenAICompatSession(
                "s", [ToolSpec("sch_x", "")], c._execute, "http://x", "m",
                transport=lambda *_: {"choices": [{"message": {
                    "role": "assistant", "content": None, "tool_calls": [calls]}}]})
        bridge, controller, worker, events = self._stopped_chat(make, drawing)
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertLessEqual(sum(e["type"] == "canvas" for e in events), 1)
        last = controller._session._messages[-1]
        self.assertEqual((last["role"], last["tool_call_id"]), ("tool", "a"))
        self.assertIn("STOPPED", last["content"])

    def test_interrupting_a_step_lets_it_finish(self):
        """«Enviar ahora» con una herramienta en marcha: acaba, su resultado queda y no se pide más."""
        from providers.base import ToolSpec
        from providers.openai_compat import OpenAICompatSession
        working, finish, sent = threading.Event(), threading.Event(), []

        def transport(_url, _key, payload):
            sent.append(json.loads(json.dumps(payload["messages"])))
            if len(sent) == 1:
                return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                    {"id": i, "function": {"name": "sch_x", "arguments": "{}"}} for i in "ab"]}}]}
            return {"choices": [{"message": {"role": "assistant", "content": "sigo"}}]}

        def make(c):
            def tool(_name, _args):
                working.set()
                finish.wait(5)
                return {"dibujado": True}
            c._run = tool
            return OpenAICompatSession("s", [ToolSpec("sch_x", "")], c._execute, "http://x", "m",
                                       transport=transport)
        from kicad_ai.agent import ChatController
        controller = ChatController(bridge=object())
        controller._session = make(controller)
        events, ended = [], threading.Event()

        def write(event):
            events.append(event)
            if event["type"] == "done" and event["id"] == 1:    # como el panel: envía en el acto
                bridge.handle({"id": 3, "cmd": "send", "text": "el motor es de 12 V"})
            if event["type"] == "done" and event["id"] == 3:
                ended.set()
        bridge = PanelBridge(write, controller=controller)
        bridge._turn_lock = threading.RLock()       # aquí contesta el mismo hilo que escribe
        bridge.handle({"id": 1, "cmd": "send", "text": "dibuja"})
        self.assertTrue(working.wait(5))
        bridge.handle({"id": 2, "cmd": "interrupt"})
        self.assertNotIn("done", [e["type"] for e in events])
        finish.set()
        self.assertTrue(ended.wait(5))
        self.assertEqual([e["ok"] for e in events if e["type"] == "tool_result"], [True, True])
        self.assertNotIn("error", [e["type"] for e in events])
        self.assertNotIn("round", [e["type"] for e in events])
        self.assertEqual(len(sent), 2)
        self.assertEqual([m["role"] for m in sent[1]],
                         ["system", "user", "assistant", "tool", "tool", "user"])
        self.assertNotIn("STOPPED", str(sent[1]))
        self.assertIn("mientras trabajabas", sent[1][-1]["content"])
        self.assertIn("12 V", sent[1][-1]["content"])

    def test_interrupting_a_thought_is_immediate(self):
        from providers.openai_compat import OpenAICompatSession
        asked, net, sent = threading.Event(), threading.Event(), []

        def transport(_url, _key, payload):
            sent.append(json.loads(json.dumps(payload["messages"])))
            if len(sent) == 1:
                asked.set()
                net.wait(5)
                return {"choices": [{"message": {"role": "assistant", "content": "tarde"}}]}
            return {"choices": [{"message": {"role": "assistant", "content": "sigo"}}]}
        from kicad_ai.agent import ChatController
        controller, events = ChatController(bridge=object()), []
        controller._session = OpenAICompatSession("s", [], controller._execute, "http://x", "m",
                                                  transport=transport)
        bridge = PanelBridge(events.append, controller=controller)
        bridge.handle({"id": 1, "cmd": "send", "text": "piensa"})
        self.assertTrue(asked.wait(5))
        bridge.handle({"id": 2, "cmd": "interrupt"})
        self.assertEqual(events[0], {"id": 1, "type": "done"})
        bridge.handle({"id": 3, "cmd": "send", "text": "12 V"})
        bridge.wait(5)
        net.set()
        self.assertNotIn("tarde", str(events))
        self.assertIn("mientras trabajabas", sent[1][-1]["content"])
        self.assertNotIn("Paré", sent[1][-1]["content"])

    def test_stopping_claude_leaves_a_history_it_accepts(self):
        """Cada tool_use lleva su resultado y una búsqueda web a medias no se reenvía."""
        from types import SimpleNamespace as Block

        from providers.anthropic_api import AnthropicSession
        session = AnthropicSession("s", [], None, client=object())
        ask = {"role": "user", "content": "hola"}
        session._messages = [ask, {"role": "assistant", "content": [
            Block(type="text", text="voy"), Block(type="tool_use", id="a"), Block(type="tool_use", id="b")]}]
        other = session.stopped()
        self.assertEqual([r["tool_use_id"] for r in other._messages[-1]["content"]], ["a", "b"])
        self.assertEqual(len(session._messages), 2)
        session._messages = [ask, {"role": "assistant", "content": [Block(type="server_tool_use", id="w")]}]
        self.assertEqual(session.stopped()._messages, [ask])
        session._messages = [ask]
        self.assertEqual(session.stopped()._messages, [ask])

    def test_the_log_keeps_what_failed(self):
        from kicad_ai.chat_log import folder
        run([{"id": 1, "cmd": "send", "text": "registro de prueba"}], FakeController(events=[
            {"type": "text", "text": "Ho"}, {"type": "text", "text": "la"},
            {"type": "tool_result", "name": "sch_look", "ok": False, "summary": "no contestó"},
            {"type": "done"}]))
        [path] = folder().glob("chat-*.jsonl")
        lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        at = next(i for i, x in enumerate(lines) if x.get("text") == "registro de prueba")
        self.assertEqual(lines[at + 1]["text"], "Hola")
        self.assertEqual((lines[at + 2]["ok"], lines[at + 2]["summary"]), (False, "no contestó"))

    def test_hello_lists_the_providers_and_kicad_state(self):
        [hello] = run([{"id": 1, "cmd": "hello"}])
        self.assertEqual(hello["id"], 1)
        self.assertEqual(hello["type"], "hello")
        self.assertEqual(hello["protocol"], 1)
        ids = [p["id"] for p in hello["providers"]]
        self.assertIn("anthropic", ids)
        self.assertIn("ollama", ids)
        self.assertFalse(hello["kicad"]["connected"])

    def test_configure_then_send_streams_and_ends_with_done(self):
        controller = FakeController(events=[
            {"type": "text", "text": "Re"}, {"type": "tool_call", "name": "kicad_board_summary",
                                             "input": {}},
            {"type": "tool_result", "name": "kicad_board_summary", "ok": True},
            {"type": "text", "text": "visado"}, {"type": "done"}])
        events = run([{"id": 1, "cmd": "configure", "provider": "openai", "model": "gpt",
                       "api_key": "k"},
                      {"id": 2, "cmd": "send", "text": "  Revisa la placa  "}], controller)
        self.assertEqual(events[0], {"id": 1, "type": "configured", "provider": "openai",
                                     "model": "gpt"})
        self.assertEqual(controller.configured, ("openai", "gpt", "k"))
        sent = [e for e in events if e["id"] == 2]
        self.assertEqual([e["type"] for e in sent],
                         ["text", "tool_call", "tool_result", "text", "done"])
        self.assertEqual(sum(1 for e in sent if e["type"] == "done"), 1)

    def test_the_ai_always_knows_which_files_are_open(self):
        from kicad_ai.agent import ChatController

        class Session:
            def send(self, text):
                self.text = text
                yield {"type": "done"}

        board = ROOT / "tests" / "test_panel_bridge.py"   # basta con que exista
        controller = ChatController(bridge=object())
        controller._session = session = Session()
        run([{"id": 1, "cmd": "send", "text": "¿Voy bien?", "board_path": str(board),
              "schematic_path": "no_existe.kicad_sch"}], controller)
        self.assertIn(f"[Proyecto abierto] Placa: {board}", session.text)
        self.assertNotIn("Esquema", session.text)
        run([{"id": 2, "cmd": "send", "text": "Hola"}], controller)
        self.assertEqual(session.text, "Hola")

    def test_provider_errors_reach_the_panel(self):
        events = run([{"id": 7, "cmd": "configure", "provider": "nadie"}])
        self.assertEqual(events, [{"id": 7, "type": "error",
                                   "text": "Proveedor desconocido: nadie"}])

    def test_a_failing_send_still_ends_with_done(self):
        controller = FakeController(fail=ProviderError("Elige un proveedor de IA antes de escribir."))
        events = run([{"id": 3, "cmd": "send", "text": "hola"}], controller)
        self.assertEqual([e["type"] for e in events], ["error", "done"])
        self.assertIn("Elige un proveedor", events[0]["text"])

    def test_a_denied_model_is_named_so_the_panel_drops_it(self):
        from providers.base import HttpError
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, KICAD_AI_HOME=home):
            for provider, retired in (("gemini", "viejo-1"), ("ollama", None)):
                controller = FakeController(fail=HttpError(404, "", "no está"))
                controller.provider_id = provider
                controller._session = SimpleNamespace(_model="viejo-1")
                events = run([{"id": 3, "cmd": "send", "text": "hola"}], controller)
                self.assertEqual(events[0].get("retired"), retired)

    def test_hopping_between_tabs_does_not_pile_up_work(self):
        out, reads, first, gate = [], [], threading.Event(), threading.Event()
        bridge = PanelBridge(lambda e: out.append(json.loads(e) if isinstance(e, str) else e),
                             controller=FakeController())

        def answer(n):
            reads.append(n)
            first.set()
            gate.wait(5)
            if n == 9:
                return {"type": "error", "text": "ay"}
            return {"type": "fab", "n": n}
        bridge._view("fab", 0, lambda: answer(0))
        self.assertTrue(first.wait(5))
        for n in range(1, 40):
            bridge._view("fab", n, lambda n=n: answer(n))
        gate.set()
        bridge.wait(5)
        self.assertEqual(reads, [0, 39])        # la que iba en marcha y la última
        self.assertEqual(sorted(e["id"] for e in out), list(range(40)))
        bridge._view("fab", 50, lambda: answer(9))
        bridge.wait(5)
        self.assertEqual(out[-1]["text"], "ay")

    def test_empty_message_and_bad_json_are_reported(self):
        events = run(["{no es json", {"id": 4, "cmd": "send", "text": "   "},
                      {"id": 5, "cmd": "volar"}])
        self.assertEqual(events[0]["id"], None)
        self.assertIn("no válida", events[0]["text"])
        self.assertEqual(events[1], {"id": 4, "type": "error", "text": "Mensaje vacío"})
        self.assertEqual(events[2]["text"], "Orden desconocida: volar")

    def test_reset_and_quit(self):
        controller = FakeController()
        events = run([{"id": 1, "cmd": "reset"}, {"cmd": "quit"}, {"id": 2, "cmd": "reset"}],
                     controller)
        self.assertEqual(events, [{"id": 1, "type": "ok"}])
        self.assertEqual(controller.resets, 1)

    def test_problems_reviews_the_board_file(self):
        import tempfile
        from test_board import CLOCK_BOARD
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reloj.kicad_pcb"
            path.write_text(CLOCK_BOARD, encoding="utf-8")
            old = os.environ.pop("KICAD_API_SOCKET", None)
            try:
                events = run([{"id": 9, "cmd": "problems", "board_path": str(path),
                               "checks": ["separacion", "borde"]}])
            finally:
                if old is not None:
                    os.environ["KICAD_API_SOCKET"] = old
        [event] = events
        self.assertEqual(event["id"], 9)
        self.assertEqual(event["type"], "problems")
        self.assertIn("problems", event)
        self.assertEqual(set(event["categories"]), {"error", "senal", "pieza", "mejora"})

    def test_firmware_overview_and_unknown_action(self):
        import tempfile
        from netlist_fixtures import c3_board
        from pcb_fixtures import pcb_from_netlist
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "placa.kicad_pcb"
            path.write_text(pcb_from_netlist(c3_board()), encoding="utf-8")
            events = run([{"id": 3, "cmd": "firmware", "action": "overview",
                           "board_path": str(path), "editor": "pcbnew"},
                          {"id": 4, "cmd": "firmware", "action": "volar",
                           "board_path": str(path)}])
        first, second = events
        self.assertEqual((first["id"], first["type"], first["action"]), (3, "firmware", "overview"))
        self.assertTrue(first["upload"]["ok"])
        self.assertEqual((second["type"], second["action"]), ("error", "volar"))

    def test_modules_overview_and_place_without_api(self):
        import tempfile
        from test_modules import VARS, full_spec, new_project
        from kicad_ai.modules.kicad_libs import LibIndex
        from kicad_ai.modules.mating import plan as make_plan
        from kicad_ai.modules.schematic import add_module_sheet
        from kicad_ai.modules.spec import parse_spec
        old = os.environ.pop("KICAD_API_SOCKET", None)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                proj = new_project(Path(tmp))
                ix = LibIndex(proj, VARS, use_global=False)
                spec, _, _ = parse_spec(full_spec())
                add_module_sheet(proj, spec, make_plan(spec, ix), ix)
                sch = str(proj / "demo.kicad_sch")
                first, = run([{"id": 3, "cmd": "modules", "action": "overview",
                               "schematic_path": sch, "editor": "eeschema"}])
                second, = run([{"id": 4, "cmd": "modules", "action": "place",
                                "schematic_path": sch, "editor": "pcbnew",
                                "instance": first["selected"], "x": 10, "y": 10}])
        finally:
            if old is not None:
                os.environ["KICAD_API_SOCKET"] = old
        self.assertEqual((first["id"], first["type"], first["action"]), (3, "modules", "overview"))
        self.assertEqual(first["modules"][0]["state"], "missing")
        self.assertEqual((second["type"], second["action"]), ("error", "place"))
        self.assertIn("servidor de API", second["text"])

    def test_problems_without_a_board_is_an_error(self):
        old = os.environ.pop("KICAD_API_SOCKET", None)
        try:
            [event] = run([{"id": 3, "cmd": "problems", "board_path": "/no/existe.kicad_pcb"}])
        finally:
            if old is not None:
                os.environ["KICAD_API_SOCKET"] = old
        self.assertEqual(event["type"], "error")
        self.assertIn("No hay placa", event["text"])

    def test_problems_while_kicad_is_not_ready_says_it_will_retry(self):
        """Justo al abrir, la API de KiCad aún no contesta: el aviso es claro."""
        old = os.environ.get("KICAD_API_SOCKET")
        os.environ["KICAD_API_SOCKET"] = "ipc:///no/existe.sock"
        try:
            [event] = run([{"id": 4, "cmd": "problems", "board_path": ""}])
        finally:
            if old is None:
                os.environ.pop("KICAD_API_SOCKET", None)
            else:
                os.environ["KICAD_API_SOCKET"] = old
        self.assertEqual(event["type"], "error")
        self.assertIn("KiCad todavía no responde", event["text"])

    def test_a_project_without_board_says_so_even_with_kicad_running(self):
        old = os.environ.get("KICAD_API_SOCKET")
        os.environ["KICAD_API_SOCKET"] = "ipc:///no/existe.sock"
        try:
            [event] = run([{"id": 8, "cmd": "problems", "board_path": "/no/existe.kicad_pcb"}])
        finally:
            if old is None:
                os.environ.pop("KICAD_API_SOCKET", None)
            else:
                os.environ["KICAD_API_SOCKET"] = old
        self.assertEqual(event["type"], "error")
        self.assertIn("No hay placa", event["text"])

    def _live(self, text, name, path):
        """_load_board con un KiCad de mentira que entrega esa placa."""
        from unittest import mock
        from kicad_ai import kicad_bridge, panel_bridge

        class Fake:
            def board_name(self):
                return name

            def board_text(self):
                return text

        with mock.patch.dict(os.environ, {"KICAD_API_SOCKET": "ipc:///kicad.sock"}), \
                mock.patch.object(kicad_bridge, "KiCadBridge", Fake):
            return panel_bridge._load_board(path)

    def test_a_blank_board_while_kicad_loads_is_not_taken_as_clean(self):
        """KiCad contesta con una placa vacía mientras abre el proyecto: el panel
        decía «sin problemas» de una placa que nadie había revisado."""
        import tempfile
        from test_board import CLOCK_BOARD
        blank = "(kicad_pcb (version 20241229) (generator \"pcbnew\"))"
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "reloj.kicad_pcb")
            Path(path).write_text(CLOCK_BOARD, encoding="utf-8")
            for name in ("", "reloj.kicad_pcb"):
                board = self._live(blank, name, path)
                self.assertEqual(board.source, path)
                self.assertTrue(board.parts)
            # Otra placa abierta: manda la del proyecto.
            self.assertEqual(self._live(CLOCK_BOARD, "otra.kicad_pcb", path).source, path)
            # Lo normal: la placa abierta, con lo no guardado.
            self.assertIn("KiCad", self._live(CLOCK_BOARD, "reloj.kicad_pcb", path).source)
        # Placa nueva sin guardar: no hay archivo al que recurrir.
        self.assertFalse(self._live(blank, "", "").parts)

    def test_the_real_process_speaks_one_json_object_per_line(self):
        """Arranca el módulo como lo hace KiCad AI y comprueba que nada más que
        JSON sale por la salida estándar."""
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        env.pop("KICAD_API_SOCKET", None)
        proc = subprocess.run(
            [sys.executable, "-m", "kicad_ai.panel_bridge"],
            input='{"id": 1, "cmd": "hello"}\n{"id": 2, "cmd": "send", "text": "¿Qué tal?"}\n'
                  '{"cmd": "quit"}\n',
            capture_output=True, text=True, encoding="utf-8", cwd=ROOT, env=env, timeout=60)
        lines = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(lines[0]["type"], "hello")
        self.assertIn("servidor de API", lines[0]["kicad"]["detail"])
        second = [e for e in lines if e["id"] == 2]
        # Sin proveedor elegido, el motor lo dice y cierra la respuesta.
        self.assertEqual(second[0]["type"], "error")


if __name__ == "__main__":
    unittest.main()
