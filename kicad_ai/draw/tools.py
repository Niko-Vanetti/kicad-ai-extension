# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Herramientas sch_*: la IA ve el esquema abierto y dibuja en él."""

from __future__ import annotations

import itertools
import json
import re
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from . import cells, figures, mirror, spots, tree, unused, wiring
from .attach import attach, in_order
from .compact import by_hand, compact, far, tidy, tidy_all
from .link import EditorBusy, EditorError, EditorLink, EditorStopped
from .sheet import PAGES, LiveSheet, SheetError
from .spots import grow as _grow, room, touch as _touch
from .wiring import Cell, cell

_ACTIONS = ("open", "page", "place", "attach", "power", "connect", "label", "set", "move", "disconnect", "nc", "delete", "block", "compact", "letters", "clear", "figure", "mirror")


def _mm(box) -> list[float]:
    return [round(v, 1) for v in box]


def _leads_nowhere(state: dict, at) -> bool:
    net = wiring.cluster_at(state, wiring.cell(at))
    edges = [wiring.Obstacles._cells(o["box"]) for o in state["others"] if o["kind"] == "sheet"]
    return len(net.pins) < 2 and not net.labels and not any(net.cells & set(e) for e in edges)


def theirs(state: dict) -> str:
    """Dónde trabaja ahora la persona: «en «USB»», o vacío si no está tocando el dibujo."""
    who = state.get("person")
    if not who:
        return ""
    if who.get("block"):
        return f"en «{who['block']}»"
    title = str(who.get("sheet") or "").strip("/").split("/")[-1]
    return "en esta hoja" if who.get("here") else f"en la hoja «{title or 'principal'}»"


def _touched(step: dict) -> list:
    """Las piezas que coloca una figura o un espejo, con sus gemelas."""
    if step.get("do") == "figure":
        return [r for p in step.get("parts") or [] for r in (p.get("ref"), p.get("twin")) if r]
    if step.get("do") == "mirror":
        return [r for r in (list((step.get("map") or {}).values()) if step.get("map") is not None else step.get("refs") or []) if r]
    return []


def _hands_off(sheet: LiveSheet, step: dict) -> None:
    """Un paso que toca el bloque donde está la persona no se empieza: se queda para después."""
    who = sheet.state.get("person") or {}
    if not (box := who.get("box")):
        return
    refs = {str(r).partition(".")[0].strip().lower() for key in ("ref", "pin", "from", "to", "under") for r in [step.get(key)] if r}
    refs |= {str(r).strip().lower() for r in _touched(step)}
    refs |= {str(r).partition(".")[0].strip().lower() for key in ("refs", "pins") for r in step.get(key) or []}
    inside = [s["ref"] for s in sheet.state["symbols"] if not s["power"] and _touch(room(s), box)]
    at = (step["x"], step["y"]) if step.get("x") is not None and step.get("y") is not None else None
    whole = step.get("do") == "clear" or (step.get("do") in ("compact", "letters") and not step.get("refs"))
    if whole or refs & {r.lower() for r in inside} or (at and box[0] <= at[0] <= box[2] and box[1] <= at[1] <= box[3]):
        raise SheetError(f"La persona está trabajando {theirs(sheet.state)}: haz antes otro bloque y repite este paso al final.")


def describe(state: dict) -> dict:
    """La hoja en palabras cortas: piezas, redes y pines sueltos."""
    nets: dict[str, list[str]] = defaultdict(list)
    parts, loose = [], []
    wired = {tuple(p) for w in state["wires"] for p in (w["a"], w["b"])} \
        | {tuple(la["at"]) for la in state["labels"]}
    count: dict[tuple, int] = defaultdict(int)
    mates: dict[str, int] = defaultdict(int)
    for s in state["symbols"]:
        for p in s["pins"]:
            count[tuple(p["at"])] += 1
            mates[p["net"]] += 1 if p["net"] else 0
    for s in state["symbols"]:
        for p in s["pins"]:
            name = f"{s['ref']}.{p['num']}"
            alone = tuple(p["at"]) not in wired and count[tuple(p["at"])] == 1
            if not alone and mates[p["net"]] < 2:       # con cable, pero sin llegar a nada
                alone = _leads_nowhere(state, p["at"])
            if p.get("nc"):
                continue
            if alone:
                loose.append(name)
            elif not s["power"]:
                nets[p["net"] or "(sin nombre)"].append(name)
        if s["power"]:
            continue
        part = {"ref": s["ref"], "value": s["value"], "lib": s["lib"], "at": s["at"], "rot": s["rot"],
                "box": _mm(room(s)),
                "pins": {p["num"]: p["name"] if p["name"] not in ("", "~") else p["num"]
                         for p in s["pins"]}}
        if s["mirror"]:
            part["mirror"] = s["mirror"]
        extra = {k: v for k, v in s["fields"].items()
                 if k not in ("Reference", "Value", "Datasheet", "Description") and v}
        if extra:
            part["fields"] = extra
        parts.append(part)
    boxes = [room(s) for s in state["symbols"]]
    out: dict[str, Any] = {"sheet": state["sheet"], "file": Path(state["file"]).name,
                           "page_mm": state["page"], "parts": parts, "nets": dict(nets)}
    if where := theirs(state):
        out["persona"] = f"La persona está trabajando {where}: no toques eso, sigue con otro bloque."
    if boxes:
        out["used_mm"] = _mm((min(b[0] for b in boxes), min(b[1] for b in boxes),
                              max(b[2] for b in boxes), max(b[3] for b in boxes)))
    if loose:
        out["unconnected_pins"] = loose
    if state["labels"]:
        out["labels"] = sorted({la["text"] for la in state["labels"]})
    boxes_in = {o["text"]: [p["name"] for p in o.get("pins", [])] + (["(vacía)"] if o.get("empty") else [])
                for o in state["others"] if o["kind"] == "sheet" and o.get("text")}
    if titles := tree.titles_of(state):
        out["marcos"] = titles
    if boxes_in:
        out["cuadros"] = boxes_in
    if len(state.get("sheets", [])) > 1:
        out["hojas"] = state["sheets"]
    if ports := tree.ports_left(state):
        out["faltan_etiquetas_hier"] = ports
    return out


def _min_bends(points: list[Cell]) -> int:
    """Esquinas que necesita como mínimo un árbol de cables entre estos pines: una por cada
    par del árbol mínimo (distancia en L) que no está en la misma fila ni columna."""
    if len(points) < 2:
        return 0
    inside, rest, bends = [points[0]], list(points[1:]), 0
    while rest:
        a, b = min(((a, b) for a in inside for b in rest),
                   key=lambda ab: abs(ab[0][0] - ab[1][0]) + abs(ab[0][1] - ab[1][1]))
        bends += a[0] != b[0] and a[1] != b[1]
        inside.append(b)
        rest.remove(b)
    return bends


def layout_report(state: dict) -> dict[str, Any]:
    """Cruces con otras redes y esquinas de más de cada red cableada, para ver si la
    colocación obliga a dar vueltas. Una esquina es un punto donde dos cables de la red
    doblan en ángulo recto sin que haya nada más."""
    nets: list[wiring.Cluster] = []
    for w in state["wires"]:
        if not any(cell(w["a"]) in n.cells for n in nets):
            nets.append(wiring.cluster_at(state, cell(w["a"])))
    stops = {cell(la["at"]) for la in state["labels"]} \
        | {cell(p["at"]) for s in state["symbols"] for p in s["pins"]} \
        | {cell(j["at"]) for j in state["junctions"]}
    segs = [(i, cell(w["a"]), cell(w["b"])) for i, n in enumerate(nets) for w in n.wires]
    crosses: dict[int, int] = defaultdict(int)
    for k, (i, a, b) in enumerate(segs):
        for j, c, d in segs[k + 1:]:
            if i == j or (a[1] == b[1]) == (c[1] == d[1]):
                continue                        # misma red o paralelos
            h, v = ((a, b), (c, d)) if a[1] == b[1] else ((c, d), (a, b))
            x, y = v[0][0], h[0][1]
            if min(h[0][0], h[1][0]) < x < max(h[0][0], h[1][0]) \
                    and min(v[0][1], v[1][1]) < y < max(v[0][1], v[1][1]):
                crosses[i] += 1
                crosses[j] += 1
    out: dict[str, dict[str, int]] = {}
    for i, net in enumerate(nets):
        if all(s["power"] or s["id"] in state.get("fixed", ()) for s, _p in net.pins):
            continue                            # una figura de libro ya tiene su forma
        ends: dict[Cell, list[bool]] = defaultdict(list)
        for w in net.wires:
            a, b = cell(w["a"]), cell(w["b"])
            for c in (a, b):
                ends[c].append(a[1] == b[1])
        bends = sum(1 for c, ways in ends.items()
                    if len(ways) == 2 and ways[0] != ways[1] and c not in stops)
        pins = sorted({cell(p["at"]) for _s, p in net.pins})
        extra = max(0, bends - _min_bends(pins))
        if extra or crosses[i]:
            names = sorted({p["net"] for _s, p in net.pins if p.get("net")}) \
                or sorted({la["text"] for la in net.labels}) \
                or sorted(f"{s['ref']}.{p['num']}" for s, p in net.pins)[:1]
            out[names[0] if names else f"red {i + 1}"] = {"cruces": crosses[i],
                                                         "esquinas_de_mas": extra}
    return out


def _rail(state: dict, symbol: dict) -> tuple[str, int] | None:
    """El símbolo de alimentación del que cuelga una pieza de dos pines, y en qué lado."""
    for side, pin in enumerate(sorted(symbol["pins"], key=lambda p: (p["at"][1], p["at"][0]))):
        near = [s["value"] or s["lib"].split(":")[-1] for s, _p in wiring.cluster_at(state, cell(pin["at"])).pins if s["power"]]
        if near:
            return near[0], side
    return None


def _leaves(symbol: dict, wire: dict) -> bool:
    """El cable sale de un pin de la pieza hacia fuera, aunque roce un adorno (las flechas de un LED)."""
    for near, far in ((wire["a"], wire["b"]), (wire["b"], wire["a"])):
        for p in symbol["pins"]:
            if cell(p["at"]) == cell(near):
                d = wiring.outward(p["at"], symbol["body"])
                if (far[0] - near[0]) * d[0] + (far[1] - near[1]) * d[1] > 0:
                    return True
    return False


def tidiness_report(state: dict) -> list[str]:
    """Lo que una persona ve feo de un vistazo: nombres encima de piezas o cables, cables que
    atraviesan una pieza y piezas gemelas que casi están en fila."""
    out: list[str] = []
    symbols = state["symbols"]
    by_id = {s["id"]: s for s in symbols}
    parts = [s for s in symbols if not s["power"]]
    bodies = [(s["ref"] if not s["power"] else s["value"], s["id"], s["body"]) for s in symbols]
    names = [(f"la etiqueta {la['text']}", la["id"], la["box"]) for la in state["labels"]] \
        + [(f"el texto de {s['ref'] if not s['power'] else s['value']}", s["id"], t)
           for s in symbols for t in s["texts"]]
    # Las cajas de KiCad llevan un margen alrededor de la letra.
    names = [(who, key, _grow(box, -0.4 if box[3] - box[1] > 1.6 else -0.15)) for who, key, box in names]
    for k, (who, key, box) in enumerate(names):
        out += [f"{who} está encima de {ref}" for ref, other, body in bodies
                if other != key and _touch(box, body)]
        out += [f"{who} está encima de {other}" for other, other_key, b in names[k + 1:]
                if other_key != key and _touch(box, b)]
    for w in state["wires"]:
        (ax, ay), (bx, by) = w["a"], w["b"]
        line = (min(ax, bx) - 0.01, min(ay, by) - 0.01, max(ax, bx) + 0.01, max(ay, by) + 0.01)
        out += [f"un cable atraviesa {ref}" for ref, key, body in bodies
                if _touch(line, _grow(body, -0.3)) and not _leaves(by_id[key], w)]
        # Un nombre se apoya en su propio cable; cortado por otro no se lee.
        out += [f"un cable tacha {who}" for who, _key, b in names if _touch(line, _grow(b, -min(0.3, (b[3] - b[1]) / 4)))]
    labels = {la["id"] for la in state["labels"]}
    out += [f"una patilla de {s['ref'] or s['value']} tacha {who}" for who, key, b in names if key in labels
            for s in symbols for p in s["pins"] if _touch(spots._leg(s, p), _grow(b, -min(0.3, (b[3] - b[1]) / 4)))]
    for box in spots.title_block(state["page"]):
        out += [f"{ref} está dentro del cajetín" for ref, _key, body in bodies if _touch(body, box)]
        out += [f"{who} está dentro del cajetín" for who, _key, b in names if _touch(b, box)]
    out += [f"{ref} se sale del marco de la hoja" for ref, _key, body in bodies
            if not spots.on_page(_grow(body, -1), state["page"])]
    out += _odd_nets(state)
    out += _far_caps(state) or far(state)
    for f in (o["box"] for o in state["others"] if o["kind"] == "frame"):
        out += [f"el marco de un bloque corta a {ref}" for ref, _key, b in bodies if _touch(b, f)
                and not (f[0] <= b[0] and f[1] <= b[1] and b[2] <= f[2] and b[3] <= f[3])]
        out += [f"el marco de un bloque corta {who}" for who, key, b in names if key in labels and _touch(b, f)
                and not (f[0] <= b[0] and f[1] <= b[1] and b[2] <= f[2] and b[3] <= f[3])]
    pairs = [s for s in parts if len(s["pins"]) == 2]
    hung = {s["id"]: _rail(state, s) for s in pairs}
    for k, a in enumerate(pairs):
        for b in pairs[k + 1:]:
            if a["lib"] != b["lib"] or hung[a["id"]] is None or hung[a["id"]] != hung[b["id"]]:
                continue
            if any(s["pins"][0]["at"][0] != s["pins"][1]["at"][0] for s in (a, b)):
                continue                        # solo las que cuelgan en vertical
            dx, dy = abs(a["at"][0] - b["at"][0]), abs(a["at"][1] - b["at"][1])
            if 0.01 < dy <= 10 and dx <= 30:
                out.append(f"{a['ref']} y {b['ref']} van a {hung[a['id']][0]} y no están en la misma fila")
    return list(dict.fromkeys(out))


NEAR_CHIP = 25.0    # mm: un desacoplo más lejos no se entiende de quién es


def _far_caps(state: dict) -> list[str]:
    """Condensadores de una alimentación a masa que están en el bloque de un chip, pero lejos de él."""
    out = []
    frames = [o["box"] for o in state["others"] if o["kind"] == "frame"]

    def within(s: dict, f) -> bool:
        return f[0] <= s["at"][0] <= f[2] and f[1] <= s["at"][1] <= f[3]

    def rails(s: dict) -> set[str]:
        return {spots.net_name(o) for p in s["pins"] for o, _p in wiring.cluster_at(state, cell(p["at"])).pins
                if o["power"]}

    chips = [s for s in state["symbols"] if s["ref"].startswith("U") and len(s["pins"]) > 3]
    for s in state["symbols"]:
        if not s["ref"].startswith("C") or len(s["pins"]) != 2:
            continue
        frame = next((f for f in frames if within(s, f)), None)
        mine = rails(s)
        if frame is None or len(mine) < 2 or not any(map(spots.is_ground, mine)):
            continue
        close = [(max(room(u)[0] - s["at"][0], s["at"][0] - room(u)[2], 0)
                  + max(room(u)[1] - s["at"][1], s["at"][1] - room(u)[3], 0), u["ref"])
                 for u in chips if within(u, frame) and mine <= rails(u)]
        if close and min(close)[0] > NEAR_CHIP:
            out.append(f"{s['ref']} es el desacoplo de {min(close)[1]} y está lejos: júntalo con compact")
    return out


def _odd_nets(state: dict) -> list[str]:
    """Nombres repetidos al lado que piden un cable, y alimentación mal colgada."""
    out = []
    nets = [(la, wiring.cluster_at(state, cell(la["at"]))) for la in state["labels"]]
    for k, (la, net) in enumerate(nets):
        if la["kind"] == "global" and spots.is_rail(la["text"]):
            out.append(f"{la['text']} va con una etiqueta: pon su símbolo de alimentación")
        for lb, other in nets[k + 1:]:
            if la["text"] == lb["text"] and la["kind"] == lb["kind"] \
                    and cell(lb["at"]) not in net.cells and spots.short_path(state, net, other):
                out.append(f"hay dos etiquetas {la['text']} al lado: une esos pines con un cable y deja una")
    for s in state["symbols"]:
        if not s["power"] or not s["pins"]:
            continue
        net = wiring.cluster_at(state, cell(s["pins"][0]["at"]))
        pins = [(o, p) for o, p in net.pins if not o["power"]]
        if len(pins) != 1 or len(net.pins) != 2 or not net.wires:
            continue
        [(o, p)] = pins
        down = 1 if spots.is_ground(spots.net_name(s)) else -1
        (x, y), (px, py) = cell(s["pins"][0]["at"]), cell(p["at"])
        if x != px and wiring.outward(p["at"], o["body"]) == (0, down):
            out.append(f"{spots.net_name(s)} de {o['ref']}.{p['num']} va con un codo: ponlo recto")
    return out


def say(step: dict) -> str:
    """Lo que se lee en el chat mientras se hace un paso."""
    do = step.get("do")
    ref, value = step.get("ref") or "", step.get("value") or ""
    if do == "place":
        what = " ".join(x for x in (ref, value) if x) or str(step.get("lib", "")).split(":")[-1]
        return f"Poniendo {what}"
    if do == "open":
        title = str(step.get("title") or "/").strip()
        return "Volviendo a la hoja principal" if title == "/" else f"Entrando en {title}"
    if do == "page":
        return f"Cambiando la hoja a {step.get('size', '')}"
    if do == "attach":
        refs = ", ".join(str(p.get("ref") or p.get("value") or "") for p in step.get("parts") or [])
        return f"Pegando {refs} a {step.get('pin', '')}"
    if do == "power":
        return f"Poniendo {step.get('name', '')} en {step.get('pin', '')}"
    if do == "connect":
        return f"Uniendo {step.get('from', '')} con {step.get('to', '')}"
    if do == "label":
        return f"Etiqueta {step.get('text', '')} en {step.get('pin', '')}"
    if do == "set":
        return f"Cambiando {ref}" + (f" a {value}" if value else "")
    if do == "move":
        return f"Moviendo {ref}"
    if do == "disconnect":
        return "Soltando " + ", ".join(step.get("pins") or [])
    if do == "nc":
        return "Marcando sin conectar " + ", ".join(step.get("pins") or [])
    if do == "delete":
        return "Quitando " + ", ".join(step.get("refs") or [])
    if do == "block":
        return f"Enmarcando {step.get('title', '')}"
    if do == "compact":
        return "Juntando las piezas"
    if do == "letters":
        return "Colocando las letras de cada pieza"
    if do == "clear":
        return "Vaciando la hoja"
    if do == "figure":
        return f"Dibujando {str(step.get('name', '')).replace('_', ' ')}"
    if do == "mirror":
        return "Espejando " + ", ".join(step.get("refs") or [])
    return str(do)


def _need(step: dict, *names: str) -> list:
    missing = [n for n in names if step.get(n) in (None, "", [])]
    if missing:
        raise SheetError(f"Al paso «{step.get('do')}» le falta: {', '.join(missing)}.")
    return [step[n] for n in names]


# Lo que va colgado de su línea, en vertical. Una bobina o un fusible van en serie, tumbados.
_HANGS = re.compile(r"^(R|C|LED|D_TVS|D_Zener|Varistor|Thermistor)(_|$)")


def _facing(steps: list[dict], step: dict, state: dict) -> Callable[[dict], float | None]:
    """Con qué giro queda mejor una pieza de dos pines, por lo que los demás pasos cuelgan de ella:
    la masa abajo, la alimentación arriba y, si va entre dos piezas, cada pin hacia la suya."""
    groups: dict[str, set[str]] = {}

    def group(pin: str) -> set[str]:
        return groups.setdefault(pin, {pin})

    rails: dict[str, int] = {}
    for s in steps:
        if s.get("do") == "connect" and s.get("from") and s.get("to"):
            both = group(str(s["from"]).lower()) | group(str(s["to"]).lower())
            for pin in both:
                groups[pin] = both
        elif s.get("do") == "power" and s.get("pin") and s.get("name"):
            rails[str(s["pin"]).lower()] = 1 if spots.is_ground(str(s["name"])) else -1
    here = {f"{s['ref']}.{p[key]}".lower(): (p["at"], p["net"]) for s in state["symbols"]
            for p in s["pins"] for key in ("name", "num")}
    planned = {str(s["ref"]).lower(): (s["x"], s["y"]) for s in steps
               if s.get("do") == "place" and s.get("ref") and s.get("x") is not None and s.get("y") is not None}

    def look(part: dict, pin: dict) -> tuple[int, list]:
        mine = {f"{part['ref']}.{pin[key]}".lower() for key in ("name", "num")}
        net = set().union(*(groups.get(m, {m}) for m in mine))
        down = next((rails[n] for n in net if n in rails), 0)
        spots_at = []
        for n in net - mine:
            if n in here:
                at, name = here[n]
                name = name.split("/")[-1]
                down = down or ((1 if spots.is_ground(name) else -1) if name and spots.is_rail(name) else 0)
                spots_at.append(at)
            elif n.partition(".")[0] in planned:
                spots_at.append(planned[n.partition(".")[0]])
        return down, spots_at

    def rot(part: dict) -> float | None:
        if len(part["pins"]) != 2 or part.get("mirror"):
            return None
        a, b = part["pins"]
        way = round(b["at"][0] - a["at"][0], 2), round(b["at"][1] - a["at"][1], 2)
        if bool(way[0]) == bool(way[1]):
            return None
        (da, near_a), (db, near_b) = look(part, a), look(part, b)
        want = None
        if da != db and _HANGS.match(part["lib"].split(":")[-1]) and part["lib"].startswith("Device:"):
            want = 0, 1 if db > da else -1
        elif not da and not db and near_a and near_b:
            ends = [[sum(p[k] for p in near) / len(near) for k in (0, 1)] for near in (near_a, near_b)]
            along = 0 if way[0] else 1
            if (ends[1][along] - ends[0][along]) * way[along] < -10 * abs(way[along]):
                want = (-1 if way[0] > 0 else 1, 0) if way[0] else (0, -1 if way[1] > 0 else 1)
        if want is None:
            return None
        turn, v = 0, ((way[0] > 0) - (way[0] < 0), (way[1] > 0) - (way[1] < 0))
        while v != want:
            v, turn = (v[1], -v[0]), turn + 90      # un cuarto de vuelta a la izquierda en pantalla
        return (part["rot"] + turn) % 360 if turn else None
    return rot


def _placed_by_hand(sheet: LiveSheet, step: dict) -> None:
    """Lo que colocó la persona no se mueve por estética: solo si ella lo pide."""
    refs = {"move": [step.get("ref")], "attach": [p.get("ref") for p in step.get("parts") or []], "compact": step.get("refs") or [], "figure": _touched(step), "mirror": _touched(step)}.get(step.get("do"), [])
    here = {s["ref"].lower() for s in sheet.state["symbols"]}
    refs = [str(r) for r in refs if r and (step.get("do") not in ("figure", "mirror") or str(r).lower() in here)]
    if refs and not step.get("force") and by_hand(sheet, refs):
        raise SheetError(f"La persona colocó a mano algo de {', '.join(refs)}: respeta su dibujo. Solo si te ha pedido moverlo, repite el paso con force.")


def _fixable(state: dict) -> list[str]:
    """Lo feo que la IA puede arreglar: de lo que colocó la persona no se le pide nada."""
    hand = {s["ref"] for s in state["symbols"] if s["id"] in state.get("hand", ()) and not s["power"]} \
        | {la["text"] for la in state["labels"] if la["id"] in state.get("hand", ())} \
        | {s["value"] for s in state["symbols"] if s["power"]} - {s["value"] for s in state["symbols"] if s["power"] and s["id"] not in state.get("hand", ())}
    return [m for m in tidiness_report(state) if not hand & set(re.findall(r"[^\s,;:.]+", m))]


def run_step(sheet: LiveSheet, step: dict, steps: list[dict] | None = None) -> dict:
    do = step.get("do")
    if do in ("place", "attach", "power", "label", "connect", "block", "figure", "mirror") and tree.only_boxes(sheet.state):
        raise SheetError(f"La hoja principal solo lleva cuadros y los conectores que pone sch_hierarchy: entra antes con open en «{tree.MAIN}» o en el "
                         "cuadro que toque.")
    if do == "page":
        return {"note": sheet.page(*_need(step, "size"))}
    if do == "place":
        lib, x, y = _need(step, "lib", "x", "y")
        done, note = sheet.place(lib, float(x), float(y), _facing(steps or [], step, sheet.state), **{
            k: step.get(k) for k in ("ref", "value", "rot", "mirror", "unit", "footprint", "fields")})
        out = {"ref": done["ref"], "at": done["at"],
               "pins": {p["num"]: p["at"] for p in done["pins"]}}
        if step.get("ref") and done["ref"] != step["ref"]:
            note = f"{step['ref']} ya existía; quedó como {done['ref']}. " + note
        return {**out, "note": note.strip()} if note else out
    if do in ("move", "delete", "disconnect"):          # quien la toca pieza a pieza ya no quiere la figura entera
        hit = {str(r).partition(".")[0].strip().lower() for r in (step.get("ref"), *(step.get("refs") or []), *(step.get("pins") or [])) if r}
        sheet.link.figures = [f for f in sheet.link.figures if not f & hit]
    if do == "figure":
        name, parts = _need(step, "name", "parts")
        done = figures.figure(sheet, name, parts, step.get("nets"), step.get("x"), step.get("y"), step.get("kind") or "local")
        note = f"{', '.join(done['refs'])} en su sitio de libro; comprobé la red de cada patilla"
        if done["unused"]:
            note += f"; no usé {', '.join(done['unused'])}: esa red no tiene patilla libre en la figura"
        if step.get("title"):
            note = "; ".join(filter(None, (note, sheet.block(step["title"], done["refs"]))))
    elif do == "mirror":
        [refs] = _need(step, "refs")
        axis = step.get("mirror") or "y"
        done = mirror.mirror(sheet, refs, axis, step.get("map"), step.get("nets"), step.get("x") if axis == "y" else step.get("y"))
        note = f"{', '.join(done['refs'])} en espejo; cada patilla quedó en la red que le toca"
        if done["open"]:
            note += f"; faltan por unir {', '.join(done['open'])}"
    elif do == "attach":
        pin, parts = _need(step, "pin", "parts")
        done = attach(sheet, pin, parts, step.get("to") or "GND")
        note = "; ".join(filter(None, (f"quedaron {', '.join(done['refs'])}", done["note"])))
    elif do == "power":
        note = sheet.power(*_need(step, "name", "pin"))
    elif do == "connect":
        note = sheet.connect(*_need(step, "from", "to"))
    elif do == "label":
        pin, text = _need(step, "pin", "text")
        note = sheet.label(pin, text, step.get("kind") or "local")
    elif do == "set":
        [ref] = _need(step, "ref")
        note = sheet.change(ref, step.get("value"), step.get("fields"), step.get("new_ref"),
                            step.get("footprint"))
    elif do == "move":
        [ref] = _need(step, "ref")
        left = sheet.move(ref, step.get("x"), step.get("y"), step.get("rot"), step.get("mirror"))
        note = f"quedaron sin unir: {', '.join(left)}" if left else ""
    elif do == "disconnect":
        note = sheet.disconnect(*_need(step, "pins"))
    elif do == "nc":
        note = sheet.unused(*_need(step, "pins"))
    elif do == "delete":
        note = sheet.delete(*_need(step, "refs"))
    elif do == "block":
        title, refs = _need(step, "title", "refs")
        near = compact(sheet, refs, only_ours=True)
        note = "; ".join(filter(None, (f"junté {', '.join(near)}" if near else "", sheet.block(title, refs))))
    elif do == "compact":
        near = tidy(sheet, step.get("refs"), bool(step.get("force")))
        note = f"junté {', '.join(near)}" if near else "apreté los bloques"
    elif do == "letters":
        note = sheet.letter_all()
    elif do == "clear":
        note = sheet.clear()
    else:
        raise SheetError(f"No conozco el paso «{do}». Valen: {', '.join(_ACTIONS)}.")
    return {"note": note} if note else {}


def bring_models(state: dict) -> None:
    """Las piezas simuladas con un subcircuito nuestro necesitan su archivo junto al esquema."""
    from ..components.kicad_link import MODELS_FILE, ensure_models
    from ..components.library import LocalLibrary
    names = {s["fields"].get("Sim.Name", "") for s in state["symbols"]
             if s["fields"].get("Sim.Library") == MODELS_FILE} - {""}
    folder = Path(state.get("file") or "").parent
    if names and folder.is_absolute() and folder.is_dir():
        ensure_models(folder, names, LocalLibrary())


LOOSE_PARTS = 14    # piezas nuestras sin marco a partir de las que se cierra el bloque antes de seguir
MESS = 4            # y cosas feas sin arreglar


def unfinished(link: EditorLink, state: dict) -> dict[str, list[str]]:
    """Lo que falta para que la parte dibujada por la IA quede limpia: piezas sin marco y lo feo."""
    if tree.only_boxes(state):
        return {}
    framed = {r.strip().lower() for refs in link.blocks.values() for r in refs}
    ours = [s for s in state["symbols"] if not s["power"] and link.ours.get(s["id"]) == tuple(s["at"])]
    out = {"sin_marco": sorted(s["ref"] for s in ours if s["ref"].lower() not in framed),
           "arreglar": [m for m in _fixable(state) if m not in (link.old_mess or set()) | link.settled]}
    return {k: v for k, v in out.items() if v}


def _first_tidy(link: EditorLink, state: dict, steps: list[dict]) -> None:
    """No se amontonan piezas nuevas sobre un dibujo a medias: antes se cierra lo que hay.

    Como mucho dos veces seguidas: si la IA no sabe arreglarlo, no se queda atascada."""
    left = unfinished(link, state)
    soon = {str(r).strip().lower() for s in steps if s.get("do") == "block" for r in s.get("refs") or []}
    alone = [r for r in left.get("sin_marco", []) if r.lower() not in soon]
    ugly = left.get("arreglar", [])
    if not any(s.get("do") in ("place", "figure") for s in steps) or link.refused >= 2 \
            or (len(alone) <= LOOSE_PARTS and len(ugly) <= MESS):
        link.refused = 0
        return
    link.refused += 1
    what = []
    if len(alone) > LOOSE_PARTS:
        what.append("enmarca con block, un marco por función: " + ", ".join(alone[:40]))
    if len(ugly) > MESS:
        what.append("arregla (move con otro sitio u otro rot, o page si no cabe): " + "; ".join(ugly[:15]))
    raise SheetError("Antes de poner más piezas, deja limpio lo dibujado. " + ". ".join(what))


# Tras estos pasos cambia lo que ocupa un bloque: al acabar hay que volver a alinear los de esa hoja.
_CHANGES = {"place", "attach", "delete", "block", "move", "compact", "connect", "disconnect", "label", "power", "figure", "mirror"}


def _only_notes(sheet: LiveSheet, step: dict) -> bool:
    """El paso no cambia lo que se ve, o cabe donde estaba: un campo, la huella, un valor igual de corto, una X."""
    if step.get("do") == "nc":
        return True
    if step.get("do") != "set" or step.get("new_ref"):
        return False
    old = next((s["value"] for s in sheet.state["symbols"] if s["ref"].lower() == str(step.get("ref") or "").strip().lower()), "")
    return len(str(step.get("value") or "")) <= len(old)


def draw_steps(link: EditorLink, steps: list[dict], pause_s: float | None = None) -> dict:
    sheet = LiveSheet(link) if pause_s is None else LiveSheet(link, pause_s)
    start = sheet.state
    done, failed, notes, placed = 0, [], [], []
    drew = False        # si algún paso cambió el dibujo de la hoja de ahora

    def enter(i: int) -> list[dict]:
        """Los pasos que van en la hoja que se acaba de abrir."""
        here = list(itertools.takewhile(lambda s: s.get("do") != "open", steps[i:]))
        if link.old_mess is None:
            link.old_mess = set(tidiness_report(start))
        _first_tidy(link, start, here)
        return here

    def leave() -> None:
        # Anotar un campo no descoloca nada: la hoja de la persona se queda como estaba.
        if not drew:
            return sheet.hold()
        # Lo que nuestros pasos dejaron suelto: el ERC lo marcaría.
        if sheet.refresh().get("person", None) and sheet.state["person"].get("here"):
            notes.append("No repasé letras ni marcos porque la persona está en esta hoja; al acabar, usa compact.")
        elif not tree.only_boxes(sheet.state):
            notes.extend(f"Limpieza: {n}" for n in sheet.tidy(start))
            sheet.letter()
            sheet.polish()
            sheet.unstick()
            sheet.letter()
            notes.extend(f"Bloques: {n}" for n in sheet.reframe())
            cells.draw(sheet)
        sheet.hold()

    here = enter(0)
    todo = list(steps)
    try:
        for i in range(1, len(steps) + 1):
            if todo[i - 1].get("do") == "attach" and (i == 1 or todo[i - 2].get("do") != "attach"):
                todo[i - 1:] = in_order(todo[i - 1:], sheet.state)
            step = todo[i - 1]
            busy_at = theirs(sheet.state)
            link.progress((f"{link.name} está trabajando {busy_at} · " if busy_at else "") + f"{say(step)} · {i} de {len(steps)}")
            if step.get("do") == "open":
                try:
                    if i > 1:
                        leave()
                    sheet.open(*_need(step, "title"))
                    start, drew = sheet.state, False
                    here = enter(i)
                    done += 1
                    continue
                except (EditorBusy, EditorStopped):
                    raise
                except (SheetError, EditorError) as err:
                    # Sin entrar en su hoja, lo que sigue caería donde no es.
                    failed.append({"step": i, "what": say(step) + " y lo que seguía", "error": str(err)})
                    sheet.refresh()
                    start = sheet.state
                    break
            try:
                _hands_off(sheet, step)
                _placed_by_hand(sheet, step)
                drew = drew or not _only_notes(sheet, step)
                out = run_step(sheet, step, here)
                if step.get("do") in _CHANGES:
                    link.dirty.add(sheet.state["sheet"])
                if "ref" in out and sheet.crowded() and (grown := sheet.grow_page()):
                    notes.append(grown)
                done += 1
                if "ref" in out:
                    placed.append(out)
                elif out.get("note"):
                    notes.append(f"{say(step)}: {out['note']}")
            except (EditorBusy, EditorStopped):
                raise
            except (SheetError, EditorError) as err:
                failed.append({"step": i, "what": say(step), "error": str(err)})
                sheet.refresh()
        leave()
    except EditorBusy as err:
        failed.append({"step": done + len(failed) + 1, "what": "el resto", "error": str(err)})
    finally:
        sheet.finish()
    after = describe(sheet.refresh())
    bring_models(sheet.state)
    out: dict[str, Any] = {"done": done, "of": len(steps), "sheet": after["sheet"]}
    if after.get("faltan_etiquetas_hier"):
        out["faltan_etiquetas_hier"] = after["faltan_etiquetas_hier"]
    if placed:
        out["placed"] = placed
    if sheet.guessed:
        out["huellas_supuestas"] = dict(sheet.guessed)
    if notes:
        out["notes"] = notes
    if failed:
        out["failed"] = failed
    out["nets"] = after["nets"]
    messy = layout_report(sheet.state)
    if messy:
        out["layout"] = {"redes": messy,
                         "cruces": sum(v["cruces"] for v in messy.values()) // 2,
                         "esquinas_de_mas": sum(v["esquinas_de_mas"] for v in messy.values()),
                         "consejo": "Recoloca las piezas de esas redes y vuelve a unirlas."}
    if ugly := [m for m in _fixable(sheet.state) if m not in link.settled]:
        out["estetica"] = {"arreglar": ugly[:20],
                           "consejo": "Mueve esas piezas o etiquetas antes de dar el dibujo por "
                                      "terminado. Lo que ya estaba así antes, solo si te lo piden."}
    if after.get("unconnected_pins"):
        out["unconnected_pins"] = after["unconnected_pins"]
    out["saved"] = False
    return out


def snapshot(link: EditorLink | None, folder: str) -> str | None:
    """Copia de la hoja abierta con lo no guardado, y del proyecto que la acompaña.
    None si no hay editor o aún no tiene archivo."""
    if link is None or not link.ready:
        return None
    try:
        return copy_open(link, folder)
    except EditorStopped:
        raise
    except EditorError:
        return None


def copy_open(link: EditorLink, folder: str) -> str:
    """Lo mismo que `snapshot`, pero dice por qué no se pudo."""
    out = link.do("snapshot", dir=str(folder))
    source, copy = Path(out["source"]), Path(out["path"])
    for ext in (".kicad_pro", ".sim.json", ".wbk"):
        side = source.with_suffix(ext)
        if side.is_file():
            copy.with_suffix(ext).write_bytes(side.read_bytes())
    for name in ("sym-lib-table", "fp-lib-table"):
        if (source.parent / name).is_file():
            table = (source.parent / name).read_text(encoding="utf-8")
            (copy.parent / name).write_text(table.replace("${KIPRJMOD}", source.parent.as_posix()),
                                            encoding="utf-8")
    from ..sim.panel import copy_models
    copy_models(source.parent, copy.parent)
    return str(copy)


def erc(path: str, kicad_cli: str | None = None) -> list[dict]:
    """ERC de KiCad sobre un esquemático guardado."""
    from ..sim.panel import find_kicad_cli
    exe = find_kicad_cli(kicad_cli)
    if not exe:
        raise EditorError("No encontré kicad-cli para pasar el ERC.")
    with tempfile.TemporaryDirectory(prefix="kicad_ai_") as tmp:
        report = Path(tmp) / "erc.json"
        subprocess.run([exe, "sch", "erc", "--format", "json", "--severity-all", "--output",
                        str(report), path], capture_output=True, timeout=120)
        if not report.is_file():
            raise EditorError("El ERC de KiCad no terminó.")
        data = json.loads(report.read_text(encoding="utf-8"))
    return [{"severity": v.get("severity"), "what": v.get("description"),
             "where": [i.get("description") for i in v.get("items", [])][:3]}
            for sheet in data.get("sheets", []) for v in sheet.get("violations", []) if not v.get("excluded")]


_STEP = {"type": "object", "properties": {
    "do": {"type": "string", "enum": list(_ACTIONS)},
    "lib": {"type": "string", "description": "place: símbolo de las bibliotecas, p. ej. Device:R"},
    "ref": {"type": "string", "description": "place, set, move: referencia, p. ej. R1"},
    "value": {"type": "string"},
    "x": {"type": "number", "description": "mm, centro de la pieza"},
    "y": {"type": "number", "description": "mm; crece hacia abajo"},
    "rot": {"type": "number", "enum": [0, 90, 180, 270]},
    "mirror": {"type": "string", "enum": ["x", "y"], "description": "place, move, mirror: y cambia izquierda por derecha; x, arriba por abajo"},
    "unit": {"type": "integer"},
    "footprint": {"type": "string"},
    "fields": {"type": "object", "description": "Otros campos: {'Sim.Params': 'dc=0 ampl=5 f=1k'}"},
    "new_ref": {"type": "string"},
    "from": {"type": "string", "description": "connect: pin, p. ej. R1.2 o D1.K"},
    "to": {"type": "string", "description": "connect: pin. attach: a qué van las piezas, GND (por defecto) o +3V3…"},
    "pin": {"type": "string", "description": "power, label y attach: pin al que va"},
    "parts": {"type": "array", "description": "attach: piezas de dos pines, nuevas (lib, ref, value) o ya puestas (ref). under: va en serie, debajo de esa ref. figure: role de cada pieza y, en puente_h, twin: su gemela de la derecha",
              "items": {"type": "object", "properties": {**{k: {"type": "string"} for k in ("lib", "ref", "value", "footprint", "under", "role", "twin", "canal")},
              "pins": {"type": "object", "description": "figure: solo si no reconoce una patilla, {G: «4»}"}}}},
    "name": {"type": "string", "description": "power: GND, +5V, +3V3, VCC... figure: " + ", ".join(figures.FIGURES)},
    "nets": {"type": "object", "description": "figure: nombre de cada red, {vcc: «+12V», in: [«IN_A», «IN_B»], salida: [«OUT_A», «OUT_B»]}. mirror: red -> nombre en el espejo"},
    "map": {"type": "object", "description": "mirror: pieza -> gemela, ya puesta o nueva, {Q1: «Q3»}. Sin map, se reflejan en su sitio"},
    "text": {"type": "string", "description": "label: nombre de la red"},
    "kind": {"type": "string", "enum": ["local", "global", "hier"]},
    "pins": {"type": "array", "items": {"type": "string"}, "description": "disconnect: pines a soltar. nc: pines que no se usan, para marcarlos con la X"},
    "refs": {"type": "array", "items": {"type": "string"}, "description": "delete y block: piezas"},
    "force": {"type": "boolean", "description": "move, attach y compact: también lo que la persona colocó a mano. Solo si ella lo pidió"},
    "size": {"type": "string", "enum": [p[0] for p in PAGES], "description": "page: tamaño de la hoja"},
    "title": {"type": "string", "description": "block y figure: título del marco, p. ej. Fuente 3,3 V. open: title del cuadro, o / para la hoja principal"}},
    "required": ["do"]}


def register_draw_tools(tool: Callable, link: EditorLink,
                        project: Callable[[], str] | None = None) -> None:
    @tool("sch_look",
          "Lee el esquema abierto en KiCad tal como se ve, con lo no guardado: piezas con sus "
          "pines y medidas en mm, qué une cada red, pines sueltos y etiquetas.")
    def _(args) -> Any:
        return describe(link.do("state"))

    @tool("sch_find_symbol",
          "Busca símbolos en las bibliotecas de KiCad de la persona. Devuelve el lib exacto para "
          "sch_draw.",
          {"query": {"type": "string", "description": "p. ej. 1N4148, resistencia, AMS1117"}},
          ["query"])
    def _(args) -> Any:
        from ..components.panel import search
        # La carpeta ya se sabe: buscar no espera al editor.
        opened = project() if project else ""
        found = search(args["query"], str(Path(opened).parent) if opened else None, limit=12)
        return {"symbols": [{k: r[k] for k in ("lib_id", "value", "description", "footprint", "sim")
                             if r.get(k)} for r in found["hits"]]}

    @tool("sch_hierarchy",
          "Monta la hoja principal con hojas jerárquicas de KiCad: un cuadro «Placa», donde va todo el "
          "circuito, y fuera, a los lados, lo que toca la persona. Las borneras y tiras de pines (batería, motores, "
          "sensores, pantalla con cable) van tal cual, sin cuadro: una entrada de outside por conector, con refs: [«J1»] si ya está "
          "dibujado o con part si es nuevo, y en signals el nombre y el pin de cada señal, también GND con su pin. El fusible, el TVS, los condensadores y los reguladores son parte de la placa y van dentro de ella. "
          "Solo lleva cuadro la conexión que tiene circuito propio, como el USB. El cuadro se llama por "
          "su función («USB UART», «USB Full Speed», «Alimentación 12 V»), nunca por el conector; el de USB lleva dentro "
          "además lo que es del propio puerto (ESD, resistencias CC, conversor USB-UART). Con inside, dentro de «Placa» pones un cuadro por función "
          "(«Alimentación y protección», «Microcontrolador», «Drivers»), que es lo que toca cuando tiene más de tres o cuatro bloques. Medidas, sitio y cables los "
          "calcula la herramienta. Crea las hojas vacías; después entras en cada una con el paso open de "
          "sch_draw. Si la hoja principal ya tenía el circuito dibujado, pasa entero a «Placa», y lo de un "
          "marco (block) al cuadro que lo nombre. Para añadir cuadros o señales, llámala otra vez con la "
          "lista completa. GND no se pone como señal: va con su símbolo dentro de cada hoja.",
          {"outside": {"type": "array", "description": "Los cuadros de fuera", "items": {
              "type": "object", "properties": {
                  "title": {"type": "string", "description": "Función, corta: USB UART"},
                  "side": {"type": "string", "enum": ["left", "right"],
                           "description": "Opcional: sin esto, lo que entra a la izquierda y lo que sale a la derecha"},
                  "signals": {"type": "array", "items": {"type": "object", "properties": {
                      "name": {"type": "string", "description": "Nombre de la red, sin repetir entre cuadros"},
                      "way": {"type": "string", "enum": ["entra", "sale", "ambos"],
                              "description": "Visto desde la placa"},
                      "pin": {"type": "string", "description": "Con refs: el pin de esa señal, J1.1"}}, "required": ["name", "way"]}},
                  "refs": {"type": "array", "items": {"type": "string"}, "description": "El conector ya dibujado, que queda fuera separado de su "
                           "circuito. A cada señal suya sin nombre ponle pin"},
                  "part": {"type": "object", "description": "Un conector nuevo", "properties": {
                      "lib": {"type": "string", "description": "Connector:Screw_Terminal_01x02"}, "ref": {"type": "string"},
                      "value": {"type": "string", "description": "Motor 1"}, "footprint": {"type": "string"}}, "required": ["lib", "ref", "value"]},
                  "block": {"type": "string", "description": "Título del marco ya dibujado que pasa a este cuadro"}},
              "required": ["title", "signals"]}},
           "inside": {"type": "array", "description": "Cuadros dentro de «Placa», uno por función. Se puede pedir después, sin outside", "items": {
              "type": "object", "properties": {
                  "title": {"type": "string"},
                  "block": {"type": "string", "description": "Título del marco ya dibujado que pasa a este cuadro"},
                  "signals": {"type": "array", "description": "Señales que entran o salen de él, sin GND ni tensiones; las del marco se añaden solas",
                              "items": {"type": "object", "properties": {"name": {"type": "string"}, "way": {
                                  "type": "string", "enum": ["entra", "sale", "ambos"], "description": "Visto desde este cuadro"}},
                                  "required": ["name"]}}},
              "required": ["title"]}},
           "requested": {"type": "boolean", "description": "true solo si la persona pidió con sus palabras hojas o cuadros jerárquicos; gana al selector del chat"}})
    def _(args) -> Any:
        if link.layout() == "bloques" and args.get("requested") is not True:
            raise SheetError("El selector está en «Bloques en una hoja»: dibuja en la hoja, con un marco (block) por función. "
                             "Si la persona pidió hojas jerárquicas en su mensaje, manda lo que pidió: repite con requested: true.")
        link.progress("Montando la hoja principal")
        sheet = LiveSheet(link)
        try:
            if not args.get("outside") and not args.get("inside"):
                raise SheetError("Di qué cuadros quieres en outside o en inside.")
            # Una hoja que ya no está (se deshizo) se ordena otra vez al volver a montarla.
            link.tidied &= {p.strip("/").split("/")[-1].lower() for p in sheet.state["sheets"]}
            out = tree.build(sheet, args["outside"]) if args.get("outside") else {}
            if args.get("inside"):
                try:
                    out["inside"] = tree.inside(sheet, args["inside"])
                except (SheetError, EditorError) as err:
                    if not out:
                        raise
                    out["inside"] = {"error": str(err), "consejo": "La hoja principal ya quedó hecha: repite solo inside."}
            tidied, held, bad = tidy_all(sheet, [b.get("title") for k in ("outside", "inside") for b in args.get(k) or []])
            if bad:
                out["revisa"] = bad
            if held:
                out["sin_ordenar"] = f"La persona está trabajando en {', '.join(held)}: ordénala con compact cuando acabe."
            if tidied:
                out["ordenadas"] = f"Ya apreté y limpié {', '.join(tidied)}: no muevas nada ahí a mano, salvo lo que salga en «arreglar»."
            if sheet.guessed:
                out["huellas_supuestas"] = dict(sheet.guessed)
            return out
        finally:
            link.do("finish")

    @tool("sch_draw",
          "Dibuja en el esquema abierto, a la vista de la persona, un paso tras otro: pone piezas, "
          "las une con cables (el recorrido lo busca la herramienta), pone alimentación y "
          "etiquetas, cambia valores, mueve, suelta y borra; «open» entra en la hoja de un cuadro y lo que sigue se dibuja ahí; «page» cambia el tamaño de la hoja; «nc» marca con una X las patillas que no se usan y que el datasheet deja al aire (SBU de un USB-C, NC): si no, el ERC da error; «block» enmarca unas piezas con su título; «compact» junta lo que cuelga de cada pin (desacoplos, divisores, filtros, pull-ups) sin tocar conexiones y ajusta los marcos; «letters» limpia las letras de un dibujo que ya estaba (ninguna debajo de un cable, GND sin letrero) "
          "sin mover piezas: úsalo al arreglar un esquema que no acabas de dibujar tú; «clear» vacía la hoja entera, para "
          "empezar de cero cuando la persona lo pide. Lo que la persona colocó a mano se respeta. Tus pasos los deshace sch_undo; Ctrl+Z solo deshace lo de la persona. No "
          "guarda el archivo. Los circuitos de siempre se dibujan como en los libros: antes de poner piezas sueltas mira si es una «figure» y pídela con "
          "sus papeles (role), también para rehacer uno ya dibujado (con sus ref). " + figures.guide() + " Lo demás que sea simétrico (par "
          "diferencial, dos canales enfrentados) lo dibujas una vez y sacas la otra mitad con «mirror», que copia piezas, giro y cables y da a "
          "cada pieza su gemela. Las dos comprueban pin a pin la red de cada patilla y no dibujan nada si una polaridad saldría al revés: si se "
          "niegan, corriges la pieza o el papel, nunca lo esquivas con move. A una figura no le muevas piezas sueltas: lo que falte se cuelga con attach o connect. "
          "Colocación: entrada a la izquierda y salida a la derecha; "
          "alimentación arriba y masa abajo. Lo que va de un pin a masa o a la alimentación (desacoplos, "
          "TVS y condensadores de una entrada, colgados todos juntos del fusible o del conector, pull-ups, resistencias CC, de configuración) va siempre con «attach», no con place: lo pega a su pin, "
          "con la forma más compacta que cabe (en fila, tumbadas una sobre otra o en línea) y las letras hacia fuera, y ya lo une todo. También las redes: un divisor es R6 y R7 con under R6; "
          "una compensación R-C con otro C en paralelo, R8, C10 con under R8, y C11; la salida de un regulador, "
          "C8, C9, R6 y R7 (under R6) colgados del pin 2 de la bobina; el diodo, del pin SW. Da seguidos todos los attach de un chip. Un desacoplo va siempre al lado del "
          "pin de su chip: ponlos todos juntos en un solo attach, justo después de poner el chip; el "
          "símbolo de la tensión va después, con power en ese pin. Las letras de cada pieza las coloca la "
          "herramienta. Todo lo cerca que se pueda sin que nada se toque: lo que va unido, a 5 o 10 mm, y nunca un cable "
          "largo entre dos piezas del mismo bloque; alinea los pines que se unen en la misma fila o columna; un puente de diodos "
          "va en un cuadrado de 2x2; las piezas gemelas (cargas, pull-ups, desacoplos) "
          "van en la misma fila, a la misma distancia y con su masa a la misma altura; "
          "si dos salidas van a cargas vecinas, la de fuera pasa por arriba y la de dentro por "
          "abajo, sin cruzarse; ningún nombre queda encima de una pieza o de otro cable. Lo que "
          "está al lado va con cable (connect), no con dos etiquetas; las etiquetas son para "
          "unir bloques distintos. Un solo power por línea: los demás pines de esa línea se "
          "unen con connect. Pero un circuito que se repite (cada pulsador, cada LED, cada canal) va suelto de sus "
          "gemelos: cada uno con sus propios símbolos de alimentación y de masa, sin riel común, todos dibujados "
          "igual y a la misma altura; dentro del marco, el programa pone a cada uno su cuadro discontinuo. "
          "GND, +3V3 y +5V van siempre con power, nunca con label. Empieza "
          "por la esquina superior izquierda y deja unos 25 mm entre bloques mientras dibujas; al terminar, el programa los junta y los "
          "alinea solo en esa esquina: no los centres ni los repartas por la hoja. Lejos del cajetín (abajo a la derecha, 110x35 mm). Al acabar cada uno ponle su marco con "
          "block: un bloque por función. Una "
          "resistencia o un condensador en rot 0 va en vertical "
          "(pin 1 arriba) y en rot 90 en horizontal. Gira cada pieza (rot 0, 90, 180, 270, o mirror) "
          "para que sus pines miren a lo que se unen y el cable salga recto: la masa abajo, la "
          "alimentación arriba, lo que va en serie tumbado. En las patillas laterales de un chip, la masa "
          "y la resistencia que va a masa van acostadas en la línea de su patilla, cada una con la suya; una pieza en serie, en la "
          "fila de lo que alimenta; y dos patillas lejanas del mismo chip se unen con una etiqueta, no con un cable que lo rodee. Los pasivos van siempre con el símbolo "
          "pequeño (Device:R_Small, C_Small, L_Small, LED_Small, Fuse_Small…). Antes de empezar, "
          "calcula el sitio: con un chip de más de 60 pines o más de cuatro bloques empieza con "
          "page A3 o A2. Haz un bloque entero (piezas, cables, etiquetas y marco) antes de pasar al "
          "siguiente; con mucho sin enmarcar o sin arreglar no deja poner más. Pon primero las piezas y después únelas. Si "
          "la respuesta trae «layout», esas redes cruzan otras o dan vueltas: recoloca y une otra "
          "vez. Si trae «estetica», corrígelo también, y repite hasta que no salga: el esquema tiene "
          "que verse limpio.",
          {"steps": {"type": "array", "items": _STEP}}, ["steps"])
    def _(args) -> Any:
        return draw_steps(link, args["steps"])

    @tool("sch_undo",
          "Deshace los últimos cambios que hizo la IA en el esquema. Nunca deshace los de la persona.",
          {"steps": {"type": "integer", "description": "Cuántos (1 por defecto)"}})
    def _(args) -> Any:
        return {"undone": link.do("undo", steps=int(args.get("steps") or 1)).get("undone", 0)}

    @tool("sch_check",
          "Pasa el ERC de KiCad al esquema entero, con todas sus hojas, tal como se ve ahora y sin guardarlo. Pone sola "
          "la X de «no conectado» en los GPIO libres, NC y SBU de lo que dibujaste. Con «errors» el esquema NO está "
          "terminado: los arreglas y la repites hasta que salga ok. «warnings» se miran uno a uno.")
    def _(args) -> Any:
        from .arrange import settle
        ordered = settle(link)
        with tempfile.TemporaryDirectory(prefix="kicad_ai_") as tmp:
            from ..parts.board import missing
            from ..sim.panel import components_of
            copy = copy_open(link, tmp)
            parts = components_of(copy, None)
            if marked := unused.mark(link, parts):
                copy = copy_open(link, tmp)
                parts = components_of(copy, None)
            found = erc(copy)
            lost = missing(parts)
        errors = [v for v in found if v["severity"] == "error"]
        out: dict[str, Any] = {"ok": not errors, "errors": errors,
                               "warnings": [v for v in found if v["severity"] != "error"]}
        todo = []
        if errors:
            todo.append(f"Hay {len(errors)} errores de ERC: arréglalos y repite sch_check antes de dar el esquema por "
                        "terminado." if len(errors) > 1 else
                        "Hay 1 error de ERC: arréglalo y repite sch_check antes de dar el esquema por terminado.")
        if marked:
            out["marcados_sin_conectar"] = marked
        if loose := unused.loose_pins(parts):
            sheets: dict[str, list[str]] = {}
            for path, pin, name, _spare in loose:
                sheets.setdefault(path, []).append(f"{pin} {name}")
            out["pines_sueltos"] = sheets
            todo.append("De «pines_sueltos», une los que falten; los que el datasheet deja al aire se marcan todos en un "
                        "solo paso de sch_draw: {\"do\": \"nc\", \"pins\": [\"U3.30\", \"U3.31\"]}, en su hoja.")
        if ordered:
            out["ordenadas"] = f"Junté y alineé los bloques de {', '.join(ordered)}: las piezas cambiaron de sitio."
        state = LiveSheet(link).state
        if left := unfinished(link, state):
            out["dibujo_sin_acabar"] = {k: v[:20] for k, v in left.items()}
        if empty := [o["text"] for o in state["others"] if o["kind"] == "sheet" and o.get("empty")]:
            out["cuadros_vacios"] = empty
        if ports := tree.ports_left(state):
            out["faltan_etiquetas_hier"] = ports
        if lost:
            out["faltan"] = lost
            todo.append("Pon tú las piezas de «faltan»: las exige el datasheet del integrado.")
        if todo:
            out["next"] = " ".join(todo)
        return out
