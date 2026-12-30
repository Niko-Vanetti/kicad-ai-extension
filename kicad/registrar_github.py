# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Registra la GitHub App de KiCad AI: se hace una vez, y la hace quien publica el programa, no quien lo usa.

Abre el navegador con todo relleno; solo hay que pulsar «Create GitHub App». Lo que devuelve GitHub queda en
kicad_ai/github_app.json, que git ignora: las compilaciones de GitHub Actions lo sacan del secreto KICAD_AI_GITHUB_APP.
https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest"""

from __future__ import annotations

import hmac
import html
import json
import secrets
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kicad_ai.github import APP_FILE, CALLBACK, PAGE, PORTS  # noqa: E402

HOME = "https://github.com/Niko-Vanetti/kicad-ai-extension"


def manifest(back: str) -> dict:
    return {"name": "KiCad AI", "url": HOME, "description": "Lee los repositorios que elijas y sube ahí tus placas, su código y su documentación.",
            "public": True, "redirect_url": back, "callback_urls": [f"http://127.0.0.1:{port}{CALLBACK}" for port in PORTS],
            "hook_attributes": {"url": HOME, "active": False}, "default_events": [],
            "default_permissions": {"contents": "write", "administration": "write", "metadata": "read"}}


def main(open_url=webbrowser.open, opener=urllib.request.urlopen, wait: float = 1800) -> dict:
    if APP_FILE.exists():
        raise SystemExit(f"Ya está registrada: {APP_FILE}")
    state, code = secrets.token_urlsafe(32), []

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            if url.path == "/":
                data = html.escape(json.dumps(manifest(f"http://127.0.0.1:{self.server.server_port}/hecho")))
                body = (f"<!doctype html><meta charset=utf-8><title>KiCad AI</title><form method=post action='https://github.com/settings/apps/new?state={state}'>"
                        f"<input type=hidden name=manifest value=\"{data}\"><button>Continuar en GitHub</button></form><script>document.forms[0].submit()</script>")
            elif url.path == "/hecho" and query.get("code") and hmac.compare_digest(query.get("state", "").encode(), state.encode()):
                code.append(query["code"])
                body = PAGE.format("Listo", "La aplicación está registrada. Puedes cerrar esta pestaña.")
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    until = time.monotonic() + wait
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.5
        home = f"http://127.0.0.1:{server.server_port}/"
        print(f"Abre {home}", flush=True)
        open_url(home)
        while not code:
            if time.monotonic() > until:
                raise SystemExit("Nadie terminó el registro en GitHub. Se puede repetir.")
            server.handle_request()
    ask = urllib.request.Request(f"https://api.github.com/app-manifests/{urllib.parse.quote(code[0], safe='')}/conversions", b"",
                                 {"Accept": "application/vnd.github+json", "User-Agent": "KiCad-AI"}, method="POST")
    with opener(ask, timeout=30) as r:
        made = json.loads(r.read())
    kept = {key: made[key] for key in ("client_id", "client_secret", "slug")}       # la clave privada no hace falta: no se guarda
    APP_FILE.write_text(json.dumps(kept, indent=1), encoding="utf-8")
    print(f"Registrada: https://github.com/apps/{kept['slug']}")
    return kept


if __name__ == "__main__":
    main()
