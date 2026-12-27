# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cada cosa en la línea de su patilla, para que el dibujo se lea sin seguir cables con el dedo:

- una patilla lateral a masa lleva su propio símbolo, acostado y pegado a ella;
- la resistencia de una patilla lateral va acostada en su misma línea;
- las de dos patillas seguidas a la misma masa van gemelas, una sobre otra, con una sola masa en medio;
- los puntos de prueba de patillas vecinas van en fila, a la misma altura y cada uno en su columna;
- una pieza en serie va en la fila de lo que alimenta, sin cables que se crucen;
- dos patillas del mismo chip que se unirían rodeándolo llevan el mismo nombre."""

from __future__ import annotations

import re

from . import names, spots, squeeze as sq, wiring
from .sheet import LiveSheet
from .wiring import GRID, Cell, cell, mm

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


def twins(state: dict) -> dict:
    """Las piezas de patillas laterales seguidas que van a la misma masa: tumbadas en la misma columna, unidas
    por fuera y con una sola masa acostada en medio, como las dos resistencias CC de un USB-C."""
    def hung(chip: dict, p: dict) -> tuple | None:
        """La pieza que cuelga sola de esa patilla y va a masa: (pieza, su pin de aquí, cables, red de masa)."""
        near = wiring.cluster_at(state, cell(p["at"]))
        mates = [(s, i) for s, q in near.pins if s["id"] != chip["id"] for i, own in enumerate(s["pins"]) if own["num"] == q["num"]]
        if len(near.pins) != 2 or len(mates) != 1 or near.labels or not names.two_pins(mates[0][0]) or mates[0][0]["mirror"]:
            return None
        part, mine = mates[0]
        land = wiring.cluster_at(state, cell(part["pins"][1 - mine]["at"]))
        return (part, mine, near, land) if _is_ground(land) else None

    for chip in [s for s in state["symbols"] if len(s["pins"]) > 3]:
        side = sorted((wiring.outward(p["at"], chip["body"])[0], *cell(p["at"]), i) for i, p in enumerate(chip["pins"]))
        runs: list[list] = []
        for out, x, y, i in side:
            got = hung(chip, chip["pins"][i]) if out else None
            if not got:
                continue
            last = runs[-1][-1] if runs else None
            alike = last and last[:2] == (out, x) and last[2] == y - 2 and last[3][0]["lib"] == got[0]["lib"] \
                and spots.net_name(next(o for o, _q in last[3][3].pins if o["power"])) == spots.net_name(next(o for o, _q in got[3].pins if o["power"]))
            runs[-1].append((out, x, y, got)) if alike else runs.append([(out, x, y, got)])
        for run in runs:
            if len(run) < 2 or len({r[3][0]["id"] for r in run}) < len(run):
                continue
            out, mine_ids = (run[0][0], 0), {r[3][0]["id"] for r in run}
            rail = next(o for o, _q in run[0][3][3].pins if o["power"])
            rest: dict | None = state
            for land in {frozenset(w["id"] for w in r[3][3].wires): r[3][3] for r in run}.values():
                keep = sorted({cell(q["at"]) for o, q in land.pins if not o["power"] and o["id"] not in mine_ids})
                rest = rest and _without(rest, land, keep)
            if rest is None:
                continue
            gone = mine_ids | {w["id"] for r in run for w in r[3][2].wires}
            rest = sq._joints({**rest, "symbols": [o for o in rest["symbols"] if o["id"] not in gone],
                               "wires": [w for w in rest["wires"] if w["id"] not in gone]})
            seen, best = spots.Occupied(rest), (sq.mess(state), None)
            for n in range(2, 17):
                parts, wires = [], []
                for _o, x, y, (part, mine, _near, _land) in run:
                    lie = next(t for rot in (90, 270, 0, 180) for t in [turned(part, rot)]
                               if (t["pins"][mine]["at"][0] - t["at"][0]) * out[0] < 0)
                    parts.append(_put(lie, mine, _step((x, y), out, n)))
                    wires.append(_wire("g", (x, y), _step((x, y), out, n)))
                ends_ = [cell(p["pins"][1 - r[3][1]]["at"]) for p, r in zip(parts, run)]
                bar = [_step(c, out, 1) for c in ends_]
                knot = bar[0][0], (bar[0][1] + bar[-1][1]) // 2
                sign = _lying(rail, out, _step(knot, out, 1), f"{run[0][3][0]['id']}g")
                if not all(seen.free(names.grow(p["body"], 0.4)) for p in parts) or not seen.free(names.grow(sign["body"], 0.1)):
                    continue
                stops = sorted({*bar, knot})
                wires += [_wire("g", a, b) for a, b in (*zip(ends_, bar), *zip(stops, stops[1:]), (knot, _step(knot, out, 1)))]
                new = sq._joints({**rest, "symbols": [*rest["symbols"], *parts, sign], "wires": [*rest["wires"], *wires]})
                for part in parts:       # la de arriba lleva las letras encima; la de abajo, debajo
                    found = names.best(new, part)
                    if not found:
                        break
                    part["texts"] = [list(b) for b in names.boxes(part, found[0], found[1])]
                    part["put"] = found[0], found[1], tuple(part["at"])
                else:
                    new = sq._letters(new, False)
                    if _same(new, state) and (value := sq.mess(new)) < best[0] - 0.5:
                        best = value, new
            if best[1]:
                state = best[1]
    return state


def elbows(state: dict) -> dict:
    """Una patilla que cae directa en un codo: su cable sale primero recto una celda, y el nudo se corre con él.
    En un diodo en paralelo con su carga, por debajo de la patilla de la carga."""
    for s in [s for s in state["symbols"] if not s["power"] and len(s["pins"]) == 2]:
        for p in s["pins"]:
            c, out = cell(p["at"]), wiring.outward(p["at"], s["body"])
            net = wiring.cluster_at(state, c)
            touching = [w for w in net.wires if c in (cell(w["a"]), cell(w["b"]))]
            if len(touching) != 1:
                continue
            far = next(e for e in (cell(touching[0]["a"]), cell(touching[0]["b"])) if e != c)
            if (far[0] - c[0]) * out[0] + (far[1] - c[1]) * out[1] or far == c:
                continue                        # ya sale recto
            for n in (1, 2):
                path = [c, _step(c, out, n), _step(far, out, n), far]
                rest = {**state, "wires": [w for w in state["wires"] if w not in net.wires]}
                wires = sq._runs(rest, [*(w for w in net.wires if w is not touching[0]), *(_wire("e", a, b) for a, b in zip(path, path[1:]))],
                                 f"e{s['id']}{p['num']}")
                new = sq._letters(sq._joints({**rest, "wires": [*rest["wires"], *wires]}), False)
                if _same(new, state) and sq.mess(new) < sq.mess(state):
                    state = new
                    break
    return state


def _joined(bare: dict, ends: set[Cell]) -> dict | None:
    """Une esos puntos con cables, empezando por cualquiera. None si alguno no llega."""
    first = min(ends)
    left, drawn, exits = ends - {first}, [], spots.exits(bare)
    while left:
        tree = wiring.cluster_at(bare, first)
        left -= tree.cells
        if left:
            if not (path := wiring.find_path(bare, spots.ends(bare, tree), left, exits)):
                return None
            bare = sq._with_path(bare, path, drawn)
    return bare


def plumb(state: dict, force: bool = False) -> dict:
    """La resistencia que cuelga de su alimentación, en la misma columna que lo que tiene enfrente (un pulsador,
    un transistor): su cable baja recto en vez de hacer un escalón. Con `force`, aunque de momento se vea peor: falta apretar lo demás."""
    for ref in [s["id"] for s in state["symbols"] if not s["power"] and names.two_pins(s) and names.upright(s)]:
        s = next(o for o in state["symbols"] if o["id"] == ref)
        for near, away in (s["pins"], s["pins"][::-1]):
            c, tail = cell(near["at"]), wiring.cluster_at(state, cell(away["at"]))
            net, out = wiring.cluster_at(state, c), wiring.outward(near["at"], s["body"])
            if tail.labels or any(not o["power"] and o["id"] != ref for o, _p in tail.pins) or not any(o["power"] for o, _p in tail.pins) \
                    or any(o["power"] for o, _p in net.pins):
                continue
            cols = {cell(p["at"])[0] - c[0] for o, p in net.pins if o["id"] != ref and not o["power"]
                    and wiring.outward(p["at"], o["body"]) == (0, -out[1]) and (cell(p["at"])[1] - c[1]) * out[1] > 0}
            ids = {ref, *(o["id"] for o, _p in tail.pins), *(w["id"] for w in tail.wires)}
            gone = {w["id"] for w in net.wires}
            for dx in sorted((d for d in cols if 0 < abs(d) <= 6), key=abs):
                by = round(dx * wiring.GRID, 4), 0.0
                part = sq._shift({**state, "wires": [w for w in state["wires"] if w["id"] not in gone]}, ids, by)
                seen = spots.Occupied(part, ids)
                if not all(seen.free(names.grow(o["body"], 0.4)) for o in part["symbols"] if o["id"] in ids):
                    continue
                ends = {cell(p["at"]) for o in part["symbols"] for p in o["pins"] if (o["id"], p["num"]) in {(q["id"], r["num"]) for q, r in net.pins}} \
                    | {cell(la["at"]) for la in net.labels}
                if (new := _joined(sq._joints(part), ends)) is None:
                    continue
                new = sq._letters(new, False)
                if _same(new, state) and (force or sq.mess(new) < sq.mess(state) - 0.5):
                    return plumb(new, force) if not force else new
    return state


def flush(state: dict) -> dict:
    """Dos ramales que salen del mismo cable a uno y otro lado casi a la misma altura: a la misma, sin escalón."""
    ends = [(w, cell(w["a"]), cell(w["b"])) for w in state["wires"]]
    pins = {cell(p["at"]) for s in state["symbols"] for p in s["pins"]} | {cell(la["at"]) for la in state["labels"]}
    for w, a, b in ends:
        if a[1] != b[1] or a[0] == b[0]:
            continue
        for trunk, far in ((a, b), (b, a)):         # el ramal va del cable común a una esquina
            legs = [(v, c, d) if c == far else (v, d, c) for v, c, d in ends if v is not w and far in (c, d)]
            if len(legs) != 1 or legs[0][2][0] != far[0] or far in pins or trunk in pins:
                continue
            leg, _far, tip = legs[0]
            side = 1 if far[0] > trunk[0] else -1
            for o, c, d in ends:
                if o is w or c[1] != d[1] or c[0] == d[0] or not 0 < abs(c[1] - trunk[1]) <= 2 or trunk[0] not in (c[0], d[0]) \
                        or min(c[0], d[0]) * side >= trunk[0] * side and max(c[0], d[0]) * side >= trunk[0] * side:
                    continue
                row = c[1]
                if (tip[1] - row) * (tip[1] - far[1]) <= 0 or wiring.cluster_at(state, trunk).cells != wiring.cluster_at(state, (trunk[0], row)).cells:
                    continue
                moved = [_wire("f", (trunk[0], row), (far[0], row)), _wire("f", (far[0], row), tip)]
                bare = sq._joints({**state, "wires": [v for v in state["wires"] if v["id"] not in (w["id"], leg["id"])]})
                seen = spots.Occupied({**bare, "wires": []})
                if not all(seen.free(spots.line(v["a"], v["b"], 0.1)) for v in moved[:1]):
                    continue
                then = sq._dead(sq._joints({**bare, "wires": [*bare["wires"], *moved]}))
                if _same(then, state) and sq.mess(then) < sq.mess(state) - 0.1:
                    return flush(then)
    return state


def lone(s: dict) -> bool:
    """Un punto de prueba o parecido: una sola patilla, de pie."""
    return not s["power"] and len(s["pins"]) == 1 and wiring.outward(s["pins"][0]["at"], s["body"])[0] == 0


def posts(state: dict) -> dict:
    """Los puntos de prueba de patillas laterales vecinas, en fila: a la misma altura, el más cercano al chip
    es el de la patilla más próxima a la fila, y entre columnas caben sus nombres."""
    def held(chip: dict, p: dict) -> tuple | None:
        net = wiring.cluster_at(state, cell(p["at"]))
        mates = [s for s, _q in net.pins if s["id"] != chip["id"]]
        return (mates[0], net) if len(net.pins) == 2 and mates and lone(mates[0]) and not net.labels else None

    for chip in [s for s in state["symbols"] if len(s["pins"]) > 3]:
        runs: dict[tuple, list] = {}
        for p in chip["pins"]:
            out = wiring.outward(p["at"], chip["body"])[0]
            if out and (got := held(chip, p)):
                part, net = got
                down = wiring.outward(part["pins"][0]["at"], part["body"])[1]       # hacia dónde baja su cable
                if (p["at"][1] - part["pins"][0]["at"][1]) * down > -0.1 - 4 * GRID:
                    runs.setdefault((out, down, part["lib"]), []).append((cell(p["at"]), part, net))
        for (out, down, _lib), run in runs.items():
            run.sort(key=lambda r: r[0][1] * down)
            if len(run) < 2 or max(abs(a[0][1] - b[0][1]) for a, b in zip(run, run[1:])) > 8:
                continue
            gone = {i["id"] for _c, part, net in run for i in (part, *net.wires)}
            rest = sq._joints({**state, "symbols": [s for s in state["symbols"] if s["id"] not in gone],
                               "wires": [w for w in state["wires"] if w["id"] not in gone]})
            best = sq.mess(state), None
            for up in (1, 2, 3, 4):
                row, new, x = run[0][0][1] - up * down, rest, run[0][0][0]
                for at, part, _net in run:
                    for x in range(x + 2 * out, x + 20 * out, out):
                        there = _put({**part, "texts": []}, 0, (x, row))
                        wires = [_wire("p", at, (x, at[1])), _wire("p", (x, at[1]), (x, row))]
                        seen = spots.Occupied(new, {chip["id"]})
                        if not seen.free(names.grow(there["body"], 0.4)) or not all(seen.free(spots.line(w["a"], w["b"], 0.2)) for w in wires):
                            continue
                        then = sq._joints({**new, "symbols": [*new["symbols"], there], "wires": [*new["wires"], *wires]})
                        found = names.best(then, there)
                        if found and not found[2] and all(way == "center" for _x, _y, way in found[0].values()):
                            there["texts"] = [list(b) for b in names.boxes(there, found[0], found[1])]
                            there["put"] = found[0], found[1], tuple(there["at"])
                            new = then
                            break
                    else:
                        new = None
                        break
                if new and _same(new, state) and (value := sq.mess(new)) < best[0] - 0.5:
                    best = value, new
            if best[1]:
                state = best[1]
    return state


def centered(state: dict) -> dict:
    """La masa acostada que recoge varias filas, a media altura de ellas."""
    for rail in [s for s in state["symbols"] if s["power"] and s["rot"] in (90, 270)]:
        pin, net = cell(rail["pins"][0]["at"]), wiring.cluster_at(state, cell(rail["pins"][0]["at"]))
        stub = [w for w in net.wires if pin in (cell(w["a"]), cell(w["b"]))]
        if not _is_ground(net) or len(stub) != 1 or cell(stub[0]["a"])[1] != cell(stub[0]["b"])[1]:
            continue
        x = next(c[0] for c in (cell(stub[0]["a"]), cell(stub[0]["b"])) if c != pin)
        bar = [w for w in net.wires if cell(w["a"])[0] == cell(w["b"])[0]]
        rows = [c[1] for w in net.wires if w not in bar and w is not stub[0] for c in (cell(w["a"]), cell(w["b"])) if c[0] == x]
        if len(set(rows)) < 2 or any(cell(w["a"])[0] != x for w in bar) or (min(rows) + max(rows)) % 2 \
                or any(cell(p["at"])[0] == x for _s, p in net.pins):
            continue
        row = (min(rows) + max(rows)) // 2
        rest = {**state, "symbols": [s for s in state["symbols"] if s is not rail], "wires": [w for w in state["wires"] if w not in net.wires]}
        sign = _put(rail, 0, (pin[0], row))
        if row == pin[1] or not spots.Occupied(rest).free(names.grow(sign["body"], 0.1)):
            continue
        wires = [*(w for w in net.wires if w not in bar and w is not stub[0]), _wire("k", (x, min(rows)), (x, max(rows))),
                 _wire("k", (x, row), (pin[0], row))]
        new = {**rest, "symbols": [*rest["symbols"], sign]}
        new = sq._letters(sq._joints({**new, "wires": [*rest["wires"], *sq._runs(new, wires, f"k{rail['id']}")]}), False)
        if _same(new, state) and sq._crossed(new) <= sq._crossed(state) and len(sq._struck(new)) <= len(sq._struck(state)):
            state = new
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
