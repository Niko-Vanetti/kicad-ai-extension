# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Dónde cabe un nombre o un símbolo de alimentación sin pisar nada.

Primero recto, luego más lejos y solo después con un codo: es lo que haría una persona."""

from __future__ import annotations

from typing import Iterator

from . import wiring
from .wiring import DIRS, GRID, Box, Cell, Obstacles, cell, mm

BEND = 6            # un codo se nota más que seis pasos de cable
EDGE = 13.0         # mm: el marco de la hoja va a 12
EXIT = 4            # tapar la salida de un pin que aún no tiene cable
NEAR = 20           # celdas: dos sitios de la misma red más cerca que esto van con cable
CHAR = 1.12         # ancho de una letra de 1,27 mm
LETTERS = 0.762     # mm: 30 milésimas de pulgada, la altura de todo lo que escribimos
_K = LETTERS / 1.27
SIDES = {(1, 0): "right", (-1, 0): "left", (0, -1): "up", (0, 1): "down"}
Spot = tuple[list[Cell], str]       # recorrido del cable (o la celda sola) y lado del texto


def grow(box, by: float) -> Box:
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def touch(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def on_page(box, page) -> bool:
    return box[0] > EDGE and box[1] > EDGE and box[2] < page[0] - EDGE and box[3] < page[1] - EDGE


def room(symbol: dict) -> Box:
    """Cuerpo y pines de una pieza."""
    xs = [symbol["body"][0], symbol["body"][2], *(p["at"][0] for p in symbol["pins"])]
    ys = [symbol["body"][1], symbol["body"][3], *(p["at"][1] for p in symbol["pins"])]
    return min(xs), min(ys), max(xs), max(ys)


def line(a, b, by: float = 0.05) -> Box:
    return min(a[0], b[0]) - by, min(a[1], b[1]) - by, max(a[0], b[0]) + by, max(a[1], b[1]) + by


def title_block(page, above: float = 0) -> list[Box]:
    """El cajetín de KiCad, abajo a la derecha."""
    width, height = page
    return [(width - 120, height - 44 - above, width - 10, height - 10)] if width >= 200 and height >= 140 else []


def net_name(symbol: dict) -> str:
    """La red de un símbolo de alimentación."""
    return symbol["value"] or symbol["lib"].split(":")[-1]


def is_ground(name: str) -> bool:
    name = name.split(":")[-1].upper()
    return "GND" in name or name.startswith(("VSS", "VEE", "-"))


def is_rail(name: str) -> bool:
    """Un nombre que en un esquema va con su símbolo, no con una etiqueta."""
    name = name.upper()
    return is_ground(name) or name in ("VCC", "VDD", "VBUS", "+BATT", "+VDC", "+VSW") \
        or (name.startswith("+") and any(c.isdigit() for c in name))


def label_box(at, text: str, kind: str, side: str) -> Box:
    """Lo que ocupará una etiqueta antes de ponerla."""
    x, y = at
    long = len(text) * CHAR * _K + 0.4
    # El texto local va encima de su cable; el de una global o jerárquica, centrado y con marco.
    above, below = (0.4 + 1.5 * _K, -0.15) if kind == "local" else (1.2 * _K, 1.2 * _K)
    long += 0 if kind == "local" else 2.5 * _K
    if side == "right":
        return x + 0.15, y - above, x + long, y + below
    if side == "left":
        return x - long, y - above, x - 0.15, y + below
    if side == "up":
        return x - above, y - long, x + below, y - 0.15
    return x - above, y + 0.15, x + below, y + long


def power_boxes(at, name: str, down: int) -> list[Box]:
    """El dibujo de un símbolo de alimentación y su nombre."""
    x, y = at
    name = name.split(":")[-1]
    half = len(name) * CHAR * _K / 2 + 0.2
    # La masa va sin letrero: su dibujo ya lo dice.
    return [(x - w, min(y + down * a, y + down * b), x + w, max(y + down * a, y + down * b))
            for w, a, b in ((1.6, 0.1, 3.0), (half, 2.8, 4.0))[:1 if name == "GND" else 2]]


def _leg(symbol: dict, pin: dict) -> Box:
    """La patilla, de la punta al cuerpo."""
    (x, y), body = pin["at"], symbol["body"]
    return line((x, y), (min(max(x, body[0]), body[2]), min(max(y, body[1]), body[3])), 0.3)


class Occupied:
    """Todo lo que ya se ve en la hoja, menos los ids de `but`."""

    def __init__(self, state: dict, but: frozenset | set = frozenset()) -> None:
        here = [s for s in state["symbols"] if s["id"] not in but]
        self.boxes: list[Box] = [grow(s["body"], 0.3) for s in here] \
            + [_leg(s, p) for s in here for p in s["pins"]] \
            + [grow(t, -0.3) for s in here for t in s["texts"]] \
            + [grow(la["box"], -0.3) for la in state["labels"] if la["id"] not in but] \
            + [o["box"] for o in state["others"] if o["kind"] != "frame" and o["id"] not in but] \
            + title_block(state["page"])
        self.wires = [line(w["a"], w["b"]) for w in state["wires"] if w["id"] not in but]
        wired = {cell(p) for w in state["wires"] for p in (w["a"], w["b"])} \
            | {cell(la["at"]) for la in state["labels"]}
        self.exits: dict[Cell, Box] = {}
        for s in here:
            for p in s["pins"]:
                if cell(p["at"]) not in wired and not s["power"]:
                    d = wiring.outward(p["at"], s["body"])
                    self.exits[cell(p["at"])] = line(p["at"], (p["at"][0] + d[0] * 2 * GRID,
                                                               p["at"][1] + d[1] * 2 * GRID))
        self.page = state["page"]

    def free(self, box: Box) -> bool:
        if not on_page(box, self.page):
            return False
        x0, y0, x1, y1 = box        # lo mismo que `touch`, sin una llamada por cada cosa de la hoja
        for group in (self.boxes, self.wires):
            for a0, b0, a1, b1 in group:
                if x0 < a1 and a0 < x1 and y0 < b1 and b0 < y1:
                    return False
        return True

    def blocks(self, box: Box, mine: set[Cell]) -> int:
        """Cuántas salidas de pines ajenos tapa."""
        return sum(1 for at, way in self.exits.items() if at not in mine and touch(box, way))


def _run(points: list[Cell]) -> list[Cell]:
    return [c for a, b in zip(points, points[1:]) for c in wiring.between(a, b)[1:]]


def _add(c: Cell, d: Cell, n: int) -> Cell:
    return c[0] + d[0] * n, c[1] + d[1] * n


_BACK = {side: (-d[0], -d[1]) for d, side in SIDES.items()}


def _new_labels(pin: Cell, out: Cell) -> Iterator[tuple[float, Spot]]:
    """Un pin sin cable: un tramo recto hacia fuera, o con un codo si recto no cabe."""
    if out[1] == 0:
        for n in range(2, 19):
            yield n, ([pin, _add(pin, out, n)], SIDES[out])
        turns: tuple[Cell, ...] = ((0, -1), (0, 1))
    else:
        # En horizontal se lee mejor que girado, y siempre al final de su propio cable, nunca en el codo.
        for n in range(1, 13):
            knee, tight = _add(pin, out, n), 6 * (n == 1)       # el codo a un paso de la patilla, solo si no hay más sitio
            for m in (1, 2):
                yield n + m + tight, ([pin, knee, _add(knee, (1, 0), m)], "right")
                yield n + m + 1 + tight, ([pin, knee, _add(knee, (-1, 0), m)], "left")
            yield n + 6 + tight, ([pin, knee], SIDES[out])
        turns = ((1, 0), (-1, 0))
    for n in range(2, 9):
        for turn in turns:
            for m in range(2, 11):
                knee = _add(pin, out, n)
                yield n + m + BEND, ([pin, knee, _add(knee, turn, m)], SIDES[turn if out[0] == 0 else out])


def _wired_labels(near: Cell, net: wiring.Cluster, ends: set[Cell], kind: str) -> Iterator[tuple[float, Spot]]:
    """Una red que ya tiene cable: el nombre sigue a una punta suelta o lleva su propio cable corto."""
    flat = {c for w in net.wires if cell(w["a"])[1] == cell(w["b"])[1]
            for c in wiring.between(cell(w["a"]), cell(w["b"]))}
    tips = [cell(w[k]) for w in net.wires for k in "ab"]
    pins = {cell(p["at"]) for _s, p in net.pins}
    for c in sorted(ends):
        far = (abs(c[0] - near[0]) + abs(c[1] - near[1])) / 2
        if c in flat and tips.count(c) == 1 and c not in pins:
            for side, d in (("right", 1), ("left", -1)):
                if (c[0] - d, c[1]) in flat and (c[0] + d, c[1]) not in flat:
                    yield far, ([c], side)
        for d in DIRS:
            for n in range(1, 9):
                tip = _add(c, d, n)
                if d[1] == 0:
                    yield far + n + BEND, ([c, tip], SIDES[d])
                else:
                    for turn in ((1, 0), (-1, 0)):
                        yield far + n + 1 + 2 * BEND, ([c, tip, _add(tip, turn, 1)], SIDES[turn])


def reading(la: dict, box: Box) -> Box:
    """Lo que abarca la vista al leer un nombre, su renglón incluido: sobre un cable ajeno parecería el de ese cable."""
    side, (x, y) = la.get("side", "right"), la["at"]
    if side in ("up", "down"):
        return box[0], box[1], max(box[2], x + 0.3), box[3]
    return box[0], box[1], box[2], max(box[3], y + 0.3)


def misread(state: dict, la: dict) -> bool:
    """Si el nombre queda encima de un cable que no es el suyo."""
    box, at = grow(reading(la, la["box"]), -0.15), cell(la["at"])
    return any(touch(box, line(w["a"], w["b"], 0.0)) and not wiring.on_segment(at, cell(w["a"]), cell(w["b"])) for w in state["wires"])


def stuck(state: dict, la: dict) -> bool:
    """Si la etiqueta va pegada a un pin, a un codo, a un nudo o encima de un cable: solo vale en la punta de
    un cable suyo que le llega recto por detrás."""
    c, back = cell(la["at"]), _BACK[la.get("side", "right")]
    ways = []
    for w in state["wires"]:
        a, b = cell(w["a"]), cell(w["b"])
        if c in (a, b):
            far = b if c == a else a
            ways.append(((far[0] > c[0]) - (far[0] < c[0]), (far[1] > c[1]) - (far[1] < c[1])))
        elif wiring.on_segment(c, a, b):
            return True
    return ways != [back]


def label_spot(state: dict, pin: Cell, out: Cell, text: str, kind: str,
               net: wiring.Cluster, ends: set[Cell]) -> Spot | None:
    """El sitio más cercano donde la etiqueta y su cable no pisan nada."""
    walls, seen = Obstacles(state, net.cells), Occupied(state)
    options = _wired_labels(pin, net, ends, kind) if net.wires else _new_labels(pin, out)
    best: tuple[float, Spot] | None = None
    for cost, (points, side) in options:
        if best and cost >= best[0]:
            continue
        cells = _run(points)
        if any(c in walls.hard or c in walls.across or (net.wires and c in net.cells)
               or walls.soft.get(c) == wiring.TEXT for c in cells if len(points) > 1):
            continue
        at = mm(points[-1])
        box = reading({"at": at, "side": side}, label_box(at, text, kind, side))
        if not seen.free(box):
            continue
        cost += EXIT * seen.blocks(box, net.cells)
        if best is None or cost < best[0]:
            best = cost, (points, side)
    return best[1] if best else None


def measure(state: dict, path: list[Cell]) -> tuple[int, int, int]:
    """Pasos, codos y estorbos (cruces y textos encima) de un recorrido."""
    walls = Obstacles(state, {path[0], path[-1]})
    cells = _run(path)
    return len(cells), max(0, len(path) - 2), \
        sum(c in walls.across or walls.soft.get(c, 0) == wiring.TEXT for c in cells[:-1])


def exits(state: dict) -> dict[Cell, Cell]:
    return {cell(p["at"]): wiring.outward(p["at"], s["body"])
            for s in state["symbols"] for p in s["pins"]}


def ends(state: dict, net: wiring.Cluster) -> set[Cell]:
    """Dónde puede empezar un cable: no en un cruce, que juntaría la otra red."""
    mine = {w["id"] for w in net.wires}
    others = [(cell(w["a"]), cell(w["b"])) for w in state["wires"] if w["id"] not in mine]
    return {c for c in net.cells if not any(wiring.on_segment(c, *w) for w in others)}


def short_path(state: dict, a: wiring.Cluster, b: wiring.Cluster, bends: int = 2,
               reach: int = NEAR, crosses: int = 0) -> list[Cell] | None:
    """Un cable corto y limpio entre dos redes vecinas, si lo hay."""
    if min(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p in a.cells for q in b.cells) > reach:
        return None
    path = wiring.find_path(state, ends(state, a), ends(state, b), exits(state))
    if not path:
        return None
    steps, turns, mess = measure(state, path)
    return path if steps <= reach and turns <= bends and mess <= crosses else None


def under_wire(state: dict, pin: Cell, name: str, down: int,
               net: wiring.Cluster) -> tuple[int, Cell, list[Cell]] | None:
    """El símbolo justo debajo (o encima) de una esquina o un extremo del cable que ya tiene la red."""
    if not net.wires:
        return None
    walls, seen = Obstacles(state, net.cells), Occupied(state)
    best = None
    for c in sorted({cell(w[k]) for w in net.wires for k in "ab"} & ends(state, net)):
        for n in (2, 3, 4):
            spot = _add(c, (0, down), n)
            path = wiring.between(c, spot)[1:]
            if any(q in net.cells or q in walls.hard or q in walls.across for q in path) \
                    or not all(seen.free(b) for b in power_boxes(mm(spot), name, down)):
                continue
            cost = n + (abs(c[0] - pin[0]) + abs(c[1] - pin[1])) // 4
            if best is None or cost < best[0]:
                best = cost, spot, [c, spot]
    return best


def power_place(state: dict, pin: Cell, out: Cell, name: str, down: int,
                net: wiring.Cluster) -> tuple[int, Cell, list[Cell]] | None:
    """Dónde queda mejor el símbolo de alimentación de una red, y su cable."""
    best: tuple[int, Cell, list[Cell]] | None = under_wire(state, pin, name, down, net)
    for cost, spot in power_spots(state, pin, out, name, down, net.cells, 16):
        if best and cost >= best[0]:
            break
        path = wiring.find_path(state, ends(state, net), {spot}, exits(state))
        # Un cable que llega por el lado del dibujo lo atravesaría.
        if not path or (path[-2][0] == spot[0] and (path[-2][1] - spot[1]) * down > 0):
            continue
        steps, turns, mess = measure(state, path)
        # El símbolo cuelga de su cable: si llega de lado se ve pegado.
        real = max(cost, steps + BEND * (turns + 4 * mess)) + (BEND + 3) * (path[-2][1] == spot[1])
        if best is None or real < best[0]:
            best = real, spot, path
    return best


def power_spots(state: dict, pin: Cell, out: Cell, name: str, down: int,
                mine: set[Cell], top: int) -> list[tuple[int, Cell]]:
    """Los `top` mejores sitios libres para el símbolo, del mejor al peor, con lo que cuesta cada uno."""
    walls, seen = Obstacles(state, set()), Occupied(state)
    side = (out[1], out[0])
    spots_, found = [], []
    for along in range(-4, 13):
        for off in range(-12, 13):
            steps = abs(along) + abs(off)
            if steps < 2:
                continue
            bends = 0 if off == 0 and along > 0 else 1 if along >= 2 else 2 if along >= 0 else 3
            at = (pin[0] + out[0] * along + side[0] * off, pin[1] + out[1] * along + side[1] * off)
            if at in walls.hard or at in walls.across or at in mine:
                continue
            jog = 4 if abs(off) == 1 and along else 0       # un saltito de una celda se ve torcido
            spots_.append((steps + jog + BEND * bends, at))
    for cost, at in sorted(spots_):
        # Tapar salidas solo encarece: con bastantes más baratos que este, los demás no entran.
        if len(found) >= top and sorted(found)[top - 1][0] < cost:
            break
        boxes = power_boxes(mm(at), name, down)
        if all(seen.free(b) for b in boxes):
            found.append((cost + EXIT * max(seen.blocks(b, mine) for b in boxes), at))
    return sorted(found)[:top]
