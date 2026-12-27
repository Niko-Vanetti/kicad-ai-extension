# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Los circuitos que se repiten dentro de un bloque (tres pulsadores, cuatro canales), en fila y a la misma
altura, cada uno en su propio cuadro discontinuo dentro del marco del bloque."""

from __future__ import annotations

import re
from typing import Callable

from . import compact, tree, wiring
from .sheet import LiveSheet, SheetError, _touch
from .spots import Box
from .wiring import GRID, cell

PAD = 2.0               # del circuito a su cuadro
BETWEEN = 2 * GRID      # entre cuadro y cuadro


def take_out(state: dict) -> None:
    """Los cuadros sin título de dentro de un marco van aparte: no son un bloque ni un estorbo."""
    frames = [f for f in state["others"] if f["kind"] == "frame"]
    texts = [t["box"] for t in state["others"] if t["kind"] == "text" and t.get("text")]

    def titled(f: dict) -> bool:
        return any(all(-0.5 < t[k] - f["box"][k] < 4 for k in (0, 1)) for t in texts)

    outer = [f["box"] for f in frames if titled(f)]
    state["cells"] = [f for f in frames if not titled(f) and any(
        o[0] <= f["box"][0] and o[1] <= f["box"][1] and f["box"][2] <= o[2] and f["box"][3] <= o[3] for o in outer)]
    ids = {f["id"] for f in state["cells"]}
    state["others"] = [o for o in state["others"] if o["id"] not in ids]


def islands(sheet: LiveSheet, refs: list[str]) -> list[list[str]]:
    """Las piezas de un bloque, por circuitos: las que une algún cable que no sea de alimentación."""
    left, out = {r.lower(): r for r in refs}, []
    while left:
        todo, mine = [next(iter(left))], []
        while todo:
            if (one := todo.pop()) not in left:
                continue
            mine.append(left.pop(one))
            for s in sheet.symbols(one):
                for p in s["pins"]:
                    net = wiring.cluster_at(sheet.state, cell(p["at"]))
                    if not any(o["power"] for o, _p in net.pins):
                        todo += [o["ref"].lower() for o, _p in net.pins]
        out.append(mine)
    return out


def _main(sheet: LiveSheet, refs: list[str]) -> dict:
    """La pieza que da nombre al circuito: la que no es pasiva, y si hay varias la más grande."""
    parts = [s for r in refs for s in sheet.symbols(r)]
    return max(parts, key=lambda s: (not re.match(r"(R|C|L|TP|F|FB)\d", s["ref"]), len(s["pins"]),
                                     round((s["body"][2] - s["body"][0]) * (s["body"][3] - s["body"][1]), 1)))


def repeated(sheet: LiveSheet, refs: list[str]) -> list[list[str]]:
    """Los circuitos del bloque, de izquierda a derecha, si son varios y del mismo tipo. Si no, nada."""
    some = islands(sheet, refs)
    if len(some) < 2 or any(len(i) < 2 for i in some):
        return []
    mains = [_main(sheet, i) for i in some]
    if len({re.sub(r"\d.*", "", m["ref"]) for m in mains}) > 1 or len({len(m["pins"]) for m in mains}) > 1:
        return []
    return [i for _x, i in sorted(zip([m["at"][0] for m in mains], some), key=lambda t: t[0])]


def carry(boxes: list[Box], moves: list[tuple[float, float]], width: float, go: Callable[[int, float, float], None]) -> None:
    """Lleva cada caja a su sitio sin pasar por encima de otra: si se cierran el paso, una espera fuera de la hoja."""
    todo, now = [i for i, m in enumerate(moves) if abs(m[0]) + abs(m[1]) > 0.1], dict(enumerate(boxes))

    def shift(b: Box, dx: float, dy: float) -> Box:
        return b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy

    aside = width + 20 * GRID
    while todo:
        i = next((i for i in todo if not any(_touch(shift(boxes[i], *moves[i]), now[j]) for j in now if j != i)), None)
        if i is None:
            i = next(i for i in todo if now[i] == boxes[i])
            dx, dy = round((aside - now[i][0]) / GRID) * GRID, 0.0
            aside += now[i][2] - now[i][0] + 10 * GRID
        else:
            dx, dy = boxes[i][0] + moves[i][0] - now[i][0], boxes[i][1] + moves[i][1] - now[i][1]
            todo.remove(i)
        go(i, dx, dy)
        now[i] = shift(now[i], dx, dy)


def _row(sheet: LiveSheet, title: str, refs: list[str], some: list[list[str]]) -> None:
    boxes = [sheet._extent(sheet._group(i)[0]) for i in some]
    mains = [_main(sheet, i) for i in some]
    moves, x = [], boxes[0][0]
    for b, m in zip(boxes, mains):
        moves.append((round((x - b[0]) / GRID) * GRID, round((mains[0]["at"][1] - m["at"][1]) / GRID) * GRID))
        x = b[2] + moves[-1][0] + 2 * PAD + BETWEEN
    carry(boxes, moves, sheet.state["page"][0], lambda i, dx, dy: sheet._shift(sheet._group(some[i])[0], dx, dy))
    if note := sheet.block(title, refs):
        raise SheetError(note)          # no cabe en fila: se queda como estaba


def line_up(sheet: LiveSheet) -> None:
    """Pone en fila los circuitos repetidos de los bloques que dibujó la IA."""
    clear(sheet)
    for title, refs in tree.titles_of(sheet.state).items():
        if title not in sheet.link.blocks or compact.by_hand(sheet, refs) or not (some := repeated(sheet, refs)):
            continue
        try:
            sheet.keeping_nets(lambda title=title, refs=refs, some=some: _row(sheet, title, refs, some))
        except SheetError:
            continue


def clear(sheet: LiveSheet) -> None:
    """Quita los cuadros interiores que puso la IA."""
    if gone := [c["id"] for c in sheet.state["cells"] if c["id"] not in sheet.state["hand"]]:
        sheet.link.do("delete", ids=gone)
        sheet.refresh()


def draw(sheet: LiveSheet) -> None:
    """Un cuadro discontinuo por circuito repetido, todos igual de altos. Solo toca los que ya no están en su sitio."""
    want: list[Box] = []
    for title, refs in tree.titles_of(sheet.state).items():
        if title not in sheet.link.blocks or not refs or not (some := repeated(sheet, refs)):
            continue
        ext = [sheet._extent(sheet._group(i)[0]) for i in some]
        level = max(m["at"][1] for m in (_main(sheet, i) for i in some)) - min(m["at"][1] for m in (_main(sheet, i) for i in some)) < 0.1
        top, low = min(b[1] for b in ext) - PAD, max(b[3] for b in ext) + PAD
        these = [(b[0] - PAD, top if level else b[1] - PAD, b[2] + PAD, low if level else b[3] + PAD) for b in ext]
        frame = next(iter(sheet._framed(title).values()))
        inside = all(frame[0] < b[0] and frame[1] + 3 < b[1] and b[2] < frame[2] and b[3] < frame[3] for b in these)
        if inside and not any(_touch(a, b) for k, a in enumerate(these) for b in these[:k]):
            want += these
    have = [c for c in sheet.state["cells"] if c["id"] not in sheet.state["hand"]]
    stay = [c for c in have if any(max(abs(a - b) for a, b in zip(c["box"], w)) < 0.5 for w in want)]
    if gone := [c["id"] for c in have if c not in stay]:
        sheet.link.do("delete", ids=gone)
    new = [w for w in want if not any(max(abs(a - b) for a, b in zip(c["box"], w)) < 0.5 for c in stay)]
    for b in new:
        sheet.link.do("block", x0=b[0], y0=b[1], x1=b[2], y1=b[3], text="")
    if gone or new:
        sheet.refresh()
