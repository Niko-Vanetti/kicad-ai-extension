# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fotos del esquema y de la placa terminados, para quien solo quiere hablar con la IA y ver el resultado
en la ventana principal. Salen como eventos «result» del puente del panel."""

from __future__ import annotations

import base64
import hashlib
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable

MAX_SHEETS = 8


def folder_of(project: str) -> Path:
    from .components.library import default_root
    stem = re.sub(r"[^A-Za-z0-9]+", "_", Path(project or "sin_guardar").stem)[:40]
    mark = hashlib.sha256(str(project).lower().encode()).hexdigest()[:10]
    return default_root().parent / "cache" / "resultados" / f"{stem}-{mark}"


def sheets(editor: Any, folder: Path) -> list[bytes]:
    from .components.pdf_image import page_image
    from .sim.panel import find_kicad_cli
    cli = find_kicad_cli(None)
    if not cli:
        return []
    copy, pdf = editor.do("snapshot", editor="eeschema", dir=str(folder))["path"], folder / "hojas.pdf"
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}
    subprocess.run([cli, "sch", "export", "pdf", "--exclude-drawing-sheet", "-o", str(pdf), copy],
                   capture_output=True, timeout=120, **flags)
    out: list[bytes] = []
    while pdf.is_file() and len(out) < MAX_SHEETS:
        try:
            out.append(base64.b64decode(page_image(pdf, len(out) + 1)["_images"][0]["data"]))
        except ValueError:              # no hay más hojas
            break
    return out


def board(editor: Any, folder: Path) -> list[bytes]:
    from .pcb.maker import picture_of
    copy = editor.do("snapshot", editor="pcbnew", dir=str(folder))["path"]
    image = picture_of(Path(copy), folder)
    return [base64.b64decode(image["data"])] if image else []


def take(editor: Any, made: Iterable[str], project: str, say: Callable[[dict], None]) -> None:
    """La placa primero, que es lo último que se hizo. Si algo falla, se queda sin foto y ya está."""
    home, shown = folder_of(project), 0
    for what, title, draw in (("pcb", "Placa", board), ("sch", "Esquema", sheets)):
        if what not in made:
            continue
        with tempfile.TemporaryDirectory(prefix="kicad-ai-fotos-") as tmp:
            try:
                images = draw(editor, Path(tmp))
            except Exception:  # noqa: BLE001  (es un extra: el trabajo ya está hecho)
                continue
        if not images:
            continue
        home.mkdir(parents=True, exist_ok=True)
        for old in home.glob(f"{what}-*.png"):
            old.unlink(missing_ok=True)
        for i, data in enumerate(images, 1):
            # El nombre cambia con el dibujo: así nadie enseña la foto anterior.
            path = home / f"{what}-{i}-{hashlib.sha256(data).hexdigest()[:8]}.png"
            path.write_bytes(data)
            shown += 1
            say({"type": "result", "what": what, "image": str(path), "first": shown == 1,
                 "title": title if len(images) == 1 else f"{title} · {i} de {len(images)}"})
