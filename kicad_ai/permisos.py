# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo que la IA no hace sin la persona: escribir en sus carpetas o tocar su GitHub.

La pregunta sale como tarjeta en el chat y la herramienta espera ahí. La respuesta llega del panel, por un clic:
nada de lo que escriba el modelo, ni de lo que lea, puede contestarla."""

from __future__ import annotations

import itertools
import json
import os
import queue
import threading
from typing import Callable

from .downloads import tools_home

YES, ALWAYS, NO = "Permitir", "Permitir siempre en este proyecto", "No"
MODES = ("ask", "full")
_disk = threading.Lock()


class Denied(RuntimeError):
    """La persona dijo que no."""


def _path():
    return tools_home().parent / "permisos.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)


def mode() -> str:
    """ask: pide aprobación cada vez. full: acceso completo."""
    return "full" if _load().get("mode") == "full" else "ask"


def set_mode(value: str) -> str:
    """Volver a ask olvida también los «siempre»: es la forma de retirarlos."""
    if value not in MODES:
        raise ValueError("El permiso es ask o full.")
    with _disk:
        _save({"mode": value} if value == "ask" else {**_load(), "mode": value})
    return value


class Permits:
    def __init__(self, say: Callable[[dict], None], stopped: Callable[[], None] = lambda: None) -> None:
        """say: manda la tarjeta al panel. stopped: lanza si la persona paró la respuesta."""
        self.say, self.stopped = say, stopped
        self._ids = itertools.count(1)
        self._open: dict[str, tuple[queue.SimpleQueue, list[str]]] = {}

    def card(self, text: str, options: list[tuple[str, str]]) -> tuple[str, queue.SimpleQueue]:
        """Pone la tarjeta y no espera: lo que se pulse llega a la cola."""
        name, answers = f"p{os.getpid()}-{next(self._ids)}", queue.SimpleQueue()
        self._open[name] = answers, [label for label, _ in options]
        self.say({"type": "ask", "permit": name, "questions": [
            {"question": text, "options": [{"label": label, "about": about} for label, about in options]}]})
        return name, answers

    def close(self, name: str) -> None:
        if self._open.pop(name, None):
            self.say({"type": "ask", "questions": []})

    def ask(self, text: str, options: list[tuple[str, str]]) -> str:
        """Espera hasta que la persona pulse una."""
        name, answers = self.card(text, options)
        try:
            while True:
                self.stopped()
                try:
                    return answers.get(timeout=0.2)
                except queue.Empty:
                    continue
        finally:
            self.close(name)

    def cancel(self) -> None:
        """La persona escribió otra cosa en vez de contestar."""
        for answers, _ in list(self._open.values()):
            answers.put(NO)

    def answer(self, name: str, label: str) -> bool:
        """Lo que llega del panel."""
        found = self._open.get(name)
        if not found or label not in found[1]:
            return False
        found[0].put(label)
        return True

    def allow(self, kind: str, project: str, text: str, about: str = "", every_time: bool = False) -> None:
        """Pide permiso si hace falta; si dicen que no, Denied. every_time: se pregunta aunque haya acceso completo."""
        saved = _load()
        if not every_time and (saved.get("mode") == "full" or kind in (saved.get("always") or {}).get(project, [])):
            return
        options = [(YES, about)] + ([] if every_time or not project else [(ALWAYS, "No vuelve a preguntar por esto aquí")]) + [(NO, "")]
        said = self.ask(text, options)
        if said == NO:
            raise Denied("La persona dijo que no. No insistas ni busques otro camino: sigue sin eso o pregúntale qué prefiere.")
        if said == ALWAYS:
            with _disk:
                data = _load()
                always = data.setdefault("always", {})
                always[project] = sorted({*always.get(project, []), kind})
                _save(data)
