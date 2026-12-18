"""Servidor local del chat: solo escucha en 127.0.0.1 y exige un token
aleatorio por arranque, para que ninguna otra página web pueda usarlo."""

from __future__ import annotations

import json
import secrets
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

from providers import ProviderError, get_catalog
from providers.registry import list_models

from .agent import ChatController
from .sim import http as sim_http
from .live import http as live_http
from .components import http_routes as components_http
from .fab import http as fab_http

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def make_handler(controller: ChatController, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "KiCadAI/0.1"

        def log_message(self, fmt, *args):  # sin ruido en la consola de KiCad
            pass

        # ---- utilidades ----
        def _json(self, status: int, body) -> None:
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self) -> bool:
            sent = self.headers.get("X-Session-Token", "")
            return secrets.compare_digest(sent, token)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 1_000_000:
                raise ValueError("Mensaje demasiado grande")
            raw = self.rfile.read(length) if length else b"{}"
            return json.loads(raw.decode() or "{}")

        # ---- rutas ----
        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/health":
                return self._json(200, {"ok": True})
            pages = {"/": "index.html", "/sim": "sim.html", "/live": "live.html", "/fab": "fab.html"}
            if path in pages:
                query = parse_qs(urlparse(self.path).query)
                if query.get("t", [""])[0] != token:
                    return self._json(403, {"error": "Abre el chat desde KiCad."})
                html = (UI_DIR / pages[path]).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy",
                                 "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                 "script-src 'self' 'unsafe-inline'")
                self.end_headers()
                self.wfile.write(html)
                return
            if path == "/componentes":
                return components_http.serve_page(self, token, UI_DIR)
            if not self._authorized():
                return self._json(403, {"error": "Token no válido"})
            if path.startswith("/api/fab/"):
                return self._json(*fab_http.handle_get(path, parse_qs(urlparse(self.path).query),
                                                       controller.bridge))
            if path == "/api/providers":
                return self._json(200, {"providers": get_catalog(),
                                        "active": controller.provider_id})
            if path.startswith("/api/sim/"):
                return self._json(*sim_http.handle_get(path))
            if path.startswith("/api/live/"):
                return self._json(*live_http.handle_get(path, controller.live_session()))
            if path.startswith("/api/components/"):
                return components_http.handle_get(self, path)
            return self._json(404, {"error": "No existe"})

        def do_POST(self):
            path = urlparse(self.path).path
            if not self._authorized():
                return self._json(403, {"error": "Token no válido"})
            try:
                body = self._body()
            except (ValueError, json.JSONDecodeError) as exc:
                return self._json(400, {"error": str(exc)})

            if path.startswith("/api/live/"):
                return self._json(*live_http.handle_post(path, body, controller.live_session()))
            try:
                if path == "/api/session":
                    controller.configure(body.get("provider", ""), body.get("model"),
                                         body.get("api_key"))
                    return self._json(200, {"ok": True, "provider": controller.provider_id})
                if path == "/api/models":
                    return self._json(200, {"models": list_models(body.get("provider", ""),
                                                                  body.get("api_key"))})
                if path == "/api/reset":
                    controller.reset()
                    return self._json(200, {"ok": True})
                if path.startswith("/api/sim/"):
                    return self._json(*sim_http.handle_post(path, body, controller.execute_tool))
                if path == "/api/chat":
                    return self._stream_chat(str(body.get("text", "")).strip())
                if path.startswith("/api/components/"):
                    return components_http.handle_post(self, path, body)
                if path.startswith("/api/fab/"):
                    return self._json(*fab_http.handle_post(path, body, controller.execute_tool,
                                                            controller.bridge))
            except ProviderError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(404, {"error": "No existe"})

        def _stream_chat(self, text: str) -> None:
            if not text:
                return self._json(400, {"error": "Mensaje vacío"})
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

            def emit(event: dict) -> None:
                payload = json.dumps(event, ensure_ascii=False, default=str)
                self.wfile.write(f"data: {payload}\n\n".encode())
                self.wfile.flush()

            try:
                for event in controller.send(text):
                    emit(event)
            except ProviderError as exc:
                emit({"type": "error", "text": str(exc)})
                emit({"type": "done"})
            except BrokenPipeError:
                return
            except Exception as exc:  # cualquier fallo llega a la ventana, no se pierde
                emit({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
                emit({"type": "done"})

    return Handler


def create_server(port: int = 0, controller: ChatController | None = None) -> tuple[ThreadingHTTPServer, str]:
    token = secrets.token_urlsafe(24)
    controller = controller or ChatController()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(controller, token))
    url = f"http://127.0.0.1:{httpd.server_port}/?t={token}"
    return httpd, url


def serve(port: int = 0, on_ready: Callable[[str], None] | None = None,
          controller: ChatController | None = None) -> None:
    httpd, url = create_server(port, controller)
    if on_ready:
        on_ready(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
