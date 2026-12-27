# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Dónde va la referencia y el valor de cada pieza: pegados a ella, pequeños y sin nada encima.

En una pieza de dos pines van a un lado (o arriba y abajo si está tumbada). Si a la derecha estorban,
a la izquierda: así dos condensadores gemelos caben juntos, con las letras hacia fuera."""

from __future__ import annotations

from typing import Iterable, Iterator

from . import spots, wiring
from .spots import grow, touch
from .wiring import Box

SMALL = spots.LETTERS          # mm de letra
LETTER = 0.93                   # ancho de una letra respecto a su altura
TIGHT = 0.3                     # lo que se pueden acercar más si no hay otro hueco
GAP = 0.5                       # aire entre la pieza y sus letras
Names = dict[str, tuple[float, float, str]]     # campo -> x, y, lado desde el que se escribe


def wide(text: str, size: float = SMALL) -> float:
    return len(text) * size * LETTER


def text_box(spot: tuple[float, float, str], text: str, size: float) -> Box:
    x, y, side = spot
    long, tall = wide(text, size), size * 0.65
    left = x if side == "left" else x - long if side == "right" else x - long / 2
    return left, y - tall, left + long, y + tall


def two_pins(s: dict) -> bool:
    return not s["power"] and len(s["pins"]) == 2


def upright(s: dict) -> bool:
    a, b = (p["at"] for p in s["pins"])
    return abs(a[0] - b[0]) < abs(a[1] - b[1])


def beside(s: dict, side: str, size: float = SMALL, far: float = 0) -> Names:
    """Las dos líneas, una encima de otra, a la derecha o a la izquierda."""
    b, y, line = s["body"], (s["body"][1] + s["body"][3]) / 2, size * 0.8
    x, way = (b[2] + GAP + far, "left") if side == "right" else (b[0] - GAP - far, "right")
    return {"Reference": (x, y - line, way), "Value": (x, y + line, way)}


def _options(s: dict, size: float) -> Iterator[Names]:
    b, line = s["body"], size * 1.6
    if s["power"]:
        # Sobre su flecha (o debajo, si va hacia abajo); si estorba, a un lado.
        down = (b[1] + b[3]) / 2 > s["pins"][0]["at"][1] if s["pins"] else False
        x, y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        yield {"Value": (x, b[3] + 0.9 if down else b[1] - 0.9, "center")}
        yield {"Value": (b[2] + GAP, y, "left")}
        yield {"Value": (b[0] - GAP, y, "right")}
        return
    x = (b[0] + b[2]) / 2
    top, low = b[1] - GAP - size * 0.65, b[3] + GAP + size * 0.65
    if two_pins(s) and upright(s):
        for far in (0, 1.27, 2.54):
            yield beside(s, "right", size, far)
            yield beside(s, "left", size, far)
        return
    for far in (0, 1.27, 2.54, 5.08):
        yield {"Reference": (x, top - line - far, "center"), "Value": (x, top - far, "center")}
        yield {"Reference": (x, low + far, "center"), "Value": (x, low + line + far, "center")}
        if not two_pins(s):
            # Con un cable que sale por el centro: a un lado de él, o también del número de su patilla.
            for dx, way in ((1.27, "left"), (-1.27, "right"), (2.2, "left"), (-2.2, "right")):
                yield {"Reference": (x + dx, top - line - far, way), "Value": (x + dx, top - far, way)}
                yield {"Reference": (x + dx, low + far, way), "Value": (x + dx, low + line + far, way)}
            yield beside(s, "right", size, far + 3)
            yield beside(s, "left", size, far + 3)
        elif not far:
            yield {"Reference": (x, top, "center"), "Value": (x, low, "center")}
            # Entre dos cables a una patilla de distancia: una letra arriba y otra abajo, muy justas.
            yield {"Reference": (x, top + TIGHT, "center"), "Value": (x, low - TIGHT, "center")}
            for dx in (-1.27, 1.27):        # corridas, si a un lado hay una patilla o una masa
                yield {"Reference": (x + dx, low, "center"), "Value": (x + dx, low + line, "center")}
                yield {"Reference": (x + dx, top - line, "center"), "Value": (x + dx, top, "center")}


def boxes(s: dict, names: Names, size: float) -> list[Box]:
    words = {"Reference": s["ref"], "Value": spots.net_name(s) if s["power"] else s["value"]}
    return [text_box(at, words[k], size) for k, at in names.items() if words[k]]


def _own(s: dict) -> list[Box]:
    """Las patas de un chip, con su número, que va encima de la pata o a su izquierda si es vertical.
    Con los nombres fuera del dibujo van en ese lado, y los números en el otro."""
    if len(s["pins"]) <= 2:
        return []
    legs = [spots._leg(s, p) for p in s["pins"]]
    other = s.get("names_out", False)
    return [(b[0] - 1.6, b[1], b[2] + 1.6 * other, b[3]) if b[3] - b[1] > b[2] - b[0]
            else (b[0], b[1] - 1.4, b[2], b[3] + 1.4 * other) for b in legs]


def clutter(state: dict, but: str) -> tuple[list[Box], list[Box]]:
    """Lo que no puede tapar un nombre: dibujos y cables, y los demás nombres."""
    solid = [grow(o["body"], 0.5) for o in state["symbols"] if o["id"] != but] \
        + [b for o in state["symbols"] if o["id"] != but for b in (_own(o) or [spots._leg(o, p) for p in o["pins"]])] \
        + [spots.line(w["a"], w["b"], 0.25) for w in state["wires"]] \
        + [o["box"] for o in state["others"] if o["kind"] != "frame"] \
        + [side for o in state["others"] if o["kind"] == "frame" for side in _edges(o["box"])] \
        + spots.title_block(state["page"])
    # Dos nombres en la misma línea piden aire entre ellos, o se leen como uno solo.
    words = [(b[0] - 0.7, b[1] + 0.15, b[2] + 0.7, b[3] - 0.15)
             for b in (*(t for o in state["symbols"] if o["id"] != but for t in o["texts"]), *(la["box"] for la in state["labels"]))]
    return solid, words


def _edges(b: Box) -> list[Box]:
    return [(b[0] - .1, b[1], b[0] + .1, b[3]), (b[2] - .1, b[1], b[2] + .1, b[3]),
            (b[0], b[1] - .1, b[2], b[1] + .1), (b[0], b[3] - .1, b[2], b[3] + .1)]


def astray(s: dict, texts: list) -> bool:
    """Las letras de una pieza pequeña quedaron tan lejos que parecen de su vecina."""
    b = s["body"]
    return two_pins(s) and bool(texts) and min(
        max(t[0] - b[2], b[0] - t[2], t[1] - b[3], b[1] - t[3]) for t in texts) > 2


def best(state: dict, s: dict) -> tuple[Names, float, int] | None:
    """El primer sitio limpio, o el que menos estorba: (sitio, letra, estorbos)."""
    size = SMALL
    if s["power"] and spots.net_name(s) == "GND":
        return {}, size, 0          # la masa va sin letrero
    solid, words = clutter(state, s["id"])
    solid += [s["body"], *_own(s)]
    found = None
    for names in _options(s, size):
        mine = boxes(s, names, size)
        if not all(spots.on_page(b, state["page"]) for b in mine):
            continue
        bad = sum(touch(b, o) for b in mine for o in solid) * 3 + 2 * sum(touch(b, o) for b in mine for o in words) + astray(s, mine)
        if found is None or bad < found[2]:
            found = names, size, bad
        if not bad:
            break
    return found


def messy(state: dict, s: dict) -> int:
    """Cuántas cosas tapan ahora los nombres de una pieza."""
    solid, words = clutter(state, s["id"])
    solid += _own(s)
    mine = [grow(t, -0.15) for t in s["texts"]]
    return sum(touch(b, o) for b in mine for o in solid) * 3 + 2 * sum(touch(b, o) for b in mine for o in words) + astray(s, mine)


def mark(s: dict) -> tuple:
    """Dónde están ahora las letras de una pieza."""
    return tuple(tuple(round(v, 2) for v in t) for t in s["texts"])


def order(names: Names, size: float) -> dict:
    return {"size": size, "at": {k: [round(x, 4), round(y, 4), side] for k, (x, y, side) in names.items()}}


def arrange(link, state: dict, which: Iterable[dict]) -> int:
    """Recoloca los nombres de esas piezas si tapan algo o aún no se pusieron. Devuelve cuántas cambió
    y deja `state` al día."""
    changed = 0
    for turn in range(2):
        moved = 0
        for s in which:
            # Si KiCad las recolocó al mover la pieza, ya no están donde las dejamos.
            same = link.named.get(s["id"]) == mark(s)
            now = messy(state, s)
            if same and not now:
                continue
            new = best(state, s)
            if new is None or (same and new[2] >= now) or (not two_pins(s) and not now):
                continue
            names, size, _bad = new
            done = link.do("edit", id=s["id"], names=order(names, size))
            s["texts"] = done["texts"]
            link.named[s["id"]] = mark(s)
            moved += 1
        changed += moved
        if not moved:
            break
    return changed
