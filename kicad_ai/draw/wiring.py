# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Por dónde va un cable del esquemático.

Trabaja sobre lo que devuelve el editor (orden «state») en pasos de 1,27 mm. Un cable
rodea las piezas y los textos, cruza otros cables solo en ángulo recto y nunca pasa por
un pin, una esquina o un final de otra red: ahí KiCad los uniría."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from math import floor

GRID = 1.27
Cell = tuple[int, int]
Point = tuple[float, float]
Box = tuple[float, float, float, float]

DIRS: tuple[Cell, ...] = ((1, 0), (0, 1), (-1, 0), (0, -1))
BEND, CROSS, TEXT, NEAR, SIDEWAYS = 6, 6, 9, 1, 3
MAX_VISITS = 120_000


# `round` lleva las mitades al par: dos bloques iguales saldrían distintos según dónde estén.
HALF = 0.5 + 1e-6


def snap(mm: float) -> float:
    return round(floor(mm / GRID + HALF) * GRID, 4)


def cell(p) -> Cell:
    return floor(p[0] / GRID + HALF), floor(p[1] / GRID + HALF)


def mm(c: Cell) -> Point:
    return round(c[0] * GRID, 4), round(c[1] * GRID, 4)


def on_grid(p) -> bool:
    x, y = mm(cell(p))
    return abs(x - p[0]) < 0.01 and abs(y - p[1]) < 0.01


def between(a: Cell, b: Cell) -> list[Cell]:
    """Las celdas de un tramo recto, con los dos extremos."""
    (x, y), (u, v) = a, b
    if y == v:
        return [(i, y) for i in range(x, u + 1)] if u >= x else [(i, y) for i in range(x, u - 1, -1)]
    if x == u:
        return [(x, i) for i in range(y, v + 1)] if v >= y else [(x, i) for i in range(y, v - 1, -1)]
    n = max(abs(b[0] - a[0]), abs(b[1] - a[1]))
    return [(a[0] + round((b[0] - a[0]) * i / n), a[1] + round((b[1] - a[1]) * i / n))
            for i in range(n + 1)]


def on_segment(p: Cell, a: Cell, b: Cell) -> bool:
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    return cross == 0 and min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) \
        and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])


def outward(pin: Point, body: Box) -> Cell:
    """Hacia dónde sale el cable de un pin: alejándose del cuerpo de la pieza."""
    x0, y0, x1, y1 = body
    gaps = {(-1, 0): x0 - pin[0], (1, 0): pin[0] - x1, (0, -1): y0 - pin[1], (0, 1): pin[1] - y1}
    return max(gaps, key=lambda d: gaps[d])


@dataclass
class Cluster:
    """Cables, pines y etiquetas unidos entre sí en esta hoja."""

    cells: set[Cell] = field(default_factory=set)
    wires: list[dict] = field(default_factory=list)
    pins: list[tuple[dict, dict]] = field(default_factory=list)     # (pieza, pin)
    labels: list[dict] = field(default_factory=list)
    ports: list[tuple[dict, dict]] = field(default_factory=list)    # (cuadro de hoja, su pin)


def ports(state: dict) -> list[tuple[dict, dict]]:
    """Los pines de los cuadros de hoja: por ahí la red sigue en otra hoja."""
    return [(o, p) for o in state.get("others", ()) if o.get("kind") == "sheet" for p in o.get("pins") or ()]


_seen: list = [None, None, None, None, None]      # el último dibujo mirado: sus listas y lo ya calculado


def _segments(state: dict) -> tuple[list, set[Cell], list]:
    """Los cables con sus límites en celdas, los puntos donde un cable puede unirse a otro y las patillas."""
    same = [state["wires"], state["symbols"], state["labels"], state["junctions"]]
    size = tuple(map(len, same))
    if _seen[4] and _seen[4][0] == size and all(x is y for x, y in zip(_seen, same)):
        return _seen[4][1]
    wires, pins = [], [(s, p, cell(p["at"])) for s in state["symbols"] for p in s["pins"]]
    anchors = {cell(i["at"]) for i in (*state["junctions"], *state["labels"])} | {c for _s, _p, c in pins}
    for w in state["wires"]:
        a, b = cell(w["a"]), cell(w["b"])
        anchors.update((a, b))
        wires.append((w, a, b, min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])))
    _seen[:] = [*same, (size, (wires, anchors, pins))]
    return wires, anchors, pins


def cluster_at(state: dict, start: Cell) -> Cluster:
    """Todo lo que toca un punto, siguiendo los cables."""
    out = Cluster(cells={start})
    left, anchors, pins = _segments(state)
    frontier, been = [start], {start}
    while frontier:
        here = x, y = frontier.pop()
        rest = []
        for item in left:
            w, a, b, x0, x1, y0, y1 = item
            if x0 <= x <= x1 and y0 <= y <= y1 and (x0 == x1 or y0 == y1 or on_segment(here, a, b)):
                out.wires.append(w)
                for c in between(a, b):
                    out.cells.add(c)
                    # Se sigue por los extremos y por lo que se apoye en medio del cable.
                    if c in anchors and c not in been:
                        been.add(c)
                        frontier.append(c)
            else:
                rest.append(item)
        left = rest
    out.pins = [(s, p) for s, p, c in pins if c in out.cells]
    out.labels = [la for la in state["labels"] if cell(la["at"]) in out.cells]
    out.ports = [(o, p) for o, p in ports(state) if cell(p["at"]) in out.cells]
    return out


class Obstacles:
    def __init__(self, state: dict, own: set[Cell]) -> None:
        self.hard: set[Cell] = set()
        self.soft: dict[Cell, int] = {}
        self.across: dict[Cell, set[str]] = {}
        for s in state["symbols"]:
            self._box(s["body"], self.hard)
            for p in s["pins"]:
                tip = cell(p["at"])
                d = outward(p["at"], s["body"])
                x0, y0 = cell(s["body"][:2])
                x1, y1 = cell(s["body"][2:])
                # Las flechas de un LED sobresalen más que su pin: la salida sigue libre.
                edge = (max(x0, tip[0]) if d == (-1, 0) else min(x1, tip[0]) if d == (1, 0) else tip[0],
                        max(y0, tip[1]) if d == (0, -1) else min(y1, tip[1]) if d == (0, 1) else tip[1])
                self.hard.update(between(tip, edge))
            for box in s["texts"]:
                self._soften(box)
        for la in state["labels"]:
            self.hard.add(cell(la["at"]))
            self._soften(la["box"])
        for other in state["others"]:
            if other["kind"] == "sheet":
                self._box(other["box"], self.hard)
            elif other["kind"] != "frame":
                self._soften(other["box"])
        for j in state["junctions"]:
            self.hard.add(cell(j["at"]))
        for w in state["wires"]:
            a, b = cell(w["a"]), cell(w["b"])
            self.hard.update((a, b))
            way = "h" if a[1] == b[1] else "v" if a[0] == b[0] else "x"
            for c in between(a, b)[1:-1]:
                if way == "x":
                    self.hard.add(c)
                else:
                    self.across.setdefault(c, set()).add(way)
        self.hard -= own
        for c in own:
            self.across.pop(c, None)
        for c in list(self.hard):
            for d in DIRS:
                n = (c[0] + d[0], c[1] + d[1])
                if n not in self.hard:
                    self.soft[n] = max(self.soft.get(n, 0), NEAR)

    @staticmethod
    def _cells(box) -> list[Cell]:
        x0, x1 = math.ceil(box[0] / GRID - 0.05), math.floor(box[2] / GRID + 0.05)
        y0, y1 = math.ceil(box[1] / GRID - 0.05), math.floor(box[3] / GRID + 0.05)
        return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]

    def _box(self, box, into: set[Cell]) -> None:
        into.update(self._cells(box))

    def _soften(self, box) -> None:
        for c in self._cells(box):
            self.soft[c] = TEXT


def find_path(state: dict, sources: set[Cell], goals: set[Cell],
              exits: dict[Cell, Cell] | None = None) -> list[Cell] | None:
    """El cable más limpio entre dos grupos de celdas, solo con sus esquinas.

    `exits` da, para los pines, hacia dónde conviene que salga el cable."""
    if sources & goals:
        return []
    exits = exits or {}
    walls = Obstacles(state, sources | goals)
    every = [*sources, *goals, *walls.hard]
    x0, x1 = min(c[0] for c in every) - 12, max(c[0] for c in every) + 12
    y0, y1 = min(c[1] for c in every) - 12, max(c[1] for c in every) + 12
    gx0, gx1 = min(c[0] for c in goals), max(c[0] for c in goals)
    gy0, gy1 = min(c[1] for c in goals), max(c[1] for c in goals)

    def ahead(c: Cell) -> int:
        return max(gx0 - c[0], 0, c[0] - gx1) + max(gy0 - c[1], 0, c[1] - gy1)

    best: dict[tuple[Cell, int], int] = {}
    came: dict[tuple[Cell, int], tuple[Cell, int]] = {}
    heap: list[tuple[int, int, Cell, int]] = []
    for c in sorted(sources):
        heapq.heappush(heap, (ahead(c), 0, c, -1))
        best[(c, -1)] = 0
    visits = 0
    while heap and visits < MAX_VISITS:
        _f, cost, here, way = heapq.heappop(heap)
        if cost > best.get((here, way), 1 << 30):
            continue
        visits += 1
        if here in goals and way >= 0:
            return _corners(came, (here, way))
        for k, d in enumerate(DIRS):
            if way >= 0 and (k + 2) % 4 == way:
                continue
            # Encima de otro cable no se dobla: solo se cruza.
            if here in walls.across and way >= 0 and k != way:
                continue
            to = (here[0] + d[0], here[1] + d[1])
            if not (x0 <= to[0] <= x1 and y0 <= to[1] <= y1) or to in sources:
                continue
            if to in walls.hard and to not in goals:
                continue
            step = 1 + walls.soft.get(to, 0)
            ways = walls.across.get(to)
            if ways:
                if ("h" if d[1] == 0 else "v") in ways:
                    continue
                step += CROSS
            if way >= 0 and k != way:
                step += BEND
            if way < 0 and here in exits and exits[here] != d:
                step += SIDEWAYS
            if to in goals and to in exits and exits[to] != (-d[0], -d[1]):
                step += SIDEWAYS
            total = cost + step
            if total < best.get((to, k), 1 << 30):
                best[(to, k)] = total
                came[(to, k)] = (here, way)
                heapq.heappush(heap, (total + ahead(to), total, to, k))
    return None


def _corners(came: dict, node: tuple[Cell, int]) -> list[Cell]:
    path = [node[0]]
    ways = [node[1]]
    while node in came:
        node = came[node]
        path.append(node[0])
        ways.append(node[1])
    path.reverse()
    ways.reverse()
    out = [path[0]]
    for i in range(1, len(path) - 1):
        if ways[i] != ways[i + 1]:
            out.append(path[i])
    out.append(path[-1])
    return out


def grow(points: list[Point], frames: int) -> list[list[Point]]:
    """El mismo cable a medio trazar, para que se vea avanzar."""
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    out = []
    for f in range(1, frames):
        left = total * f / frames
        part = [points[0]]
        for a, b, n in zip(points, points[1:], lengths):
            if left >= n:
                part.append(b)
                left -= n
                continue
            t = left / n if n else 0
            part.append((round(a[0] + (b[0] - a[0]) * t, 4), round(a[1] + (b[1] - a[1]) * t, 4)))
            break
        out.append(part)
    return out
