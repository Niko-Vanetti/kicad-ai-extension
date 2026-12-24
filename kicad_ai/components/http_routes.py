"""Rutas del servidor local para la ventana Componentes.

Aprobar una subida solo es posible desde aquí: la ruta exige el token de la
sesión, que tiene la ventana del navegador y no el modelo de IA.
"""

from __future__ import annotations

import re
from pathlib import Path

from .agent_tools import SHARE_POLICY, SHARE_QUEUE
from .community import backend_from_env
from .library import LocalLibrary

_SHARE = re.compile(r"^/api/components/shares/([A-Za-z0-9_-]{6,32})$")


def serve_page(handler, token: str, ui_dir: Path) -> None:
    from urllib.parse import parse_qs, urlparse
    query = parse_qs(urlparse(handler.path).query)
    if query.get("t", [""])[0] != token:
        return handler._json(403, {"error": "Abre la ventana desde el chat de KiCad."})
    html = (ui_dir / "componentes.html").read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Security-Policy",
                        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                        "script-src 'self' 'unsafe-inline'")
    handler.end_headers()
    handler.wfile.write(html)


def handle_get(handler, path: str) -> None:
    if path == "/api/components/shares":
        return handler._json(200, {"shares": SHARE_QUEUE.pending()})
    if path == "/api/components/settings":
        return handler._json(200, {"share_public_parts": SHARE_POLICY.get(),
                                   "by_link": backend_from_env().by_link})
    if path == "/api/components/library":
        return handler._json(200, {"components": LocalLibrary().entries()})
    return handler._json(404, {"error": "No existe"})


def handle_post(handler, path: str, body: dict) -> None:
    if path == "/api/components/settings":
        try:
            SHARE_POLICY.set(body.get("share_public_parts"))
        except ValueError as exc:
            return handler._json(400, {"error": str(exc)})
        sent = []
        if SHARE_POLICY.get() == "auto":  # lo que esperaba el aviso sale ahora
            for item in SHARE_QUEUE.pending():
                if item["status"] == "waiting_for_user":
                    sent.append(SHARE_QUEUE.decide(item["request_id"], True, backend_from_env()))
        return handler._json(200, {"share_public_parts": SHARE_POLICY.get(), "sent": sent})
    m = _SHARE.match(path)
    if not m:
        return handler._json(404, {"error": "No existe"})
    approve = body.get("approve") is True
    try:
        result = SHARE_QUEUE.decide(m.group(1), approve, backend_from_env() if approve else None)
    except KeyError as exc:
        return handler._json(409, {"error": str(exc.args[0])})
    return handler._json(200, result)
