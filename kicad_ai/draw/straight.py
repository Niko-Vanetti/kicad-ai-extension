# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cada cosa en la línea de su patilla, para que el dibujo se lea sin seguir cables con el dedo:

- una patilla lateral a masa lleva su propio símbolo, acostado y pegado a ella;
- la resistencia de una patilla lateral va acostada en su misma línea;
- una pieza en serie va en la fila de lo que alimenta, sin cables que se crucen;
- dos patillas del mismo chip que se unirían rodeándolo llevan el mismo nombre."""

from __future__ import annotations

import re

from . import names, spots, squeeze as sq, wiring
from .sheet import LiveSheet
from .wiring import Cell, cell, mm

_CONNECTOR = re.compile(r"^(J|P|CN|CON|TB|X)\d")       # ahí la masa va siempre abajo
LABEL = 14              # lo que cuesta cada nombre puesto en lugar de un cable
AROUND = 24             # celdas: un cable así entre dos patillas del mismo chip ya lo rodea


def turned(s: dict, rot: int) -> dict:
    """La pieza girada sobre su centro, aún sin letras."""
    quarter = (rot - s["rot"]) // 90 % 4

    def go(p) -> list[float]:
        x, y = p[0] - s["at"][0], p[1] - s["at"][1]
        for _ in range(quarter):
            x, y = y, -x
        return [round(s["at"][0] + x, 4), round(s["at"][1] + y, 4)]

    (a, b), (c, d) = go(s["body"][:2]), go(s["body"][2:])
    return {**s, "rot": rot, "body": [min(a, c), min(b, d), max(a, c), max(b, d)], "texts": [],
            "pins": [{**p, "at": go(p["at"])} for p in s["pins"]]}


def _put(s: dict, pin: int, at: Cell) -> dict:
    """La pieza, corrida para que esa patilla caiga en esa celda."""
    here, to = s["pins"][pin]["at"], mm(at)
    return sq._moved(s, (to[0] - here[0], to[1] - here[1]))


def _wire(name: str, a: Cell, b: Cell) -> dict:
    return {"id": f"{name}{a}{b}", "net": "", "a": list(mm(a)), "b": list(mm(b))}


def _step(c: Cell, out: Cell, n: int) -> Cell:
    return c[0] + out[0] * n, c[1] + out[1] * n


def _same(new: dict, old: dict) -> bool:
    return LiveSheet.pins_joined(new) == LiveSheet.pins_joined(old)


def _is_ground(net: wiring.Cluster) -> bool:
    rails = {spots.net_name(s) for s, _p in net.pins if s["power"]}
    return len(rails) == 1 and spots.is_ground(next(iter(rails))) and not net.labels


def _lying(rail: dict, out: Cell, at: Cell, name: str) -> dict:
    """El símbolo de masa acostado, mirando hacia fuera."""
    new = turned({**rail, "id": f"+{name}", "mirror": ""} if rail["mirror"] else rail, 90 if out[0] > 0 else 270)
    return _put({**new, "id": f"+{name}"}, 0, at)


def _without(state: dict, net: wiring.Cluster, keep: list[Cell]) -> dict | None:
    """Esa masa rehecha solo con las patillas de `keep`."""
    rails = [s for s, _p in net.pins if s["power"]]
    ids = {i["id"] for i in (*net.wires, *rails)}
    bare = sq._joints({**state, "wires": [w for w in state["wires"] if w["id"] not in ids],
                       "symbols": [s for s in state["symbols"] if s["id"] not in ids]})
    if not keep:
        return bare
    if any(s["rot"] or s["mirror"] for s in rails):
        return None
    return sq._with_rails(bare, keep, rails[0], rails, spots.exits(bare), wiring.Obstacles(bare, set(keep)))[1]


def grounds(state: dict) -> dict:
    """Las patillas laterales a masa, cada una con su símbolo acostado."""
    tried: set[Cell] = set()
    while True:
        todo = [(s, p) for s in state["symbols"] if not s["power"] and not _CONNECTOR.match(s["ref"]) for p in s["pins"]
                if cell(p["at"]) not in tried and wiring.outward(p["at"], s["body"])[0]]
        for s, p in todo:
            pin, out = cell(p["at"]), wiring.outward(p["at"], s["body"])
            tried.add(pin)
            net = wiring.cluster_at(state, pin)
            others = sorted({cell(q["at"]) for o, q in net.pins if not o["power"]} - {pin})
            if not _is_ground(net) or (len(s["pins"]) == 2 and others):
                continue        # varias piezas tumbadas una sobre otra comparten su masa
            rail = next(o for o, _q in net.pins if o["power"])
            # Las patillas de al lado que también van a masa no dejan sitio a otro símbolo: van con esta.
            mates = [pin]
            while (next_ := (pin[0], mates[-1][1] + 2)) in others:
                mates.append(next_)
            if not others and rail["rot"] and len(net.wires) == 1:
                continue        # ya está así
            rest = _without(state, net, [c for c in others if c not in mates])
            if rest is None:
                continue
            best = sq.mess(state), None
            for n in (2, 3, 4):
                knee, low = _step(pin, out, n), mates[-1]
                tip = (_step(low, out, n + 2) if len(mates) > 1 else knee)
                new = _lying(rail, out, tip, f"{s['id']}{p['num']}")
                if not spots.Occupied(rest).free(names.grow(new["body"], 0.1)):
                    continue
                wires = [_wire("m", c, _step(c, out, n)) for c in mates]
                if len(mates) > 1:
                    wires += [_wire("m", a, b) for a, b in zip([_step(c, out, n) for c in mates], [_step(c, out, n) for c in mates[1:]])]
                    wires.append(_wire("m", _step(low, out, n), tip))
                then = sq._letters(sq._joints({**rest, "symbols": [*rest["symbols"], new], "wires": [*rest["wires"], *wires]}), False)
                if _same(then, state) and (value := sq.mess(then)) < best[0] - 0.5:
                    best = value, then
            if best[1]:
                state = best[1]
                tried.update(mates)
                break
        else:
            return state


def lined(state: dict) -> dict:
    """La pieza que va de una patilla lateral a masa, acostada en la línea de su patilla."""
    for ref in [s["id"] for s in state["symbols"] if names.two_pins(s) and names.upright(s) and not s["mirror"]]:
        s = next(o for o in state["symbols"] if o["id"] == ref)
        nets = [wiring.cluster_at(state, cell(p["at"])) for p in s["pins"]]
        for mine in (0, 1):
            near, land = nets[mine], nets[1 - mine]
            chip = [(o, q) for o, q in near.pins if o["id"] != ref]
            if len(chip) != 1 or len(chip[0][0]["pins"]) < 4 or near.labels or not _is_ground(land):
                continue
            pin, out = cell(chip[0][1]["at"]), wiring.outward(chip[0][1]["at"], chip[0][0]["body"])
            if not out[0]:
                continue
            rail = next(o for o, _q in land.pins if o["power"])
            rest = _without(state, land, sorted({cell(q["at"]) for o, q in land.pins if not o["power"] and o["id"] != ref}))
            if rest is None:
                continue
            gone = {ref, *(w["id"] for w in near.wires)}
            rest = sq._joints({**rest, "symbols": [o for o in rest["symbols"] if o["id"] not in gone],
                               "wires": [w for w in rest["wires"] if w["id"] not in gone]})
            lie = next(t for rot in (90, 270, 0, 180) for t in [turned(s, rot)]
                       if (t["pins"][mine]["at"][0] - t["at"][0]) * out[0] < 0)
            seen, best = spots.Occupied(rest), (sq.mess(state), None)
            for n in range(2, 17):
                part = _put(lie, mine, _step(pin, out, n))
                far = cell(part["pins"][1 - mine]["at"])
                sign = _lying(rail, out, _step(far, out, 2), f"{ref}m")
                if not seen.free(names.grow(part["body"], 0.4)) or not seen.free(names.grow(sign["body"], 0.1)):
                    continue
                new = {**rest, "symbols": [*rest["symbols"], part, sign],
                       "wires": [*rest["wires"], _wire("l", pin, _step(pin, out, n)), _wire("l", far, _step(far, out, 2))]}
                found = names.best(new, part)
                if not found:
                    continue
                part["texts"] = [list(b) for b in names.boxes(part, found[0], found[1])]
                part["put"] = found[0], found[1], tuple(part["at"])
                new = sq._letters(sq._joints(new), False)
                if _same(new, state) and (value := sq.mess(new)) < best[0] - 0.5:
                    best = value, new
            if best[1]:
                state = best[1]
                break
    return state


def _pruned(state: dict, start: Cell) -> tuple[dict, Cell]:
    """Sin el ramal que solo servía a esa patilla, y el nudo del que salía."""
    here, wires = start, sq._cut(state)["wires"]
    fixed = {cell(p["at"]) for s in state["symbols"] for p in s["pins"]} | {cell(la["at"]) for la in state["labels"]}
    while True:
        on = [w for w in wires if here in (cell(w["a"]), cell(w["b"]))]
        if len(on) != 1 or (here != start and here in fixed):
            break
        here = cell(on[0]["b"]) if cell(on[0]["a"]) == here else cell(on[0]["a"])
        wires = [w for w in wires if w is not on[0]]
    return sq._joints({**state, "wires": wires}), here


def series(state: dict) -> dict:
    """La pieza en serie cuyo cable se cruza con otros, en la fila de lo que alimenta o de donde sale."""
    for ref in [s["id"] for s in state["symbols"] if names.two_pins(s) and not names.upright(s)]:
        if not sq._crossed(state):
            break
        s = next(o for o in state["symbols"] if o["id"] == ref)
        rest = {**state, "symbols": [o for o in state["symbols"] if o["id"] != ref]}
        knots = []
        for p in s["pins"]:
            rest, knot = _pruned(rest, cell(p["at"]))
            knots.append(knot)
        if sq._crossed(rest) >= sq._crossed(state) or any(k == cell(p["at"]) for k, p in zip(knots, s["pins"])):
            continue
        best, seen = (sq.mess(state), None), spots.Occupied(rest)
        pins = [cell(p["at"]) for p in s["pins"]]
        low, high = min(k[0] for k in knots), max(k[0] for k in knots)
        for row in sorted({k[1] for k in knots}):
            spots_ = sorted(range(low + 1, high), key=lambda x: min(abs(x - low), abs(x - high)))[:24]
            for x in spots_:
                part = _put(s, 0 if pins[0][0] < pins[1][0] else 1, (x, row))
                if not seen.free(names.grow(part["body"], 0.4)):
                    continue
                new, ok = {**rest, "symbols": [*rest["symbols"], part]}, True
                for p, knot in zip(part["pins"], knots):
                    path = wiring.find_path(new, spots.ends(new, wiring.cluster_at(new, knot)), {cell(p["at"])}, spots.exits(new))
                    if not path:
                        ok = False
                        break
                    new = sq._with_path(new, path, [])
                if not ok or sq._crossed(new) >= sq._crossed(state):
                    continue
                new = sq._letters(new, False)
                if _same(new, state) and (value := sq.mess(new)) < best[0] - 1:
                    best = value, new
        if best[1]:
            state = best[1]
    return state


def _name_for(state: dict, chip: dict, pin: dict) -> str:
    """El nombre de la patilla; con el del chip si en la hoja ya hay otra igual."""
    name = re.sub(r"~\{([^}]*)\}|~", r"\1", pin["name"]).strip()
    if not re.fullmatch(r"[A-Za-z][\w+\-/]*", name) or spots.is_rail(name):
        return ""
    taken = set(state.get("taken", ())) | {la["text"] for la in state["labels"]}
    return f"{name}_{chip['ref']}" if name in taken else name


def named(state: dict) -> dict:
    """Dos patillas del mismo chip unidas por un cable que lo rodea: el mismo nombre en las dos."""
    for chip in [s for s in state["symbols"] if len(s["pins"]) > 5]:
        for p in chip["pins"]:
            pin, out = cell(p["at"]), wiring.outward(p["at"], chip["body"])
            net = wiring.cluster_at(state, pin)
            mates = [q for o, q in net.pins if o["id"] == chip["id"] and q is not p and wiring.outward(q["at"], chip["body"]) != out]
            if not out[0] or not mates or net.labels or any(o["power"] for o, _q in net.pins):
                continue
            rest, knot = _pruned(state, pin)
            gone = sum(abs(cell(w["a"])[0] - cell(w["b"])[0]) + abs(cell(w["a"])[1] - cell(w["b"])[1]) for w in net.wires) \
                - sum(abs(cell(w["a"])[0] - cell(w["b"])[0]) + abs(cell(w["a"])[1] - cell(w["b"])[1])
                      for w in wiring.cluster_at(rest, knot).wires)
            text = _name_for(state, chip, mates[0])
            if gone < AROUND or not text or knot == pin:
                continue
            new = {**rest, "invented": {*state.get("invented", ()), text}}
            for at, way in ((pin, out), (knot, spots.exits(rest).get(knot, (0, -1)))):
                here = wiring.cluster_at(new, at)
                spot = spots.label_spot(new, at, way, text, "local", here, spots.ends(new, here))
                if not spot:
                    break
                points, side = spot
                tip = list(mm(points[-1]))
                new = sq._joints({**new, "wires": [*new["wires"], *(_wire("d", a, b) for a, b in zip(points, points[1:]))],
                                  "labels": [*new["labels"], {"id": f"d{chip['id']}{at}", "text": text, "kind": "local", "side": side,
                                                              "at": tip, "box": list(spots.label_box(tip, text, "local", side))}]})
            else:
                new = sq._letters(new, False)
                if LiveSheet.pins_joined(new) == LiveSheet.pins_joined(state) and sq.mess(new) < sq.mess(state) - 1:
                    return named(new)
    return state
