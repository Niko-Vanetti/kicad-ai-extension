# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Aprieta un bloque ya dibujado: quita los huecos que sobran, rehace los cables con escalones y deja
las letras pequeñas y sin nada encima. Se calcula entero antes de tocar la hoja, sin cambiar qué hay a
la izquierda o encima de qué: por eso ninguna conexión cambia."""

from __future__ import annotations

import math
from collections import deque
from typing import Iterable

from . import names, spots, wiring
from .sheet import LiveSheet
from .spots import grow, line, touch
from .wiring import BEND, CROSS, GRID, TEXT, Cell, cell, mm

# Aire (mm) entre cuerpos, patillas, textos, cables y puntas de cable. Si ya hay menos, se queda como está.
AIR = {"bb": 2.54, "bl": 2.54, "ll": 2.54, "bt": 0.8, "lt": 0.6, "tt": 0.9, "bw": 1.9, "lw": 1.27, "tw": 0.6,
       "ww": 2.54, "be": 1.27, "el": 1.27, "et": 0.6, "ew": 1.27, "ee": 1.27}
SYMBOL = 14              # lo que cuesta otro símbolo de alimentación
THROUGH = 60            # lo que cuesta un cable por encima de una pieza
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
            slack = max(0, b[k] - a[k] - (2 if (a in pins or b in pins) and b[k] - a[k] > 1 else 0))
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


def _tight(state: dict, k: int) -> dict:
    """El mismo dibujo con los huecos del eje `k` al mínimo. La pieza más grande no se mueve."""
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
    return total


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


def _banks(state: dict) -> dict:
    """Los condensadores que se quedaron sueltos entre las mismas alimentaciones, juntos en una fila y
    lo más cerca que quepan de su chip."""
    rows: dict[tuple, list[dict]] = {}
    chips = [s for s in state["symbols"] if len(s["pins"]) > 3]
    for s in state["symbols"]:
        if not s["ref"].startswith("C") or not names.two_pins(s) or not names.upright(s):
            continue
        top, low = sorted(s["pins"], key=lambda p: p["at"][1])
        nets = [wiring.cluster_at(state, cell(p["at"])) for p in (top, low)]
        hung = [[o for o, _p in n.pins if o["power"]] for n in nets]
        if all(hung) and not any(n.labels or len(n.pins) != len(h) + 1 for n, h in zip(nets, hung)):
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
            s["texts"] = [list(b) for b in names.boxes(s, names.beside(s, "right"), names.SMALL)]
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


def _moved(s: dict, by: tuple[float, float]) -> dict:
    def box(b) -> list[float]:
        return [round(b[0] + by[0], 4), round(b[1] + by[1], 4), round(b[2] + by[0], 4), round(b[3] + by[1], 4)]

    return {**s, "at": [round(s["at"][0] + by[0], 4), round(s["at"][1] + by[1], 4)], "body": box(s["body"]),
            "texts": [box(t) for t in s["texts"]],
            "pins": [{**p, "at": [round(p["at"][0] + by[0], 4), round(p["at"][1] + by[1], 4)]} for p in s["pins"]]}


def _with_rails(bare: dict, ends: list[Cell], rail: dict, spare: list[dict], exits: dict, walls) -> tuple[float, dict | None]:
    """Una red de alimentación: lo que está al lado, junto; lo que queda lejos, con su propio símbolo."""
    name, best = spots.net_name(rail), (math.inf, None)
    down = 1 if spots.is_ground(name) else -1
    for near in (0, 6, 12, 20):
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
        if new:
            total = _cost(new, drawn, walls) + SYMBOL * count
            if total < best[0]:
                best = total, new
    return best


def _with_path(state: dict, path: list[Cell], drawn: list[dict]) -> dict:
    more = [{"id": f"n{path[0]}{path[-1]}{i}", "net": "", "a": list(mm(a)), "b": list(mm(b))}
            for i, (a, b) in enumerate(zip(path, path[1:])) if a != b]
    drawn += more
    return _joints({**state, "wires": [*state["wires"], *more]})


def _letters(state: dict, spot: dict[str, tuple], every: bool) -> dict:
    """Las letras al tamaño pequeño y donde no tapen nada. En `spot` queda dónde van."""
    state = {**state, "symbols": [dict(s) for s in state["symbols"]]}
    for s in sorted(state["symbols"], key=lambda s: (names.two_pins(s), s["power"])):
        if not s["texts"] or (not every and not names.messy(state, s)):
            continue
        if new := names.best(state, s):
            s["texts"] = [list(b) for b in names.boxes(s, new[0], new[1])]
            spot[s["id"]] = new[0], new[1], tuple(s["at"])
    return state


def _small_labels(state: dict) -> dict:
    return {**state, "labels": [{**la, "box": list(spots.label_box(la["at"], la["text"], la["kind"], la.get("side", "right")))}
                                for la in state["labels"]]}


def mess(state: dict) -> float:
    """Lo mal que se ve: ancho y alto, cables y cosas tapadas."""
    boxes = [b for s in state["symbols"] for b in (spots.room(s), *s["texts"])] + [la["box"] for la in state["labels"]]
    wide = sum(max(b[k + 2] for b in boxes) - min(b[k] for b in boxes) for k in (0, 1))
    walls = wiring.Obstacles({**state, "wires": [], "junctions": []}, {cell(p["at"]) for s in state["symbols"] for p in s["pins"]}
                             | {cell(la["at"]) for la in state["labels"]})
    return wide + _cost(state, state["wires"], walls) + 25 * sum(names.messy(state, s) for s in state["symbols"] if s["texts"])


def better(state: dict) -> tuple[dict, dict[str, tuple]] | None:
    """El bloque apretado y dónde va cada nombre, o None si no se puede o ya está bien."""
    if not state["symbols"] or not _movable(state):
        return None
    spot: dict[str, tuple] = {}
    new = _letters(_small_labels(_joints(state)), spot, True)
    for _turn in range(3):
        old = new
        new = _rewire(_banks(_rewire(new)))
        for k in (0, 1):
            new = _tight(new, k)
        new = _letters(new, spot, False)
        if mess(new) >= mess(old) - 0.5:
            new = min((new, old), key=mess)
            break
    return new, spot


def _names_at(s: dict, spot: tuple) -> dict:
    """La orden de letras, corrida con la pieza desde que se eligió."""
    put, size, at = spot
    dx, dy = s["at"][0] - at[0], s["at"][1] - at[1]
    return names.order({k: (x + dx, y + dy, side) for k, (x, y, side) in put.items()}, size)


def squeeze(sheet: LiveSheet, refs: Iterable[str] | None = None) -> bool:
    """Aprieta esas piezas con lo que cuelga de ellas, o toda la hoja. No hace nada si sus cables
    llegan a otro bloque."""
    state = sheet.state
    if refs is None:
        group = {key: {i["id"]: i for i in state[key]} for key in ("symbols", "wires", "labels")}
    else:
        group, leaves = sheet._group(list(refs))
        if leaves:
            return False
    old = {**state, "others": [], **{key: list(bag.values()) for key, bag in group.items()}}
    found = better(old)
    if found is None:
        return False
    new, spot = found
    was, now = {i["id"]: i for i in old["symbols"]}, new["symbols"]
    fresh = [s for s in now if s["id"] not in was]
    now = [s for s in now if s["id"] in was]
    gone = [i for i in was if not any(s["id"] == i for s in now)]
    moved = [s for s in now if s["at"] != list(was[s["id"]]["at"])]
    lettered = [s for s in now if s["id"] in spot and (
        s in moved or len(s["texts"]) != len(was[s["id"]]["texts"]) or any(
            abs(a - b) > 0.6 for t, o in zip(s["texts"], was[s["id"]]["texts"]) for a, b in zip(t, o)))]
    same = {(tuple(w["a"]), tuple(w["b"])) for w in old["wires"]} == {(tuple(w["a"]), tuple(w["b"])) for w in new["wires"]}
    same = same and not fresh and not gone
    if not moved and not lettered and same:
        return False
    if LiveSheet.pins_joined(new) != LiveSheet.pins_joined(old):
        return False
    if not same or moved:
        sheet.link.do("delete", ids=[*(w["id"] for w in old["wires"]), *(la["id"] for la in old["labels"]), *gone])
    for s in now:
        if s not in moved and s not in lettered:
            continue
        done = sheet.link.do("edit", id=s["id"], **({"x": s["at"][0], "y": s["at"][1]} if s in moved else {}),
                             **({"names": _names_at(s, spot[s["id"]])} if s["id"] in spot else {}))
        if s["id"] in sheet.link.ours:
            sheet.link.ours[s["id"]] = tuple(done["at"])
        sheet.link.named[s["id"]] = names.mark(done)
    for s in fresh:
        done = sheet.link.do("symbol", lib=s["lib"], x=s["at"][0], y=s["at"][1])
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
