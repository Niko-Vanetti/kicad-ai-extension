# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Los bloques de una hoja, juntos y alineados, y el repaso que se hace solo antes de darla por acabada."""

from __future__ import annotations

from typing import Iterable

from . import compact, spots, tree, wiring
from .link import EditorBusy, EditorError, EditorLink, EditorStopped
from .sheet import LiveSheet, SheetError, _touch, _union
from .spots import Box
from .wiring import GRID, cell

GAP = 4 * GRID          # entre marco y marco
EDGE = 12.7             # hasta el borde de la hoja
BETTER = 0.85           # solo se mueven si el conjunto ocupa bastante menos
SHAPE = 1.41            # ancho por alto de una hoja


def _clusters(sheet: LiveSheet) -> tuple[list[list[str]], set[str]]:
    """Los marcos que van juntos porque un cable los une, y los que no se pueden mover."""
    state = sheet.state
    inside = {t: refs for t, refs in tree.titles_of(state).items() if refs}
    home = {r.lower(): t for t, refs in inside.items() for r in refs}
    side = {t: t for t in inside}

    def top(t: str) -> str:
        while side[t] != t:
            t = side[t]
        return t

    stuck = {t for t, refs in inside.items() if t not in sheet.link.blocks or compact.by_hand(sheet, refs)}
    for t, refs in inside.items():
        for s in (s for r in refs for s in sheet.symbols(r)):
            for p in s["pins"]:
                for o, _p in wiring.cluster_at(state, cell(p["at"])).pins:
                    if o["power"]:
                        continue
                    if (other := home.get(o["ref"].lower())) is None:
                        stuck.add(t)                # unido a una pieza sin marco
                    else:
                        side[top(other)] = top(t)
    out: dict[str, list[str]] = {}
    for t in inside:
        out.setdefault(top(t), []).append(t)
    held = {t for some in out.values() if stuck & set(some) for t in some}
    return [some for some in out.values() if not held & set(some)], held


def _pack(sizes: list[tuple[float, float]], order: list[int], limit: float, turn: bool) -> list[tuple[float, float]]:
    """En columnas de hasta `limit` de alto (o en filas, con `turn`), con los bordes alineados."""
    out = [(0.0, 0.0)] * len(sizes)
    across = along = wide = 0.0
    for i in order:
        w, h = sizes[i][::-1] if turn else sizes[i]
        if along and along + h > limit:
            across, along, wide = across + wide + GAP, 0.0, 0.0
        out[i] = (along, across) if turn else (across, along)
        along, wide = along + h + GAP, max(wide, w)
    return out


def _room(boxes: Iterable[Box]) -> float:
    """La hoja que hace falta para esas cajas, con su forma apaisada."""
    x0, y0, x1, y1 = _union(boxes)
    return max(x1 - x0, (y1 - y0) * SHAPE) ** 2


def plan(boxes: list[Box], page: tuple[float, float], fixed: list[Box]) -> list[tuple[float, float]] | None:
    """Cuánto mover cada caja para que queden juntas y alineadas. None: ya están bien o no caben."""
    if len(boxes) < 2:
        return None
    sizes = [(b[2] - b[0], b[3] - b[1]) for b in boxes]
    middle = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for b in boxes]
    every = range(len(boxes))
    orders = [sorted(every, key=lambda i: (boxes[i][0], boxes[i][1])), sorted(every, key=lambda i: (boxes[i][1], boxes[i][0])),
              sorted(every, key=lambda i: -sizes[i][0] * sizes[i][1]), sorted(every, key=lambda i: -sizes[i][1]),
              sorted(every, key=lambda i: -sizes[i][0])]
    fixed = [*fixed, *spots.title_block(page)]
    room = page[0] - 2 * EDGE, page[1] - 2 * EDGE
    best = None
    for turn in (False, True):
        tall = max(s[0 if turn else 1] for s in sizes)
        for order in orders:
            limit = tall
            while limit <= room[0 if turn else 1] + 0.01:
                at = _pack(sizes, order, limit + 0.01, turn)
                limit += 2 * GRID
                put = [(x, y, x + w, y + h) for (x, y), (w, h) in zip(at, sizes)]
                _x, _y, width, height = _union(put)
                if width > room[0] or height > room[1]:
                    continue
                # Lo que estaba a la izquierda, a la izquierda: así se sigue leyendo de la entrada a la salida.
                swapped = sum(middle[i][0] + 20 < middle[j][0] and put[i][0] > put[j][0] + 1 for i in every for j in every)
                cost = _room(put) * (1 + 0.3 * swapped / len(boxes))
                if best is not None and cost >= best[0]:
                    continue
                for dx, dy in (((page[0] - width) / 2, (page[1] - height) / 2), ((page[0] - width) / 2, EDGE), (EDGE, EDGE)):
                    moves = [tuple(round((p[k] + d - b[k]) / GRID) * GRID for k, d in ((0, dx), (1, dy))) for p, b in zip(put, boxes)]
                    new = [(b[0] + m[0], b[1] + m[1], b[2] + m[0], b[3] + m[1]) for b, m in zip(boxes, moves)]
                    if not any(_touch(n, f) for n in new for f in fixed):
                        best = cost, moves, _room(put)
                        break
    return best[1] if best and best[2] < BETTER * _room(boxes) else None


def _gather(sheet: LiveSheet) -> bool:
    free, _held = _clusters(sheet)
    if len(free) < 2:
        return False
    titles = tree.titles_of(sheet.state)
    found = [({t: next(iter(sheet._framed(t).values())) for t in some}, sheet._group([r for t in some for r in titles[t]])[0])
             for some in free]
    boxes = [_union([*frames.values(), sheet._extent(group)]) for frames, group in found]
    ids = {i for frames, group in found for bag in group.values() for i in bag} | {i for some in free for t in some for i in sheet._framed(t)}
    seen = spots.Occupied(sheet.state, ids)
    others = [o["box"] for o in sheet.state["others"] if o["id"] not in ids]
    if any(_touch(b, o) for b in boxes for o in others):
        return False                    # una nota o un dibujo dentro de un marco se quedaría atrás
    moves = plan(boxes, tuple(sheet.state["page"]), [*seen.boxes, *seen.wires, *others])
    if not moves:
        return False
    sheet.link.progress("Alineando los bloques")
    todo = [i for i, m in enumerate(moves) if abs(m[0]) + abs(m[1]) > 0.1]
    now = dict(enumerate(boxes))

    def go(i: int, dx: float, dy: float) -> None:
        frames, _old = found[i]
        group = sheet._group([r for t in frames for r in titles[t]])[0]
        sheet._shift(group, dx, dy)
        for t, b in frames.items():
            sheet._frame(t, (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy))
            frames[t] = b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy
        now[i] = now[i][0] + dx, now[i][1] + dy, now[i][2] + dx, now[i][3] + dy

    aside = sheet.state["page"][0] + 20 * GRID
    while todo:
        def clear(i: int) -> bool:
            b = boxes[i][0] + moves[i][0], boxes[i][1] + moves[i][1], boxes[i][2] + moves[i][0], boxes[i][3] + moves[i][1]
            return not any(_touch(b, now[j]) for j in now if j != i)
        i = next((i for i in todo if clear(i)), None)
        if i is None:                   # se cierran el paso unos a otros: uno espera fuera de la hoja
            i = next(i for i in todo if now[i] == boxes[i])
            dx = round((aside - now[i][0]) / GRID) * GRID
            aside += now[i][2] - now[i][0] + 10 * GRID
            go(i, dx, 0.0)
            continue
        go(i, boxes[i][0] + moves[i][0] - now[i][0], boxes[i][1] + moves[i][1] - now[i][1])
        todo.remove(i)
    return True


def gather(sheet: LiveSheet) -> bool:
    """Junta y alinea los bloques que dibujó la IA. Los que tocó la persona, y lo que no tiene marco, no se mueven."""
    sheet.refresh()
    if tree.only_boxes(sheet.state):
        return False
    return bool(sheet.keeping_nets(lambda: _gather(sheet)))


def settle(link: EditorLink, pause_s: float | None = None) -> list[str]:
    """Repasa las hojas donde la IA puso o quitó algo: aprieta sus bloques, quita marcos vacíos y los alinea.
    Vuelve a la hoja que se veía. Devuelve las que repasó."""
    if not link.dirty:
        return []
    done: list[str] = []
    try:
        sheet = LiveSheet(link) if pause_s is None else LiveSheet(link, pause_s)
        back = sheet.state["sheet"]
        for path in sorted(link.dirty):
            if path != "/" and path not in sheet.state.get("sheets", []):
                link.dirty.discard(path)
                continue
            if sheet.state["sheet"] != path:
                sheet.open(path.strip("/").split("/")[-1] or "/")
            if (sheet.state.get("person") or {}).get("here"):
                continue                # la está usando la persona: queda para la próxima vez
            link.dirty.discard(path)
            title = path.strip("/").split("/")[-1]
            link.progress(f"Ordenando {title}" if title else "Ordenando los bloques")
            try:
                framed = {t for t, refs in tree.titles_of(sheet.state).items() if refs}
                if framed <= set(link.blocks):
                    compact.tidy(sheet)
                else:                   # lo que ya estaba en la hoja no se toca
                    for t in framed & set(link.blocks):
                        compact.tidy(sheet, link.blocks[t])
                gather(sheet)
                sheet.letter()
                sheet.unstick()
                sheet.hold()
                done.append(title or "/")
            except (SheetError, EditorError) as err:
                if isinstance(err, (EditorBusy, EditorStopped)):
                    raise
                sheet.refresh()
        if sheet.state["sheet"] != back:
            sheet.open(back.strip("/").split("/")[-1] or "/")
        sheet.finish()
    except EditorBusy:
        pass                            # la persona usa el editor: el dibujo se queda como está
    return done
