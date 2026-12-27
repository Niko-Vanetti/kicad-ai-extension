# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""La hoja principal: un cuadro «Placa» con todo el circuito dentro y, a los lados, lo que toca la
persona: las borneras y tiras de pines, tal cual, y un cuadro por cada conexión con circuito propio
(el USB). Cada cuadro es una hoja jerárquica, y dentro de «Placa» puede haber otros, uno por función.

El sitio lo calcula el código: los pines que se unen quedan a la misma altura, así que todos los
cables salen rectos, y los cuadros miden lo justo para sus nombres."""

from __future__ import annotations

import itertools
import math
import re
from typing import Any

from . import names as lettering, spots, wiring
from .sheet import PAGES, LiveSheet, SheetError
from .spots import CHAR, EDGE, touch
from .wiring import Box, cell, mm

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
    if box.get("rows"):
        return (box["rows"] + 1 + bool(box["rails"])) * P       # y sitio para la masa, debajo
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
    wide = [_up(max([_wide([s["name"] for b in col if not b.get("rows") for s in b["signals"]]), 5 * P,
                     *(b["long"] if b.get("rows") else len(b["title"]) * CHAR + 1 for b in col)])) if col else 0.0
            for col in (left, right)]
    x_main = wide[0] + WIRE if left else 0.0
    sheets, wires, pins, parts = [], [], [], []
    for col, side in ((left, "left"), (right, "right")):
        y = math.floor((tall - _column(col)) / 2 / P) * P
        x = 0.0 if side == "left" else x_main + width + WIRE
        near = wide[0] if side == "left" else x                         # borde que mira a la placa
        edge = x_main if side == "left" else x_main + width
        for b in col:
            own = []
            for k, s in enumerate(b["signals"], start=1):
                at = round(y + s.get("row", k) * P, 4)
                inside, outside = _TYPES.get(s["way"], ("passive", "passive"))
                own.append({"name": s["name"], "side": "right" if side == "left" else "left",
                            "y": at, "type": outside})
                pins.append({"name": s["name"], "side": side, "y": at, "type": inside})
                # La punta de un conector queda un paso más atrás que los cuadros: ahí baja su masa.
                back = 0 if not b.get("rows") else -P if side == "left" else P
                wires.append(((round(near + back, 4), at), (edge, at)))
            if b.get("rows"):
                parts.append({"box": b, "side": side, "x": round(near + (-P if side == "left" else P), 4), "y": round(y + P, 4)})
                y += _tall(b) + BETWEEN
                continue
            sheets.append({"name": b["title"], "x": x, "y": y, "w": wide[side == "right"], "h": _tall(b),
                           "pins": own})
            y += _tall(b) + BETWEEN
    sheets.append({"name": main, "x": x_main, "y": 0.0, "w": width, "h": tall, "pins": pins})
    return {"sheets": sheets, "wires": wires, "parts": parts,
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
            direct = b.get("part") or b.get("refs") and not b.get("block")
            if spots.is_ground(name) and direct and s.get("pin"):
                signals.append({"name": name, "way": "", "pin": str(s["pin"]).strip()})
                continue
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
            signals.append({"name": name, "way": str(s.get("way") or ""), "pin": str(s.get("pin") or "").strip()})
        out.append({"title": title, "side": b.get("side"), "signals": signals,
                    "refs": [str(r).strip() for r in b.get("refs") or []], "part": b.get("part") or None,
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
    own = {b["id"] for b in boxes if b.get("rows")}             # los conectores se quedan fuera
    state = {**sheet.state, "symbols": [s for s in sheet.state["symbols"] if s["id"] not in own]}
    items = [*state["symbols"], *state["labels"], *state["junctions"], *state.get("extras", []),
             *(o for o in state["others"] if o["kind"] != "sheet"), *state.get("cells", [])]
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
    boxes = [b for b in boxes if not b.get("rows")]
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


def _pull_out(sheet: LiveSheet, box: dict, frame: bool = True) -> None:
    """Separa unas piezas (la bornera) de su circuito, con un nombre a cada lado de cada cable, y las
    deja en un marco propio: lo que protege o convierte se queda en la placa."""
    mine = {r.lower() for r in box["refs"]}
    named = {s["pin"].lower(): s["name"] for s in box["signals"] if s["pin"]}
    for ref in box["refs"]:
        for part in sheet.symbols(ref):
            sheet.link.ours[part["id"]] = tuple(part["at"])
            for p in part["pins"]:
                pin = f"{part['ref']}.{p['num']}"
                net = wiring.cluster_at(sheet.state, cell(sheet.pin(pin)[1]["at"]))
                others = [f"{o['ref']}.{q['num']}" for o, q in net.pins if not o["power"] and o["ref"].lower() not in mine]
                rails = [spots.net_name(o) for o, _q in net.pins if o["power"]]
                if not others:
                    continue
                ground = next((r for r in rails if spots.is_ground(r)), "")
                name = named.get(pin.lower()) or next((la["text"] for la in net.labels), "") or (rails or [""])[0]
                if not ground and not name:
                    raise SheetError(f"{pin} se une a {', '.join(others[:4])}: pon en signals su señal con "
                                     f"pin «{pin}» y un nombre.")
                sheet.disconnect([pin])
                if ground:
                    sheet.power(ground, pin)
                    continue
                for one in (others[0], pin):
                    sheet.label(one, name, join=False)
                if name.lower() not in {s["name"].lower() for s in box["signals"]}:
                    box["signals"].append({"name": name, "way": "", "pin": pin})
    for title, refs in list(titles_of(sheet.state).items()):
        left = [r for r in refs if r.lower() not in mine]
        if len(left) < len(refs):
            sheet.link.blocks.pop(title, None)
            if left:
                sheet.block(title, left)
            else:
                sheet.link.do("delete", ids=list(sheet._framed(title)))
                sheet.refresh()
    if not frame:
        return
    sheet.block(box["title"], box["refs"])
    sheet.refresh()
    box["block"] = box["title"]


_PLUG = re.compile(r"^(J|P|X|CN|TB|BT|K_?J)\d", re.I)


def _is_plug(lib: str, ref: str) -> bool:
    """Una bornera o una tira de pines: va tal cual en la hoja principal. El USB tiene circuito propio."""
    return "USB" not in lib.upper() and (lib.startswith("Connector") or bool(_PLUG.match(ref)))


def _one_sided(s: dict) -> bool:
    return len({wiring.outward(p["at"], s["body"]) for p in s["pins"]}) == 1


def _one_each(sheet: LiveSheet, boxes: list[dict]) -> list[dict]:
    """Lo que son solo conectores, uno por uno."""
    out, found = [], {s["ref"].lower(): s for s in sheet.state["symbols"]}
    for b in boxes:
        got = [found.get(r.lower()) for r in b["refs"]]
        b["plug"] = bool(b["part"]) or bool(got) and not b["block"] and all(
            s and _is_plug(s["lib"], s["ref"]) and _one_sided(s) for s in got)
        if not b["plug"] or len(got) < 2:
            out.append(b)
            continue
        for ref in b["refs"]:
            own = [s for s in b["signals"] if s["pin"].partition(".")[0].lower() == ref.lower()]
            out.append({**b, "title": f"{b['title']} {ref}", "refs": [ref], "signals": own})
        if left := [s["name"] for s in b["signals"] if not any(s in o["signals"] for o in out[-len(got):])]:
            raise SheetError(f"«{b['title']}» lleva varios conectores: di en pin de cuál es {', '.join(left)}.")
    return out


def _nets_of(state: dict, part: dict) -> dict[str, tuple[str, bool]]:
    """A qué va cada pin de un conector: (nombre, si es con su símbolo)."""
    gates = {cell(p["at"]): p["name"] for o in state["others"] if o["kind"] == "sheet" for p in o.get("pins", []) if p.get("at")}
    out = {}
    for p in part["pins"]:
        net = wiring.cluster_at(state, cell(p["at"]))
        rail = next((spots.net_name(o) for o, _q in net.pins if o["power"]), "")
        name = next((la["text"] for la in net.labels), "") or next((gates[c] for c in net.cells if c in gates), "")
        if name or rail:
            out[p["num"]] = (name or rail, not name)
    return out


def _lift(sheet: LiveSheet, b: dict) -> dict | None:
    """Un cuadro que solo tenía dentro un conector: se quita, y el conector vuelve a la hoja principal."""
    old = next((o for o in sheet.state["others"] if o["kind"] == "sheet" and o["text"].lower() == b["title"].lower()), None)
    if not old:
        return None
    sheet.open(b["title"])
    inside_ = [s for s in sheet.state["symbols"] if not s["power"]]
    if len(inside_) != 1 or not _is_plug(inside_[0]["lib"], inside_[0]["ref"]) or not _one_sided(inside_[0]) \
            or any(o["kind"] == "sheet" for o in sheet.state["others"]):
        sheet.open("/")
        return None
    part, nets = inside_[0], _nets_of(sheet.state, inside_[0])
    sheet.open("/")
    sheet.link.do("delete", ids=[old["id"]])
    sheet.refresh()
    fields = {k: v for k, v in part["fields"].items() if k not in ("Reference", "Value", "Footprint") and v}
    return {"lib": part["lib"], "ref": part["ref"], "value": part["value"],
            "footprint": part["fields"].get("Footprint", ""), "fields": fields, "nets": nets}


def _plug(sheet: LiveSheet, b: dict, k: int, first: bool) -> None:
    """Deja el conector solo, aparte y mirando a la placa, y apunta en `b` sus filas y sus señales."""
    want = dict(b["part"] or {})
    here = {s["ref"].lower(): s for s in sheet.state["symbols"] if not s["power"]}
    ref = (b["refs"] or [want.get("ref") or ""])[0]
    nets: dict[str, tuple[str, bool]] = {}
    part = here.get(ref.lower()) if ref else None
    if part is None and (was := b.pop("was", None) or _lift(sheet, b)):
        nets, want = was.pop("nets"), was
    aside = {"x": sheet.state["page"][0] + 50.8, "y": round(25.4 * (k + 1), 4)}
    if part is not None:
        if first:
            _pull_out(sheet, {**b, "refs": [part["ref"]]}, frame=False)
            part = sheet.symbols(part["ref"])[0]
        nets = _nets_of(sheet.state, part)
        gone: set[str] = set()
        for p in part["pins"]:
            net = wiring.cluster_at(sheet.state, cell(p["at"]))
            gone |= {i["id"] for i in (*net.wires, *net.labels)} | {o["id"] for o, _q in net.pins if o["power"]}
        if gone:
            sheet.link.do("delete", ids=sorted(gone))
    else:
        if not want.get("lib"):
            raise SheetError(f"A «{b['title']}» le falta part con lib (p. ej. Connector:Screw_Terminal_01x02), ref y value.")
        if any(o["kind"] == "sheet" and o["text"].lower() == b["title"].lower() for o in sheet.state["others"]):
            raise SheetError(f"El cuadro «{b['title']}» ya existe y tiene su propio circuito: déjalo como cuadro.")
        part = sheet._new(want["lib"], aside["x"], aside["y"], {k2: v for k2, v in want.items() if k2 in ("ref", "value", "footprint", "fields") and v})
        if not _one_sided(part):
            sheet.link.do("delete", ids=[part["id"]])
            raise SheetError(f"{want['lib']} tiene pines a los dos lados: usa uno de una fila, o ponlo en un cuadro.")
    nums = {q for p in part["pins"] for q in (p["num"], p["name"]) if q}
    for s in b["signals"]:
        pin = s["pin"].rpartition(".")[2]
        if pin and pin not in nums:
            raise SheetError(f"{part['ref']} no tiene el pin {pin}. Tiene: {', '.join(p['num'] for p in part['pins'])}.")
        if pin:
            num = next(p["num"] for p in part["pins"] if pin in (p["num"], p["name"]))
            nets[num] = s["name"], spots.is_ground(s["name"])
    free = [p["num"] for p in part["pins"] if p["num"] not in nets]
    for s in b["signals"]:
        if s["name"] not in {n for n, _r in nets.values()}:
            if len(free) != 1:
                raise SheetError(f"Di en pin a qué pin de {part['ref']} va {s['name']}.")
            nets[free.pop()] = s["name"], False
    ways = {s["name"]: s["way"] for s in b["signals"]}
    b.update(id=part["id"], ref=part["ref"], aside=aside, nets=nets)
    b["signals"] = [{"name": n, "way": ways.get(n, "")} for n, rail in nets.values() if not rail]
    b["rails"] = {num: n for num, (n, rail) in nets.items() if rail}
    ys = [p["at"][1] for p in part["pins"]]
    xs = [p["at"][0] for p in part["pins"]]
    b["rows"] = round(max(max(ys) - min(ys), max(xs) - min(xs)) / P) + 1
    b["long"] = max(lettering.wide(part["ref"]), lettering.wide(part["value"])) + 4 * P
    sheet.refresh()


def _face(sheet: LiveSheet, b: dict, side: str) -> None:
    """Gira el conector para que mire a la placa, con la masa abajo si puede ser y el pin 1 arriba."""
    way = (1, 0) if side == "left" else (-1, 0)
    best = None
    tries = [(rot, mirror) for rot in (0, 180, 90, 270) for mirror in ("", "x")]
    for rot, mirror in tries:
        done = sheet.link.do("edit", id=b["id"], rot=rot, **b["aside"], **({"mirror": mirror} if mirror else {}))
        pins = sorted(done["pins"], key=lambda p: p["at"][1])
        if {wiring.outward(p["at"], done["body"]) for p in pins} != {way} or len({p["at"][1] for p in pins}) < len(pins):
            continue
        ground = [spots.is_ground(b["rails"].get(p["num"], "")) for p in pins]
        order = [(len(p["num"]), p["num"]) for p in pins]
        bad = 10 * sum(g and not all(ground[i:]) for i, g in enumerate(ground)) + sum(a > c for a, c in zip(order, order[1:]))
        if best is None or bad < best[0]:
            best = bad, rot, mirror
        if not bad:
            break
    if best is None:
        raise SheetError(f"{b['ref']} no tiene todos los pines a un lado: ponlo dentro de un cuadro, con block.")
    if best[0]:
        done = sheet.link.do("edit", id=b["id"], rot=best[1], **b["aside"], **({"mirror": best[2]} if best[2] else {}))
    top = min(p["at"][1] for p in done["pins"])
    row = {p["num"]: round((p["at"][1] - top) / P) + 1 for p in done["pins"]}
    names_at = {n: row[num] for num, (n, rail) in b["nets"].items() if not rail}
    b["signals"] = sorted(({**s, "row": names_at[s["name"]]} for s in b["signals"]), key=lambda s: s["row"])
    b["side"] = side


def _put_plug(sheet: LiveSheet, one: dict, x0: float, y0: float) -> None:
    """El conector en su sitio, con las letras hacia fuera y su masa debajo."""
    b, left = one["box"], one["side"] == "left"
    s = next(o for o in sheet.state["symbols"] if o["id"] == b["id"])
    top = min(s["pins"], key=lambda p: p["at"][1])["at"]
    done = sheet.link.do("edit", id=b["id"], x=round(s["at"][0] + x0 + one["x"] - top[0], 4), y=round(s["at"][1] + y0 + one["y"] - top[1], 4))
    done = sheet.link.do("edit", id=b["id"], names=lettering.order(lettering.beside(done, "left" if left else "right"), lettering.SMALL))
    sheet.link.ours[b["id"]] = tuple(done["at"])
    sheet.link.named[b["id"]] = lettering.mark(done)
    low = max(p["at"][1] for p in done["pins"])
    sheet.refresh()
    for p in done["pins"]:
        if (rail := b["rails"].get(p["num"])) and p["at"][1] == low and spots.is_ground(rail):
            x, y = p["at"]
            to = round(x + (P if left else -P), 4), round(y + P, 4)
            sheet.link.do("wire", points=[(x, y), (to[0], y), to])
            gnd = sheet.link.do("symbol", lib=f"power:{rail}", x=to[0], y=to[1])
            sheet.link.ours[gnd["id"]] = tuple(gnd["at"])
        elif rail and spots.is_ground(rail):        # entre otros pines: acostada en la punta de su cable
            x, y = p["at"]
            to = round(x + (P if left else -P), 4), y
            sheet.link.do("wire", points=[(x, y), to])
            gnd = sheet.link.do("symbol", lib=f"power:{rail}", x=to[0], y=to[1])
            for rot in (90, 270):
                if gnd["pins"] and wiring.outward(gnd["pins"][0]["at"], gnd["body"]) != ((-1, 0) if left else (1, 0)):
                    gnd = sheet.link.do("edit", id=gnd["id"], rot=rot)
            sheet.link.ours[gnd["id"]] = tuple(gnd["at"])


def build(sheet: LiveSheet, outside: list[dict]) -> dict[str, Any]:
    """Monta la hoja principal, o la rehace con los cuadros nuevos sin tocar lo de dentro."""
    if sheet.state["sheet"] != "/":
        sheet.open("/")
    state = sheet.state
    boxes, notes = _ask(outside)
    boxes = _one_each(sheet, boxes)
    here = {o["text"].lower(): o for o in state["others"] if o["kind"] == "sheet"}
    lost = [o["text"] for k, o in here.items() if k not in {MAIN.lower(), *(b["title"].lower() for b in boxes)}]
    if lost:
        raise SheetError("En la hoja principal ya están estos cuadros y no los nombraste: " + ", ".join(lost)
                         + ". Inclúyelos en outside con el mismo title.")
    first = MAIN.lower() not in here
    known = {r.lower() for b in boxes if b["plug"] for r in (*b["refs"], str((b["part"] or {}).get("ref") or ""))}
    parts = [s["ref"] for s in state["symbols"] if not s["power"] and s["ref"].lower() not in known]
    take: dict[str, list[str]] = {}
    if parts and not first:
        raise SheetError("En la hoja principal hay piezas que no nombraste (" + ", ".join(parts[:12]) + "). Si son "
                         "conectores, inclúyelos en outside con refs; si no, bórralas y dibújalas dentro de "
                         f"«{MAIN}» o de su cuadro.")
    for k, b in enumerate(boxes):
        if not b["plug"] and not first and b["title"].lower() in here and not b["block"] and b["refs"]:
            b["was"] = _lift(sheet, b)          # un conector que se quedó dentro de un cuadro
            b["plug"] = bool(b["was"])
        if b["plug"]:
            _plug(sheet, b, k, first)
    if first:
        for b in boxes:
            if b["refs"] and not b["plug"]:
                _pull_out(sheet, b)
        state = sheet.state
        take = _split(sheet, boxes, notes)
        taken = [b["title"] for b in boxes if b["title"].lower() in here and b["title"] in take]
        if taken:
            raise SheetError(f"El cuadro «{taken[0]}» ya existe y tiene su propio dibujo.")
    else:
        plugs = {b.get("id") for b in boxes}
        state = sheet.state
        old = [i["id"] for key in ("wires", "labels", "junctions", "symbols") for i in state[key] if i["id"] not in plugs]
        if old:
            sheet.link.do("delete", ids=old)
    for col, side in zip(_sides(boxes), ("left", "right")):
        for b in col:
            if b["plug"]:
                _face(sheet, b, side)
            b["side"] = side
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
    for one in plan["parts"]:
        _put_plug(sheet, one, x0, y0)
    for a, b in plan["wires"]:
        sheet.link.do("wire", points=[(round(x0 + x, 4), round(y0 + y, 4)) for x, y in (a, b)])
        sheet._pause()
    sheet.refresh()
    for one in plan["parts"]:           # lo que no es masa de abajo: 3V3 de un sensor, una masa en medio
        for num, rail in one["box"]["rails"].items():
            sheet.power(rail, f"{one['box']['ref']}.{num}")
    sheet.show((x0 - 5, y0 - 8, x0 + plan["size"][0] + 5, y0 + plan["size"][1] + 5))
    out: dict[str, Any] = {
        "sheets": {s["name"]: [p["name"] for p in s["pins"]] for s in plan["sheets"]},
        "page": page, "conectores": {one["box"]["title"]: one["box"]["ref"] for one in plan["parts"]},
        "next": f"Dibuja dentro de cada cuadro: sch_draw con el paso open y su title, y en cada hoja una "
                "etiqueta kind hier por cada uno de sus pines, con el mismo nombre. Los conectores ya están "
                "puestos y unidos en la hoja principal, que no lleva nada más."}
    if notes:
        out["notes"] = notes
    return out


STUB = 2 * P        # cable de cada pin de un cuadro interior hasta su nombre


def _box_in(b: dict) -> dict[str, Any]:
    """Medidas de un cuadro interior con la esquina en (0, 0): lo que sale, a la derecha."""
    sides = {"left": [s for s in b["signals"] if s["way"] != "sale"], "right": [s for s in b["signals"] if s["way"] == "sale"]}
    if not sides["right"] and len(sides["left"]) > 6:
        half = (len(sides["left"]) + 1) // 2
        sides = {"left": sides["left"][:half], "right": sides["left"][half:]}
    names = {k: [s["name"] for s in v] for k, v in sides.items()}
    w = _up(max(_wide(names["left"]) + _wide(names["right"]) + P, len(b["title"]) * CHAR + 1, 6 * P))
    h = (max(map(len, sides.values()), default=0) + 1) * P
    pins = [{"name": s["name"], "side": side, "y": i * P, "type": _TYPES.get(s["way"], ("", "passive"))[0]}
            for side, row in sides.items() for i, s in enumerate(row, start=1)]
    # Dentro de la placa, «entra» y «sale» se miran desde el propio cuadro.
    pad = {k: STUB + _wide(v) + 1 if v else 2.0 for k, v in names.items()}
    return {"w": w, "h": max(h, 2 * P), "pins": pins, "room": (-pad["left"], -4.0, w + pad["right"], max(h, 2 * P) + 2)}


def inside(sheet: LiveSheet, boxes: list[dict]) -> dict[str, Any]:
    """Pone dentro de «Placa» un cuadro por función y se lleva a cada uno su marco. Las señales que
    van de uno a otro salen por un pin con su nombre; la alimentación va con su símbolo."""
    if sheet.state["sheet"].strip("/").lower() != MAIN.lower():
        sheet.open(MAIN)
    state = sheet.state
    here = {o["text"].lower(): o for o in state["others"] if o["kind"] == "sheet"}
    used = {n.strip("/").split("/")[-1].lower() for n in state.get("sheets", [])}
    asked, notes, frames = [], [], titles_of(state)
    for b in boxes:
        title = str(b.get("title") or "").strip()
        if not title or "/" in title or title.lower() in {MAIN.lower(), *(a["title"].lower() for a in asked)}:
            raise SheetError("Cada cuadro necesita un title corto, sin barras y sin repetir.")
        if title.lower() in here:
            notes.append(f"«{title}» ya estaba: lo dejé como está")
            continue
        if title.lower() in used:
            raise SheetError(f"Ya hay una hoja que se llama «{title}»: usa otro nombre.")
        signals: dict[str, dict] = {}
        for s in b.get("signals") or []:
            s = {"name": s} if isinstance(s, str) else s
            name = str(s.get("name") or "").strip()
            if name and not spots.is_rail(name):
                signals.setdefault(name, {"name": name, "way": str(s.get("way") or "")})
        block = str(b.get("block") or "").strip()
        ids: set[str] = set()
        if block:
            close = [t for t in frames if t.lower() == block.lower()] or [t for t in frames if block.lower() in t.lower()]
            if len(close) != 1:
                raise SheetError(f"No sé qué marco es «{block}». Los de la hoja son: "
                                 + (", ".join(f"«{t}»" for t in frames) or "ninguno") + ".")
            block, framed = close[0], sheet._framed(close[0])
            area = next(iter(framed.values()))
            for w in state["wires"]:
                ends = [_inside({"at": w[k]}, area) for k in "ab"]
                if ends[0] != ends[1]:
                    raise SheetError(f"Un cable sale del marco «{block}»: pon una etiqueta (label) a cada "
                                     "lado en vez de ese cable y vuelve a pedirlo.")
                ids |= {w["id"]} if all(ends) else set()
            ids |= {i["id"] for i in (*state["symbols"], *state["labels"], *state["junctions"], *state.get("extras", []),
                                      *(o for o in state["others"] if o["kind"] != "sheet")) if _inside(i, area)}
            ids |= set(framed)
        asked.append({"title": title, "signals": signals, "block": block, "ids": ids})
    if not asked:
        return {"notes": notes or ["no había cuadros nuevos que poner"]}
    owner = {i: a["title"] for a in asked for i in a["ids"]}
    ports = {p["name"]: p["type"] for p in state.get("ports", [])}
    where: dict[str, set[str]] = {}
    for la in state["labels"]:
        if la["kind"] != "global":
            where.setdefault(la["text"], set()).add(owner.get(la["id"], ""))
    for o in here.values():
        for p in o.get("pins", []):
            where.setdefault(p["name"], set()).add("")
    ways = {"input": "entra", "output": "sale", "bidirectional": "ambos"}
    for name, own in where.items():
        for a in asked:
            if a["title"] in own and (len(own) > 1 or name in ports) and name not in a["signals"]:
                a["signals"][name] = {"name": name, "way": ways.get(ports.get(name, ""), "")}
    refs = {s["id"]: s["ref"].lower() for s in state["symbols"]}
    hier = {la["text"] for la in state["labels"] if la["kind"] == "hier" and la["id"] not in owner}
    titles = dict(sheet.link.blocks)
    gone = set(owner)
    for a in asked:
        a["signals"] = list(a["signals"].values())
    asked.sort(key=lambda a: -len(a["signals"]))
    sizes = [_box_in(a) for a in asked]
    rest = [i for key in ("symbols", "wires", "labels", "others") for i in state[key] if i["id"] not in gone]
    if rest and not here and all(i.get("power", True) for i in rest) and not any(i["id"] not in gone and not i["power"] for i in state["symbols"]):
        # Sin piezas, lo que queda son marcos vacíos y nombres sueltos de lo que se fue.
        titled = {i for t in titles_of(state) for i in sheet._framed(t)}
        if all(i["id"] in titled or i.get("kind") not in ("text", "frame", "other") for i in rest):
            sheet.link.do("delete", ids=[i["id"] for i in rest])
            sheet.refresh()
            rest = []
    page, spots_at = ("", None) if rest else _shelves([z["room"] for z in sizes])
    for a, size, at_ in zip(asked, sizes, spots_at or [None] * len(asked)):
        x, y = at_ or _free_spot(sheet, size["room"], gone)
        done = sheet.link.do("sheet", timeout=60, name=a["title"], x=x, y=y, w=size["w"], h=size["h"], take=sorted(a["ids"]),
                             pins=[{**p, "y": round(y + p["y"], 4)} for p in size["pins"]])
        for old, new in (done.get("moved") or {}).items():
            if old in sheet.link.ours:
                sheet.link.ours[new] = sheet.link.ours.pop(old)
        gone -= a["ids"]
        mine = {refs[i] for i in a["ids"] if i in refs}
        went = {t: r for t, r in titles.items() if r and all(q.strip().lower() in mine for q in r)}
        sheet.refresh()
        path = f"{sheet.state['sheet'].rstrip('/')}/{a['title']}/"
        sheet.link.blocks_of(path).update(went)
        for t in went:
            sheet.link.blocks.pop(t, None)
        a["at"] = x, y
    if page:
        sheet.link.do("page", size=page)
        sheet.refresh()
    # Los nombres, cuando ya no queda debajo nada de lo que se fue.
    for a, size in zip(asked, sizes):
        x, y = a["at"]
        for p in size["pins"]:
            way = -1 if p["side"] == "left" else 1
            at = mm(cell((x if way < 0 else x + size["w"], y + p["y"])))
            end = round(at[0] + way * STUB, 4), at[1]
            sheet.link.do("wire", points=[at, end])
            kind = "hier" if p["name"] in ports and p["name"] not in hier else "local"
            if kind == "hier":
                hier.add(p["name"])
            done = sheet.link.do("label", x=end[0], y=end[1], text=p["name"], kind=kind, side=p["side"], size=spots.LETTERS)
            if done.get("id"):
                sheet.link.ours[done["id"]] = end
        sheet.refresh()
        sheet._pause()
    out: dict[str, Any] = {"sheets": {a["title"]: [s["name"] for s in a["signals"]] for a in asked},
                           "next": "Los cuadros vacíos se dibujan con sch_draw: open con su title y una etiqueta hier por cada pin."}
    if left := ports_left(sheet.state):
        out["faltan_etiquetas_hier"] = left
    if notes:
        out["notes"] = notes
    return out


def _shelves(rooms: list[Box]) -> tuple[str, list[tuple[float, float]] | None]:
    """Reparte los cuadros en filas, en la hoja más pequeña donde quepan, centrados y sin tocar el cajetín."""
    air = 2 * P
    for name, w, h in PAGES:
        best = None
        for wide in range(100, int(w - 2 * EDGE) + 1, 10):
            rows: list[list[int]] = []
            used = math.inf
            for i, r in enumerate(rooms):
                if used + r[2] - r[0] > wide:
                    rows.append([])
                    used = 0.0
                rows[-1].append(i)
                used += r[2] - r[0] + air
            spots_at, y, right = {}, 0.0, 0.0
            for row in rows:
                x, top = 0.0, min(rooms[i][1] for i in row)
                for i in row:
                    spots_at[i] = x - rooms[i][0], y - top
                    x += rooms[i][2] - rooms[i][0] + air
                right = max(right, x - air)
                y += max(rooms[i][3] for i in row) - top + air
            tall = y - air
            for up in ((h - tall) / 2, EDGE + 1):
                box = (w - right) / 2, up, (w + right) / 2, up + tall
                if spots.on_page(box, (w, h)) and not any(touch(box, t) for t in spots.title_block((w, h))):
                    # Filas parejas: ni una tira larga ni una torre.
                    cost = abs(right / w - tall / h)
                    if best is None or cost < best[0]:
                        best = cost, [(_up(box[0] + spots_at[i][0]), _up(box[1] + spots_at[i][1])) for i in range(len(rooms))]
                    break
        if best:
            return name, best[1]
    return "", None


def _free_spot(sheet: LiveSheet, room: Box, gone: set[str]) -> tuple[float, float]:
    """El primer hueco de la hoja, por filas, para algo que ocupa `room` alrededor de su esquina."""
    while True:
        state, step = sheet.state, 2 * P
        seen = spots.Occupied(state, gone)
        taken = [*seen.boxes, *seen.wires, *(o["box"] for o in state["others"] if o["kind"] == "frame" and o["id"] not in gone)]
        wide, tall = state["page"]
        y = _up(EDGE + 1 - room[1])
        while y + room[3] < tall - EDGE:
            x = _up(EDGE + 1 - room[0])
            while x + room[2] < wide - EDGE:
                area = x + room[0], y + room[1], x + room[2], y + room[3]
                if not any(touch(area, t) for t in taken):
                    return round(x, 4), round(y, 4)
                x += step
            y += step
        if not sheet.grow_page():
            raise SheetError("No caben más cuadros en la hoja.")


def titles_of(state: dict) -> dict[str, list[str]]:
    """Los marcos con título de la hoja y las piezas que hay dentro de cada uno."""
    out = {}
    for t in state["others"]:
        for f in state["others"]:
            if t["kind"] == "text" and f["kind"] == "frame" and t.get("text") \
                    and abs(f["box"][0] - t["box"][0]) < 4 and abs(f["box"][1] - t["box"][1]) < 4:
                out[t["text"]] = [s["ref"] for s in state["symbols"] if not s["power"] and _inside(s, f["box"])]
    return out


def empty_frames(state: dict) -> list[str]:
    """Marcos con título que ya no tienen nada dentro: el marco y su título."""
    out = []
    things = [*state["symbols"], *state["labels"], *(o for o in state["others"] if o["kind"] == "sheet")]
    for t in state["others"]:
        for f in state["others"]:
            if t["kind"] == "text" and f["kind"] == "frame" and t.get("text") \
                    and abs(f["box"][0] - t["box"][0]) < 4 and abs(f["box"][1] - t["box"][1]) < 4 \
                    and not any(_inside(i, f["box"]) for i in things) \
                    and not any(_inside({"at": w[k]}, f["box"]) for w in state["wires"] for k in "ab") \
                    and not any(o is not t and o is not f and _inside(o, f["box"]) for o in state["others"]):
                out += [t["id"], f["id"]]
    return out


def ports_left(state: dict) -> list[str]:
    """Pines del cuadro de esta hoja que aún no tienen dentro su etiqueta jerárquica unida a algo."""
    boxes = {cell(p["at"]) for o in state["others"] if o["kind"] == "sheet" for p in o.get("pins", []) if p.get("at")}
    done = {la["text"] for la in state["labels"] if la["kind"] == "hier"
            for net in [wiring.cluster_at(state, cell(la["at"]))] if net.pins or net.cells & boxes}
    return [p["name"] for p in state.get("ports", []) if p["name"] not in done]


def only_boxes(state: dict) -> bool:
    """Si la hoja abierta es la principal, que solo lleva cuadros."""
    return state["sheet"] == "/" and any(o["kind"] == "sheet" and o.get("text") == MAIN for o in state["others"])
