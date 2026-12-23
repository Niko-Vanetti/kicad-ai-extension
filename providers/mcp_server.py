"""Ofrece las herramientas de KiCad a un agente oficial de línea de comandos por MCP.

Escucha solo en 127.0.0.1, en un puerto libre y con una clave nueva en cada arranque.
Ejecuta las mismas herramientas que las APIs, así que valen las mismas reglas: la IA
propone y la persona aprueba en KiCad.
"""

from __future__ import annotations

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .base import ToolExecutor, ToolSpec, run_tool

SERVER_NAME = "kicad"
PROTOCOL = "2025-06-18"
MAX_BODY = 8_000_000


class _Http(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        """El agente corta la conexión al terminar; no es un fallo que haya que contar."""


class McpServer:
    def __init__(self, tools: list[ToolSpec], executor: ToolExecutor) -> None:
        self._specs = {t.name: t for t in tools}
        self._executor = executor
        self._lock = threading.Lock()       # las herramientas corren de una en una
        self.token = secrets.token_urlsafe(32)
        self._http = _Http(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self._http.server_address[1]}/mcp"
        threading.Thread(target=self._http.serve_forever, name="kicad-ai-mcp",
                         daemon=True).start()

    def close(self) -> None:
        self._http.shutdown()
        self._http.server_close()

    def answer(self, message: dict) -> dict | None:
        """Respuesta JSON-RPC, o None si es una notificación."""
        if "id" not in message:
            return None
        method, params = message.get("method"), message.get("params") or {}
        reply: dict = {"jsonrpc": "2.0", "id": message["id"]}
        if method == "initialize":
            reply["result"] = {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                               "capabilities": {"tools": {}},
                               "serverInfo": {"name": SERVER_NAME, "version": "1"}}
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": [
                {"name": t.name, "description": t.description, "inputSchema": t.input_schema}
                for t in self._specs.values()]}
        elif method == "tools/call":
            reply["result"] = self._call(params)
        else:
            reply["error"] = {"code": -32601, "message": f"Método desconocido: {method}"}
        return reply

    def _call(self, params: dict) -> dict:
        spec = self._specs.get(params.get("name", ""))
        if spec is None:
            ok, text, images = False, '{"error": "UNKNOWN_TOOL"}', []
        else:
            with self._lock:
                ok, text, images = run_tool(spec, params.get("arguments") or {}, self._executor)
        return {"isError": not ok, "content": [
            {"type": "text", "text": text},
            *({"type": "image", "data": i["data"], "mimeType": i["media_type"]} for i in images)]}

    def _handler(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def _send(self, status: int, body=None) -> None:
                data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
                self.send_response(status)
                if data:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _refuse(self, status: int) -> None:
                self.close_connection = True     # el cuerpo queda sin leer
                self._send(status)

            def do_GET(self):  # sin canal de avisos del servidor
                self._refuse(405)

            do_DELETE = do_GET

            def do_POST(self):
                sent = self.headers.get("Authorization", "").encode()
                if not secrets.compare_digest(sent, f"Bearer {owner.token}".encode()):
                    return self._refuse(401)
                if self.path != "/mcp":
                    return self._refuse(404)
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= MAX_BODY:
                    return self._refuse(413)
                try:
                    message = json.loads(self.rfile.read(size))
                except ValueError:
                    return self._send(400)
                if not isinstance(message, dict):
                    return self._send(400)
                reply = owner.answer(message)
                self._send(202 if reply is None else 200, reply)

        return Handler
