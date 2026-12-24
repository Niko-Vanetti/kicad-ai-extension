# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Qué pines une un pulsador, un interruptor o un relé, y qué parte de su dibujo se mueve.

Las bibliotecas de KiCad no lo dicen en ningún campo, pero lo dibujan siempre igual: la barra de
un pulsador sobre sus dos contactos, la palanca de un conmutador que toca uno de los dos, la
bobina de un relé con su línea diagonal. De ese dibujo salen a la vez las conexiones para
simular y el movimiento para la pantalla, así que nunca se contradicen.

Las medidas van en milímetros y con la Y hacia arriba, como en el archivo del símbolo.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .schematic import _children, _value, parse_sexpr

TOUCH = 0.06            # dos trazos que se tocan
PLUNGE = 0.762          # lo que baja un pulsador que abre
Point = tuple[float, float]


@dataclass
class Pole:
    """Un contacto: con el mando suelto une `com` con `nc`; accionado, `com` con `no`."""

    com: list[str]
    nc: list[str] = field(default_factory=list)
    no: list[str] = field(default_factory=list)


@dataclass
class Stroke:
    points: list[Point]
    width: float = 0.0
    to: list[Point] | None = None       # dónde acaba al accionarlo; None: no se mueve
    pin: bool = False


@dataclass
class Drawing:
    """Una unidad de un símbolo, ya entendida."""

    poles: list[Pole] = field(default_factory=list)
    coil: list[list[str]] = field(default_factory=list)     # los pines de cada extremo
    strokes: list[Stroke] = field(default_factory=list)
    circles: list[tuple[Point, float, float]] = field(default_factory=list)
    filled: bool = False                # el cuerpo tiene fondo de color

    def to_dict(self) -> dict:
        def flat(points):
            return [[round(x, 4), round(y, 4)] for x, y in points]
        return {"filled": self.filled,
                "strokes": [{"pts": flat(s.points), "w": s.width, "pin": s.pin,
                             **({"to": flat(s.to)} if s.to else {})} for s in self.strokes],
                "circles": [{"c": list(c), "r": r, "w": w} for c, r, w in self.circles]}


def _floats(node) -> Point:
    return float(node[1]), float(node[2])


def _at(node, name: str) -> Point:
    return _floats(_children(node, name)[0])


def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _toward(a: Point, b: Point, length: float) -> Point:
    d = _dist(a, b) or 1.0
    return a[0] + (b[0] - a[0]) * length / d, a[1] + (b[1] - a[1]) * length / d


def _arc(a: Point, m: Point, b: Point, steps: int = 12) -> list[Point]:
    """El arco que pasa por tres puntos, en tramos rectos."""
    d = 2 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]))
    if abs(d) < 1e-9:
        return [a, b]
    sa, sm, sb = (p[0] ** 2 + p[1] ** 2 for p in (a, m, b))
    cx = (sa * (m[1] - b[1]) + sm * (b[1] - a[1]) + sb * (a[1] - m[1])) / d
    cy = (sa * (b[0] - m[0]) + sm * (a[0] - b[0]) + sb * (m[0] - a[0])) / d
    r = _dist((cx, cy), a)
    ta, tm, tb = (math.atan2(p[1] - cy, p[0] - cx) for p in (a, m, b))
    span = (tb - ta) % (2 * math.pi)
    if (tm - ta) % (2 * math.pi) > span:
        span -= 2 * math.pi
    return [(cx + r * math.cos(ta + span * i / steps), cy + r * math.sin(ta + span * i / steps))
            for i in range(steps + 1)]


def middle_y(stroke: Stroke) -> float:
    return sum(y for _x, y in stroke.points) / len(stroke.points)


class _Reader:
    def __init__(self, symbol, unit: int) -> None:
        self.out = Drawing()
        self.pins: list[tuple[str, Point]] = []         # número y extremo de dentro
        self.boxes: list[tuple[float, float, float, float]] = []
        for part in _children(symbol, "symbol"):
            m = re.search(r"_(\d+)_(\d+)$", str(part[1]))
            if m and int(m.group(1)) in (0, unit) and int(m.group(2)) in (0, 1):
                self._read(part)

    def _read(self, part) -> None:
        for node in part[2:]:
            if not isinstance(node, list) or not node:
                continue
            kind = node[0]
            strokes = _children(node, "stroke")
            width = float(_value(strokes[0], "width", "0")) if strokes else 0.0
            if kind == "pin":
                x, y = _at(node, "at")
                angle = math.radians(float((_children(node, "at")[0] + ["0"])[3]))
                length = float(_value(node, "length", "2.54"))
                inner = (x + length * math.cos(angle), y + length * math.sin(angle))
                number = next((str(c[1]) for c in _children(node, "number") if len(c) > 1), "")
                self.pins.append((number, inner))
                self.out.strokes.append(Stroke([(x, y), inner], pin=True))
            elif kind == "polyline":
                points = [_floats(p) for p in _children(_children(node, "pts")[0], "xy")]
                self.out.strokes.append(Stroke(points, width))
            elif kind == "arc":
                self.out.strokes.append(Stroke(
                    _arc(_at(node, "start"), _at(node, "mid"), _at(node, "end")), width))
            elif kind == "circle":
                radius = float(_value(node, "radius", "0"))
                self.out.circles.append((_at(node, "center"), radius, width))
            elif kind == "rectangle":
                (x0, y0), (x1, y1) = _at(node, "start"), _at(node, "end")
                box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                self.boxes.append(box)
                fill = _children(node, "fill")
                if fill and _value(fill[0], "type") == "background":
                    self.out.filled = True
                self.out.strokes.append(Stroke([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)],
                                               width))

    # ---- lo que se toca entre sí -------------------------------------------
    def _groups(self, moving: list[Stroke]) -> list[tuple[list[str], list[Point]]]:
        """Los pines unidos por trazos fijos, con los puntos por los que pasan."""
        loose = [s.points for s in self.out.strokes
                 if not s.pin and not any(s is m for m in moving)
                 and not (len(s.points) == 5 and s.points[0] == s.points[-1])]
        groups: list[tuple[list[str], list[Point]]] = []
        for number, inner in self.pins:
            for numbers, points in groups:
                if any(_dist(inner, p) < TOUCH for p in points):
                    numbers.append(number)
                    break
            else:
                groups.append(([number], [inner]))
        for _numbers, points in groups:
            grown = True
            while grown:
                grown = False
                for line in loose:
                    if any(p not in points for p in line) and any(
                            _dist(a, b) < TOUCH for a in (line[0], line[-1]) for b in points):
                        points.extend(line)
                        grown = True
        return groups

    def understand(self) -> Drawing:
        out = self.out
        diagonal = [s for s in out.strokes if len(s.points) == 2 and not s.pin
                    and abs(s.points[0][0] - s.points[1][0]) > 0.3
                    and abs(s.points[0][1] - s.points[1][1]) > 0.3]
        coils = [(box, s) for box in self.boxes for s in diagonal
                 if all(box[0] - TOUCH <= x <= box[2] + TOUCH and box[1] - TOUCH <= y <= box[3] + TOUCH
                        for x, y in s.points)
                 and abs(box[2] - box[0]) < 7 and _dist(*s.points) > 0.8 * math.hypot(
                     box[2] - box[0], box[3] - box[1]) * 0.7]
        marks = [s for _box, s in coils]
        blades = [s for s in diagonal if s not in marks and _dist(*s.points) > 2]
        groups = self._groups(blades + marks)

        for box, _mark in coils:
            ends = [numbers for numbers, points in groups if any(
                box[0] - TOUCH <= x <= box[2] + TOUCH and box[1] - TOUCH <= y <= box[3] + TOUCH
                for x, y in points)]
            out.coil += ends
        coil_pins = {n for numbers in out.coil for n in numbers}
        contacts = [g for g in groups if not coil_pins & set(g[0])]
        if out.circles:
            self._bars(contacts)
            self._levers(blades, contacts)
        else:
            self._armatures(blades, contacts)
        return out

    def _pins_of(self, circle: Point, radius: float, groups) -> list[str]:
        """Los pines que llegan a un contacto redondo."""
        return next((numbers for numbers, points in groups
                     if any(_dist(p, circle) < radius + TOUCH for p in points)), [])

    def _bars(self, groups) -> None:
        """Pulsadores: una barra recta frente a dos contactos."""
        out = self.out
        rows = [(a, b) for i, a in enumerate(out.circles) for b in out.circles[i + 1:]]
        moves: list[tuple[Stroke, float]] = []
        for bar in [s for s in out.strokes if len(s.points) == 2 and not s.pin]:
            (x0, y0), (x1, y1) = sorted(bar.points)
            if abs(y0 - y1) > TOUCH or x1 - x0 < 3:
                continue
            near = [(abs(a[0][1] - y0), a, b) for a, b in rows
                    if abs(a[0][1] - b[0][1]) < TOUCH and abs(a[0][1] - y0) < 2
                    and x0 - TOUCH <= min(a[0][0], b[0][0]) and max(a[0][0], b[0][0]) <= x1 + TOUCH]
            if not near:
                continue
            gap, a, b = min(near, key=lambda n: n[0])
            ends = [self._pins_of(a[0], a[1], groups), self._pins_of(b[0], b[1], groups)]
            if not all(ends):
                continue
            mid = (x0 + x1) / 2
            stems = [s for s in out.strokes if len(s.points) == 2 and s is not bar and not s.pin
                     and all(abs(x - mid) < TOUCH for x, _y in s.points)]
            # El vástago sobresale por el lado en que empuja el dedo.
            middle = sum(c[0][1] for c in out.circles) / len(out.circles)
            far = max((y for s in stems for _x, y in s.points), key=lambda y: abs(y - middle),
                      default=y0)
            push = -1.0 if far > middle else 1.0
            opens = (a[0][1] - y0) * push <= 0          # la barra ya está al otro lado: abre
            travel = push * (PLUNGE if opens else max(gap - a[1], 0.2))
            out.poles.append(Pole(ends[0], nc=ends[1]) if opens else Pole(ends[0], no=ends[1]))
            moves += [(s, travel) for s in [bar] + stems]
        for stroke, travel in moves:
            if stroke.to is None:
                stroke.to = [(x, y + travel) for x, y in stroke.points]

    def _levers(self, blades: list[Stroke], groups) -> None:
        """Interruptores y conmutadores: una palanca entre contactos redondos."""
        out = self.out
        found = []
        for blade in blades:
            middle = tuple(sum(v) / 2 for v in zip(*blade.points))
            if any(_dist(middle, c[0]) < c[1] for c in out.circles):
                continue                    # la cruz de una lámpara
            choice = [(_dist(end, c[0]) - c[1], i, c) for i, end in enumerate(blade.points)
                      for c in out.circles]
            gap, i, pivot = min(choice, key=lambda n: n[0], default=(9.0, 0, None))
            if gap < 0.35:
                found.append((blade, i, pivot))
        pivots = [p for _b, _i, p in found]
        for blade, i, pivot in found:
            free = blade.points[1 - i]
            length = _dist(*blade.points)
            others = [c for c in out.circles if c not in pivots
                      and _dist(c[0], pivot[0]) < 1.4 * length]
            rest = [c for c in others if _dist(c[0], free) < c[1] + 0.55]
            away = [c for c in others if c not in rest]
            com = self._pins_of(pivot[0], pivot[1], groups)
            if not com or len(away) > 1 or len(rest) > 1 or not (rest or away):
                continue
            pole = Pole(com, nc=self._pins_of(rest[0][0], rest[0][1], groups) if rest else [],
                        no=self._pins_of(away[0][0], away[0][1], groups) if away else [])
            goal = away[0] if away else None
            if goal:
                ends = [_toward(pivot[0], goal[0], pivot[1]), _toward(goal[0], pivot[0], goal[1])]
            else:
                ends = [blade.points[i], (free[0], 2 * pivot[0][1] - free[1])]
            blade.to = ends if i == 0 else ends[::-1]
            out.poles.append(pole)
            # El vástago o la unión con la otra palanca acompañan.
            drop = sum(y for _x, y in ends) / 2 - middle_y(blade)
            for s in out.strokes:
                if (len(s.points) == 2 and s.to is None and not s.pin
                        and all(abs(x - sum(p[0] for p in blade.points) / 2) < 0.5
                                for x, _y in s.points)):
                    s.to = [(x, y + drop) for x, y in s.points]

    def _armatures(self, blades: list[Stroke], groups) -> None:
        """Relés: la palanca sale del pin común y toca, o no, la punta de otro contacto."""
        out = self.out
        found = []
        for blade in blades:
            for i, end in enumerate(blade.points):
                com = next((g for g in groups if any(_dist(end, p) < TOUCH for p in g[1])), None)
                if com:
                    found.append((blade, i, com))
                    break
        commons = [com for _b, _i, com in found]
        free_ends = [b.points[1 - i] for b, i, _c in found]
        for n, (blade, i, com) in enumerate(found):
            pivot, free = blade.points[i], blade.points[1 - i]
            mirrored = (2 * pivot[0] - free[0], free[1])
            mine = []
            for group in groups:
                if group in commons:
                    continue
                gaps = [min(min(_dist(p, e), _dist(p, (2 * b.points[j][0] - e[0], e[1])))
                            for p in group[1])
                        for e, (b, j, _c) in zip(free_ends, found)]
                if min(gaps) < 2.6 and gaps.index(min(gaps)) == n:
                    mine.append((min(_dist(p, free) for p in group[1]), group))
            rest = [g for gap, g in mine if gap < 0.8]
            away = [g for gap, g in mine if gap >= 0.8]
            if len(rest) > 1 or len(away) > 1 or not mine:
                continue
            goal = mirrored
            if away and len(away[0][1]) > 1:
                tip = min(away[0][1], key=lambda p: _dist(p, free))
                goal = _toward(pivot, tip, _dist(pivot, free))
            blade.to = [pivot, goal] if i == 0 else [goal, pivot]
            out.poles.append(Pole(com[0], nc=rest[0][0] if rest else [],
                                  no=away[0][0] if away else []))


def read_symbol(symbol, unit: int = 1) -> Drawing:
    """Entiende una unidad de un símbolo (el nodo `symbol` de una biblioteca o de `lib_symbols`)."""
    return _Reader(symbol, unit).understand()


def drawings(schematic: str | Path, refs: set[str]) -> dict[str, dict[int, Drawing]]:
    """Las unidades dibujadas de cada pieza pedida, en todas las hojas: {ref: {unidad: dibujo}}."""
    out: dict[str, dict[int, Drawing]] = {}
    todo, seen = [Path(schematic)], set()
    while todo:
        path = todo.pop()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        root = parse_sexpr(path.read_text(encoding="utf-8", errors="replace"))
        library = {str(s[1]): s for box in _children(root, "lib_symbols")
                   for s in _children(box, "symbol")}
        for sheet in _children(root, "sheet"):
            for prop in _children(sheet, "property"):
                if prop[1] == "Sheetfile":
                    todo.append(path.parent / prop[2])
        for symbol in _children(root, "symbol"):
            placed = [(_value(p, "reference"), int(_value(p, "unit", "1")))
                      for box in _children(symbol, "instances")
                      for project in _children(box, "project") for p in _children(project, "path")]
            placed += [(prop[2], int(_value(symbol, "unit", "1")))
                       for prop in _children(symbol, "property") if prop[1] == "Reference"]
            source = library.get(_value(symbol, "lib_name") or _value(symbol, "lib_id"))
            for ref, unit in placed:
                if source and ref in refs and unit not in out.get(ref, {}):
                    out.setdefault(ref, {})[unit] = read_symbol(source, unit)
    return out
