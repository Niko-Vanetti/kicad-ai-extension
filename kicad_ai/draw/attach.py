# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cuelga de un pin las piezas de dos pines que van a masa o a la alimentación: desacoplos,
pull-ups, resistencias de configuración. Quedan pegadas a su pin y en una sola fila; las de una
misma línea, de dos en dos con las letras hacia fuera, para que ocupen lo mínimo."""

from __future__ import annotations

import math
from typing import Iterator

from . import names, spots, wiring
from .sheet import LiveSheet, SheetError
from .spots import BEND, EXIT, line, touch
from .wiring import GRID, Point, cell, mm

REACH = 34          # celdas que se aleja como mucho del pin


def _shape(part: dict, way: Point) -> tuple[float, dict]:
    """Con qué giro va el pin 1 hacia `way`, y la pieza ya girada alrededor de (0, 0)."""
    (ax, ay), (bx, by) = (p["at"] for p in part["pins"])
    cx, cy = part["at"]
    one = ((ax > bx) - (ax < bx), (ay > by) - (ay < by))
    turn, pts = 0, [(round(p["at"][0] - cx, 4), round(p["at"][1] - cy, 4)) for p in part["pins"]]
    b = part["body"]
    corners = [(b[0] - cx, b[1] - cy), (b[2] - cx, b[3] - cy)]
    while one != way:
        if turn >= 270:
            raise SheetError(f"{part['ref']} no tiene los pines en línea: colócala con place.")
        one, turn = (one[1], -one[0]), turn + 90
        pts, corners = ([(y, -x) for x, y in q] for q in (pts, corners))
    xs, ys = zip(*corners)
    return (part["rot"] + turn) % 360, {**part, "at": [0, 0], "body": (min(xs), min(ys), max(xs), max(ys)),
                                        "pins": [{**p, "at": list(q)} for p, q in zip(part["pins"], pts)]}


def _at(part: dict, x: float, y: float) -> dict:
    b = part["body"]
    return {**part, "at": [x, y], "body": (b[0] + x, b[1] + y, b[2] + x, b[3] + y),
            "pins": [{**p, "at": [p["at"][0] + x, p["at"][1] + y]} for p in part["pins"]]}


def _row(parts: list[dict]) -> tuple[list[float], list[str]]:
    """Distancia de cada pieza a la primera, de izquierda a derecha, y a qué lado van sus letras."""
    count = len(parts)
    sides = ["left" if i % 2 == 0 and i + 1 < count else "right" for i in range(count)]
    xs = [0.0]
    for i in range(1, count):
        a, b = parts[i - 1], parts[i]
        gap = a["body"][2] - b["body"][0] + 1.0
        for p, side, wants in ((a, sides[i - 1], "right"), (b, sides[i], "left")):
            if side == wants:
                gap += names.GAP + 0.6 + max(names.wide(p["ref"]), names.wide(p["value"]))
        xs.append(xs[-1] + math.ceil(gap / GRID - 1e-6) * GRID)
    return xs, sides


class _Plan:
    def __init__(self, cost: float, parts: list[dict], texts: list[names.Names],
                 wires: list[list[Point]], bus: list[Point] | None) -> None:
        self.cost, self.parts, self.texts, self.wires, self.bus = cost, parts, texts, wires, bus


def _plans(pin: Point, out: tuple[int, int], shapes: list[dict], lying: dict | None,
           down: int) -> Iterator[_Plan]:
    px, py = pin
    xs, sides = _row(shapes)
    leg = abs(shapes[0]["pins"][0]["at"][1])        # del centro a la punta del pin
    span = xs[-1]
    ways = (out[0],) if out[0] else (-1, 1)
    for n in range(2, REACH):
        if lying and out[0]:
            # Tumbada, en línea con el pin.
            half = abs(lying["pins"][0]["at"][0])
            part = _at(lying, px + out[0] * (n * GRID + half), py)
            wire = [pin, (px + out[0] * n * GRID, py)]
            for text in names._options(part, names.SMALL):
                yield _Plan(n + 4, [part], [text], [wire], None)
        for s in ways:
            for k in (range(-12, 13) if out[0] else [out[1] * j for j in range(2, 14)]):
                y = py + k * GRID
                first = px + s * n * GRID
                left = first if s > 0 else first - span
                row = [_at(p, left + x, y + down * leg) for p, x in zip(shapes, xs)]
                far = left + span if s > 0 else left
                if out[0]:
                    route = [pin, (far, y)] if k == 0 else \
                        [pin, (px + s * 2 * GRID, py), (px + s * 2 * GRID, y), (far, y)]
                    if k and n < 3:
                        continue
                else:
                    route = [pin, (px, y), (far, y)]
                bus_y = y + down * 2 * leg
                bus = [(row[0]["at"][0], bus_y), (row[-1]["at"][0], bus_y)] if len(row) > 1 else None
                cost = n + (0 if k == 0 else 2 * abs(k) + (BEND if out[0] else 0))
                for flip in ((sides,) if len(row) > 1 else (["right"], ["left"])):
                    yield _Plan(cost + (flip != sides) * 0.5, row,
                                [names.beside(p, side) for p, side in zip(row, flip)], [route], bus)


def _find(sheet: LiveSheet, s: dict, p: dict, shapes: list[dict], lying: dict | None, to: str,
          but: set[str]) -> _Plan | None:
    net = wiring.cluster_at(sheet.state, cell(p["at"]))
    seen = spots.Occupied(sheet.state, but | {w["id"] for w in net.wires})
    start, out = mm(cell(p["at"])), wiring.outward(p["at"], s["body"])
    down = 1 if spots.is_ground(to) else -1
    pins = {cell(q["at"]) for o in sheet.state["symbols"] if o["id"] not in but for q in o["pins"]}
    best: _Plan | None = None
    for plan in _plans(start, out, shapes, lying, down):
        if best and plan.cost >= best.cost:
            continue
        solid = [spots.grow(o["body"], 0.6) for o in plan.parts] \
            + [b for o, t in zip(plan.parts, plan.texts) for b in names.boxes(o, t, names.SMALL)]
        if not all(map(seen.free, solid)):
            continue
        segs = [(a, b) for w in [*plan.wires, *([plan.bus] if plan.bus else [])] for a, b in zip(w, w[1:])]
        cells = {c for a, b in segs for c in wiring.between(cell(a), cell(b))} - {cell(start)}
        ends = [cell(q["at"]) for o in plan.parts for q in o["pins"]]
        if pins & (cells | set(ends)):
            continue
        # El cable nace en la patilla del pin: ese primer tramo no cuenta como estorbo.
        thin = []
        for a, b in segs:
            if a == start:
                a = a[0] + out[0] * 0.5, a[1] + out[1] * 0.5
            thin.append(line(a, b))
        tail = plan.bus[-1] if plan.bus else plan.parts[0]["pins"][1 if down > 0 else 0]["at"]
        rail = spots.power_boxes((tail[0], tail[1] + down * 2 * GRID), to, down) if plan.parts[0]["pins"][0]["at"][0] \
            == plan.parts[0]["pins"][1]["at"][0] else []
        if any(touch(t, b) for t in [*thin, *rail] for b in [*seen.boxes, *seen.wires]):
            continue
        mine = net.cells | {cell(start)}
        plan.cost += EXIT * sum(seen.blocks(b, mine) for b in [*solid, *thin, *rail])
        if best is None or plan.cost < best.cost:
            best = plan
    return best


def attach(sheet: LiveSheet, pin: str, parts: list[dict], to: str) -> dict:
    """Pone esas piezas (o recoloca las que ya están) entre el pin y `to`."""
    to = to.split(":")[-1]
    if not spots.is_rail(to):
        raise SheetError(f"attach cuelga piezas de una alimentación (GND, +3V3…), no de «{to}»: usa connect.")
    s, p = sheet.pin(pin)
    got, names_back = [], []
    here = {o["ref"].lower(): o for o in sheet.state["symbols"] if not o["power"]}
    made: list[str] = []
    try:
        for k, one in enumerate(parts):
            old = here.get(str(one.get("ref") or "").strip().lower())
            if old and old["id"] == s["id"]:
                raise SheetError(f"{pin} es de la misma pieza que quieres colgar.")
            if old:
                for q in old["pins"]:
                    if len(old["pins"]) != 2:
                        break
                    names_back += [(f"{old['ref']}.{q['num']}", [h for h in sheet._take_hung(old, q, False) if h[1].split(":")[-1] != to])]
                    old = sheet.symbols(old["ref"])[0]
                    sheet._release(old, q)
                got.append(sheet.symbols(old["ref"])[0])
            else:
                if not one.get("lib"):
                    raise SheetError("A cada pieza nueva de attach le falta lib, p. ej. Device:C.")
                order = {k2: v for k2, v in one.items() if k2 in ("ref", "value", "footprint", "fields") and v}
                # Fuera de la hoja hasta saber cuánto mide.
                new = sheet._new(one["lib"], sheet.state["page"][0] + 25.4, 25.4 * (k + 1), order)
                made.append(new["id"])
                got.append(new)
            if len(got[-1]["pins"]) != 2:
                raise SheetError(f"{got[-1]['ref']} no es una pieza de dos pines.")
        sheet.refresh()
        s, p = sheet.pin(pin)
        ids = {g["id"] for g in got}
        up = [_shape(g, (0, -1)) for g in got]
        if len({abs(q["pins"][0]["at"][1]) for _r, q in up}) > 1:
            raise SheetError("Esas piezas no miden lo mismo: usa la versión pequeña (_Small) de todas.")
        out = wiring.outward(p["at"], s["body"])
        flat = None
        if len(got) == 1 and out[0]:
            toward = -out[0] if spots.is_ground(to) else out[0]
            flat = _shape(got[0], (toward, 0))
        plan = _find(sheet, s, p, [q for _r, q in up], flat and flat[1], to, ids)
        if plan is None and sheet.grow_page():
            plan = _find(sheet, s, p, [q for _r, q in up], flat and flat[1], to, ids)
        if plan is None:
            raise SheetError(f"No hay sitio junto a {pin}: aparta lo que tiene al lado y repite.")
    except Exception:
        if made:
            sheet.link.do("delete", ids=made)
        sheet.refresh()
        raise
    lying = plan.parts[0]["pins"][0]["at"][1] == plan.parts[0]["pins"][1]["at"][1]
    for g, put, text, (rot, _q) in zip(got, plan.parts, plan.texts, [flat] if lying else up):
        done = sheet.link.do("edit", id=g["id"], x=round(put["at"][0], 4), y=round(put["at"][1], 4), rot=rot,
                             names=names.order(text, names.SMALL))
        sheet.link.ours[g["id"]] = tuple(done["at"])
        sheet.link.named[g["id"]] = names.mark(done)
    sheet.refresh()
    for wire in [*plan.wires, *([plan.bus] if plan.bus else [])]:
        sheet.draw(wire)
    ground = spots.is_ground(to)
    far = f"{got[-1]['ref']}.{got[-1]['pins'][1 if ground else 0]['num']}"
    note = sheet.power(to, far)
    for name, hung in names_back:
        if hung and not wiring.cluster_at(sheet.state, cell(sheet.pin(name)[1]["at"])).labels:
            sheet._hang(name, hung)
    return {"refs": [g["ref"] for g in got], "note": note}
