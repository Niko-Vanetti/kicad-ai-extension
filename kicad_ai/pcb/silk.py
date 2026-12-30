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
NAME_STROKE = 0.121         # mm: con este grueso se reconoce, otro día, lo que rotuló KiCad AI
TITLE_SIZES, TITLE_STROKE = (1.0, 0.9, 0.8), 0.161
FRAME_LINE, FRAME_GAP, BEVEL = 0.151, 0.4, 0.8     # el trazo de un cuadro, lo que lo separa del vecino y su esquina cortada
DOT = 0.701                 # el punto del pin 1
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
           missing: list[str] | None = None, only: set[str] | None = None, taken: list[BOX] = (),
           dots: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    """(dónde va cada referencia, los nombres de pines que se añaden). Las piezas de abajo no se tocan.
    only: solo las de esas piezas; las letras de las demás se quedan donde están. taken: lo que ya ocupan cuadros y títulos.
    dots: ahí se dejan los puntos del pin 1."""
    first: list[str] = []
    best = None
    for _ in range(4):                  # a la que no le cupo se le deja elegir sitio antes que a las demás
        lost: list[str] = []
        marks: list[dict] = []
        got = _labels(layout, at, outline, holes, lost, only, first, taken, marks)
        if best is None or len(lost) < len(best[1]):
            best = got, lost, marks
        if not lost or set(lost) <= set(first):
            break
        first += [r for r in lost if r not in first]
    if missing is not None:
        missing += best[1]
    if dots is not None:
        dots += best[2]
    return best[0]


def _labels(layout: Layout, at: dict, outline: BOX, holes, missing: list[str], only: set[str] | None,
            first: list[str], taken: list[BOX], dots: list[dict]) -> tuple[list[dict], list[dict]]:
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
    vias = _Map()                       # van tapadas de barniz: se esquivan, pero antes una letra encima que ninguna
    for x, y, d in holes:
        vias.add((x - d / 2, y - d / 2, x + d / 2, y + d / 2))
    for b in taken:
        ink.add(b)
    inside = (outline[0] + 0.3, outline[1] + 0.3, outline[2] - 0.3, outline[3] - 0.3)

    def loose(b: BOX) -> bool:
        return inside[0] <= b[0] and inside[1] <= b[1] and b[2] <= inside[2] and b[3] <= inside[3] and not ink.hits(b) and not bodies.hits(b, 0.05)

    def free(b: BOX) -> bool:
        return loose(b) and not vias.hits(b)

    refs, names = [], []
    # Primero las que menos sitio tienen: las pequeñas rodeadas de otras.
    order = sorted((p for r, p in parts.items() if only is None or r in only),
                   key=lambda p: (p.ref not in first, (p.court[2] - p.court[0]) * (p.court[3] - p.court[1]), p.ref))
    for p in order:
        if spot := _first_pin(p, at[p.ref], free):
            ink.add((spot[0] - DOT / 2, spot[1] - DOT / 2, spot[0] + DOT / 2, spot[1] + DOT / 2))
            dots.append({"layer": "F.SilkS", "a": list(spot), "b": [round(spot[0] + 0.01, 3), spot[1]], "width": DOT})
    for p in [q for q in order if named_pads(q)]:
        names += _pin_names(p, at[p.ref], free, ink) or _pin_names(p, at[p.ref], loose, ink)
    for p in order:
        if (word := function_of(p)) and (spot := _function_spot(p, at[p.ref], word, free) or _function_spot(p, at[p.ref], word, loose)):
            tx, ty, size, turned = spot
            ink.add(text_box(word, size, tx, ty, turned))
            names.append({"text": word, "x": round(tx, 3), "y": round(ty, 3), "rot": turned, "size": size,
                          "width": NAME_STROKE})
    for p in order:
        x, y, rot = at[p.ref]
        box = _moved(turn_box(p.body, rot), x, y)
        for pad in p.pads:
            b = _moved(turn_box(pad.box, rot), x, y)
            box = min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3])
        # Fuera, a 0,8 mm si cabe; luego más pequeña o sobre una vía. Dentro, solo si no hay otra: montada la pieza, no se lee.
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        wide = box[2] - box[0] >= box[3] - box[1]
        spot = _near(p.ref, box, free, sizes=(SIZES[0],)) or _near(p.ref, box, free, sizes=SIZES[1:]) or _near(p.ref, box, loose)
        if spot is None:
            inner = [(cx, cy, s, 0 if wide else 90) for s in (*SIZES, 0.5)]
            spot = next((s for s in inner if not ink.hits(text_box(p.ref, s[2], s[0], s[1], s[3]), 0.05)), None)
        if spot is None:
            missing.append(p.ref)
            continue
        tx, ty, size, turned = spot
        ink.add(text_box(p.ref, size, tx, ty, turned))
        width = max(MIN_STROKE, round(size * STROKE, 3))
        refs.append({"ref": p.ref, "x": round(tx, 3), "y": round(ty, 3), "size": size, "width": width, "rot": turned})
    return refs, names


def _first_pin(p: Part, at, free) -> tuple[float, float] | None:
    """Dónde va el punto grande del pin 1 de un integrado: junto a su pad, por fuera."""
    pad = next((q for q in p.pads if q.n in ("1", "A1")), None)
    if pad is None or len(p.pads) < 5 or p.hole or not re.match(r"(U|IC|Q|M)\d", p.ref):
        return None
    x, y, rot = at
    b, xs, ys = pad.box, [q.x for q in p.pads], [q.y for q in p.pads]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    sx, sy = 1 if pad.x > cx else -1, 1 if pad.y > cy else -1
    for off in (0.2, 0.4, 0.7):
        r = DOT / 2 + off
        side, tip = (b[0] - r if sx < 0 else b[2] + r), (b[1] - r if sy < 0 else b[3] + r)
        mx, my = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        for spot in ((mx, tip), (side, my)) if b[2] - b[0] > b[3] - b[1] else ((side, my), (mx, tip)):
            dx, dy = turn(*spot, rot)
            if free((x + dx - DOT / 2, y + dy - DOT / 2, x + dx + DOT / 2, y + dy + DOT / 2)):
                return round(x + dx, 3), round(y + dy, 3)
    return None


def function_of(p: Part) -> str:
    """Para qué sirve un pulsador, si su valor lo dice (RESET, BOOT, MODO); un modelo (TS-1088, SW_Push) no lo dice. De un
    punto de prueba, la red que se mide en él."""
    if re.match(r"TP\d", p.ref) and len(p.pads) == 1:
        net = p.pads[0].net
        return "" if not net or re.match(r"(Net-\(|unconnected-)", net) else leaf(net)[:12]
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


def framed(title: str, refs) -> bool:
    """Si ese bloque lleva cuadro: es una etapa con nombre propio, no una pieza suelta ni lo que sobró."""
    return len(refs) >= 2 and title not in ("Otros", "Fijación", "Piezas nuevas") and title not in refs


def _short(title: str) -> list[str]:
    """El título, y versiones más cortas por si no cabe: «Alimentación 3,3 V» → «Alimentación», «Driver Motor 1» → «Motor 1»."""
    words = re.sub(r"\s*\(.*?\)", "", title).split() or [title]
    out = [" ".join(words)]
    if len(words) > 2 and words[-1].isdigit():
        out.append(" ".join(words[-2:]))
    elif len(words) > 1:
        if len(words[1]) == 1 and words[1].lower() not in "yeao":
            out.append(" ".join(words[:2]))
        out.append(words[0])
    return list(dict.fromkeys(out))


def title_fits(title: str, layout: Layout, at: dict[str, tuple[float, float, float]], box: BOX, letters: list[BOX]) -> bool:
    """Si el título entero cabe en algún rincón de ese bloque sin hacerle más sitio."""
    ink = _ink_of([(p, at[r]) for r, p in layout.parts.items()])
    for b in letters:
        ink.add(b)
    full = _short(title)[0]
    return any(s[0] == full and not ink.hits(text_box(s[0], s[1], *s[2:]), 0.15) for s in _title_spots(title, box))


def _ink_of(placed: list[tuple[Part, tuple[float, float, float]]]) -> _Map:
    """Lo que no se puede pisar de unas piezas: su cuerpo, sus pads y sus trazos."""
    ink = _Map()
    for p, (x, y, rot) in placed:
        ink.add(_moved(turn_box(p.body, rot), x, y))
        for q in p.pads:
            ink.add(_moved(turn_box(q.box, rot), x, y))
        for x0, y0, x1, y1, w in p.silk:
            ink.add(_moved(turn_box((x0 - w / 2, y0 - w / 2, x1 + w / 2, y1 + w / 2), rot), x, y))
    return ink


def stage_frames(layout: Layout, groups: dict[str, list[str]], outline: BOX, holes: list[tuple[float, float, float]] = (),
                 tight: set[str] = frozenset()) \
        -> tuple[list[dict], list[dict], list[BOX]]:
    """El cuadro de cada etapa con su título: (líneas, títulos, lo que ocupan). Rodea a sus piezas con sus letras y, si queda
    poco hasta el cuadro de al lado o el borde, llega hasta ahí para que todo quede alineado.
    tight: las piezas cuya letra no cabe con el cuadro entero; ahí se corta el cuadro."""
    groups = {t: [r for r in refs if r in layout.parts and not layout.parts[r].bottom] for t, refs in groups.items()}
    names = [t for t, refs in groups.items() if framed(t, refs)]
    at = {r: (p.x, p.y, p.rot) for r, p in layout.parts.items()}
    rim = (outline[0] + 0.6, outline[1] + 0.6, outline[2] - 0.6, outline[3] - 0.6)
    clip = lambda b: (max(b[0], rim[0]), max(b[1], rim[1]), min(b[2], rim[2]), min(b[3], rim[3]))
    join = lambda bs: (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
    court = {r: clip(_moved(turn_box(p.court, p.rot), p.x, p.y)) for r, p in layout.parts.items() if not p.bottom}
    dots: list[dict] = []
    refs, words = labels(layout, at, outline, holes, dots=dots)
    tags: dict[str, list[BOX]] = {}
    for r in refs:
        tags.setdefault(r["ref"], []).append(text_box(r["ref"], r["size"], r["x"], r["y"], r["rot"]))
    seeds = {r: b for r, b in court.items() if r in at}
    for w in words:                             # cada nombre, de la pieza que tiene al lado
        b = text_box(w["text"], w["size"], w["x"], w["y"], w["rot"])
        near = min(seeds, key=lambda r: math.hypot(max(seeds[r][0] - w["x"], 0, w["x"] - seeds[r][2]), max(seeds[r][1] - w["y"], 0, w["y"] - seeds[r][3])))
        tags.setdefault(near, []).append(b)
    owner = {r: t for t in names for r in groups[t]}
    plain = {t: join([court[r] for r in groups[t]]) for t in names}
    names = [t for t in names if not any(_hit(plain[t], b, -0.3) for r, b in court.items() if owner.get(r) != t)]     # revueltas, no hay cuadro que valga
    box = {}
    for t in names:
        rest = [b for r, b in court.items() if owner.get(r) != t] + [plain[o] for o in names if o != t] + list(box.values())
        box[t] = plain[t]
        for b in (b for r in groups[t] for b in tags.get(r, ())):       # cada letra que quepa sin meterse en el de al lado
            if not any(_hit(wider := clip(join([box[t], b])), o, FRAME_GAP) for o in rest):
                box[t] = wider
    fixed = [b for r, b in court.items() if owner.get(r) not in names]
    order = sorted(names, key=lambda t: (box[t][1], box[t][0]))

    def room(t: str, side: int) -> float:
        k, way, b = side % 2, -1 if side < 2 else 1, box[t]
        stop = way * rim[side]
        for o in [box[o] for o in names if o != t] + fixed:
            face = o[k + 2] if way < 0 else o[k]
            if o[1 - k] < b[3 - k] + FRAME_GAP and b[1 - k] < o[3 - k] + FRAME_GAP and way * face >= way * b[side] - 0.01:
                stop = min(stop, way * face - FRAME_GAP)
        return stop - way * b[side]

    def grow(t: str, side: int, by: float) -> None:
        box[t] = tuple(v + (-by if side < 2 else by) if k == side else v for k, v in enumerate(box[t]))

    for _ in range(3):                          # un poco de aire para todos por igual
        for t in order:
            for side in range(4):
                if (free := room(t, side)) > 0:
                    grow(t, side, min(0.1, free))
    for t in order:
        for side in (1, 0, 2, 3):
            if 0 < (free := room(t, side)) <= 5.0:
                grow(t, side, free)
    ink = _ink_of([(p, at[r]) for r, p in layout.parts.items() if not p.bottom])
    for b in layout.voids():
        ink.add((b[0] - 0.3, b[1] - 0.3, b[2] + 0.3, b[3] + 0.3))
    lines, taken = [], []
    trim = _ink_of([(p, at[r]) for r, p in layout.parts.items() if not p.bottom])
    for b in [b for r in tight for b in tags.get(r, ())] + layout.voids():
        trim.add(b)
    for t in names:
        x0, y0, x1, y1 = box[t]
        ring = [(x0 + BEVEL, y0), (x1 - BEVEL, y0), (x1, y0 + BEVEL), (x1, y1 - BEVEL),
                (x1 - BEVEL, y1), (x0 + BEVEL, y1), (x0, y1 - BEVEL), (x0, y0 + BEVEL)]
        for a, b in zip(ring, ring[1:] + ring[:1]):
            for a, b in _clean(a, b, trim):
                lines.append({"layer": "F.SilkS", "a": [round(v, 3) for v in a], "b": [round(v, 3) for v in b], "width": FRAME_LINE})
                n = 1 if a[0] == b[0] or a[1] == b[1] else 6            # una diagonal no ocupa toda su caja
                path = [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1)]
                taken += [(min(p[0], q[0]) - 0.08, min(p[1], q[1]) - 0.08, max(p[0], q[0]) + 0.08, max(p[1], q[1]) + 0.08)
                          for p, q in zip(path, path[1:])]
    for b in taken:
        ink.add(b)
    soft = _Map()                               # mejor sin quitarle el sitio a una referencia ni caer sobre una vía
    for x, y, d in holes:
        soft.add((x - d / 2, y - d / 2, x + d / 2, y + d / 2))
    for b in [b for bs in tags.values() for b in bs] + [(d["a"][0] - 0.35, d["a"][1] - 0.35, d["a"][0] + 0.35, d["a"][1] + 0.35) for d in dots]:
        soft.add(b)
    titles = []
    for t in names:
        spot = next((s for polite in (True, False) for s in _title_spots(t, box[t])
                     if not ink.hits(b := text_box(s[0], s[1], *s[2:]), 0.1) and not (polite and soft.hits(b, 0.1))), None)
        if spot:
            word, size, x, y, rot = spot
            b = text_box(word, size, x, y, rot)
            ink.add(b)
            taken.append(b)
            titles.append({"text": word, "x": round(x, 3), "y": round(y, 3), "rot": rot, "size": size, "width": TITLE_STROKE})
    return lines, titles, taken


def _title_spots(title: str, box: BOX):
    """Los sitios del título dentro de su cuadro, del mejor al peor: arriba a la izquierda, y entero antes que cortado."""
    x0, y0, x1, y1 = box
    for word in _short(title):
        for size in TITLE_SIZES:
            w, h = len(word) * size * WIDE, size * TALL
            if w + 0.8 <= x1 - x0:
                for y in (y0 + h / 2 + 0.25, y1 - h / 2 - 0.25):
                    x = x0 + w / 2 + 0.4
                    while x <= x1 - w / 2 - 0.39:
                        yield word, size, x, y, 0
                        x += 0.5
            if w + 0.8 <= y1 - y0:
                for x in (x0 + h / 2 + 0.25, x1 - h / 2 - 0.25):
                    y = y1 - w / 2 - 0.4
                    while y >= y0 + w / 2 + 0.39:
                        yield word, size, x, y, 90
                        y -= 0.5


def _clean(a, b, ink: _Map) -> list[tuple]:
    """Los trozos de esa línea que no pasan por encima de un pad, una pieza u otro trazo."""
    size = math.dist(a, b)
    n = max(1, round(size / 0.1))
    dot = lambda k: (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
    good = [not ink.hits((p[0] - 0.08, p[1] - 0.08, p[0] + 0.08, p[1] + 0.08), 0.2) for p in map(dot, range(n + 1))]
    out, start = [], None
    for k, ok in enumerate(good + [False]):
        if ok and start is None:
            start = k
        elif not ok and start is not None:
            if (k - 1 - start) * size / n >= min(0.8, size * 0.9):
                out.append((dot(start), dot(k - 1)))
            start = None
    return out


def our_marks(layout: Layout) -> tuple[list[str], bool]:
    """Los nombres, títulos, cuadros y puntos que puso KiCad AI otra vez, para no dejarlos debajo de los nuevos; y si había
    cuadros. Se reconocen por su grueso; los de antes de eso, por decir lo que dice hoy la placa."""
    known = {w for p in layout.parts.values() for w in (function_of(p), *_words(named_pads(p))) if w}
    out, had = [], False
    for t in _children(layout.tree, "gr_text"):
        font = _child(_child(t, "effects") or [""], "font") or [""]
        thick, ident = float((_child(font, "thickness") or ["", 0])[1]), _child(t, "uuid")
        if _layer(t) == "F.SilkS" and ident and (min(abs(thick - v) for v in (NAME_STROKE, TITLE_STROKE)) < 1e-4
                                                 or abs(thick - MIN_STROKE) < 1e-4 and str(t[1]) in known):
            out.append(str(ident[1]))
    for g in _children(layout.tree, "gr_line"):
        wide, ident = float((_child(_child(g, "stroke") or [""], "width") or ["", 0])[1]), _child(g, "uuid")
        if _layer(g) == "F.SilkS" and ident and min(abs(wide - v) for v in (FRAME_LINE, DOT)) < 1e-4:
            out.append(str(ident[1]))
            had = had or abs(wide - FRAME_LINE) < 1e-4
    return out, had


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
            width = NAME_STROKE
            return [{"text": t, "x": round(s[0], 3), "y": round(s[1], 3), "rot": s[2], "size": size, "width": width}
                    for t, s in zip(words, row)]
    return []
