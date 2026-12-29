# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Aprieta un bloque ya dibujado: quita los huecos que sobran, rehace los cables con escalones y deja
las letras pequeñas y sin nada encima. Se calcula entero antes de tocar la hoja, sin cambiar qué hay a
la izquierda o encima de qué: por eso ninguna conexión cambia."""

from __future__ import annotations

import math
from collections import deque
from functools import partial
from itertools import combinations
from typing import Iterable, NamedTuple

from . import names, spots, straight, wiring
from .sheet import LiveSheet
from .spots import grow, line, touch
from .wiring import BEND, CROSS, GRID, TEXT, Cell, cell, mm

# Aire (mm) entre cuerpos, patillas, textos, cables y puntas de cable. Si ya hay menos, se queda como está.
AIR = {"bb": 2.54, "bl": 2.54, "ll": 2.54, "bt": 0.8, "lt": 0.6, "tt": 0.9, "bw": 1.9, "lw": 1.27, "tw": 0.6,
       "ww": 2.54, "be": 1.27, "el": 1.27, "et": 0.6, "ew": 1.27, "ee": 1.27}
SYMBOL = 30              # lo que cuesta otro símbolo de alimentación
LYING = 6                # y el que va acostado, pegado a su patilla
ROOT = 25               # lo que cuesta un cable que gira o se reparte pegado a la patilla
LOOSE = 20              # lo que cuesta, en cada alimentación, un desacoplo suelto que podría ir en fila con sus gemelos
SKEWED = 10             # un diodo que no está a la altura de la carga con la que va en paralelo
THROUGH = 60            # lo que cuesta un cable por encima de una pieza
CROSSED = 15            # lo que cuesta un cruce de dos cables
STUCK = 40              # y una pegada a una patilla, a un codo o a otro cable
STRUCK = 40             # lo que cuesta una etiqueta tachada por un cable
WIRE, PULL, WALL = 100, 2, 30       # peso de acortar un cable, de juntar vecinos y de estrechar el bloque

Item = tuple[str, tuple[float, float, float, float]]


class _Union:
    def __init__(self) -> None:
        self.up: dict = {}

    def root(self, p):
        self.up.setdefault(p, p)
        while self.up[p] != p:
            self.up[p] = self.up[self.up[p]]
            p = self.up[p]
        return p

    def join(self, a, b) -> None:
        self.up[self.root(a)] = self.root(b)


def _movable(state: dict) -> bool:
    points = [p["at"] for s in state["symbols"] for p in s["pins"]] + [la["at"] for la in state["labels"]] \
        + [w[k] for w in state["wires"] for k in "ab"]
    return all(map(wiring.on_grid, points)) \
        and all(w["a"][0] == w["b"][0] or w["a"][1] == w["b"][1] for w in state["wires"])


def _shifts(state: dict, k: int) -> tuple[_Union, dict]:
    """Cuántas celdas se corre cada grupo rígido en el eje `k` para que los cables queden lo más cortos."""
    m, u = 1 - k, _Union()
    boxes: dict = {}            # se apuntan sueltas y luego se juntan por grupo
    net: dict[Cell, int] = {}
    for c in [cell(w["a"]) for w in state["wires"]]:
        if c not in net:
            net.update(dict.fromkeys(wiring.cluster_at(state, c).cells, len(net)))
    for s in state["symbols"]:
        me = ("s", s["id"])
        boxes[me] = [("b", s["body"], None)] + [("l", spots._leg(s, p), net.get(cell(p["at"]))) for p in s["pins"]] \
            + [("t", t, None) for t in s["texts"]]
        for p in s["pins"]:
            u.join(me, cell(p["at"]))
    for la in state["labels"]:
        me = ("e", la["id"])
        boxes[me] = [("t", la["box"], None)]
        u.join(me, cell(la["at"]))
    ends = {cell(w[q]) for w in state["wires"] for q in "ab"} | {cell(la["at"]) for la in state["labels"]} \
        | {cell(p["at"]) for s in state["symbols"] for p in s["pins"]}
    pins = {cell(p["at"]) for s in state["symbols"] for p in s["pins"]}
    loose = []
    for w in state["wires"]:
        a, b = cell(w["a"]), cell(w["b"])
        if a == b:
            continue
        if a[k] == b[k]:
            for c in wiring.between(a, b):
                if c in ends:
                    u.join(a, c)
            boxes[("w", w["id"])] = [("w", line(w["a"], w["b"], 0), net[a])]
            u.join(("w", w["id"]), a)
        else:
            loose.append((a, b) if a[k] < b[k] else (b, a))
            for c in (a, b):
                boxes[("p", c)] = [("e", line(mm(c), mm(c), 0), net[c])]
                u.join(("p", c), c)
    items: list[tuple] = [(u.root(who), kind, b) for who, all_ in boxes.items() for kind, b, _n in all_]
    whose = [n for all_ in boxes.values() for _k, _b, n in all_]
    near: dict[tuple, int] = {}         # (izquierda, derecha) -> cuánto se pueden acercar
    for i, (one, kind_a, a) in enumerate(items):
        for j, (two, kind_b, b) in enumerate(items[i + 1:], start=i + 1):
            # Dos tramos seguidos de la misma red pueden acabar en línea: un escalón menos.
            by = 0.6 if whose[i] is None or whose[i] != whose[j] else -0.65
            if one == two or a[m] >= b[m + 2] + by or b[m] >= a[m + 2] + by:
                continue
            (left, p), (right, q) = ((one, a), (two, b)) if a[k] + a[k + 2] <= b[k] + b[k + 2] else ((two, b), (one, a))
            gap = q[k] - p[k + 2]
            slack = max(0, math.floor((gap - AIR["".join(sorted(kind_a + kind_b))]) / GRID + 1e-6))
            near[left, right] = min(slack, near.get((left, right), 1 << 20))
    gain: dict = {root: 0 for root, _k, _b in items}
    for a, b in loose:
        one, two = u.root(a), u.root(b)
        if one != two:
            slack = max(0, b[k] - a[k] - (2 if a in pins or b in pins else 0))
            near[one, two] = min(slack, near.get((one, two), 1 << 20))
            gain[two] += WIRE
            gain[one] -= WIRE
    for one, two in near:
        gain[two] += PULL
        gain[one] -= PULL
    wide = round((max(b[k + 2] for _r, _k, b in items) - min(b[k] for _r, _k, b in items)) / GRID)
    low, high = ("pared", 0), ("pared", 1)
    for root in list(gain):
        mine = [b for r, _k, b in items if r == root]
        near[low, root] = round((min(b[k] for b in mine) - min(b[k] for _r, _k, b in items)) / GRID)
        near[root, high] = wide - round((max(b[k + 2] for b in mine) - min(b[k] for _r, _k, b in items)) / GRID)
    gain[low], gain[high] = -WALL, WALL
    move = {root: 0 for root in gain}
    step = 1
    while step * 2 <= wide:
        step *= 2
    while step:
        for _again in range(200):
            tight: dict = {}
            for (one, two), slack in near.items():
                if one != two and move[two] - step < move[one] - slack:
                    tight.setdefault(two, []).append(one)
            group = _best_group(gain, tight)
            if not group:
                break
            for root in group:
                move[root] -= step
        step //= 2
    return u, move


def _best_group(gain: dict, tight: dict) -> set:
    """Los grupos que conviene correr juntos: si va uno, van los que tiene pegados (corte mínimo)."""
    room: dict = {n: {} for n in gain}
    room["de"], room["a"] = {}, {}
    for n, g in gain.items():
        if g > 0:
            room["de"][n] = g
            room[n].setdefault("de", 0)
        elif g < 0:
            room[n]["a"] = -g
            room["a"][n] = 0
        for o in tight.get(n, ()):
            room[n][o] = 1 << 40
            room[o].setdefault(n, 0)
    while True:
        came: dict = {"de": None}
        queue = deque(["de"])
        while queue and "a" not in came:
            here = queue.popleft()
            for n, left in room[here].items():
                if left > 0 and n not in came:
                    came[n] = here
                    queue.append(n)
        if "a" not in came:
            break
        path, n = [], "a"
        while came[n] is not None:
            path.append((came[n], n))
            n = came[n]
        flow = min(room[a][b] for a, b in path)
        for a, b in path:
            room[a][b] -= flow
            room[b][a] = room[b].get(a, 0) + flow
    group = {n for n in came if n != "de"}
    return group if sum(gain[n] for n in group) > 0 else set()


def _cut(state: dict) -> dict:
    """Los cables, partidos donde les llega algo por el medio: así nada se suelta al estirarlos."""
    ends = {cell(w[q]) for w in state["wires"] for q in "ab"} | {cell(la["at"]) for la in state["labels"]} \
        | {cell(p["at"]) for s in state["symbols"] for p in s["pins"]}
    out = []
    for w in state["wires"]:
        cells = wiring.between(cell(w["a"]), cell(w["b"]))
        stops = [cells[0], *(c for c in cells[1:-1] if c in ends), cells[-1]]
        out += [w] if len(stops) == 2 else [{**w, "id": f"{w['id']}/{i}", "a": list(mm(a)), "b": list(mm(b))}
                                            for i, (a, b) in enumerate(zip(stops, stops[1:]))]
    return {**state, "wires": out}


def _tight(state: dict, k: int) -> dict:
    """El mismo dibujo con los huecos del eje `k` al mínimo. La pieza más grande no se mueve."""
    state = _cut(state)
    u, move = _shifts(state, k)
    big = max(state["symbols"], key=lambda s: (len(s["pins"]), s["id"]))
    home = move[u.root(("s", big["id"]))]

    def by(key) -> float:
        return round((move[u.root(key)] - home) * GRID, 4)

    def at(p, d: float) -> list[float]:
        return [round(p[0] + d, 4), p[1]] if k == 0 else [p[0], round(p[1] + d, 4)]

    def box(b, d: float) -> list[float]:
        return [*at(b[:2], d), *at(b[2:], d)]

    symbols = [{**s, "at": at(s["at"], d), "body": box(s["body"], d), "texts": [box(t, d) for t in s["texts"]],
                "pins": [{**p, "at": at(p["at"], d)} for p in s["pins"]]}
               for s in state["symbols"] for d in [by(("s", s["id"]))]]
    labels = [{**la, "at": at(la["at"], d), "box": box(la["box"], d)}
              for la in state["labels"] for d in [by(("e", la["id"]))]]
    wires = [{**w, "a": at(w["a"], by(cell(w["a"]))), "b": at(w["b"], by(cell(w["b"])))}
             for w in state["wires"] if cell(w["a"]) != cell(w["b"])]
    wires = [w for w in wires if w["a"] != w["b"]]
    return _joints({**state, "symbols": symbols, "labels": labels, "wires": wires})


def _joints(state: dict) -> dict:
    """Las uniones que pondría KiCad."""
    count: dict[Cell, int] = {}
    for w in state["wires"]:
        for q in "ab":
            count[cell(w[q])] = count.get(cell(w[q]), 0) + 1
    return {**state, "junctions": [{"id": f"u{i}", "at": list(mm(c))} for i, (c, n) in enumerate(count.items()) if n > 2]}


def _cost(state: dict, wires: list[dict], walls: wiring.Obstacles) -> float:
    """Largo, codos, cruces y textos tapados por unos cables de la misma red."""
    total, ways = 0.0, {}
    for w in wires:
        a, b = cell(w["a"]), cell(w["b"])
        cells = wiring.between(a, b)
        total += len(cells) - 1
        for c in cells[1:-1]:
            total += THROUGH * (c in walls.hard) + CROSS * (c in walls.across) + TEXT * (walls.soft.get(c) == TEXT)
        for c, far in ((a, b), (b, a)):
            ways.setdefault(c, []).append((far[0] == c[0], (far[0] > c[0]) - (far[0] < c[0]) + (far[1] > c[1]) - (far[1] < c[1])))
    pins = {cell(p["at"]) for s in state["symbols"] for p in s["pins"]} | {cell(la["at"]) for la in state["labels"]}
    for c, out in ways.items():
        total += BEND * (len(out) == 2 and out[0][0] != out[1][0])
        if len(out) == 1 and c not in pins and not any(
                c != cell(w["a"]) and c != cell(w["b"]) and wiring.on_segment(c, cell(w["a"]), cell(w["b"])) for w in wires):
            total += 3 * BEND       # una punta que no llega a nada
    return total + ROOT * _roots(state, wires)


def _roots(state: dict, wires: list[dict]) -> int:
    """Patillas cuyo cable no sale recto, hacia fuera de la pieza, antes de girar o repartirse."""
    ways: dict[Cell, set[Cell]] = {}
    for w in wires:
        cells = wiring.between(cell(w["a"]), cell(w["b"]))
        for one, two in zip(cells, cells[1:]):
            d = two[0] - one[0], two[1] - one[1]
            ways.setdefault(one, set()).add(d)
            ways.setdefault(two, set()).add((-d[0], -d[1]))
    return sum(1 for s in state["symbols"] if not s["power"] for p in s["pins"]
               if ways.get(cell(p["at"]), set()) - {wiring.outward(p["at"], s["body"])})


def _dead(state: dict) -> dict:
    """Sin los rabitos de cable que se quedaron sin llegar a nada."""
    held = {cell(p["at"]) for s in state["symbols"] for p in s["pins"]} | {cell(la["at"]) for la in state["labels"]}
    while True:
        gone = [w for w in state["wires"] for c in (cell(w["a"]), cell(w["b"])) if c not in held and not any(
            o is not w and wiring.on_segment(c, cell(o["a"]), cell(o["b"])) for o in state["wires"])]
        if not gone:
            return state
        ids = {w["id"] for w in gone}
        state = _joints({**state, "wires": [w for w in state["wires"] if w["id"] not in ids]})


def _stubs(state: dict) -> dict:
    """Donde un cable gira pegado a la patilla, abre una fila y lo saca recto antes de girar."""
    for _again in range(12):
        now, best = mess(state), None
        spots_ = {(k, d[k], cell(p["at"])[k]) for s in state["symbols"] if not s["power"] for p in s["pins"]
                  for d in [wiring.outward(p["at"], s["body"])] for k in (0, 1) if d[k]
                  if _roots({"symbols": [{**s, "pins": [p]}]}, state["wires"])}
        for k, way, edge in sorted(spots_):
            new = _letters(_spread(state, k, way, edge), False)
            if LiveSheet.pins_joined(new) == LiveSheet.pins_joined(state) and (value := mess(new)) < now - 1 \
                    and (best is None or value < best[0]):
                best = value, new
        if best is None:
            break
        state = best[1]
    return state


def _struck(state: dict) -> list[tuple[Cell, Cell]]:
    """Los cables y las patillas que tachan una etiqueta."""
    boxes = [(cell(la["at"]), names.grow(spots.reading(la, la["box"]), -0.15)) for la in state["labels"]]
    lines = [(w["a"], w["b"]) for w in state["wires"]] + [
        (leg[:2], leg[2:]) for s in state["symbols"] for p in s["pins"] for leg in [spots._leg(s, p)]]
    return [(cell(a), cell(b)) for at, box in boxes for a, b in lines
            if touch(box, line(a, b, 0.0)) and not wiring.on_segment(at, cell(a), cell(b))]


def _crossed(state: dict) -> int:
    """Cuántas veces se cruzan dos cables que no van unidos."""
    lines = [(cell(w["a"]), cell(w["b"])) for w in state["wires"]]
    flat = [(min(a[0], b[0]), max(a[0], b[0]), a[1]) for a, b in lines if a[1] == b[1]]
    tall = [(min(a[1], b[1]), max(a[1], b[1]), a[0]) for a, b in lines if a[0] == b[0]]
    return sum(x0 < x < x1 and y0 < y < y1 for x0, x1, y in flat for y0, y1, x in tall)


def _clear(state: dict) -> dict:
    """Aparta lo que tacha una etiqueta, con todo lo de más allá, hasta que se lea."""
    for a, b in _struck(state):
        k = 0 if a[0] == b[0] else 1
        edge, tries = a[k], []
        for way in (1, -1):
            new, at = state, edge
            for _step in range(12):
                new, at = _spread(new, k, way, at), at + way
                if len(_struck(new)) < len(_struck(state)):
                    if LiveSheet.pins_joined(new) == LiveSheet.pins_joined(state):
                        tries.append(_letters(new, False))
                    break
        if tries and mess(new := min(tries, key=mess)) < mess(state):
            return _clear(new)
    return state


def _tags(state: dict) -> dict:
    """La etiqueta que solo nombra una patilla, delante de ella y en línea recta."""
    for la in state["labels"]:
        net = wiring.cluster_at(state, cell(la["at"]))
        if len(net.pins) != 1 or len(net.labels) != 1 or not net.wires or net.pins[0][0]["power"]:
            continue
        s, p = net.pins[0]
        pin, out = cell(p["at"]), wiring.outward(p["at"], s["body"])
        if out[1] or cell(la["at"])[1] == pin[1]:
            continue
        ids, side, best = {w["id"] for w in net.wires}, "left" if out[0] < 0 else "right", (mess(state), state)
        for far in (2, 1, 3, 4):
            at = list(mm((pin[0] + out[0] * far, pin[1])))
            new = {**la, "at": at, "side": side, "box": list(spots.label_box(at, la["text"], la["kind"], side))}
            new = _clear(_joints({**state, "labels": [new if o is la else o for o in state["labels"]],
                                  "wires": [*(w for w in state["wires"] if w["id"] not in ids),
                                            {"id": f"t{la['id']}", "net": "", "a": list(mm(pin)), "b": at}]}))
            if LiveSheet.pins_joined(new) == LiveSheet.pins_joined(state) and (value := mess(new)) < best[0] - 0.5:
                best = value, new
        if best[1] is not state:
            return _tags(best[1])
    return state


def _ends(state: dict) -> dict:
    """La etiqueta de una red que une varias patillas, en la punta de su línea y mirando hacia fuera. El
    cable se tiende como si ella no estuviera, para que no dé un rodeo por donde quedó."""
    for la in state["labels"]:
        net = wiring.cluster_at(state, cell(la["at"]))
        pins = sorted({cell(p["at"]) for _s, p in net.pins})
        if len(net.labels) != 1 or not 2 <= len(pins) <= 6 or any(s["power"] for s, _p in net.pins):
            continue
        ids, best = {w["id"] for w in net.wires}, (mess(state), state)
        bare = _joints({**state, "labels": [o for o in state["labels"] if o is not la],
                        "wires": [w for w in state["wires"] if w["id"] not in ids]})
        for first in pins:
            new, left, drawn = bare, set(pins) - {first}, []
            while left:
                tree = wiring.cluster_at(new, first)
                left -= tree.cells
                path = left and wiring.find_path(new, spots.ends(new, tree), left, spots.exits(new))
                if not path:
                    break
                new = _with_path(new, path, drawn)
            if left:
                continue
            tips = {(b, (b[0] > a[0]) - (b[0] < a[0])) for w in drawn for q in ((cell(w["a"]), cell(w["b"])),) for a, b in (q, q[::-1])
                    if a[1] == b[1] and a != b and b not in pins}
            for (x, y), way in sorted(tips):
                side = "right" if way > 0 else "left"
                for far in (1, 2, 3):
                    at = list(mm((x + way * far, y)))
                    tag = {**la, "at": at, "side": side, "box": list(spots.label_box(at, la["text"], la["kind"], side))}
                    then = _joints({**new, "labels": [tag if o is la else o for o in state["labels"]],
                                    "wires": [*new["wires"], {"id": f"e{la['id']}", "net": "", "a": list(mm((x, y))), "b": at}]})
                    then = _letters(then, False)
                    if LiveSheet.pins_joined(then) == LiveSheet.pins_joined(state) and (value := mess(then)) < best[0] - 0.5:
                        best = value, then
        state = best[1]
    return state


def _tabs(state: dict) -> dict:
    """Cada etiqueta en la punta de un cable corto suyo: nunca pegada a una patilla, a un codo o a otro cable."""
    for old in [la for la in state["labels"] if spots.stuck(state, la) or spots.misread(state, la)]:
        at, best, base = cell(old["at"]), (mess(state), state), state
        if not spots.stuck(state, old):         # su cable la lleva a mal sitio: se busca otro
            tail = next(w for w in state["wires"] if at in (cell(w["a"]), cell(w["b"])))
            at = next(c for c in (cell(tail["a"]), cell(tail["b"])) if c != at)
            base = {**state, "wires": [w for w in state["wires"] if w is not tail]}
        bare = _joints({**base, "labels": [la for la in state["labels"] if la is not old]})
        net = wiring.cluster_at(bare, at)
        ways = [([at, (at[0] + d * n, at[1])], side) for n in (1, 2, 3) for d, side in ((1, "right"), (-1, "left"))]
        near = spots.label_spot(bare, at, spots.exits(bare).get(at, (1, 0)), old["text"], old["kind"], net, spots.ends(bare, net))
        for points, side in ([near] if near else []) + ways:
            tip = list(mm(points[-1]))
            new = {**old, "at": tip, "side": side, "box": list(spots.label_box(tip, old["text"], old["kind"], side))}
            wires = [{"id": f"p{old['id']}{i}", "net": "", "a": list(mm(a)), "b": list(mm(b))} for i, (a, b) in enumerate(zip(points, points[1:]))]
            new = _clear(_joints({**state, "labels": [new if la is old else la for la in state["labels"]],
                                  "wires": [*base["wires"], *wires]}))
            put = next(la for la in new["labels"] if la["id"] == old["id"])
            mine = {old["id"], *(w["id"] for w in wires)}
            if spots.Occupied(new, mine).free(names.grow(spots.reading(put, put["box"]), -0.1)) and LiveSheet.pins_joined(new) == LiveSheet.pins_joined(state) \
                    and (value := mess(new)) < best[0] - 0.5:
                best = value, new
        state = best[1]
    return state


def _runs(state: dict, wires: list[dict], name: str) -> list[dict]:
    """Los mismos cables sin tramos repetidos ni solapados, partidos solo en nudos y esquinas."""
    edges: dict[Cell, set[Cell]] = {}
    for w in wires:
        cells = wiring.between(cell(w["a"]), cell(w["b"]))
        for a, b in zip(cells, cells[1:]):
            edges.setdefault(a, set()).add(b)
            edges.setdefault(b, set()).add(a)
    stops = {cell(p["at"]) for s in state["symbols"] for p in s["pins"]} | {cell(la["at"]) for la in state["labels"]}
    stops |= {c for c, to in edges.items() if len(to) != 2 or len({(a[0] == c[0]) for a in to}) == 2}
    out, seen = [], set()
    for start in sorted(stops & edges.keys()):
        for to in sorted(edges[start]):
            if (start, to) in seen:
                continue
            before, here = start, to
            while here not in stops:
                before, here = here, next(c for c in edges[here] if c != before)
            seen.add((here, before))
            out.append({"id": f"{name}{len(out)}", "net": "", "a": list(mm(start)), "b": list(mm(here))})
    return out


def _rails(state: dict) -> dict:
    """Dos líneas paralelas de la misma red, una al lado de otra: queda una sola, recta, y todo se
    engancha a ella. El símbolo de alimentación sube (o la masa baja) a la punta."""
    for _again in range(12):
        now, best = mess(state), None
        joined, done = LiveSheet.pins_joined(state), set()
        for start in [cell(w["a"]) for w in state["wires"]]:
            if start in done:
                continue
            net = wiring.cluster_at(state, start)
            done |= net.cells
            ids = {w["id"] for w in net.wires}
            pins = {cell(p["at"]) for s, p in net.pins if not s["power"]}
            for k in (0, 1):
                lines = sorted({cell(w["a"])[k] for w in net.wires if cell(w["a"])[k] == cell(w["b"])[k] and w["a"] != w["b"]})
                for old, to in ((a, b) for a in lines for b in lines if 0 < abs(a - b) <= 8):
                    if any(c[k] == old for c in pins) or any(cell(la["at"])[k] == old for la in net.labels):
                        continue

                    def go(at, k=k, old=old, to=to) -> list[float]:
                        c = cell(at)
                        return list(at) if c[k] != old else list(mm((to, c[1]) if k == 0 else (c[0], to)))

                    wires = [{**w, "a": go(w["a"]), "b": go(w["b"])} for w in net.wires]
                    symbols = state["symbols"]
                    for s, p in net.pins:
                        if not s["power"] or k:
                            continue
                        x, y = cell(p["at"])
                        if x == old:
                            x = to
                        if x != to:
                            continue
                        way = 1 if s["body"][1] + s["body"][3] > 2 * p["at"][1] else -1
                        ys = [c[1] for w in wires for c in (cell(w["a"]), cell(w["b"])) if c[0] == to and c != (x, y)]
                        if not ys:
                            continue
                        tip = max(ys) + 2 if way > 0 else min(ys) - 2
                        new_y = y if (tip - y) * way <= 0 and x == cell(p["at"])[0] else tip
                        at = mm((x, new_y))
                        wires.append({"id": "p", "net": "", "a": list(mm((x, tip - 2 * way))), "b": list(at)})
                        by = at[0] - p["at"][0], at[1] - p["at"][1]
                        symbols = [_moved(o, by) if o["id"] == s["id"] else o for o in symbols]
                    new = {**state, "symbols": symbols}
                    new = _joints({**new, "wires": [*(w for w in state["wires"] if w["id"] not in ids),
                                                    *_runs(new, wires, f"c{start}{_again}")]})
                    if LiveSheet.pins_joined(new) != joined:
                        continue
                    new = _letters(new, False)
                    value = mess(new)
                    if value < now - 1 and (best is None or value < best[0]):
                        best = value, new
        if best is None:
            break
        state = best[1]
    return state


def _spread(state: dict, k: int, way: int, edge: int) -> dict:
    """Corre una celda hacia `way` los cables que hay en esa línea y todo lo de más allá. Las patillas
    que se quedan siguen unidas a lo suyo por un tramo recto."""
    def go(at) -> list[float]:
        by = way * GRID if cell(at)[k] * way >= edge * way else 0.0
        return [round(at[0] + by, 4), at[1]] if k == 0 else [at[0], round(at[1] + by, 4)]

    used = {c for w in state["wires"] for c in wiring.between(cell(w["a"]), cell(w["b"]))} | {cell(la["at"]) for la in state["labels"]}
    symbols, wires = [], []
    for s in state["symbols"]:
        middle = (s["body"][k] + s["body"][k + 2]) / 2
        by = [0.0, 0.0]
        by[k] = way * GRID if middle * way >= edge * GRID * way - 0.1 else 0.0
        new = _moved(s, tuple(by))
        symbols.append(new)
        for p, q in zip(s["pins"], new["pins"]):
            to = go(p["at"])
            if to != q["at"] and cell(p["at"]) in used:
                wires.append({"id": f"r{s['id']}{p['num']}{len(state['wires'])}", "net": "", "a": list(q["at"]), "b": to})
    return _joints({**state, "symbols": symbols,
                    "wires": [*({**w, "a": go(w["a"]), "b": go(w["b"])} for w in state["wires"]), *wires],
                    "labels": [{**la, "at": to, "box": [la["box"][0] + to[0] - la["at"][0], la["box"][1] + to[1] - la["at"][1],
                                                        la["box"][2] + to[0] - la["at"][0], la["box"][3] + to[1] - la["at"][1]]}
                               for la in state["labels"] for to in [go(la["at"])]]})


def _rewire(state: dict) -> dict:
    """Vuelve a tender los cables que dan rodeos, tapan letras o acaban en el aire."""
    done: set[Cell] = set()
    for start in [cell(w["a"]) for w in state["wires"]]:
        if start in done:
            continue
        net = wiring.cluster_at(state, start)
        done |= net.cells
        ids = {w["id"] for w in net.wires}
        rails = [s for s, _p in net.pins if s["power"]]
        plain = {spots.net_name(s) for s in rails}
        rail = rails[0] if len(plain) == 1 and not net.labels and all(s["rot"] == 0 and not s["mirror"] for s in rails) else None
        ends = sorted({cell(p["at"]) for s, p in net.pins if rail is None or not s["power"]} | {cell(la["at"]) for la in net.labels})
        if not ids or len(ends) < (1 if rail else 2):
            continue
        bare = _joints({**state, "wires": [w for w in state["wires"] if w["id"] not in ids],
                        "symbols": [s for s in state["symbols"] if rail is None or s not in rails]})
        walls = wiring.Obstacles(bare, {*ends, *(cell(p["at"]) for _s, p in net.pins)})
        now = _cost(state, net.wires, walls) + SYMBOL * len(rails)
        if now <= sum(max(e[k] for e in ends) - min(e[k] for e in ends) for k in (0, 1)):
            continue            # ya es recto
        exits = spots.exits(state)
        best = None
        if rail:
            cost, new = _with_rails(bare, ends, rail, rails, exits, walls)
            if new and cost < now - 1:
                state = new
            continue
        for first in ends[:6]:
            new, left, drawn = bare, set(ends) - {first}, []
            while left:
                tree = wiring.cluster_at(new, first)
                left -= tree.cells
                if not left:
                    break
                path = wiring.find_path(new, spots.ends(new, tree), left, exits)
                if not path:
                    break
                new = _with_path(new, path, drawn)
            if not left:
                cost = _cost(bare, drawn, walls)
                if best is None or cost < best[0]:
                    best = cost, new
        if best and best[0] < now - 1:
            state = best[1]
    return state


def _standing_cap(s: dict) -> bool:
    return s["ref"].startswith("C") and names.two_pins(s) and names.upright(s)


def _banks(state: dict) -> dict:
    """Los condensadores que se quedaron sueltos entre las mismas alimentaciones, juntos en una fila y
    lo más cerca que quepan de su chip."""
    rows: dict[tuple, list[dict]] = {}
    chips = [s for s in state["symbols"] if len(s["pins"]) > 3]
    for s in state["symbols"]:
        if not _standing_cap(s):
            continue
        top, low = sorted(s["pins"], key=lambda p: p["at"][1])
        nets = [wiring.cluster_at(state, cell(p["at"])) for p in (top, low)]
        hung = [[o for o, _p in n.pins if o["power"]] for n in nets]
        # Sueltos, o ya en fila: en sus dos redes no hay más que condensadores.
        if all(hung) and not any(n.labels or not all(o["power"] or _standing_cap(o) for o, _p in n.pins) for n in nets):
            rows.setdefault((spots.net_name(hung[0][0]), spots.net_name(hung[1][0])), []).append(
                {"part": s, "top": top, "hung": hung, "ids": {i["id"] for n in nets for i in n.wires} | {o["id"] for h in hung for o in h[1:]}})
    for (rail, _ground), row in rows.items():
        if len(row) < 2 or not all(h["rot"] == 0 and not h["mirror"] for one in row for hs in one["hung"] for h in hs):
            continue
        ids = {i for one in row for i in one["ids"]} | {o["id"] for one in row for h in one["hung"] for o in h} | {one["part"]["id"] for one in row}
        rest = {**state, "symbols": [s for s in state["symbols"] if s["id"] not in ids],
                "wires": [w for w in state["wires"] if w["id"] not in ids]}
        goals = [p["at"] for s in chips for p in s["pins"]
                 if rail in {spots.net_name(o) for o, _q in wiring.cluster_at(state, cell(p["at"])).pins if o["power"]}]
        if not goals:
            continue
        row.sort(key=lambda one: one["part"]["at"][0])
        xs, wide = [0], 0.0
        for one in row:
            s = one["part"]
            wide = max(names.wide(s["ref"]), names.wide(s["value"])) + names.GAP + 1.0
            xs.append(xs[-1] + math.ceil((s["body"][2] - s["body"][0] + wide) / GRID))
        first, seen = row[0]["part"], spots.Occupied(rest)
        tall = abs(first["pins"][0]["at"][1] - first["pins"][1]["at"][1])
        size = -1.5, -5.08 - 3.8, xs[-1] * GRID, tall + 5.08
        best = None
        for goal in goals:
            for dx in range(-60, 61):
                for dy in range(-30, 31):
                    x, y = cell(goal)[0] + dx, cell(goal)[1] + dy
                    far = abs((x + xs[-1] / 2) * GRID - goal[0]) + 1.5 * abs(y * GRID - goal[1])
                    if (best is None or far < best[0]) and seen.free((x * GRID + size[0], y * GRID + size[1], x * GRID + size[2], y * GRID + size[3])):
                        best = far, x, y
        if best is None:
            continue
        symbols, wires = rest["symbols"], list(rest["wires"])
        tips: list[list] = []
        for one, dx in zip(row, xs):
            s = one["part"]
            by = mm((best[1] + dx - cell(one["top"]["at"])[0], best[2] - cell(one["top"]["at"])[1]))
            s = _moved(s, by)
            put = names.beside(s, "right")
            s["texts"] = [list(b) for b in names.boxes(s, put, names.SMALL)]
            s["put"] = put, names.SMALL, tuple(s["at"])
            tips.append(sorted((p["at"] for p in s["pins"]), key=lambda at: at[1]))
            symbols = [*symbols, s]
        # Una línea arriba y otra abajo, con un solo símbolo en cada una.
        for k, way, (power, *_more), at in zip((0, 1), (-1, 1), row[0]["hung"], (tips[0][0], tips[-1][1])):
            to = at[0], round(at[1] + way * 2 * GRID, 4)
            old = power["pins"][0]["at"]
            symbols = [*symbols, _moved(power, (to[0] - old[0], to[1] - old[1]))]
            wires += [{"id": f"b{at}{i}", "net": "", "a": list(a), "b": list(b)}
                      for i, (a, b) in enumerate([(at, to), *((p[k], q[k]) for p, q in zip(tips, tips[1:]))])]
        state = _joints({**rest, "symbols": symbols, "wires": wires})
    return state


def _tangled(state: dict) -> list[set[str]]:
    """Las filas de desacoplos de una misma alimentación que no están a la misma altura."""
    rows: dict[tuple, list[dict]] = {}
    for s in filter(_standing_cap, state["symbols"]):
        nets = [wiring.cluster_at(state, cell(p["at"])) for p in sorted(s["pins"], key=lambda p: p["at"][1])]
        rails = [{spots.net_name(o) for o, _p in n.pins if o["power"]} for n in nets]
        if all(len(r) == 1 for r in rails) and not any(n.labels for n in nets):
            rows.setdefault(tuple(next(iter(r)) for r in rails), []).append(s)
    return [{s["id"] for s in row} for row in rows.values() if len({s["at"][1] for s in row}) > 1]


def _bus(bare: dict, ends: list[Cell], rail: dict, exits: dict, walls) -> dict | None:
    """Una línea horizontal de la que cuelga todo, con el símbolo de alimentación encima."""
    top, seen, tries = min(c[1] for c in ends), spots.Occupied(bare), []
    for row in range(top - 4, top + 1):
        drops, xs = [], []
        for c in ends:
            out = exits.get(c, (0, -1))
            x = c[0] + out[0]           # la que sale de lado, primero recta
            drops += [p for p in ((c, (x, c[1])), ((x, c[1]), (x, row))) if p[0] != p[1]]
            xs.append(x)
        for x in range(min(xs), max(xs) + 1):
            at = mm((x, row - 2))
            new = _moved(rail, (at[0] - rail["pins"][0]["at"][0], at[1] - rail["pins"][0]["at"][1]))
            if not seen.free(names.grow(spots.room(new), 0.6)):
                continue
            state = {**bare, "symbols": [*bare["symbols"], new]}
            wires = _runs(state, [{"a": mm(a), "b": mm(b)} for a, b in (*drops, ((min(xs), row), (max(xs), row)), ((x, row - 2), (x, row)))],
                          f"b{row},{x},")
            tries.append((_cost(state, wires, walls), row, x, state, wires))
    if not tries:
        return None
    _cost_, _row, _x, state, wires = min(tries, key=lambda t: t[:3])
    return _joints({**state, "wires": [*state["wires"], *wires]})


def _unite(state: dict) -> dict:
    """Dos trozos vecinos de la misma alimentación, cada uno con su símbolo (la bobina y sus condensadores
    de salida): uno solo, si queda mejor."""
    for _again in range(6):
        now, best, nets = mess(state), None, {}
        joined, exits = LiveSheet.pins_joined(state), spots.exits(state)
        for s in state["symbols"]:
            if s["power"] and not spots.is_ground(spots.net_name(s)) and not s["rot"] and not s["mirror"]:
                net = wiring.cluster_at(state, cell(s["pins"][0]["at"]))
                if not net.labels and len({spots.net_name(o) for o, _p in net.pins if o["power"]}) == 1:
                    nets.setdefault(spots.net_name(s), {})[min(net.cells)] = net
        for some in nets.values():
            for one, two in combinations(some.values(), 2):
                rails = [o for net in (one, two) for o, _p in net.pins if o["power"]]
                ends = [cell(p["at"]) for net in (one, two) for o, p in net.pins if not o["power"]]
                if any(o["rot"] or o["mirror"] for o in rails) or min(
                        (abs(a[0] - b[0]) + abs(a[1] - b[1]) for a in one.cells for b in two.cells), default=99) > 12:
                    continue
                ids = {i["id"] for i in (*one.wires, *two.wires, *rails)}
                bare = _joints({**state, "wires": [w for w in state["wires"] if w["id"] not in ids],
                                "symbols": [o for o in state["symbols"] if o["id"] not in ids]})
                walls = wiring.Obstacles(bare, {*ends, *(cell(o["pins"][0]["at"]) for o in rails)})
                for new in (_bus(bare, ends, rails[0], exits, walls), _with_rails(bare, ends, rails[0], rails, exits, walls, (12, 20))[1]):
                    if new and LiveSheet.pins_joined(new) == joined:
                        new = _letters(new, False)
                        if (value := mess(new)) < now - 1 and (best is None or value < best[0]):
                            best = value, new
        if best is None:
            break
        state = best[1]
    return state


def _loosen(state: dict, row: set[str]) -> dict | None:
    """Esos desacoplos, sueltos de lo demás de su alimentación: cada patilla con su propio símbolo, para
    que `_banks` haga la fila y `_rewire` una lo que quede al lado."""
    for start in [cell(p["at"]) for s in state["symbols"] if s["id"] in row for p in s["pins"]]:
        net = wiring.cluster_at(state, start)
        power = [s for s, _p in net.pins if s["power"]]
        ends = sorted({cell(p["at"]) for s, p in net.pins if not s["power"]})
        if len(ends) < 2 or any(s["rot"] or s["mirror"] for s in power):
            continue
        ids = {i["id"] for i in (*net.wires, *power)}
        bare = _joints({**state, "wires": [w for w in state["wires"] if w["id"] not in ids],
                        "symbols": [s for s in state["symbols"] if s["id"] not in ids]})
        walls = wiring.Obstacles(bare, {*ends, *(cell(p["at"]) for _s, p in net.pins)})
        new = _with_rails(bare, ends, power[0], power, spots.exits(bare), walls, (0,))[1]
        if new is None:
            return None
        state = new
    return state


def _lands(state: dict) -> list[tuple[list[dict], list[dict], list[dict]]]:
    """Los grupos de piezas unidas por cable: (piezas, etiquetas, cables), de menor a mayor."""
    u = _Union()
    for s in state["symbols"]:
        for p in s["pins"]:
            u.join(cell(p["at"]), s["id"])
    for w in state["wires"]:
        u.join(cell(w["a"]), cell(w["b"]))
    for w in state["wires"]:            # y lo que se apoya en medio de un cable
        for at in [p["at"] for s in state["symbols"] for p in s["pins"]] + [la["at"] for la in state["labels"]] + [j["at"] for j in state["junctions"]]:
            if wiring.on_segment(cell(at), cell(w["a"]), cell(w["b"])):
                u.join(cell(at), cell(w["a"]))
    lands: dict = {}
    for s in state["symbols"]:
        lands.setdefault(u.root(s["id"]), []).append(s)
    return [(parts, [la for la in state["labels"] if u.root(cell(la["at"])) == root],
             [w for w in state["wires"] if u.root(cell(w["a"])) == root])
            for root, parts in sorted(lands.items(), key=lambda kv: len(kv[1]))]


def _shift(state: dict, ids: set, by: tuple[float, float]) -> dict:
    """Esas piezas, cables y etiquetas, corridos."""
    def go(at) -> list[float]:
        return [round(at[0] + by[0], 4), round(at[1] + by[1], 4)]

    return _joints({**state, "symbols": [_moved(s, by) if s["id"] in ids else s for s in state["symbols"]],
                    "wires": [{**w, "a": go(w["a"]), "b": go(w["b"])} if w["id"] in ids else w for w in state["wires"]],
                    "labels": [{**la, "at": go(la["at"]), "box": [*go(la["box"][:2]), *go(la["box"][2:])]} if la["id"] in ids else la
                               for la in state["labels"]]})


def _land_boxes(land: tuple) -> list:
    parts, labels, wires = land
    return [names.grow(b, 0.6) for s in parts for b in (spots.room(s), *s["texts"])] + [names.grow(la["box"], 0.6) for la in labels] \
        + [spots.line(w["a"], w["b"], 0.6) for w in wires]


def _align(state: dict) -> dict:
    """Los grupos vecinos que cuelgan de la misma tensión (dos pulsadores con su resistencia), a la
    misma altura."""
    for _again in range(4):
        hung = [(land, spots.net_name(s), s["at"][1]) for land in _lands(state) if not any(len(s["pins"]) > 3 and not s["ref"].startswith("SW") for s in land[0])
                for s in [min((s for s in land[0] if s["power"] and not spots.is_ground(spots.net_name(s))), key=lambda s: s["at"][1], default=None)] if s]
        best = mess(state), None
        for land, rail, y in hung:
            for _other, rail2, y2 in hung:
                if rail != rail2 or not 0.1 < abs(y2 - y) < 16:
                    continue
                ids, by = {i["id"] for part in land for i in part}, round(y2 - y, 4)
                seen = spots.Occupied(state, ids)
                if all(seen.free((b[0], b[1] + by, b[2], b[3] + by)) for b in _land_boxes(land)):
                    new = _shift(state, ids, (0.0, by))
                    if (value := mess(new)) < best[0]:
                        best = value, new
        if best[1] is None:
            break
        state = best[1]
    return state


def _islands(state: dict) -> dict:
    """Lo que solo va unido por el nombre de su etiqueta (el divisor de realimentación), pegado a su chip."""
    for land in _lands(state):
        parts, labels, wires = land
        if any(len(s["pins"]) > 3 for s in parts) or not all(names.two_pins(s) or s["power"] for s in parts):
            continue
        ids = {i["id"] for i in (*parts, *labels, *wires)}
        pairs = [(la["at"], o["at"]) for la in labels for o in state["labels"] if o["text"] == la["text"] and o["id"] not in ids]
        if not pairs:
            continue
        seen, mine = spots.Occupied(state, ids), _land_boxes(land)
        hull = [b for s in state["symbols"] if s["id"] not in ids for b in (spots.room(s), *s["texts"])]
        lim = [f(b[k] for b in hull) for f, k in ((min, 0), (min, 1), (max, 2), (max, 3))]
        own = [f(b[k] for b in mine) for f, k in ((min, 0), (min, 1), (max, 2), (max, 3))]

        def cost(dx: float, dy: float) -> float:
            """Lo que agranda el dibujo y lo lejos que queda de su otra punta."""
            grown = max(0, lim[0] - own[0] - dx) + max(0, own[2] + dx - lim[2]) + max(0, lim[1] - own[1] - dy) + max(0, own[3] + dy - lim[3])
            return 2 * grown + min(abs(a[0] + dx - b[0]) + abs(a[1] + dy - b[1]) for a, b in pairs)

        now, at0 = cost(0, 0), pairs[0]
        places = sorted((c, dx, dy) for x in range(-45, 46) for y in range(-45, 46)
                        for dx, dy in [(round(at0[1][0] - at0[0][0] + x * GRID, 4), round(at0[1][1] - at0[0][1] + y * GRID, 4))]
                        for c in [cost(dx, dy)] if c < now - 5)
        for _c, dx, dy in places:
            if all(seen.free((b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)) for b in mine):
                state = _shift(state, ids, (dx, dy))
                break
    return state


def _open(state: dict) -> dict:
    """Donde unas letras no caben entre dos piezas, corre a la derecha todo lo que hay desde ahí."""
    for s in [s for s in state["symbols"] if s["texts"] and names.messy(state, s)]:
        x = s["at"][0]
        for c in sorted({cell(p["at"])[0] - 0.5 for o in state["symbols"] for p in o["pins"] if x - 13 < p["at"][0] < x + 13},
                        key=lambda c: abs(c * GRID - x)):
            edge = c * GRID
            if any(b[0] < edge < b[2] for o in state["symbols"] for b in (o["body"], *(spots._leg(o, p) for p in o["pins"]))) \
                    or any(la["box"][0] < edge < la["box"][2] for la in state["labels"]):
                continue
            for by in (1, 2, 3):
                def go(at, by=by):
                    return [round(at[0] + by * GRID, 4), at[1]] if at[0] > edge else list(at)

                new = _joints({**state, "symbols": [_moved(o, (by * GRID, 0.0)) if o["body"][0] >= edge else o for o in state["symbols"]],
                               "wires": [{**w, "a": go(w["a"]), "b": go(w["b"])} for w in state["wires"]],
                               "labels": [{**la, "at": go(la["at"]), "box": [la["box"][0] + d, la["box"][1], la["box"][2] + d, la["box"][3]]}
                                          for la in state["labels"] for d in [go(la["at"])[0] - la["at"][0]]]})
                new = _letters(new, False)
                if mess(new) < mess(state) - 5 and LiveSheet.pins_joined(new) == LiveSheet.pins_joined(state):
                    return _open(new)
    return state


STAIR = 30       # lo que cuesta cada par de condensadores gemelos a distinta altura


def _level(state: dict) -> dict:
    """Los condensadores de una misma alimentación, a la misma altura: sin escalera. Rehace los cables
    de esas dos redes, con la masa abajo."""
    hung: dict[tuple, list[dict]] = {}
    for s in state["symbols"]:
        if not s["ref"].startswith("C") or not names.two_pins(s) or not names.upright(s):
            continue
        rails = [{spots.net_name(o) for o, _q in wiring.cluster_at(state, cell(p["at"])).pins if o["power"]}
                 for p in sorted(s["pins"], key=lambda p: p["at"][1])]
        if all(len(r) == 1 for r in rails):
            hung.setdefault((*rails[0], *rails[1]), []).append(s)
    for pair, row in hung.items():
        tops = {min(cell(p["at"])[1] for p in s["pins"]) for s in row}
        if len(row) < 2 or len(tops) < 2 or max(tops) - min(tops) > 12 or not spots.is_ground(pair[1]):
            continue
        nets = {name: [wiring.cluster_at(state, cell(p["at"])) for s in state["symbols"] if s["power"] and spots.net_name(s) == name
                       for p in s["pins"]] for name in pair}
        nets = {name: [n for n in all_ if any(o["id"] in {s["id"] for s in row} for o, _p in n.pins)] for name, all_ in nets.items()}
        every = [n for all_ in nets.values() for n in all_]
        power = {name: list({o["id"]: o for n in all_ for o, _p in n.pins if o["power"]}.values()) for name, all_ in nets.items()}
        if any(n.labels for n in every) or any(o["rot"] or o["mirror"] for all_ in power.values() for o in all_):
            continue
        gone = {w["id"] for n in every for w in n.wires} | {o["id"] for all_ in power.values() for o in all_}
        bare = _joints({**state, "wires": [w for w in state["wires"] if w["id"] not in gone],
                        "symbols": [s for s in state["symbols"] if s["id"] not in gone]})
        best = None
        for top in sorted(tops):
            new = bare
            for s in sorted(row, key=lambda s: s["at"][0]):
                up = top - min(cell(p["at"])[1] for p in s["pins"])
                if not up:
                    continue
                there = _moved(s, (0.0, round(up * GRID, 4)))
                if not spots.Occupied(new, {s["id"]}).free(spots.room(there)):
                    new = None
                    break
                new = {**new, "symbols": [there if o["id"] == s["id"] else o for o in new["symbols"]]}
            for name in pair if new else ():
                pins = {(o["id"], p["num"]) for n in nets[name] for o, p in n.pins if not o["power"]}
                ends = sorted({cell(p["at"]) for o in new["symbols"] for p in o["pins"] if (o["id"], p["num"]) in pins})
                walls = wiring.Obstacles(new, set(ends))
                _cost_, new = _with_rails(new, ends, power[name][0], power[name], spots.exits(new), walls)
                if not new:
                    break
            if new:
                new = _open(_letters(_stubs(new), False))     # con los cables rectos, como lo que hay ahora
                value = mess(new)
                if best is None or value < best[0]:
                    best = value, new
        if best and best[0] < mess(state):
            state = best[1]
    return state


def _stairs(state: dict) -> int:
    """Pares de piezas gemelas en pie, vecinas, a distinta altura."""
    rows: dict[tuple, list[tuple]] = {}
    for s in state["symbols"]:
        if s["ref"].startswith("C") and names.two_pins(s) and names.upright(s):
            pins = sorted(s["pins"], key=lambda p: p["at"][1])
            rails = tuple(next((spots.net_name(o) for o, _q in wiring.cluster_at(state, cell(p["at"])).pins if o["power"]), "") for p in pins)
            if all(rails):
                rows.setdefault(rails, []).append((pins[0]["at"][0], pins[0]["at"][1]))
        elif s["ref"].startswith("R") and names.two_pins(s) and names.upright(s):       # y las que cuelgan de una tensión
            top = min(s["pins"], key=lambda p: p["at"][1])
            rail = next((spots.net_name(o) for o, _q in wiring.cluster_at(state, cell(top["at"])).pins if o["power"]), "")
            if rail and not spots.is_ground(rail):
                rows.setdefault(("R", rail), []).append((top["at"][0], top["at"][1]))
        elif straight.lone(s):       # y los puntos de prueba
            rows.setdefault((s["lib"], s["rot"]), []).append(tuple(s["pins"][0]["at"]))
    return sum(1 for row in rows.values() for a, b in zip(sorted(row), sorted(row)[1:])
               if abs(a[1] - b[1]) > 0.1 and abs(b[0] - a[0]) < 30 and abs(a[1] - b[1]) < 16)


def _loose(state: dict) -> int:
    """Condensadores en pie entre las mismas alimentaciones, cada uno con sus propios símbolos."""
    rows: dict[tuple, set] = {}
    for s in state["symbols"]:
        if _standing_cap(s):
            nets = [wiring.cluster_at(state, cell(p["at"])) for p in sorted(s["pins"], key=lambda p: p["at"][1])]
            if all(any(o["power"] for o, _q in n.pins) for n in nets) and not any(
                    not o["power"] and not _standing_cap(o) for n in nets for o, _q in n.pins):
                rails = tuple(next(spots.net_name(o) for o, _q in n.pins if o["power"]) for n in nets)
                rows.setdefault(rails, set()).add(min(nets[0].cells))
    return sum(len(row) - 1 for row in rows.values())


def _moved(s: dict, by: tuple[float, float]) -> dict:
    def box(b) -> list[float]:
        return [round(b[0] + by[0], 4), round(b[1] + by[1], 4), round(b[2] + by[0], 4), round(b[3] + by[1], 4)]

    return {**s, "at": [round(s["at"][0] + by[0], 4), round(s["at"][1] + by[1], 4)], "body": box(s["body"]),
            "texts": [box(t) for t in s["texts"]],
            "pins": [{**p, "at": [round(p["at"][0] + by[0], 4), round(p["at"][1] + by[1], 4)]} for p in s["pins"]]}


def _with_rails(bare: dict, ends: list[Cell], rail: dict, spare: list[dict], exits: dict, walls,
                nears: tuple[int, ...] = (0, 6, 12, 20)) -> tuple[float, dict | None]:
    """Una red de alimentación: lo que está al lado, junto; lo que queda lejos, con su propio símbolo."""
    name, best = spots.net_name(rail), (math.inf, None)
    down = 1 if spots.is_ground(name) else -1
    for near in nears:
        new, left, drawn, count, total = bare, set(ends), [], 0, 0.0
        while left and new:
            first = min(left, key=lambda c: (-c[1] * down, c[0]))
            left.discard(first)
            while left:
                tree = wiring.cluster_at(new, first)
                left -= tree.cells
                if not left:
                    break
                path = wiring.find_path(new, spots.ends(new, tree), left, exits)
                if not path or sum(spots.measure(new, path)[:1]) + BEND * max(0, len(path) - 3) > near:
                    break
                new = _with_path(new, path, drawn)
            net = wiring.cluster_at(new, first)
            s, p = next((s, p) for s, p in net.pins if cell(p["at"]) in ends)
            put = spots.power_place(new, first, exits[first], name, down, net) if first in exits else None
            if put is None:
                new = None
                break
            at = mm(put[1])
            old = spare[count] if count < len(spare) else {**rail, "id": f"+{len(new['symbols'])}{first}"}
            by = at[0] - old["pins"][0]["at"][0], at[1] - old["pins"][0]["at"][1]
            new = {**new, "symbols": [*new["symbols"], _moved(old, by)]}
            new = _with_path(new, put[2], drawn)
            count += 1
            total += LOOSE * all(o["power"] or _standing_cap(o) for o, _p in net.pins)
        if new:
            total += _cost(new, drawn, walls) + SYMBOL * count
            if total < best[0]:
                best = total, new
    return best


def _with_path(state: dict, path: list[Cell], drawn: list[dict]) -> dict:
    more = [{"id": f"n{path[0]}{path[-1]}{i}", "net": "", "a": list(mm(a)), "b": list(mm(b))}
            for i, (a, b) in enumerate(zip(path, path[1:])) if a != b]
    drawn += more
    return _joints({**state, "wires": [*state["wires"], *more]})


def _letters(state: dict, every: bool) -> dict:
    """Las letras al tamaño pequeño y donde no tapen nada. En `put` queda dónde van."""
    state = {**state, "symbols": [dict(s) for s in state["symbols"]]}
    for turn in range(4):       # al quitarse una de en medio, puede caber otra
        changed = False
        for s in sorted(state["symbols"], key=lambda s: (names.two_pins(s), s["power"])):
            first = every and turn < 2      # dos vueltas: la que esquivó a otra vuelve si esta se apartó
            now = 0 if first or not s["texts"] else names.messy(state, s)
            if not s["texts"] or not (first or now):
                continue
            new = names.best(state, s)
            if new and (first or new[2] < now):
                s["texts"] = [list(b) for b in names.boxes(s, new[0], new[1])]
                s["put"] = new[0], new[1], tuple(s["at"])
                changed = True
        if not changed:
            break
    return state


def _small_labels(state: dict) -> dict:
    return {**state, "labels": [{**la, "box": list(spots.label_box(la["at"], la["text"], la["kind"], la.get("side", "right")))}
                                for la in state["labels"]]}


def _signs(state: dict) -> float:
    """Lo que cuestan los símbolos de alimentación y los nombres puestos en lugar de un cable."""
    return sum(LYING if s["rot"] in (90, 270) else SYMBOL for s in state["symbols"] if s["power"]) \
        + straight.LABEL * sum(la["text"] in state.get("invented", ()) for la in state["labels"])


def _skewed(state: dict) -> int:
    """Diodos en paralelo con su carga que no están a su altura: los codos de arriba y de abajo salen distintos."""
    pairs = {s["id"]: (s, {tuple(sorted(o["id"] + p["num"] for o, p in wiring.cluster_at(state, cell(q["at"])).pins)) for q in s["pins"]})
             for s in state["symbols"] if not s["power"] and len(s["pins"]) == 2}
    rows = {i: sorted(cell(p["at"])[1] for p in s["pins"]) for i, (s, _nets) in pairs.items()}
    return sum(nets == other and s["ref"].startswith("D") and not o["ref"].startswith("D") and
               rows[i][1] - rows[i][0] == rows[j][1] - rows[j][0] != 0 and rows[i] != rows[j]
               for i, (s, nets) in pairs.items() for j, (o, other) in pairs.items() if i != j)


def mess(state: dict) -> float:
    """Lo mal que se ve: ancho y alto, cables y cosas tapadas."""
    boxes = [b for s in state["symbols"] for b in (spots.room(s), *s["texts"])] + [la["box"] for la in state["labels"]]
    wide = sum(max(b[k + 2] for b in boxes) - min(b[k] for b in boxes) for k in (0, 1))
    walls = wiring.Obstacles({**state, "wires": [], "junctions": []}, {cell(p["at"]) for s in state["symbols"] for p in s["pins"]}
                             | {cell(la["at"]) for la in state["labels"]})
    return wide + CROSSED * _crossed(state) + STRUCK * len(_struck(state)) + STUCK * sum(spots.stuck(state, la) for la in state["labels"]) + _signs(state) + STAIR * _stairs(state) + 2 * LOOSE * _loose(state) + SKEWED * _skewed(state) + _cost(state, state["wires"], walls) + 25 * sum(names.messy(state, s) for s in state["symbols"] if s["texts"])


def better(state: dict) -> tuple[dict, dict[str, tuple]] | None:
    """El bloque apretado y dónde va cada nombre, o None si no se puede o ya está bien."""
    if not state["symbols"] or not _movable(state):
        return None
    nets = LiveSheet.pins_joined(state)
    first = _letters(_small_labels(_joints(state)), True)

    ends = tuple(partial(_tight, k=k) for k in (0, 1))
    known: dict = {}

    def do(step, old: dict) -> dict:
        """El paso, una sola vez por cada dibujo igual."""
        key = step, tuple((s["id"], *s["at"], *(v for t in s["texts"] for v in t)) for s in old["symbols"]), \
            tuple((*w["a"], *w["b"]) for w in old["wires"]), tuple((la["id"], *la["at"]) for la in old["labels"])
        if key not in known:
            new = step(old)
            known[key] = None if new is old else new
        return known[key] or old

    def improve(new: dict, banks: tuple) -> dict:
        for _turn in range(3):
            old = new
            for step in (_dead, straight.elbows, straight.plumb, _stubs, _rewire, *banks, _level, _stubs, _rewire, _unite, _rails, straight.grounds, straight.twins, straight.posts, straight.lined, straight.series,
                         straight.named, _islands, _align, _clear, _tags, _ends, _tabs, *ends):
                then = do(step, new)
                if then is new or LiveSheet.pins_joined(then) != nets:      # un retoque que cambie una conexión no vale
                    continue
                if step not in ends or mess(_letters(then, False)) < mess(_letters(new, False)):
                    new = then
            new = _open(_letters(new, False))
            if mess(new) >= mess(old) - 0.5:
                return min((new, old), key=mess)
        return new

    # Rehacer las filas de condensadores no siempre compensa.
    new = min((improve(first, banks) for banks in ((_banks, _rewire), ())), key=mess)
    # Ni poner en columna la resistencia y su pulsador: se ve mejor solo después de apretar lo demás.
    for _turn in range(3):
        if (loose := straight.plumb(new, True)) is new or LiveSheet.pins_joined(loose) != nets or mess(then := improve(loose, ())) >= mess(new) - 0.5:
            break
        new = then
    for row in _tangled(new):
        if (loose := _loosen(new, row)) and LiveSheet.pins_joined(loose) == nets:
            new = min((new, improve(loose, (_banks, _rewire))), key=mess)
    new = straight.centered(min((_letters(new, True), new), key=mess))
    for step in (straight.flush, _tabs, _dead):
        if LiveSheet.pins_joined(then := step(new)) == nets:
            new = then
    return new, {s["id"]: s["put"] for s in new["symbols"] if "put" in s}


def _names_at(s: dict, spot: tuple) -> dict:
    """La orden de letras, corrida con la pieza desde que se eligió."""
    put, size, at = spot
    dx, dy = s["at"][0] - at[0], s["at"][1] - at[1]
    return names.order({k: (x + dx, y + dy, side) for k, (x, y, side) in put.items()}, size)


class Plan(NamedTuple):
    old: dict           # el bloque como está
    new: dict           # y como quedaría
    spot: dict
    mess: float


def squeeze_plan(sheet: LiveSheet, refs: Iterable[str] | None = None) -> Plan | None:
    """Cómo quedarían esas piezas apretadas, con lo que cuelga de ellas, o toda la hoja. None si sus
    cables llegan a otro bloque."""
    state = sheet.state
    if refs is None:
        group = {key: {i["id"]: i for i in state[key]} for key in ("symbols", "wires", "labels")}
    else:
        group, leaves = sheet._group(list(refs))
        if leaves:
            return None
    taken = {la["text"] for la in state["labels"]} | {p["name"] for s in state["symbols"] for p in s["pins"]
                                                      if sum(p["name"] in {q["name"] for q in o["pins"]} for o in state["symbols"]) > 1}
    old = {**state, "others": [], "taken": taken, "invented": set(sheet.link.invented), **{key: list(bag.values()) for key, bag in group.items()}}
    found = better(old)
    return found and Plan(old, *found, mess(found[0]))


def squeeze(sheet: LiveSheet, refs: Iterable[str] | None = None, plan: Plan | None = None) -> bool:
    """Aprieta esas piezas, o toda la hoja, según el plan. No hace nada si no hay cómo."""
    here = {i["id"] for key in ("symbols", "wires", "labels") for i in sheet.state[key]}
    if plan is None or any(i["id"] not in here for key in ("symbols", "wires", "labels") for i in plan.old[key]):
        plan = squeeze_plan(sheet, refs)        # al deshacer, algo pudo volver con otro nombre
    if plan is None:
        return False
    old, new, spot, _mess = plan
    was, now = {i["id"]: i for i in old["symbols"]}, new["symbols"]
    fresh = [s for s in now if s["id"] not in was]
    now = [s for s in now if s["id"] in was]
    gone = [i for i in was if not any(s["id"] == i for s in now)]
    moved = [s for s in now if s["at"] != list(was[s["id"]]["at"]) or s["rot"] != was[s["id"]]["rot"]]
    lettered = [s for s in now if s["id"] in spot and (
        s in moved or len(s["texts"]) != len(was[s["id"]]["texts"]) or any(
            abs(a - b) > 0.6 for t, o in zip(s["texts"], was[s["id"]]["texts"]) for a, b in zip(t, o)))]
    same = {(tuple(w["a"]), tuple(w["b"])) for w in old["wires"]} == {(tuple(w["a"]), tuple(w["b"])) for w in new["wires"]}
    same = same and not fresh and not gone
    size = {la["id"]: la["box"] for la in new["labels"]}
    if any(abs((a[k + 2] - a[k]) - (b[k + 2] - b[k])) > 0.8 for la in old["labels"] if la["id"] in size
           for a, b in [(la["box"], size[la["id"]])] for k in (0, 1)):
        same = False            # etiquetas con otra letra: se vuelven a poner
    if not moved and not lettered and same:
        return False
    invented = new.get("invented", set())
    if LiveSheet.pins_joined(new) != LiveSheet.pins_joined({**old, "invented": invented}):
        return False
    sheet.link.invented |= invented
    if not same or moved:
        sheet.link.do("delete", ids=[*(w["id"] for w in old["wires"]), *(la["id"] for la in old["labels"]), *gone])
    for s in now:
        if s not in moved and s not in lettered:
            continue
        done = sheet.link.do("edit", id=s["id"], **({"x": s["at"][0], "y": s["at"][1]} if s in moved else {}),
                             **({"rot": s["rot"], **({"mirror": s["mirror"]} if s["mirror"] else {})} if s["rot"] != was[s["id"]]["rot"] else {}),
                             **({"names": _names_at(s, spot[s["id"]])} if s["id"] in spot else {}))
        sheet.link.ours[s["id"]] = tuple(done["at"])
        sheet.link.named[s["id"]] = names.mark(done)
    for s in fresh:
        done = sheet.link.do("symbol", lib=s["lib"], x=s["at"][0], y=s["at"][1], **({"rot": s["rot"]} if s["rot"] else {}))
        if s["id"] in spot:
            done = sheet.link.do("edit", id=done["id"], names=_names_at(s, spot[s["id"]]))
        sheet.link.ours[done["id"]] = tuple(done["at"])
    if not same or moved:
        for w in new["wires"]:
            sheet.link.do("wire", points=[tuple(w["a"]), tuple(w["b"])])
        for la in new["labels"]:
            done = sheet.link.do("label", x=la["at"][0], y=la["at"][1], text=la["text"], kind=la["kind"],
                                 side=la.get("side", "right"), size=names.SMALL)
            if done.get("id"):
                sheet.link.ours[done["id"]] = tuple(la["at"])
    sheet.refresh()
    sheet._pause()
    return True
