# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Colocar en el esquema abierto un bloque de otro proyecto, en un hueco libre y dentro de su marco."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import proyectos
from .link import EditorLink
from .sheet import LiveSheet, SheetError
from .tree import _free_spot

GRID = 1.27


def place_block(link: EditorLink, path: str, block: str, into: str) -> dict[str, Any]:
    if not into:
        raise SheetError("Guarda antes el esquema una primera vez.")
    link.progress("Copiando el bloque")
    sheet = LiveSheet(link)
    state = sheet.state
    got = proyectos.take_out(path, block, into, labels=[la["text"] for la in state["labels"]],
                             refs=[s["ref"] for s in state["symbols"]])
    file = Path(got["file"])
    try:
        x0, y0, x1, y1 = got["box"]
        x, y = _free_spot(sheet, (0.0, 0.0, x1 - x0, y1 - y0), set())
        dx, dy = (round((to - at) / GRID) * GRID for to, at in ((x, x0), (y, y0)))
        link.do("paste", file=str(file), dx=dx, dy=dy, libraries=bool(got["libraries"]))
        sheet.refresh()
        sheet.show((x0 + dx, y0 + dy, x1 + dx, y1 + dy))
    finally:
        file.unlink(missing_ok=True)
        link.do("finish")
    old = {s["id"] for s in state["symbols"]}
    fresh = [s for s in sheet.state["symbols"] if s["id"] not in old and not s["power"]]
    return {"title": got["title"], "refs": sorted(s["ref"] for s in fresh), "nets": sorted(
                {la["text"] for la in sheet.state["labels"]} - {la["text"] for la in state["labels"]}),
            **({"renamed": got["renamed"]} if got["renamed"] else {}),
            **({"libraries": got["libraries"]} if got["libraries"] else {}),
            "next": "Une sus entradas y salidas con lo de aquí por el nombre de la red, y comprueba que tensiones y corrientes valen para este diseño."}
