"""Claude Code como proveedor: herramientas por MCP, mensaje, eventos y errores."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from providers import cli_agents as C  # noqa: E402
from providers.base import ToolSpec  # noqa: E402
from providers.mcp_server import McpServer  # noqa: E402

SPEC = ToolSpec("medir", "mide", {"type": "object", "properties": {"n": {"type": "integer"}},
                                  "required": ["n"]})


def executor(name, args):
    return {"doble": 2 * args["n"], "_images": [{"media_type": "image/png", "data": "QUJD"}]}


class Mcp(unittest.TestCase):
    def setUp(self):
        self.server = McpServer([SPEC], executor)
        self.addCleanup(self.server.close)

    def post(self, body, token=None):
        req = urllib.request.Request(
            self.server.url, json.dumps(body).encode(),
            {"Authorization": f"Bearer {token or self.server.token}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = r.read()
            return r.status, json.loads(data) if data else None

    def call(self, name, args):
        return self.post({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": name, "arguments": args}})[1]["result"]

    def test_saludo_y_lista(self):
        _, hello = self.post({"id": 0, "method": "initialize",
                              "params": {"protocolVersion": "2025-03-26"}})
        self.assertEqual(hello["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(self.post({"method": "notifications/initialized"}), (202, None))
        _, tools = self.post({"id": 2, "method": "tools/list"})
        self.assertEqual(tools["result"]["tools"][0]["inputSchema"], SPEC.input_schema)
        self.assertEqual(self.post({"id": 3, "method": "otra"})[1]["error"]["code"], -32601)

    def test_llamada_con_imagen_y_errores(self):
        got = self.call("medir", {"n": 4})
        self.assertFalse(got["isError"])
        self.assertEqual(json.loads(got["content"][0]["text"]), {"doble": 8})
        self.assertEqual(got["content"][1], {"type": "image", "data": "QUJD",
                                             "mimeType": "image/png"})
        self.assertTrue(self.call("medir", {})["isError"])
        self.assertTrue(self.call("nada", {})["isError"])

    def test_sin_la_clave_no_entra(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post({"id": 1, "method": "tools/list"}, token="otra")
        self.assertEqual(cm.exception.code, 401)
        cm.exception.close()


class Pipe(io.StringIO):
    def close(self):
        self.sent = self.getvalue()
        super().close()


class FakeProc:
    def __init__(self, lines, code):
        self.stdin, self.stdout, self.code = Pipe(), io.StringIO("\n".join(lines)), code

    def wait(self):
        return self.code

    poll = wait


INIT = {"type": "system", "subtype": "init", "mcp_servers": [{"name": "kicad",
                                                             "status": "connected"}]}


class Sesion(unittest.TestCase):
    def run_with(self, items, code=0, stderr=b"", text="¿señal?"):
        def runner(cmd, **kw):
            self.cmd, self.kw = cmd, kw
            kw["stderr"].write(stderr)
            self.proc = FakeProc([json.dumps(i) for i in items], code)
            return self.proc
        if not hasattr(self, "s"):
            self.s = C.ClaudeCodeSession("Eres…", [SPEC], executor, binary="claude", runner=runner)
            self.addCleanup(self.s.close)
        self.s._runner = runner
        return list(self.s.send(text))

    def test_conversacion_con_herramienta(self):
        events = self.run_with([
            INIT,
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "a", "name": "mcp__kicad__medir", "input": {"n": 1}}]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "a", "content": "x"}]}},
            {"type": "user", "message": {"content": "texto suelto"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Listo"}]}},
            {"type": "result", "is_error": False}])
        self.assertEqual(events, [
            {"type": "tool_call", "name": "medir", "input": {"n": 1}},
            {"type": "tool_result", "ok": True, "name": "medir"},
            {"type": "text", "text": "Listo"}, {"type": "done"}])
        self.assertEqual(self.proc.stdin.sent, "¿señal?")
        self.assertEqual(self.kw["encoding"], "utf-8")
        self.assertNotIn("¿señal?", self.cmd)
        self.assertIn("--session-id", self.cmd)
        self.run_with([INIT])
        self.assertIn("--resume", self.cmd)

    def test_la_clave_no_sale_en_el_archivo_ni_en_la_orden(self):
        self.run_with([INIT])
        token = self.kw["env"]["KICAD_AI_MCP_TOKEN"]
        config = Path(self.cmd[self.cmd.index("--mcp-config") + 1]).read_text(encoding="utf-8")
        self.assertNotIn(token, config + " ".join(self.cmd))
        self.assertIn(self.s._mcp.url, config)

    def test_si_no_arranca_dice_por_que_y_no_reanuda(self):
        events = self.run_with([], code=1, stderr="Inicia sesión".encode())
        self.assertIn("Inicia sesión", events[0]["text"])
        self.run_with([INIT])
        self.assertIn("--session-id", self.cmd)

    def test_un_fallo_se_cuenta_una_vez(self):
        events = self.run_with([INIT, {"type": "result", "is_error": True, "result": "Límite"}],
                               code=1)
        self.assertEqual([e for e in events if e["type"] == "error"],
                         [{"type": "error", "text": "Límite"}])

    def test_el_limite_de_uso_sale_una_vez_y_en_espanol(self):
        texto = "You've hit your 5-hour limit · resets 4:30am (America/Santo_Domingo)"
        events = self.run_with([
            INIT,
            {"type": "assistant", "message": {"model": "<synthetic>", "content": [
                {"type": "text", "text": texto}]}},
            {"type": "result", "is_error": True, "result": texto}], code=1)
        self.assertEqual([e["type"] for e in events], ["error", "done"])
        self.assertIn("límite de uso de tu plan de Claude Code. Se renueva: 4:30am "
                      "(America/Santo_Domingo). Mientras tanto", events[0]["text"])


class Antigravity(unittest.TestCase):
    def step(self, index, state, kind="tool", **more):
        return {"event": "step_update", "step_update": {
            "step_index": index, "state": state, "step_type": kind, **more}}

    def run_with(self, items, code=0):
        def runner(cmd, **kw):
            self.cmd, self.proc = cmd, FakeProc([json.dumps(i) for i in items], code)
            self.files = {p.name: p.read_text(encoding="utf-8")
                          for p in Path(kw["cwd"]).rglob("*") if p.is_file()}
            return self.proc
        if not hasattr(self, "s"):
            self.s = C.AntigravitySession("Eres…", [SPEC], executor, binary="agy", runner=runner)
            self.addCleanup(self.s.close)
        self.s._runner = runner
        return list(self.s.send("¿señal?"))

    def test_conversacion_con_herramienta(self):
        call = {"tool_name": "call_mcp_tool", "tool_info": {"parameters": {
            "ServerName": "kicad", "ToolName": "medir", "Arguments": {"n": 1}}}}
        events = self.run_with([
            {"event": "init", "init": {}},
            self.step(1, "DONE", tool_name="read_file"),
            self.step(2, "ACTIVE", **call), self.step(2, "DONE", **call),
            self.step(3, "ERROR", tool_name="run_command"),
            self.step(4, "ACTIVE", "agent_response", text_delta="Listo"),
            {"event": "result", "result": {"status": "SUCCESS", "conversation_id": "abc"}}])
        self.assertEqual(events, [
            {"type": "tool_call", "name": "medir", "input": {"n": 1}},
            {"type": "tool_result", "ok": True, "name": "medir"},
            {"type": "tool_call", "name": "run_command", "input": {}},
            {"type": "tool_result", "ok": False, "name": "run_command"},
            {"type": "text", "text": "Listo"}, {"type": "done"}])
        self.assertEqual(json.loads(self.proc.stdin.sent)["message"]["content"], "¿señal?")
        self.assertEqual(self.files["AGENTS.md"], "Eres…")
        self.assertNotIn(self.s._mcp.token, " ".join(self.cmd))
        rules = json.loads(self.cmd[self.cmd.index("--settings") + 1])["permissions"]
        self.assertEqual(rules["allow"], ["mcp(kicad/*)"])
        self.assertTrue({"command(*)", "write_file(*)"} <= set(rules["deny"]))
        self.assertNotIn("--conversation", self.cmd)
        self.run_with([])
        self.assertEqual(self.cmd[-2:], ["--conversation", "abc"])
        self.s.reset()
        self.run_with([])
        self.assertNotIn("--conversation", self.cmd)

    def test_un_fallo_se_cuenta_una_vez(self):
        events = self.run_with([{"event": "result", "result": {"status": "ERROR",
                                                               "error": "Límite"}}], code=1)
        self.assertEqual(events, [{"type": "error", "text": "Límite"}, {"type": "done"}])


class Buscar(unittest.TestCase):
    def test_el_mas_nuevo_de_vs_code(self):
        exe = "claude.exe" if C.os.name == "nt" else "claude"
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(C.shutil, "which", return_value=None):
            home = Path(tmp)
            self.assertIsNone(C.find_claude(home))
            for v in ("2.1.99", "2.1.354"):
                f = home / f".vscode/extensions/anthropic.claude-code-{v}-x/resources/native-binary"
                f.mkdir(parents=True)
                (f / exe).touch()
            self.assertIn("2.1.354", C.find_claude(home))


if __name__ == "__main__":
    unittest.main()
