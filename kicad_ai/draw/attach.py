# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cuelga de un pin las piezas de dos pines que van a masa o a la alimentación: desacoplos,
divisores, pull-ups, redes de compensación. Prueba todas las formas que usaría una persona (de pie en
fila, tumbadas una encima de otra, en línea con el pin) y se queda con la que deja las piezas más
cerca sin tapar nada. Las letras van de dos en dos hacia fuera, para que las piezas queden juntas.

Cada columna es una pieza, o varias en serie una detrás de otra."""

from __future__ import annotations

import math
from itertools import chain
from typing import Callable, Iterator

from . import names, spots, wiring
from .sheet import LiveSheet, NoRoom, SheetError
from .spots import BEND, EXIT, line, touch
from .wiring import GRID, Point, cell, mm

REACH = 40          # celdas que se aleja como mucho del pin
STEP = 2 * GRID     # cable entre dos piezas en serie
SAME_ROW = 5        # lo que se gana por quedar a la altura de sus vecinas
PAIR = 3 * GRID     # entre dos piezas tumbadas con las letras hacia fuera
APART = 6 * GRID    # entre dos parejas tumbadas: ahí caben las letras de las dos
LYING = 2           # a igual distancia, mejor de pie y con la masa abajo


def _first_pin(part: dict) -> list[dict]:
    """Sus pines, primero el que queda arriba: del lado de más tensión."""
    pins = sorted(part["pins"], key=lambda p: (len(p["num"]), p["num"]))
    # En un diodo el 1 es el cátodo y arriba está bien, menos en un LED, que tiene que conducir.
    top = part.get("top") or next((p["num"] for p in pins if "LED" in part["lib"] and p["name"] == "A"), pins[0]["num"])
    return sorted(pins, key=lambda p: p["num"] != top)


def _keep_way(state: dict, part: dict, near: str | None, pin_id: str, to: str) -> None:
    """Una pieza ya conectada no se puede dar la vuelta: apunta en `top` qué patilla va arriba."""
    a, b = part["pins"]
    for one, other in ((a, b), (b, a)):
        if near:
            hit = one["num"] == near
        else:
            net = wiring.cluster_at(state, cell(other["at"]))
            mine = wiring.cluster_at(state, cell(one["at"]))
            hit = any(o["power"] and spots.net_name(o) == to for o, _q in net.pins) \
                or any(f"{o['ref']}.{q['num']}" == pin_id for o, q in mine.pins)
        if hit:
            part["top"] = (one if spots.is_ground(to) else other)["num"]
            return


def _shape(part: dict, way: tuple[int, int]) -> dict:
    """La pieza alrededor de (0, 0) con el pin 1 hacia `way`, y en `turn` con qué giro."""
    pins = _first_pin(part)
    (ax, ay), (bx, by) = (p["at"] for p in pins)
    cx, cy = part["at"]
    one = ((ax > bx) - (ax < bx), (ay > by) - (ay < by))
    turn, pts = 0, [(round(p["at"][0] - cx, 4), round(p["at"][1] - cy, 4)) for p in pins]
    b = part["body"]
    corners = [(b[0] - cx, b[1] - cy), (b[2] - cx, b[3] - cy)]
    while one != way:
        if turn >= 270:
            raise SheetError(f"{part['ref']} no tiene los pines en línea: colócala con place.")
        one, turn = (one[1], -one[0]), turn + 90
        pts, corners = ([(y, -x) for x, y in q] for q in (pts, corners))
    xs, ys = zip(*corners)
    return {**part, "turn": (part["rot"] + turn) % 360, "at": [0, 0], "body": (min(xs), min(ys), max(xs), max(ys)),
            "pins": [{**p, "at": list(q)} for p, q in zip(pins, pts)]}


def _at(part: dict, x: float, y: float) -> dict:
    b = part["body"]
    return {**part, "at": [x, y], "body": (b[0] + x, b[1] + y, b[2] + x, b[3] + y),
            "pins": [{**p, "at": [p["at"][0] + x, p["at"][1] + y]} for p in part["pins"]]}


Column = list[dict]     # piezas en serie, de la más cercana al pin a la más lejana


def _row(cols: list[Column]) -> tuple[list[float], list[str]]:
    """Distancia de cada columna a la primera, de izquierda a derecha, y a qué lado van sus letras."""
    count = len(cols)
    sides = ["left" if i % 2 == 0 and i + 1 < count else "right" for i in range(count)]
    xs = [0.0]
    for i in range(1, count):
        a, b = cols[i - 1], cols[i]
        gap = max(p["body"][2] for p in a) - min(p["body"][0] for p in b) + 1.0
        for col, side, wants in ((a, sides[i - 1], "right"), (b, sides[i], "left")):
            if side == wants:
                gap += names.GAP + 0.8 + max(names.wide(t) for p in col for t in (p["ref"], p["value"]))
        xs.append(xs[-1] + math.ceil(gap / GRID - 1e-6) * GRID)
    return xs, sides


class _Plan:
    """Una forma de ponerlas. `ground`: dónde va el símbolo de masa, si no es bajo la última pieza."""

    def __init__(self, pin: Point, extra: float, cols: list[Column], wires: list[list[Point]],
                 texts: list[names.Names], ground: Point | None = None, bare: bool = False) -> None:
        self.wires = [w for w in wires if len(set(w)) > 1]
        self.cols, self.parts = cols, [p for col in cols for p in col]
        self.texts, self.ground, self.bare = texts, ground, bare
        long = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for w in self.wires for a, b in zip(w, w[1:]))
        self.cost = (_reach(pin, self.parts) + long / 2) / GRID + extra     # lo cerca que queda todo, en celdas


def _above(p: dict) -> names.Names:
    x, line = p["at"][0], names.SMALL * 1.6
    y = p["body"][1] - names.GAP - names.SMALL * 0.65
    return {"Reference": (x, y - line, "center"), "Value": (x, y, "center")}


def _below(p: dict) -> names.Names:
    x, line = p["at"][0], names.SMALL * 1.6
    y = p["body"][3] + names.GAP + names.SMALL * 0.65
    return {"Value": (x, y, "center"), "Reference": (x, y + line, "center")}


def _stacks(pin: Point, out: tuple[int, int], sides: dict[int, list[Column]]) -> Iterator[_Plan]:
    """Tumbadas, una encima de otra, con la masa abajo: lo más compacto."""
    px, py = pin
    for s, cols in sides.items():
        half = abs(cols[0][0]["pins"][0]["at"][0])
        deep = max(map(len, cols))
        span = deep * 2 * half + (deep - 1) * STEP
        steps = [0.0]
        for i in range(1, len(cols)):
            steps.append(steps[-1] + (PAIR if i % 2 else APART))
        for d in range(2, 16):
            near = round(px + s * d * GRID, 4)
            far = round(near + s * span, 4)
            for k in ((0,) if out[0] else range(2, 20)):
                first = round(py + out[1] * k * GRID, 4)
                for grow in ((-1, 1) if out[0] else (out[1],)):
                    ys = [round(first + grow * v, 4) for v in steps]
                    wires = [[pin, (near, first)] if out[0] else [pin, (px, first), (near, first)],
                             [(near, ys[0]), (near, ys[-1])], [(far, ys[0]), (far, ys[-1])]]
                    placed, texts = [], []
                    for i, (col, y) in enumerate(zip(cols, ys)):
                        x, row = near, []
                        for j, p in enumerate(col):
                            if j:
                                wires.append([(x, y), (round(x + s * STEP, 4), y)])
                                x += s * STEP
                            row.append(_at(p, round(x + s * half, 4), y))
                            x = round(x + s * 2 * half, 4)
                        wires.append([(x, y), (far, y)])
                        placed.append(row)
                        # En cada pareja, la de arriba con las letras arriba y la de abajo, abajo.
                        top = (i % 2 == 0) == (grow > 0) if i % 2 or i + 1 < len(cols) else grow < 0
                        texts += [(_above if top else _below)(p) for p in row]
                    # La masa siempre hacia abajo, y al lado de las letras, no debajo.
                    low = max(ys)
                    for n in range(5):
                        gx = round(far + s * n * GRID, 4)
                        ground = gx, round(low + STEP, 4)
                        more = [*wires, [(far, low), (gx, low), ground]]
                        yield _Plan(pin, LYING if out[0] else 0, placed, more, texts, ground)
                        if len(texts) == 1:
                            for text in names._options(placed[0][0], names.SMALL):
                                yield _Plan(pin, LYING + 0.5, placed, more, [text], ground)


def _rows(pin: Point, out: tuple[int, int], cols: list[Column], down: int, rows: set[float]) -> Iterator[_Plan]:
    """De pie, en una fila, colgadas de un cable que sale del pin."""
    px, py = pin
    xs, sides = _row(cols)
    leg = abs(cols[0][0]["pins"][0]["at"][1])       # del centro a la punta del pin
    depth = max(map(len, cols))
    tall = depth * 2 * leg + (depth - 1) * STEP
    span = xs[-1]
    ways = (out[0],) if out[0] else (-1, 1)
    # Un pin que ya mira hacia donde van: la primera, justo en su línea.
    for n in ((0, *range(2, REACH)) if out == (0, down) else range(2, REACH)):
        for s in ways:
            for k in (range(-14, 15) if out[0] else [out[1] * j for j in range(2, 16)]):
                if out[0] and k and n < 4:
                    continue
                y = round(py + k * GRID, 4)
                first = px + s * n * GRID
                left = first if s > 0 else first - span
                far = left + span if s > 0 else left
                if out[0]:
                    route = [pin, (far, y)] if k == 0 else \
                        [pin, (px + s * 2 * GRID, py), (px + s * 2 * GRID, y), (far, y)]
                else:
                    route = [pin, (px, y), (far, y)]
                for drop in range(0, 13 if out[0] and k == 0 else 1):
                    top = y + down * drop * GRID
                    end = round(top + down * tall, 4)
                    placed, wires = [], [route]
                    for col, x in zip(cols, xs):
                        x = round(left + x, 4)
                        # La columna corta se alinea con lo de abajo de la larga.
                        at = top + down * (depth - len(col)) * (2 * leg + STEP)
                        wires.append([(x, y), (x, round(at, 4))])
                        column = []
                        for i, p in enumerate(col):
                            column.append(_at(p, x, round(at + down * leg, 4)))
                            if i:
                                wires.append([(x, round(at - down * STEP, 4)), (x, round(at, 4))])
                            at += down * (2 * leg + STEP)
                        placed.append(column)
                    if len(cols) > 1:
                        wires.append([(placed[0][0]["at"][0], end), (placed[-1][0]["at"][0], end)])
                    extra = BEND * bool(out[0] and k) - SAME_ROW * (round(end - down * leg, 2) in rows)
                    for flip in ((sides,) if len(cols) > 1 else (["right"], ["left"])):
                        yield _Plan(pin, extra + (flip != sides) * 0.5, placed, wires,
                                    [names.beside(p, side) for col, side in zip(placed, flip) for p in col])


def _inline(pin: Point, out: tuple[int, int], part: dict) -> Iterator[_Plan]:
    """Una sola, tumbada en línea con el pin."""
    half = abs(part["pins"][0]["at"][0])
    for n in range(2, REACH):
        edge = pin[0] + out[0] * n * GRID
        there = _at(part, round(edge + out[0] * half, 4), pin[1])
        for i, text in enumerate(names._options(there, names.SMALL)):
            yield _Plan(pin, LYING + i * 0.5, [[there]], [[pin, (edge, pin[1])]], [text], bare=True)


def _without(state: dict, ids: set[str], pin_id: str) -> tuple[dict, set[str], dict[str, list[tuple[str, str]]]]:
    """La hoja sin esas piezas ni lo que solo colgaba de ellas (o del pin): lo que se puede quitar, y
    los nombres y alimentaciones que hay que volver a poner después."""
    gone, back = set(ids), {}
    pins = [(s, p) for s in state["symbols"] if s["id"] in ids for p in s["pins"]]
    pins += [(s, p) for s in state["symbols"] for p in s["pins"] if f"{s['ref']}.{p['num']}" == pin_id]
    for s, p in pins:
        net = wiring.cluster_at(state, cell(p["at"]))
        rest = [o for o, q in net.pins if not o["power"] and o["id"] not in ids
                and f"{o['ref']}.{q['num']}" != pin_id]
        if rest:
            continue
        gone |= {i["id"] for i in (*net.wires, *net.labels)} | {o["id"] for o, _q in net.pins if o["power"]}
        hung = [("power", o["lib"]) for o, _q in net.pins if o["power"]] \
            + [(la["kind"], la["text"]) for la in net.labels]
        if hung:
            back[f"{s['ref']}.{p['num']}"] = list(dict.fromkeys(hung))
    left = {**state, **{key: [i for i in state[key] if i["id"] not in gone] for key in ("symbols", "wires", "labels")}}
    ends = {cell(w[k]) for w in left["wires"] for k in "ab"}
    left["junctions"] = [j for j in state["junctions"] if cell(j["at"]) in ends]
    return left, gone, back


def _find(state: dict, s: dict, p: dict, plans: Callable[[Point, tuple[int, int]], Iterator[_Plan]], to: str) -> _Plan | None:
    net = wiring.cluster_at(state, cell(p["at"]))
    seen = spots.Occupied(state, {w["id"] for w in net.wires})
    start, out = mm(cell(p["at"])), wiring.outward(p["at"], s["body"])
    down = 1 if spots.is_ground(to) else -1
    pins = {cell(q["at"]) for o in state["symbols"] for q in o["pins"]}
    mine = net.cells | {cell(start)}
    # Una punta de la pieza encima del cable o del nombre de otra red sería un corto.
    other = ({c for w in state["wires"] for c in wiring.between(cell(w["a"]), cell(w["b"]))}
             | {cell(la["at"]) for la in state["labels"]}) - mine
    own = [line(w["a"], w["b"]) for w in net.wires]
    numbers = [b for o in state["symbols"] for b in names._own(o)]
    best: _Plan | None = None
    for plan in plans(start, out):
        if best and plan.cost > best.cost - 0.01:        # un empate no lo decide el ruido de los decimales
            continue
        words = [b for o, t in zip(plan.parts, plan.texts) for b in names.boxes(o, t, names.SMALL)]
        solid = [spots.grow(o["body"], 0.6) for o in plan.parts] + words
        if not all(map(seen.free, solid)) or any(touch(b, w) for b in solid for w in own) \
                or any(touch(b, n) for b in words for n in numbers):
            continue
        segs = [(a, b) for w in plan.wires for a, b in zip(w, w[1:]) if a != b]
        ends = {cell(q["at"]) for o in plan.parts for q in o["pins"]}
        if ends & other or pins & (ends | {c for a, b in segs for c in wiring.between(cell(a), cell(b))} - {cell(start)}):
            continue
        # La otra patilla, y lo que sale de ella, no puede tocar la red del pin: sería un corto.
        near = {cell(col[0]["pins"][0 if down > 0 else 1]["at"]) for col in plan.cols}
        after = set(ends - near)
        for a, b in segs:
            path = set(wiring.between(cell(a), cell(b)))
            after |= path if path & (ends - near) else set()
        if after & (net.cells | {cell(start)} | near):
            continue
        # El cable nace en la patilla del pin: ese primer tramo no cuenta como estorbo.
        thin = [line((a[0] + out[0] * 0.5, a[1] + out[1] * 0.5) if a == start else a, b) for a, b in segs]
        tail = plan.parts[-1]["pins"][1 if down > 0 else 0]["at"]
        if plan.ground:
            rail = spots.power_boxes(plan.ground, to, 1)
        else:
            rail = [] if plan.bare else spots.power_boxes((tail[0], tail[1] + down * STEP), to, down)
        if any(touch(t, b) for t in [*thin, *rail] for b in [*seen.boxes, *seen.wires]):
            continue
        # Entre ellas tampoco: ni letras con letras, ni letras con cables o con la masa.
        if any(touch(a, b) for i, a in enumerate(words) for b in [*words[i + 1:], *thin, *rail]) \
                or any(touch(w, o["body"]) for w in words for o in plan.parts):
            continue
        if out[1] < 0 and down > 0:
            # Encima del pin irá el símbolo de su tensión, con su nombre.
            top = min(y for w in plan.wires for x, y in w if x == start[0])
            plan.cost += 3 * any(touch(a, b) for a in words for b in spots.power_boxes((start[0], top - STEP), "+3V3", -1))
        plan.cost += EXIT * sum(seen.blocks(b, mine) for b in [*solid, *thin, *rail])
        if best is None or plan.cost < best.cost - 0.01:
            best = plan
    return best


def _columns(parts: list[dict], got: list[dict]) -> list[list[int]]:
    """Qué piezas van en serie, por su «under»."""
    cols: list[list[int]] = []
    where = {str(one.get("ref") or g["ref"]).strip().lower(): i for i, (one, g) in enumerate(zip(parts, got))}
    for i, one in enumerate(parts):
        above = str(one.get("under") or "").strip().lower()
        if not above:
            cols.append([i])
            continue
        col = next((c for c in cols if where.get(above) == c[-1]), None)
        if col is None:
            raise SheetError(f"under: «{one['under']}» no está antes en la lista, o ya tiene otra debajo.")
        col.append(i)
    return cols


def _reach(pin: Point, parts: list[dict]) -> float:
    """Lo lejos que están del pin, de media."""
    return sum(abs(p["at"][0] - pin[0]) + abs(p["at"][1] - pin[1]) for p in parts) / len(parts)


def attach(sheet: LiveSheet, pin: str, parts: list[dict], to: str, closer: bool = False) -> dict:
    """Pone esas piezas (o recoloca las que ya están) entre el pin y `to`. Con `closer`, solo si así
    quedan claramente más cerca de lo que están."""
    to = to.split(":")[-1]
    if not spots.is_rail(to):
        raise SheetError(f"attach cuelga piezas de una alimentación (GND, +3V3…), no de «{to}»: usa connect.")
    s, p = sheet.pin(pin)
    pin_id = f"{s['ref']}.{p['num']}"
    here = {o["ref"].lower(): o for o in sheet.state["symbols"] if not o["power"]}
    got: list[dict] = []
    made: set[str] = set()
    try:
        for k, one in enumerate(parts):
            old = here.get(str(one.get("ref") or "").strip().lower())
            if old and old["id"] == s["id"]:
                raise SheetError(f"{pin} es de la misma pieza que quieres colgar.")
            if not old:
                if not one.get("lib"):
                    raise SheetError("A cada pieza nueva de attach le falta lib, p. ej. Device:C.")
                order = {k2: v for k2, v in one.items() if k2 in ("ref", "value", "footprint", "fields") and v}
                # Fuera de la hoja hasta saber cuánto mide.
                old = sheet._new(one["lib"], sheet.state["page"][0] + 25.4, 25.4 * (k + 1), order)
                made.add(old["id"])
            elif len(old["pins"]) == 2:
                _keep_way(sheet.state, old := dict(old), one.get("near"), pin_id, to)
            got.append(old)
            if len(old["pins"]) != 2:
                raise SheetError(f"{old['ref']} no es una pieza de dos pines.")
        if len({g["id"] for g in got}) < len(got):
            raise SheetError("Hay una pieza repetida en attach.")
        order_cols = _columns(parts, got)
        down = 1 if spots.is_ground(to) else -1
        up = [_shape(g, (0, -1)) for g in got]
        if len({abs(q["pins"][0]["at"][1]) for q in up}) > 1:
            raise SheetError("Esas piezas no miden lo mismo: usa la versión pequeña (_Small) de todas.")
        out = wiring.outward(p["at"], s["body"])
        cols = [[up[i] for i in col] for col in order_cols]
        lying: dict[int, list[Column]] = {}
        if spots.is_ground(to) and len(cols) <= 4:
            lying = {w: [[_shape(got[i], (-w, 0)) for i in col] for col in order_cols]
                     for w in ((out[0],) if out[0] else (-1, 1))}
        ids = {g["id"] for g in got}
        rows = {round(o["at"][1], 2) for o in sheet.state["symbols"] if len(o["pins"]) == 2 and o["id"] not in ids
                and sheet._is_ours(o) and abs(o["at"][0] - s["at"][0]) < 60 and abs(o["at"][1] - s["at"][1]) < 40}

        def plans(at: Point, way: tuple[int, int]) -> Iterator[_Plan]:
            single = not lying and len(got) == 1 and way[0]
            return chain(_stacks(at, way, lying), _rows(at, way, cols, down, rows),
                         _inline(at, way, _shape(got[0], (-way[0] * down, 0))) if single else ())

        def look() -> tuple[_Plan | None, set[str], dict]:
            left, gone, back = _without(sheet.refresh(), ids, pin_id)
            return _find(left, s, p, plans, to), gone, back

        plan, gone, back = look()
        if plan is None and not closer and sheet.grow_page():
            plan, gone, back = look()
        if plan is None:
            raise NoRoom(f"No hay sitio junto a {pin}: aparta lo que tiene al lado y repite.")
        # Las dos celdas son el tramo recto que `squeeze` deja a la salida de cada patilla.
        now = _reach(p["at"], got)
        if closer and _reach(p["at"], plan.parts) > 0.85 * now - (2.54 if now < 12 else 0):
            return {"refs": [], "note": ""}
    except Exception:
        if made:
            for g in got:
                if g["id"] in made:
                    sheet.guessed.pop(g["ref"], None)
            sheet.link.do("delete", ids=sorted(made))
        sheet.refresh()
        raise
    # Hasta aquí no se tocó nada de lo que había.
    if gone - ids:
        sheet.link.do("delete", ids=sorted(gone - ids))
        sheet.refresh()
    for g in got:
        if g["id"] not in made:
            for q in g["pins"]:
                old = next(o for o in sheet.state["symbols"] if o["id"] == g["id"])
                sheet._release(old, next(o for o in old["pins"] if o["num"] == q["num"]))
    flat_order = [i for col in order_cols for i in col]
    for i, put, text in zip(flat_order, plan.parts, plan.texts):
        g, rot = got[i], put["turn"]
        spot = {"x": round(put["at"][0], 4), "y": round(put["at"][1], 4), "names": names.order(text, names.SMALL)}
        done = sheet.link.do("edit", id=g["id"], rot=rot, **spot)
        want = put["pins"][0]
        if cell(next(q["at"] for q in done["pins"] if q["num"] == want["num"])) != cell(want["at"]):
            # Estaba en espejo: un condensador con polaridad al revés sería un fallo grave.
            done = sheet.link.do("edit", id=g["id"], rot=(rot + 180) % 360, **spot)
        sheet.link.ours[g["id"]] = tuple(done["at"])
        sheet.link.named[g["id"]] = names.mark(done)
    sheet.refresh()
    for wire in plan.wires:
        sheet.draw([a for a, b in zip(wire, [*wire[1:], None]) if a != b])
    last = got[flat_order[-1]]
    far = f"{last['ref']}.{_first_pin(last)[1 if down > 0 else 0]['num']}"
    if plan.ground:
        x, y = plan.ground
        done = sheet.link.do("symbol", lib=f"power:{to}", x=x, y=y)
        sheet.link.ours[done["id"]] = tuple(done["at"])
        sheet.refresh()
    note = sheet.power(to, far)
    moved = {g["ref"].lower() for g in got}
    for name, hung in back.items():
        # Lo del pin vuelve siempre; lo de una pieza, si no es la alimentación de la que ya cuelga.
        if name.partition(".")[0].lower() in moved:
            hung = [h for h in hung if h[0] != "power"]
        have = wiring.cluster_at(sheet.state, cell(sheet.pin(name)[1]["at"]))
        sheet._hang(name, [h for h in hung if h[1] not in {la["text"] for la in have.labels}])
    return {"refs": [g["ref"] for g in got], "note": note}


def in_order(steps: list[dict], state: dict) -> list[dict]:
    """Los attach seguidos de un mismo chip, de forma que ninguno tape la salida del siguiente: lo que
    cuelga hacia abajo empieza por el pin más bajo, y lo que sube, por el más alto."""
    where = {f"{s['ref']}.{p[k]}".lower(): (s, p) for s in state["symbols"] for p in s["pins"] for k in ("name", "num")}

    def rank(step: dict) -> tuple:
        s, p = where[str(step.get("pin")).strip().lower()]
        out = wiring.outward(p["at"], s["body"])
        ground = spots.is_ground(str(step.get("to") or "GND"))
        return s["ref"], out, not ground, -p["at"][1] if ground else p["at"][1]

    out: list[dict] = []
    run: list[dict] = []
    for step in [*steps, {}]:
        if step.get("do") == "attach" and str(step.get("pin")).strip().lower() in where:
            run.append(step)
            continue
        out += sorted(run, key=rank)
        run = []
        out.append(step)
    return out[:-1]
