# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""La serigrafía: cada referencia pegada a su pieza, sin pisar pads ni otra letra, y los pines de los conectores con su nombre.

Si no cabe, antes se gira o se encoge que se aleja: una referencia suelta en medio de la placa no dice de quién es.
"""

from __future__ import annotations

import math
import re

from ..fab.pcbfile import _child, _children
from ..sim.stimulus import is_ground
from .model import BOX, Layout, Part, _layer, _xy, leaf, turn, turn_box

SIZES = (0.8, 0.7, 0.6)     # mm de alto. Por debajo de 0,8 algunas fábricas no la garantizan
MIN_STROKE = 0.12           # mm: trazo mínimo para que la serigrafía sea legible
STROKE = 0.15               # grueso, en veces el alto
AIR = 0.12
WIDE, TALL = 1.02, 1.3     # lo que ocupa cada letra de KiCad con su trazo, en veces el alto


def text_box(text: str, size: float, x: float, y: float, rot: float) -> BOX:
    w, h = len(text) * size * WIDE, size * TALL
    if round(rot / 90) % 2:
        w, h = h, w
    return x - w / 2, y - h / 2, x + w / 2, y + h / 2


def _hit(a: BOX, b: BOX, air: float = 0.0) -> bool:
    return a[0] < b[2] + air and b[0] < a[2] + air and a[1] < b[3] + air and b[1] < a[3] + air


class _Map:
    """Cajas en cuadrículas de 5 mm: solo se miran las de alrededor."""

    def __init__(self) -> None:
        self.cells: dict[tuple[int, int], list[BOX]] = {}

    def _keys(self, b: BOX):
        return [(i, j) for i in range(int(b[0] // 5), int(b[2] // 5) + 1) for j in range(int(b[1] // 5), int(b[3] // 5) + 1)]

    def add(self, b: BOX) -> None:
        for k in self._keys(b):
            self.cells.setdefault(k, []).append(b)

    def hits(self, b: BOX, air: float = AIR) -> bool:
        grown = (b[0] - air, b[1] - air, b[2] + air, b[3] + air)
        return any(_hit(grown, c) for k in self._keys(grown) for c in self.cells.get(k, ()))


def _moved(b: BOX, x: float, y: float) -> BOX:
    return b[0] + x, b[1] + y, b[2] + x, b[3] + y


def labels(layout: Layout, at: dict[str, tuple[float, float, float]], outline: BOX,
           holes: list[tuple[float, float, float]] = (),
           missing: list[str] | None = None, only: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    """(dónde va cada referencia, los nombres de pines que se añaden). Las piezas de abajo no se tocan.
    only: solo las de esas piezas; las letras de las demás se quedan donde están."""
    first: list[str] = []
    best = None
    for _ in range(4):                  # a la que no le cupo se le deja elegir sitio antes que a las demás
        lost: list[str] = []
        got = _labels(layout, at, outline, holes, lost, only, first)
        if best is None or len(lost) < len(best[1]):
            best = got, lost
        if not lost or set(lost) <= set(first):
            break
        first += [r for r in lost if r not in first]
    if missing is not None:
        missing += best[1]
    return best[0]


def _labels(layout: Layout, at: dict, outline: BOX, holes, missing: list[str], only: set[str] | None,
            first: list[str]) -> tuple[list[dict], list[dict]]:
    ink, bodies = _Map(), _Map()
    parts = {r: p for r, p in layout.parts.items() if r in at and not p.bottom}
    for r, p in parts.items():
        x, y, rot = at[r]
        for pad in p.pads:
            ink.add(_moved(turn_box(pad.box, rot), x, y))
        for x0, y0, x1, y1, w in p.silk:
            ink.add(_moved(turn_box((x0 - w / 2, y0 - w / 2, x1 + w / 2, y1 + w / 2), rot), x, y))
        bodies.add(_moved(turn_box(p.body, rot), x, y))
        for t in p.texts if only is not None and r not in only else ():
            if not t["hidden"] and t["layer"] == "F.SilkS":
                ink.add(text_box(t["text"], t["size"], *(a + b for a, b in zip(turn(t["x"], t["y"], rot), (x, y))), t["rot"]))
    for b in layout.voids():
        ink.add((b[0] - 0.3, b[1] - 0.3, b[2] + 0.3, b[3] + 0.3))       # fuera de la placa no hay letras
    for x, y, d in holes:
        ink.add((x - d / 2, y - d / 2, x + d / 2, y + d / 2))
    inside = (outline[0] + 0.3, outline[1] + 0.3, outline[2] - 0.3, outline[3] - 0.3)

    def free(b: BOX) -> bool:
        return inside[0] <= b[0] and inside[1] <= b[1] and b[2] <= inside[2] and b[3] <= inside[3] and not ink.hits(b) and not bodies.hits(b, 0.05)

    refs, names = [], []
    # Primero las que menos sitio tienen: las pequeñas rodeadas de otras.
    order = sorted((p for r, p in parts.items() if only is None or r in only),
                   key=lambda p: (p.ref not in first, (p.court[2] - p.court[0]) * (p.court[3] - p.court[1]), p.ref))
    for p in [q for q in order if named_pads(q)]:
        names += _pin_names(p, at[p.ref], free, ink)
    for p in order:
        if (word := function_of(p)) and (spot := _function_spot(p, at[p.ref], word, free)):
            tx, ty, size, turned = spot
            ink.add(text_box(word, size, tx, ty, turned))
            names.append({"text": word, "x": round(tx, 3), "y": round(ty, 3), "rot": turned, "size": size,
                          "width": max(MIN_STROKE, round(size * STROKE, 3))})
    for p in order:
        x, y, rot = at[p.ref]
        box = _moved(turn_box(p.body, rot), x, y)
        for pad in p.pads:
            b = _moved(turn_box(pad.box, rot), x, y)
            box = min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3])
        # Primero se intenta con 0,8 mm (trazo >= 0,12 mm) fuera; luego dentro libre; solo al final se encoge.
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        wide = box[2] - box[0] >= box[3] - box[1]
        spot = _near(p.ref, box, free, sizes=(SIZES[0],))
        if spot is None:
            cand = (cx, cy, SIZES[0], 0 if wide else 90)
            if not ink.hits(text_box(p.ref, cand[2], cand[0], cand[1], cand[3]), 0.05):
                spot = cand
        if spot is None:
            spot = _near(p.ref, box, free, sizes=SIZES[1:])
        if spot is None:
            inner = [(cx, cy, s, 0 if wide else 90) for s in (*SIZES[1:], 0.5)]
            spot = next((s for s in inner if not ink.hits(text_box(p.ref, s[2], s[0], s[1], s[3]), 0.05)), None)
        if spot is None:
            missing.append(p.ref)
            continue
        tx, ty, size, turned = spot
        ink.add(text_box(p.ref, size, tx, ty, turned))
        width = max(MIN_STROKE, round(size * STROKE, 3))
        refs.append({"ref": p.ref, "x": round(tx, 3), "y": round(ty, 3), "size": size, "width": width, "rot": turned})
    return refs, names


def function_of(p: Part) -> str:
    """Para qué sirve un pulsador, si su valor lo dice (RESET, BOOT, MODO); un modelo (TS-1088, SW_Push) no lo dice."""
    word = p.value.strip()
    plain = re.fullmatch(r"[^\W\d_]+(?: ?[^\W_]+)?", word) and len(word) <= 12
    if not re.match(r"(SW|S|BTN)\d", p.ref) or not plain or re.match(r"(push|button|switch|pulsador|bot[oó]n|tact|key ?switch)", word, re.I):
        return ""
    return word.upper()


def _function_spot(p: Part, at, word: str, free) -> tuple[float, float, float, float] | None:
    """Encima del pulsador, donde se le guardó sitio: en una fila de iguales, todas las funciones quedan en el mismo lado."""
    x, y, rot = at
    box = [p.body, *(q.box for q in p.pads)]
    top = min([b[1] for b in box] + [min(y0, y1) - w / 2 for _, y0, _, y1, w in p.silk])
    for size in SIZES:
        for run in (0, 0.4, -0.4, 0.8, -0.8, 1.2, -1.2):                # una vía en medio se esquiva corriéndolo un poco
            dx, dy = turn((p.body[0] + p.body[2]) / 2 + run, top - size * TALL / 2 - 0.18, rot)
            spot = x + dx, y + dy, size, 90 if round(rot / 90) % 2 else 0
            if free(text_box(word, size, *spot[:2], spot[3])):
                return spot
    box = [_moved(turn_box(b, rot), x, y) for b in box]
    return _near(word, (min(b[0] for b in box), min(b[1] for b in box), max(b[2] for b in box), max(b[3] for b in box)), free)


def _near(text: str, box: BOX, free, sizes=SIZES) -> tuple[float, float, float, float] | None:
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    best = None
    for size in sizes:
        w, h = len(text) * size * WIDE, size * TALL
        spots = []
        for off in (0.18, 0.4, 0.8):
            up, side = h / 2 + off, h / 2 + off
            for k in (0, 1, -1, 2, -2, 3, -3):
                run = k * (x1 - x0) / 6
                spots += [(cx + run, y0 - up, 0, off + abs(run) * 0.3), (cx + run, y1 + up, 0, off + abs(run) * 0.3 + 0.02)]
                run = k * (y1 - y0) / 6
                tall = 0.15 if y1 - y0 < x1 - x0 else 0.0          # girada, mejor junto a una pieza de pie
                spots += [(x1 + side, cy + run, 90, off + abs(run) * 0.3 + tall), (x0 - side, cy + run, 90, off + abs(run) * 0.3 + tall)]
                flat = w / 2 + off
                spots += [(x1 + flat, cy + run, 0, off + abs(run) * 0.3 + 0.2), (x0 - flat, cy + run, 0, off + abs(run) * 0.3 + 0.2)]
        for x, y, rot, cost in sorted(spots, key=lambda s: s[3]):
            cost += (SIZES[0] - size) * 2.5
            if best and cost >= best[0]:
                break
            if free(text_box(text, size, x, y, rot)):
                best = cost, (x, y, size, rot)
                break
    return best and best[1]


def named_pads(p: Part) -> list:
    """Los bornes de un conector de cable, que llevan su nombre al lado. Un USB no: ya se sabe cuál es cuál."""
    pads = [q for q in p.pads if q.net and not q.net.startswith("unconnected-")]
    if not p.mouth or not re.match(r"(J|P|X|CN|CON|TB|BT)\d", p.ref) or not 2 <= len(pads) <= 12 or len({q.n for q in pads}) != len(pads) \
            or min(q.drill for q in pads) < 0.8:
        return []
    return pads


def _words(pads: list) -> list[str]:
    raw = [re.sub(r"^(Net-\()|\)$", "", leaf(q.net)) for q in pads]
    words = [w[:10] for w in raw]
    if len(set(words)) < len(set(raw)):
        words = [w if words.count(w[:10]) == 1 else (w[:4] + "_" + w[-5:]) if len(w) > 10 else w for w in raw]
    return words


def old_names(layout: Layout, refs) -> list[str]:
    """Los nombres de borne que se pusieron junto a esos conectores: si se mueven, sobran donde estaban."""
    texts = [(str(t[1]), _xy(t, "at"), str((_child(t, "uuid") or ["", ""])[1])) for t in _children(layout.tree, "gr_text")
             if _layer(t) == "F.SilkS"]
    out = []
    for p in (layout.parts[r] for r in refs):
        if word := function_of(p):
            out += [i for text, at, i in texts if i and text == word and i not in out and math.dist(at, (p.x, p.y)) < 15]
        pads = named_pads(p)
        for q, word in zip(pads, _words(pads)):
            out += [i for text, at, i in texts if i and text == word and i not in out and math.dist(at, p.spot(q)) < 15]
    return out


def _pin_names(p: Part, at, free, ink: _Map) -> list[dict]:
    """Junto a cada borne, su red: es lo que se mira al conectar un cable."""
    pads = named_pads(p)
    if not pads:
        return []
    x, y, rot = at
    mx, my = turn(*p.mouth, rot)
    box = _moved(turn_box(p.body, rot), x, y)
    spots = [turn(q.x, q.y, rot) for q in pads]
    words = _words(pads)
    longest = max(map(len, words))
    # Todos igual: el mismo tamaño, el mismo giro y a la misma distancia. Si uno no cabe, se cambian todos.
    ways = [(size, off, across) for across in (False, True) for size in (*SIZES[:2], 0.65, SIZES[2]) for off in (0.2, 0.45, 0.8, 1.2)]
    for size, off, across in ways:
        w, h = longest * size * WIDE, size * TALL
        deep = (w if across else h) / 2 + off
        if abs(my) >= abs(mx):
            row = [(px + x, box[1] - deep if my > 0 else box[3] + deep, 90 if across else 0) for px, _ in spots]
        else:
            row = [(box[0] - deep if mx > 0 else box[2] + deep, py + y, 0 if across else 90) for _, py in spots]
        boxes = [text_box(t, size, *s) for t, s in zip(words, row)]
        if all(map(free, boxes)) and not any(_hit(a, b, AIR) for k, a in enumerate(boxes) for b in boxes[:k]):
            for b in boxes:
                ink.add(b)
            width = max(MIN_STROKE, round(size * STROKE, 3))
            return [{"text": t, "x": round(s[0], 3), "y": round(s[1], 3), "rot": s[2], "size": size, "width": width}
                    for t, s in zip(words, row)]
    return []
