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

MAX_SHEETS = 40
LONG_PX = 3000          # para poder acercarse a leer
MARGIN = 0.03           # alrededor del dibujo; el papel vacío no se enseña


def folder_of(project: str) -> Path:
    from .components.library import default_root
    stem = re.sub(r"[^A-Za-z0-9]+", "_", Path(project or "sin_guardar").stem)[:40]
    mark = hashlib.sha256(str(project).lower().encode()).hexdigest()[:10]
    return default_root().parent / "cache" / "resultados" / f"{stem}-{mark}"


def pages(pdf: Path) -> list[tuple[str, int, bytes]]:
    """Las hojas de un esquema en PDF: su nombre, lo dentro que cuelga y su dibujo. La jerarquía es la del índice del PDF."""
    from .components import pdf_image
    out: list[tuple[str, int, bytes]] = []
    with pdf_image._lock:
        doc = pdf_image._pdfium().PdfDocument(str(pdf))
        try:
            named: dict[int, tuple[str, int]] = {}
            for mark in doc.get_toc():
                dest = mark.get_dest()
                if dest is not None:            # las piezas de cada hoja también salen, después de ella
                    title = re.sub(r"\s*\([^()]*\d+\)$", "", mark.get_title())
                    named.setdefault(dest.get_index(), (title if mark.level else "Esquema", mark.level))
            for i in range(min(len(doc), MAX_SHEETS)):
                sheet = doc[i]
                w, h = sheet.get_size()
                bounds = [o.get_bounds() for o in sheet.get_objects(max_depth=1)]
                # El fondo de la hoja no cuenta como dibujo.
                bounds = [b for b in bounds if b[2] - b[0] < 0.97 * w or b[3] - b[1] < 0.97 * h]
                pad = MARGIN * max(w, h)
                box = (max(0, min(b[0] for b in bounds) - pad), max(0, min(b[1] for b in bounds) - pad),
                       min(w, max(b[2] for b in bounds) + pad), min(h, max(b[3] for b in bounds) + pad)) if bounds else (0, 0, w, h)
                scale = min(10.0, LONG_PX / max(box[2] - box[0], box[3] - box[1]))
                bitmap = sheet.render(scale=scale, rev_byteorder=True, crop=(box[0], box[1], w - box[2], h - box[3]))
                name, level = named.get(i, (f"Hoja {i + 1}", 0 if i == 0 else 1))
                out.append((name, level, pdf_image._png(bitmap.width, bitmap.height, bitmap.stride, bytes(bitmap.buffer))))
        finally:
            doc.close()
    return out


def sheets(editor: Any, folder: Path) -> list[tuple[str, int, bytes]]:
    from .sim.panel import find_kicad_cli
    cli = find_kicad_cli(None)
    if not cli:
        return []
    copy, pdf = editor.do("snapshot", editor="eeschema", dir=str(folder))["path"], folder / "hojas.pdf"
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}
    subprocess.run([cli, "sch", "export", "pdf", "--exclude-drawing-sheet", "-o", str(pdf), copy],
                   capture_output=True, timeout=120, **flags)
    return pages(pdf) if pdf.is_file() else []


def board(editor: Any, folder: Path) -> list[tuple[str, int, bytes]]:
    from .pcb.maker import picture_of
    copy = editor.do("snapshot", editor="pcbnew", dir=str(folder))["path"]
    image = picture_of(Path(copy), folder)
    return [("Placa", 0, base64.b64decode(image["data"]))] if image else []


def take(editor: Any, made: Iterable[str], project: str, say: Callable[[dict], None]) -> None:
    """La placa primero, que es lo último que se hizo. Si algo falla, se queda sin foto y ya está."""
    home, shown = folder_of(project), 0
    for what, draw in (("pcb", board), ("sch", sheets)):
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
        for i, (title, depth, data) in enumerate(images, 1):
            # El nombre cambia con el dibujo: así nadie enseña la foto anterior.
            path = home / f"{what}-{i}-{hashlib.sha256(data).hexdigest()[:8]}.png"
            path.write_bytes(data)
            shown += 1
            say({"type": "result", "what": what, "image": str(path), "first": shown == 1, "title": title,
                 "depth": depth})
