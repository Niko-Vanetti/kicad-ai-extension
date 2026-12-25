# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo último que hizo la IA, en esta computadora, para saber después qué le falló.

Un archivo por día en la carpeta de datos de KiCad AI, con una línea JSON por suceso. No sale
de aquí y solo se guardan los últimos días."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

KEEP_DAYS = 7
MAX_BYTES = 5_000_000


def folder() -> Path:
    if path := os.environ.get("KICAD_AI_REGISTRO"):
        return Path(path)
    from .components.library import default_root
    return default_root().parent / "registro"


class ChatLog:
    """Una respuesta. Escribir nunca estropea el chat: si el disco falla, se sigue sin registro."""

    _lock = threading.Lock()

    def __init__(self, text: str, project: str = "") -> None:
        self._answer = ""
        self._write({"type": "user", "text": text, "project": Path(project).name})

    def add(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "text":
            self._answer += event.get("text") or ""
            return
        if self._answer:
            answer, self._answer = self._answer, ""
            self._write({"type": "text", "text": answer})
        if kind in ("tool_call", "tool_result", "notice", "error"):
            self._write({k: event[k] for k in ("type", "step", "name", "label", "detail", "ok", "outcome",
                                               "summary", "text") if event.get(k) not in (None, "")})

    def _write(self, entry: dict) -> None:
        try:
            with self._lock:
                where = folder()
                where.mkdir(parents=True, exist_ok=True)
                path = where / time.strftime("chat-%Y-%m-%d.jsonl")
                if not path.exists():
                    for old in sorted(where.glob("chat-*.jsonl"))[:-(KEEP_DAYS - 1)]:
                        old.unlink()
                elif path.stat().st_size > MAX_BYTES:
                    return
                with path.open("a", encoding="utf-8") as out:
                    out.write(json.dumps({"at": time.strftime("%H:%M:%S"), **entry},
                                         ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass
