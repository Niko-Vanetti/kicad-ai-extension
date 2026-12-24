# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""La hoja principal: un cuadro «Placa» con todo el circuito dentro y, a los lados, un cuadro por
cada cosa que toca la persona (alimentación, USB, borneras). Cada cuadro es una hoja jerárquica.

El sitio lo calcula el código: los pines que se unen quedan a la misma altura, así que todos los
cables salen rectos, y los cuadros miden lo justo para sus nombres."""

from __future__ import annotations

import itertools
import math
from typing import Any

from . import spots, wiring
from .sheet import PAGES, LiveSheet, SheetError
from .spots import CHAR, EDGE, touch
from .wiring import Box, cell

MAIN = "Placa"
P = 2.54            # de un pin al siguiente
BETWEEN = 3 * P     # entre dos cuadros de la misma columna: cabe el nombre del de abajo
WIRE = 6 * P        # largo de los cables
_TYPES = {"entra": ("input", "output"), "sale": ("output", "input"),
          "ambos": ("bidirectional", "bidirectional")}


def _up(value: float) -> float:
    return math.ceil(value / P - 1e-6) * P


def _wide(names: list[str]) -> float:
    return max((len(n) * CHAR + 3.0 for n in names), default=0.0)


def _tall(box: dict) -> float:
    return (max(len(box["signals"]), 1) + 1) * P


def _column(boxes: list[dict]) -> float:
    return sum(map(_tall, boxes)) + BETWEEN * max(len(boxes) - 1, 0)


def _sides(boxes: list[dict]) -> tuple[list[dict], list[dict]]:
    """Lo que entra a la izquierda y lo que sale a la derecha, salvo que pasar alguno al otro lado
    acorte bastante la columna más larga: es la que da el alto del cuadro central."""
    def natural(b: dict) -> str:
        ways = [s["way"] for s in b["signals"]]
        return "right" if ways.count("sale") > ways.count("entra") else "left"

    free = [i for i, b in enumerate(boxes) if b.get("side") not in ("left", "right")]
    want = [b["side"] if i not in free else natural(b) for i, b in enumerate(boxes)]
    best = None
    # Con muchos cuadros solo se reparten los primeros: probarlos todos crecería sin freno.
    for flips in itertools.product((False, True), repeat=min(len(free), 10)):
        sides = list(want)
        for i, flip in zip(free, flips):
            if flip:
                sides[i] = "left" if want[i] == "right" else "right"
        cols = tuple([b for b, s in zip(boxes, sides) if s == k] for k in ("left", "right"))
        cost = max(map(_column, cols)) / P + 1.5 * sum(flips)
        if best is None or cost < best[0]:
            best = cost, cols
    return best[1]


def arrange(boxes: list[dict], main: str = MAIN) -> dict[str, Any]:
    """Medidas de cada cuadro con la esquina del conjunto en (0, 0):
    {"sheets": [{name, x, y, w, h, pins}], "wires": [((x, y), (x, y))], "size": (w, h)}."""
    left, right = _sides(boxes)
    tall = max(_column(left), _column(right), 4 * P)
    names = [[s["name"] for b in col for s in b["signals"]] for col in (left, right)]
    width = _up(max(_wide(names[0]) + _wide(names[1]) + P, len(main) * CHAR + P, 6 * P))
    wide = [_up(max([_wide(n), 5 * P, *(len(b["title"]) * CHAR + 1 for b in col)])) if col else 0.0
            for n, col in zip(names, (left, right))]
    x_main = wide[0] + WIRE if left else 0.0
    sheets, wires, pins = [], [], []
    for col, side in ((left, "left"), (right, "right")):
        y = math.floor((tall - _column(col)) / 2 / P) * P
        x = 0.0 if side == "left" else x_main + width + WIRE
        near = wide[0] if side == "left" else x                         # borde que mira a la placa
        edge = x_main if side == "left" else x_main + width
        for b in col:
            own = []
            for k, s in enumerate(b["signals"], start=1):
                at = round(y + k * P, 4)
                inside, outside = _TYPES.get(s["way"], ("passive", "passive"))
                own.append({"name": s["name"], "side": "right" if side == "left" else "left",
                            "y": at, "type": outside})
                pins.append({"name": s["name"], "side": side, "y": at, "type": inside})
                wires.append(((near, at), (edge, at)))
            sheets.append({"name": b["title"], "x": x, "y": y, "w": wide[side == "right"], "h": _tall(b),
                           "pins": own})
            y += _tall(b) + BETWEEN
    sheets.append({"name": main, "x": x_main, "y": 0.0, "w": width, "h": tall, "pins": pins})
    return {"sheets": sheets, "wires": wires,
            "size": (x_main + width + (WIRE + wide[1] if right else 0.0), tall)}


def _page_for(size: tuple[float, float]) -> tuple[str, float, float, float, float]:
    """La hoja más pequeña donde cabe centrado sin tocar el cajetín, y su esquina."""
    for name, w, h in PAGES:
        x = round((w - size[0]) / 2 / P) * P
        y = round((h - size[1]) / 2 / P) * P
        for top in (y, math.ceil((EDGE + 5) / P) * P):      # centrado o, si pisa el cajetín, arriba
            box = x - 1, top - 4, x + size[0] + 1, top + size[1] + 1
            if spots.on_page(box, (w, h)) and not any(touch(box, t) for t in spots.title_block((w, h))):
                return name, w, h, x, top
    raise SheetError("No caben tantos cuadros en la hoja principal: junta los que van juntos.")


def _ask(boxes: list[dict]) -> tuple[list[dict], list[str]]:
    """Lo que pidió la IA, comprobado."""
    out, notes, seen, titles = [], [], {}, {MAIN.lower()}
    for b in boxes:
        title = str(b.get("title") or "").strip()
        if not title or "/" in title:
            raise SheetError("Cada cuadro necesita un title corto, sin barras.")
        if title.lower() in titles:
            raise SheetError(f"El cuadro «{title}» está repetido, o se llama como el central.")
        titles.add(title.lower())
        signals = []
        for s in b.get("signals") or []:
            s = {"name": s} if isinstance(s, str) else s
            name = str(s.get("name") or "").strip()
            if not name:
                raise SheetError(f"A una señal de «{title}» le falta el nombre.")
            if spots.is_ground(name):
                notes.append(f"{name} no lleva pin: va con su símbolo dentro de cada cuadro")
                continue
            if name.lower() in seen:
                if spots.is_rail(name):
                    notes.append(f"{name} ya sale de «{seen[name.lower()]}»: en «{title}» ponla con su símbolo")
                    continue
                raise SheetError(f"La señal {name} está en «{seen[name.lower()]}» y en «{title}»: "
                                 "dale un nombre distinto en cada cuadro.")
            seen[name.lower()] = title
            signals.append({"name": name, "way": str(s.get("way") or "")})
        out.append({"title": title, "side": b.get("side"), "signals": signals,
                    "block": str(b.get("block") or "").strip()})
    if not out:
        raise SheetError("Falta outside: los cuadros de lo que va fuera de la placa.")
    return out, notes


def _inside(item: dict, box: Box) -> bool:
    b = item.get("box") or item.get("body") or (*item["at"], *item["at"])
    x, y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _split(sheet: LiveSheet, boxes: list[dict], notes: list[str]) -> dict[str, list[str]]:
    """Qué elementos de la hoja se lleva cada cuadro: los de su marco, y «Placa» todo lo demás."""
    state = sheet.state
    items = [*state["symbols"], *state["labels"], *state["junctions"], *state.get("extras", []),
             *(o for o in state["others"] if o["kind"] != "sheet")]
    owner: dict[str, str] = {}
    for b in boxes:
        if not b["block"]:
            continue
        want, all_titles = b["block"].lower(), titles_of(state)
        close = [t for t in all_titles if t.lower() == want] or [t for t in all_titles if want in t.lower()]
        frame = sheet._framed(close[0]) if len(close) == 1 else None
        if not frame:
            raise SheetError(f"No sé qué marco es «{b['block']}». Los de la hoja son: "
                             + (", ".join(f"«{t}»" for t in all_titles) or "ninguno") + ".")
        box = next(iter(frame.values()))
        for w in state["wires"]:
            ends = [_inside({"at": w[k]}, box) for k in "ab"]
            if ends[0] != ends[1]:
                raise SheetError(f"Un cable sale del marco «{b['block']}»: pon una etiqueta (label) a cada "
                                 "lado en vez de ese cable y vuelve a pedirlo.")
            if all(ends):
                owner[w["id"]] = b["title"]
        owner.update({i["id"]: b["title"] for i in [*items] if _inside(i, box)})
        owner.update({i: b["title"] for i in frame})
    # Una red que quedaría partida entre dos cuadros necesita su pin.
    where: dict[str, set[str]] = {}
    for la in state["labels"]:
        if la["kind"] != "global":
            where.setdefault(la["text"], set()).add(owner.get(la["id"], MAIN))
    have = {s["name"]: b["title"] for b in boxes for s in b["signals"]}
    for name, spots_in in sorted(where.items()):
        out = spots_in - {MAIN}
        if len(spots_in) < 2:
            continue
        if len(out) > 1:
            raise SheetError(f"La red {name} está en {', '.join(sorted(out))}: dale un nombre distinto en cada uno.")
        [title] = out
        if have.get(name) != title:
            if name in have:
                raise SheetError(f"La red {name} está en «{title}», no en «{have[name]}».")
            next(b for b in boxes if b["title"] == title)["signals"].append({"name": name, "way": ""})
            notes.append(f"añadí {name} a «{title}»: su red también llega a la placa")
    take: dict[str, list[str]] = {}
    for i in [*items, *state["wires"]]:
        take.setdefault(owner.get(i["id"], MAIN), []).append(i["id"])
    return take


def build(sheet: LiveSheet, outside: list[dict]) -> dict[str, Any]:
    """Monta la hoja principal, o la rehace con los cuadros nuevos sin tocar lo de dentro."""
    if sheet.state["sheet"] != "/":
        sheet.open("/")
    state = sheet.state
    boxes, notes = _ask(outside)
    here = {o["text"].lower(): o for o in state["others"] if o["kind"] == "sheet"}
    lost = [o["text"] for k, o in here.items() if k not in {MAIN.lower(), *(b["title"].lower() for b in boxes)}]
    if lost:
        raise SheetError("En la hoja principal ya están estos cuadros y no los nombraste: " + ", ".join(lost)
                         + ". Inclúyelos en outside con el mismo title.")
    first = MAIN.lower() not in here
    parts = [s["ref"] for s in state["symbols"] if not s["power"]]
    take: dict[str, list[str]] = {}
    if first:
        take = _split(sheet, boxes, notes)
        taken = [b["title"] for b in boxes if b["title"].lower() in here and b["title"] in take]
        if taken:
            raise SheetError(f"El cuadro «{taken[0]}» ya existe y tiene su propio dibujo.")
    elif parts:
        raise SheetError("En la hoja principal hay piezas sueltas (" + ", ".join(parts[:12]) + "): bórralas y "
                         f"dibújalas dentro de «{MAIN}» o de su cuadro.")
    else:
        old = [i["id"] for key in ("wires", "labels", "junctions", "symbols") for i in state[key]]
        if old:
            sheet.link.do("delete", ids=old)
    plan = arrange(boxes)
    page, wide, tall, x0, y0 = _page_for(plan["size"])
    titles = dict(sheet.link.blocks)
    refs = {s["id"]: s["ref"].lower() for s in state["symbols"]}
    for s in plan["sheets"]:
        ids = take.get(s["name"], [])
        done = sheet.link.do("sheet", timeout=60, name=s["name"], x=x0 + s["x"], y=y0 + s["y"], w=s["w"],
                             h=s["h"], take=ids, pins=[{**p, "y": round(y0 + p["y"], 4)} for p in s["pins"]])
        for old_id, new_id in (done.get("moved") or {}).items():
            if old_id in sheet.link.ours:
                sheet.link.ours[new_id] = sheet.link.ours.pop(old_id)
        mine = {refs[i] for i in ids if i in refs}
        went = {t: r for t, r in titles.items() if r and all(x.strip().lower() in mine for x in r)}
        if went:
            sheet.link.blocks_of(f"/{s['name']}/").update(went)
            for t in went:
                sheet.link.blocks.pop(t, None)
    if [round(v) for v in state["page"]] != [wide, tall] and (first or wide > state["page"][0]):
        sheet.link.do("page", size=page)
    sheet.refresh()
    for a, b in plan["wires"]:
        sheet.link.do("wire", points=[(round(x0 + x, 4), round(y0 + y, 4)) for x, y in (a, b)])
        sheet._pause()
    sheet.refresh()
    sheet.show((x0 - 5, y0 - 8, x0 + plan["size"][0] + 5, y0 + plan["size"][1] + 5))
    out: dict[str, Any] = {
        "sheets": {s["name"]: [p["name"] for p in s["pins"]] for s in plan["sheets"]},
        "page": page,
        "next": f"Dibuja dentro de cada cuadro: sch_draw con el paso open y su title, y en cada hoja una "
                "etiqueta kind hier por cada uno de sus pines, con el mismo nombre. En la hoja principal no "
                "se pone nada más."}
    if notes:
        out["notes"] = notes
    return out


def titles_of(state: dict) -> dict[str, list[str]]:
    """Los marcos con título de la hoja y las piezas que hay dentro de cada uno."""
    out = {}
    for t in state["others"]:
        for f in state["others"]:
            if t["kind"] == "text" and f["kind"] == "frame" and t.get("text") \
                    and abs(f["box"][0] - t["box"][0]) < 4 and abs(f["box"][1] - t["box"][1]) < 4:
                out[t["text"]] = [s["ref"] for s in state["symbols"] if not s["power"] and _inside(s, f["box"])]
    return out


def ports_left(state: dict) -> list[str]:
    """Pines del cuadro de esta hoja que aún no tienen dentro su etiqueta jerárquica unida a algo."""
    done = {la["text"] for la in state["labels"] if la["kind"] == "hier"
            and wiring.cluster_at(state, cell(la["at"])).pins}
    return [p["name"] for p in state.get("ports", []) if p["name"] not in done]


def only_boxes(state: dict) -> bool:
    """Si la hoja abierta es la principal, que solo lleva cuadros."""
    return state["sheet"] == "/" and any(o["kind"] == "sheet" and o.get("text") == MAIN for o in state["others"])
