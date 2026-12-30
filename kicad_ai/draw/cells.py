# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Los circuitos que se repiten dentro de un bloque (tres pulsadores, cuatro canales), en fila y a la misma
altura, cada uno en su propio cuadro discontinuo dentro del marco del bloque."""

from __future__ import annotations

import re
from typing import Callable

from . import compact, spots, squeeze, tree, wiring
from .sheet import LiveSheet, SheetError, _touch
from .spots import Box
from .wiring import GRID, cell

PAD = 2.0               # del circuito a su cuadro
BETWEEN = 2 * GRID      # entre cuadro y cuadro


def take_out(state: dict) -> None:
    """Los cuadros sin título de dentro de un marco van aparte: no son un bloque ni un estorbo."""
    frames = [f for f in state["others"] if f["kind"] == "frame"]
    texts = [t["box"] for t in state["others"] if t["kind"] == "text" and t.get("text")]

    def titled(f: dict) -> bool:
        return any(all(-0.5 < t[k] - f["box"][k] < 4 for k in (0, 1)) for t in texts)

    outer = [f["box"] for f in frames if titled(f)]
    state["cells"] = [f for f in frames if not titled(f) and any(
        o[0] <= f["box"][0] and o[1] <= f["box"][1] and f["box"][2] <= o[2] and f["box"][3] <= o[3] for o in outer)]
    ids = {f["id"] for f in state["cells"]}
    state["others"] = [o for o in state["others"] if o["id"] not in ids]


def islands(sheet: LiveSheet, refs: list[str]) -> list[list[str]]:
    """Las piezas de un bloque, por circuitos: las que une algún cable que no sea de alimentación."""
    left, out = {r.lower(): r for r in refs}, []
    while left:
        todo, mine = [next(iter(left))], []
        while todo:
            if (one := todo.pop()) not in left:
                continue
            mine.append(left.pop(one))
            for s in sheet.symbols(one):
                for p in s["pins"]:
                    net = wiring.cluster_at(sheet.state, cell(p["at"]))
                    if not any(o["power"] for o, _p in net.pins):
                        todo += [o["ref"].lower() for o, _p in net.pins]
        out.append(mine)
    return out


def _main(sheet: LiveSheet, refs: list[str]) -> dict:
    """La pieza que da nombre al circuito: la que no es pasiva, y si hay varias la más grande."""
    parts = [s for r in refs for s in sheet.symbols(r)]
    return max(parts, key=lambda s: (not re.match(r"(R|C|L|TP|F|FB)\d", s["ref"]), len(s["pins"]),
                                     round((s["body"][2] - s["body"][0]) * (s["body"][3] - s["body"][1]), 1)))


def repeated(sheet: LiveSheet, refs: list[str]) -> list[list[str]]:
    """Los circuitos del bloque, de izquierda a derecha, si son varios y del mismo tipo. Si no, nada."""
    if any(s["id"] in sheet.state["fixed"] for r in refs for s in sheet.symbols(r)):
        return []                   # las dos mitades de un puente H no son dos canales
    some = islands(sheet, refs)
    if len(some) < 2 or any(len(i) < 2 for i in some):
        return []
    mains = [_main(sheet, i) for i in some]
    if len({re.sub(r"\d.*", "", m["ref"]) for m in mains}) > 1 or len({len(m["pins"]) for m in mains}) > 1:
        return []
    return [i for _x, i in sorted(zip([m["at"][0] for m in mains], some), key=lambda t: t[0])]


def carry(boxes: list[Box], moves: list[tuple[float, float]], width: float, go: Callable[[int, float, float], None]) -> None:
    """Lleva cada caja a su sitio sin pasar por encima de otra: si se cierran el paso, una espera fuera de la hoja."""
    todo, now = [i for i, m in enumerate(moves) if abs(m[0]) + abs(m[1]) > 0.1], dict(enumerate(boxes))

    def shift(b: Box, dx: float, dy: float) -> Box:
        return b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy

    aside = width + 20 * GRID
    while todo:
        i = next((i for i in todo if not any(_touch(shift(boxes[i], *moves[i]), now[j]) for j in now if j != i)), None)
        if i is None:
            i = next(i for i in todo if now[i] == boxes[i])
            dx, dy = round((aside - now[i][0]) / GRID) * GRID, 0.0
            aside += now[i][2] - now[i][0] + 10 * GRID
        else:
            dx, dy = boxes[i][0] + moves[i][0] - now[i][0], boxes[i][1] + moves[i][1] - now[i][1]
            todo.remove(i)
        go(i, dx, dy)
        now[i] = shift(now[i], dx, dy)


def shared(sheet: LiveSheet, some: list[list[str]]) -> list[tuple[str, wiring.Cluster]]:
    """Las alimentaciones que un mismo cable reparte entre varios de esos circuitos."""
    home = {r.lower(): i for i, refs in enumerate(some) for r in refs}
    out, seen = [], set()
    for refs in some:
        for s in (s for r in refs for s in sheet.symbols(r)):
            for p in s["pins"]:
                if (c := cell(p["at"])) in seen:
                    continue
                net = wiring.cluster_at(sheet.state, c)
                seen |= {cell(q["at"]) for _o, q in net.pins}
                rails = {spots.net_name(o) for o, _q in net.pins if o["power"]}
                homes = {home.get(o["ref"].lower()) for o, _q in net.pins if not o["power"]}
                if len(rails) == 1 and len(homes) > 1 and None not in homes and not net.labels:
                    out.append((rails.pop(), net))
    return out


def part(sheet: LiveSheet, some: list[list[str]]) -> None:
    """Cada circuito con sus propios símbolos de alimentación, sin un cable común que los ate."""
    for name, net in shared(sheet, some):
        libs = [o["lib"] for o, _q in net.pins if o["power"]]
        sheet.link.do("delete", ids=[*(w["id"] for w in net.wires), *{o["id"] for o, _q in net.pins if o["power"]}])
        sheet.refresh()
        for o, q in net.pins:
            if not o["power"]:
                sheet.power(libs[0] if libs[0].split(":")[-1] == name else name, f"{o['ref']}.{q['num']}")


_EITHER = re.compile(r"^(R|C)\d")          # da igual qué patilla es cuál


def _parts(state: dict) -> list[dict]:
    return [s for s in state["symbols"] if not s["power"]]


def _marks(state: dict, turns: int = 5) -> tuple[dict[str, object], dict[tuple[str, str], object]]:
    """Una marca por pieza y por patilla que solo depende de a qué está unida y cómo. De una alimentación
    cuenta el nombre, no con cuántos símbolos se dibujó."""
    parts = _parts(state)
    nets = {(s["id"], p["num"]): wiring.cluster_at(state, cell(p["at"])) for s in parts for p in s["pins"]}
    rails = {key: tuple(sorted({spots.net_name(o) for o, _q in net.pins if o["power"]})) for key, net in nets.items()}
    either = {s["id"] for s in parts if _EITHER.match(s["ref"]) and len(s["pins"]) == 2}
    mark: dict[str, object] = {s["id"]: hash((s["lib"], len(s["pins"]), s["mirror"])) for s in parts}
    pins: dict[tuple[str, str], object] = {}
    for _turn in range(turns):
        pins = {key: hash((len(net.labels), rails[key], () if rails[key] else tuple(sorted(
                    hash((mark[o["id"]], "" if o["id"] in either else q["num"])) for o, q in net.pins)))) for key, net in nets.items()}
        mark = {s["id"]: hash((mark[s["id"]], tuple(sorted(hash(("" if s["id"] in either else p["num"], pins[s["id"], p["num"]])) for p in s["pins"]))))
                for s in parts}
    return mark, pins


def pairs(one: dict, two: dict) -> list[tuple[dict, dict, bool]] | None:
    """Qué pieza de un circuito es la de otro igual, y si está del revés. None si no son iguales."""
    (ma, pa), (mb, pb) = _marks(one), _marks(two)
    if sorted(ma.values()) != sorted(mb.values()) or len(one["labels"]) != len(two["labels"]):
        return None
    left, out = _parts(two), []
    for a in _parts(one):
        b = next(b for b in left if mb[b["id"]] == ma[a["id"]])
        left.remove(b)
        out.append((a, b, any(pa[a["id"], p["num"]] != pb[b["id"], p["num"]] for p in a["pins"])))
    return out


def copy(one: dict, two: dict, by: tuple[float, float]) -> dict | None:
    """El segundo circuito dibujado como el primero, corrido `by`. None si no son iguales."""
    if (match := pairs(one, two)) is None:
        return None
    symbols = []
    for a, b, swap in match:
        there = squeeze._moved(a, by)
        nums = [p["num"] for p in a["pins"]]
        at = {n: p["at"] for n, p in zip(nums[::-1] if swap else nums, there["pins"])}
        symbols.append({**b, "at": there["at"], "rot": (a["rot"] + 180 * swap) % 360, "body": there["body"],
                        "texts": there["texts"] if len(there["texts"]) == len(b["texts"]) else b["texts"],
                        "pins": [{**p, "at": at[p["num"]]} for p in b["pins"]]})
    spare = [s for s in two["symbols"] if s["power"]]
    for n, a in enumerate(s for s in one["symbols"] if s["power"]):
        mine = next((s for s in spare if spots.net_name(s) == spots.net_name(a) and s["mirror"] == a["mirror"]), None)
        if mine:
            spare.remove(mine)
        there = squeeze._moved(a, by)
        symbols.append({**there, "id": mine["id"] if mine else f"n{n}{two['symbols'][0]['id']}", "ref": mine["ref"] if mine else f"#PWRn{n}"})
    twin = {a["id"]: b["id"] for a, b, _swap in match}
    turned = {a["id"]: swap for a, _b, swap in match}
    labels, left = [], list(two["labels"])
    for la in one["labels"]:
        net = wiring.cluster_at(one, cell(la["at"]))
        ends = {(twin[o["id"]], q["num"] if not turned[o["id"]] else next(p["num"] for p in o["pins"] if p["num"] != q["num"]))
                for o, q in net.pins if not o["power"]}
        mine = next((m for m in left if ends == {(o["id"], q["num"]) for o, q in wiring.cluster_at(two, cell(m["at"])).pins if not o["power"]}), None)
        if mine is None or mine["kind"] != la["kind"]:
            return None
        left.remove(mine)
        at, side = [round(la["at"][k] + by[k], 4) for k in (0, 1)], la.get("side", "right")
        labels.append({**mine, "at": at, "side": side, "box": list(spots.label_box(at, mine["text"], mine["kind"], side))})
    wires = [{**w, "id": f"g{i}", **{k: [round(w[k][n] + by[n], 4) for n in (0, 1)] for k in "ab"}} for i, w in enumerate(one["wires"])]
    new = squeeze._letters(squeeze._joints({**two, "symbols": symbols, "labels": labels, "wires": wires}), True)
    return new if LiveSheet.pins_joined(new) == LiveSheet.pins_joined(two) else None


def _bends(state: dict) -> int:
    """Codos de los cables: donde uno gira sin repartirse."""
    ways: dict[tuple, list[bool]] = {}
    for w in state["wires"]:
        for k in "ab":
            ways.setdefault(cell(w[k]), []).append(w["a"][0] == w["b"][0])
    return sum(len(w) == 2 and w[0] != w[1] for w in ways.values())


def _states(sheet: LiveSheet, some: list[list[str]]) -> list[dict] | None:
    """Cada circuito suelto, o None si un cable los une."""
    out = []
    for refs in some:
        group, leaves = sheet._group(refs)
        if leaves:
            return None
        out.append({**sheet.state, "others": [], **{key: list(bag.values()) for key, bag in group.items()}})
    return [squeeze._joints(s) for s in out]


def _drawn_alike(a: dict, b: dict) -> bool:
    def shape(s: dict) -> set:
        x, y = min(p[0] for p in ends(s)), min(p[1] for p in ends(s))
        return {(round(p[0] - x, 1), round(p[1] - y, 1)) for p in ends(s)}

    def ends(s: dict) -> list:
        return [p["at"] for i in s["symbols"] for p in i["pins"]] + [w[k] for w in s["wires"] for k in "ab"]
    return shape(a) == shape(b)


def alike(sheet: LiveSheet, some: list[list[str]]) -> bool:
    """Si los circuitos ya están sueltos y dibujados todos igual."""
    states = _states(sheet, some)
    return bool(states) and all(_drawn_alike(states[0], s) for s in states[1:])


def _twins(sheet: LiveSheet, some: list[list[str]]) -> None:
    """Dibuja todos los circuitos como el que quedó más limpio."""
    states = _states(sheet, some)
    if not states or alike(sheet, some):
        return
    known = [(sum(pairs(s, o) is None for o in states), _bends(s), squeeze.mess(squeeze._letters(s, False)), i) for i, s in enumerate(states)]
    model = states[min(known)[3]]
    lead = next(s for s in model["symbols"] if s["ref"] == _main(sheet, some[min(known)[3]])["ref"])
    aside = sheet.state["page"][0] + 20 * GRID
    for refs, two in zip(some, states):
        if two is model or _drawn_alike(model, two):
            continue
        main = _main(sheet, refs)
        by = [round((main["at"][k] - lead["at"][k]) / GRID) * GRID for k in (0, 1)]
        new = copy(model, two, tuple(by))
        if new is None:
            continue
        ids = {i["id"] for key in ("symbols", "wires", "labels") for i in two[key]}
        seen = spots.Occupied(sheet.state, ids)
        box = sheet._extent({key: {i["id"]: i for i in new[key]} for key in ("symbols", "wires", "labels")})
        if any(_touch(box, o) for o in (*seen.boxes, *seen.wires)):     # encima de otro: se dibuja aparte y luego vuelve a la fila
            by[0] += round((aside - box[0]) / GRID) * GRID
            aside += box[2] - box[0] + 10 * GRID
            new = copy(model, two, tuple(by))
        spot = {s["id"]: s["put"] for s in new["symbols"] if "put" in s}
        old = {**two, "invented": set(sheet.link.invented)}
        squeeze.squeeze(sheet, refs, squeeze.Plan(old, {**new, "invented": set(sheet.link.invented)}, spot, 0.0))


def _row(sheet: LiveSheet, title: str, refs: list[str], some: list[list[str]]) -> None:
    part(sheet, some)
    _twins(sheet, some)
    if _states(sheet, some) is None:
        raise SheetError("Un cable une los circuitos.")
    boxes = [sheet._extent(sheet._group(i)[0]) for i in some]
    mains = [_main(sheet, i) for i in some]
    moves, x = [], boxes[0][0]
    for b, m in zip(boxes, mains):
        moves.append((round((x - b[0]) / GRID) * GRID, round((mains[0]["at"][1] - m["at"][1]) / GRID) * GRID))
        x = b[2] + moves[-1][0] + 2 * PAD + BETWEEN
    carry(boxes, moves, sheet.state["page"][0], lambda i, dx, dy: sheet._shift(sheet._group(some[i])[0], dx, dy))
    if note := sheet.block(title, refs):
        raise SheetError(note)          # no cabe en fila: se queda como estaba


def line_up(sheet: LiveSheet) -> None:
    """Pone en fila los circuitos repetidos de los bloques que dibujó la IA."""
    clear(sheet)
    for title, refs in tree.titles_of(sheet.state).items():
        if title not in sheet.link.blocks or compact.by_hand(sheet, refs) or not (some := repeated(sheet, refs)):
            continue
        try:
            sheet.keeping_nets(lambda title=title, refs=refs, some=some: _row(sheet, title, refs, some))
        except SheetError:
            continue


def clear(sheet: LiveSheet) -> None:
    """Quita los cuadros interiores que puso la IA."""
    if gone := [c["id"] for c in sheet.state["cells"] if c["id"] not in sheet.state["hand"]]:
        sheet.link.do("delete", ids=gone)
        sheet.refresh()


def draw(sheet: LiveSheet) -> None:
    """Un cuadro discontinuo por circuito repetido, todos igual de altos. Solo toca los que ya no están en su sitio."""
    want: list[Box] = []
    for title, refs in tree.titles_of(sheet.state).items():
        if title not in sheet.link.blocks or not refs or not (some := repeated(sheet, refs)) or not _states(sheet, some):
            continue
        ext = [sheet._extent(sheet._group(i)[0]) for i in some]
        level = max(m["at"][1] for m in (_main(sheet, i) for i in some)) - min(m["at"][1] for m in (_main(sheet, i) for i in some)) < 0.1
        top, low = min(b[1] for b in ext) - PAD, max(b[3] for b in ext) + PAD
        these = [(b[0] - PAD, top if level else b[1] - PAD, b[2] + PAD, low if level else b[3] + PAD) for b in ext]
        frame = next(iter(sheet._framed(title).values()))
        inside = all(frame[0] < b[0] and frame[1] + 3 < b[1] and b[2] < frame[2] and b[3] < frame[3] for b in these)
        if inside and not any(_touch(a, b) for k, a in enumerate(these) for b in these[:k]):
            want += these
    have = [c for c in sheet.state["cells"] if c["id"] not in sheet.state["hand"]]
    stay = [c for c in have if any(max(abs(a - b) for a, b in zip(c["box"], w)) < 0.5 for w in want)]
    if gone := [c["id"] for c in have if c not in stay]:
        sheet.link.do("delete", ids=gone)
    new = [w for w in want if not any(max(abs(a - b) for a, b in zip(c["box"], w)) < 0.5 for c in stay)]
    for b in new:
        sheet.link.do("block", x0=b[0], y0=b[1], x1=b[2], y1=b[3], text="")
    if gone or new:
        sheet.refresh()
