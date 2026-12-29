# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo terminado, para verlo al lado del chat. Lo dibuja el panel (ai_result_view.cpp); de aquí sale una copia de lo que
hay en el editor, que puede no estar guardado todavía, como evento «result» del puente."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Callable, Iterable


def folder_of(project: str) -> Path:
    from .components.library import default_root
    stem = re.sub(r"[^A-Za-z0-9]+", "_", Path(project or "sin_guardar").stem)[:40]
    mark = hashlib.sha256(str(project).lower().encode()).hexdigest()[:10]
    return default_root().parent / "cache" / "resultados" / f"{stem}-{mark}"


def take(editor: Any, made: Iterable[str], project: str, say: Callable[[dict], None]) -> None:
    """La placa primero, que es lo último que se hizo. Si algo falla, se ve lo guardado y ya está."""
    first = True
    for what, window in (("pcb", "pcbnew"), ("sch", "eeschema")):
        if what not in made:
            continue
        try:
            copy = editor.do("snapshot", editor=window, dir=str(folder_of(project) / what))["path"]
        except Exception:  # noqa: BLE001  (es un extra: el trabajo ya está hecho)
            continue
        say({"type": "result", "what": what, "path": copy, "first": first})
        first = False
