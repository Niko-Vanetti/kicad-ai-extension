# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""El espejo exacto de un dibujo y la comprobación, pin a pin, de que no invierte ninguna polaridad.

Un retoque de aquí dice antes de empezar qué pines tienen que quedar unidos. Al acabar se compara con lo que
de verdad hay en la hoja, y si un solo pin está en otra red se deshace entero."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import names, spots, wiring
from .link import EditorBusy, EditorError, EditorStopped, EditorTimeout
from .sheet import LiveSheet, SheetError, _touch, _union
from .wiring import GRID, cell, snap

Pin = tuple[str, str]               # id de la pieza y número de su patilla
POSES = [(rot, flip) for flip in ("", "y") for rot in (0, 90, 180, 270)]        # con «x» salen las mismas ocho
_PLAIN = re.compile(r"^Device:(R|C|L|Fuse|FerriteBead)(_Small)?(_US)?$")        # sin polaridad: se giran, no se espejan


def turn(rot: float, flip: str, v) -> tuple[float, float]:
    """Un punto del símbolo tal como se ve: primero el giro y después el espejo, como KiCad."""
    x, y = v
    for _ in range(round(rot / 90) % 4):
        x, y = y, -x
    return (x, -y) if flip == "x" else (-x, y) if flip == "y" else (x, y)


def _axes(rot: float, flip: str) -> tuple:
    return turn(rot, flip, (1, 0)), turn(rot, flip, (0, 1))


def flat(v, axis: str) -> tuple[float, float]:
    return (-v[0], v[1]) if axis == "y" else (v[0], -v[1])


def posed(s: dict, rot: int, flip: str, at=None) -> dict:
    """La misma pieza con otra orientación y en otro sitio, sin tocar la hoja."""
    a, b = _axes(s["rot"], s["mirror"])
    old, new = s["at"], s["at"] if at is None else at

    def go(p) -> list[float]:
        v = p[0] - old[0], p[1] - old[1]
        x, y = turn(rot, flip, (v[0] * a[0] + v[1] * a[1], v[0] * b[0] + v[1] * b[1]))
        return [round(new[0] + x, 4), round(new[1] + y, 4)]

    (x0, y0), (x1, y1) = go(s["body"][:2]), go(s["body"][2:])
    return {**s, "at": list(new), "rot": rot, "mirror": flip, "texts": [], "pins": [{**p, "at": go(p["at"])} for p in s["pins"]],
            "body": [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]}


def plain(s: dict) -> bool:
    return bool(_PLAIN.match(s["lib"])) and len(s["pins"]) == 2


def reflected(s: dict, axis: str) -> tuple[int, str]:
    """La orientación de una pieza vista en el espejo."""
    want = tuple(flat(v, axis) for v in _axes(s["rot"], s["mirror"]))
    if s["power"] or plain(s):
        # Un símbolo de alimentación o una resistencia dan lo mismo girados: así no queda nada del revés.
        spot = {p["num"]: flat((p["at"][0] - s["at"][0], p["at"][1] - s["at"][1]), axis) for p in s["pins"]}
        side = flat(((s["body"][0] + s["body"][2]) / 2 - s["at"][0], (s["body"][1] + s["body"][3]) / 2 - s["at"][1]), axis)
        for rot in (0, 90, 180, 270):
            t = posed(s, rot, "", (0, 0))
            middle = (t["body"][0] + t["body"][2]) / 2, (t["body"][1] + t["body"][3]) / 2
            if all(_near(p["at"], spot[p["num"]]) for p in t["pins"]) and _near(middle, side, 0.7):
                return rot, ""
    return next(p for p in POSES if _axes(*p) == want)


def _near(a, b, by: float = 0.02) -> bool:
    return abs(a[0] - b[0]) < by and abs(a[1] - b[1]) < by


@dataclass
class Plan:
    """Un dibujo entero por hacer, en mm."""
    poses: dict[str, dict] = field(default_factory=dict)                # id -> la pieza ya colocada
    spots: dict[str, names.Names] = field(default_factory=dict)         # id -> dónde van sus letras
    wires: list[tuple] = field(default_factory=list)
    powers: list[dict] = field(default_factory=list)                    # lib, value, at, rot
    labels: list[dict] = field(default_factory=list)                    # text, kind, at, side
    hang: list[tuple[str, str]] = field(default_factory=list)           # alimentación y pin del que cuelga
    tags: list[tuple[str, str, str]] = field(default_factory=list)      # pin, nombre y tipo de etiqueta
    route: list[tuple[str, str]] = field(default_factory=list)          # pines que une el buscador de caminos
    sweep: set[str] = field(default_factory=set)                        # lo de otra red que quedaría debajo
    nets: list[tuple[set[Pin], set[str]]] = field(default_factory=list)     # lo que cada red une, y sus nombres


def named(state: dict, key: tuple) -> str:
    """Un pin como lo lee una persona: «D2.K»."""
    if key[0] != "pin":
        return key[1]
    s = next((s for s in state["symbols"] if s["id"] == key[1]), None)
    p = next((p for p in s["pins"] if p["num"] == key[2]), None) if s else None
    return f"{s['ref']}.{p['name'] if p['name'] not in ('', '~') else p['num']}" if p else str(key[1:])


def expected(state: dict, nets: list[tuple[set[Pin], set[str]]]) -> set[frozenset]:
    """Cómo tienen que quedar unidos todos los pines de la hoja: lo que ya lo estaba más lo que añade el plan.

    Si el plan juntaría dos redes suyas o dos nombres distintos, hay una patilla cambiada: no se dibuja."""
    parent: dict = {}

    def root(k):
        parent.setdefault(k, k)
        while parent[k] != k:
            k = parent[k]
        return k

    before = LiveSheet.pins_joined(state)
    for g in before:
        first, *rest = g
        for k in rest or [first]:
            parent[root(k)] = root(first)
    together = {frozenset(k for k in g if k[0] == "red") for g in before}
    for pins, words in nets:
        keys = [("pin", *p) for p in sorted(pins)] + [("red", w) for w in sorted(words)]
        for k in keys[1:]:
            parent[root(k)] = root(keys[0])
    seen: dict = {}
    for pins, words in nets:
        here = root(("pin", *min(pins)))
        if here in seen and not words & seen[here][1]:
            bad = next((p for p in sorted(pins) for g in before if ("pin", *p) in g
                        and any(("pin", *q) in g for q in seen[here][0])), None)
            other = sorted(named(state, k) for g in before if bad and ("pin", *bad) in g for k in g if k != ("pin", *bad))[:3]
            raise SheetError(f"{named(state, ('pin', *bad))} está unido a {', '.join(other)}, y aquí le toca otra red: polaridad o patillas cambiadas. "
                             "No dibujé nada: revisa esa pieza o el papel que le diste." if bad else
                             "Dos redes distintas quedarían unidas: no dibujé nada. Revisa los papeles y los nombres.")
        seen[here] = (seen[here][0] | pins, seen[here][1] | words) if here in seen else (set(pins), set(words))
    groups: dict = {}
    for k in list(parent):
        groups.setdefault(root(k), set()).add(k)
    for g in groups.values():
        words = {k for k in g if k[0] == "red"}
        if len(words) > 1 and not any(words <= t for t in together):
            raise SheetError(f"Eso uniría {' con '.join(sorted(w[1] for w in words))}: no dibujé nada. Revisa los nombres y las patillas.")
    return {frozenset(g) for g in groups.values() if any(k[0] == "pin" for k in g)}


def wrong(state: dict, want: set[frozenset], ids: set[str]) -> str:
    """El primer pin que no quedó en su red, por el dibujo o por lo que dice KiCad. Vacío: todo está bien."""
    now = LiveSheet.pins_joined(state)
    if now != want:
        for g in sorted(want - now, key=len, reverse=True):
            for k in sorted(g):
                here = next((n for n in now if k in n), frozenset())
                if here != g:
                    what = [named(state, q) for q in sorted(here ^ g)][:3]
                    return f"{named(state, k)} no coincide en {', '.join(what)}"
        return "hay uniones de más"
    # La segunda opinión: el nombre de red que KiCad da a cada patilla.
    net = {("pin", s["id"], p["num"]): p["net"] for s in state["symbols"] for p in s["pins"] if p.get("net")}
    owner: dict[str, frozenset] = {}
    for g in want:
        if not any(k[0] == "pin" and k[1] in ids for k in g):
            continue
        has = {net[k] for k in g if k in net}
        if len(has) > 1:
            return "KiCad separa " + ", ".join(sorted(named(state, k) for k in g if k[0] == "pin")[:4])
        for name in has:
            if owner.setdefault(name, g) != g:
                return f"KiCad junta en {name} dos redes distintas"
    return ""


def loosen(sheet: LiveSheet, ids: set[str]) -> None:
    """Suelta unas piezas: quita los cables que solo eran suyos y deja entera la red de las demás."""
    gone: set[str] = set()
    shared: list[tuple[str, str]] = []
    for s in [s for s in sheet.state["symbols"] if s["id"] in ids]:
        for p in s["pins"]:
            net = wiring.cluster_at(sheet.state, cell(p["at"]))
            if net.ports or any(o["id"] not in ids and not o["power"] for o, _p in net.pins):
                shared.append((s["id"], p["num"]))
            else:
                gone |= {i["id"] for i in (*net.wires, *net.labels, *(o for o, _p in net.pins if o["power"]))}
    if gone:
        sheet.link.do("delete", ids=sorted(gone))
        sheet.refresh()
    for key, num in shared:
        s = next(s for s in sheet.state["symbols"] if s["id"] == key)
        sheet._release(s, next(p for p in s["pins"] if p["num"] == num), touching=True)


def _finish(sheet: LiveSheet, want: set[frozenset], ids: set[str]) -> None:
    """Une con un cable lo que aún falte: la red que sigue en una pieza de fuera."""
    for g in sorted(want, key=lambda g: sorted(g)):
        if not any(k[0] == "pin" and k[1] in ids for k in g):
            continue
        for _ in range(len(g)):
            parts = [n & g for n in LiveSheet.pins_joined(sheet.state) if n & g]
            pins = [sorted(k for k in n if k[0] == "pin") for n in parts]
            if len(parts) < 2:
                break
            at = {(s["id"], p["num"]): (s, p) for s in sheet.state["symbols"] for p in s["pins"]}
            _far, a, b = min((abs(at[a[1:]][1]["at"][0] - at[b[1:]][1]["at"][0]) + abs(at[a[1:]][1]["at"][1] - at[b[1:]][1]["at"][1]), a, b)
                             for i, one in enumerate(pins) for other in pins[i + 1:] for a in one for b in other)
            sheet._join(*(f"{at[k[1:]][0]['ref']}.{k[2]}" for k in (a, b)))


def commit(sheet: LiveSheet, plan: Plan, start: dict) -> None:
    """Dibuja el plan y comprueba cada pin. `start`: la hoja a la que se vuelve si algo no coincide."""
    ours, tags = dict(sheet.link.ours), dict(sheet.link.named)
    ids = {i for pins, _w in plan.nets for i, _n in pins} | set(plan.poses)
    try:
        want = expected(sheet.state, plan.nets)
        if plan.sweep:
            sheet.link.do("delete", ids=sorted(plan.sweep))
            sheet.refresh()
        loosen(sheet, set(plan.poses))
        link = sheet.link
        for key, s in plan.poses.items():
            done = link.do("edit", id=key, x=s["at"][0], y=s["at"][1], rot=s["rot"], **({"mirror": s["mirror"]} if s["mirror"] else {}))
            if key in plan.spots:
                done = link.do("edit", id=key, names=names.order(plan.spots[key], names.SMALL))
            link.ours[key] = tuple(done["at"])
            link.named[key] = names.mark(done)
            sheet._pause(0.5)
        for a, b in plan.wires:
            link.do("wire", points=[tuple(a), tuple(b)])
        for o in plan.powers:
            done = _rail(sheet, o)
            if spot := names.best({**sheet.state, "symbols": []}, done):
                done = link.do("edit", id=done["id"], names=names.order(*spot[:2]))
            link.ours[done["id"]] = tuple(done["at"])
        for la in plan.labels:
            done = link.do("label", x=la["at"][0], y=la["at"][1], text=la["text"], kind=la["kind"], side=la["side"], size=names.SMALL)
            if done.get("id"):
                link.ours[done["id"]] = tuple(la["at"])
        sheet.refresh()
        for key in plan.poses.keys() - plan.spots.keys():
            s = next(s for s in sheet.state["symbols"] if s["id"] == key)
            if spot := names.best(sheet.state, s):
                s["texts"] = link.do("edit", id=key, names=names.order(*spot[:2]))["texts"]
                link.named[key] = names.mark(s)
        for name, pin in plan.hang:
            sheet.power(name, pin)
        for pin, text, kind in plan.tags:
            sheet.power(text, pin) if spots.is_rail(text) else sheet.label(pin, text, kind)
        for a, b in plan.route:
            sheet._join(a, b)
        _finish(sheet, want, ids)
        sheet.refresh()
        if bad := wrong(sheet.state, want, ids):
            raise SheetError(f"Al comprobar los pines, {bad}. Lo deshice entero para no dejar nada mal conectado.")
    except (EditorBusy, EditorStopped):
        raise                               # la persona paró o usa el editor: ahora no se le puede tocar la hoja
    except (SheetError, EditorError):
        sheet.roll_back(start, ours, tags)
        raise
    sheet.show(spots.grow(_union([spots.room(s) for s in sheet.state["symbols"] if s["id"] in ids]), 5))
    sheet._pause()


def _rail(sheet: LiveSheet, o: dict) -> dict:
    """El símbolo de una alimentación. Si no hay uno con ese nombre (+8V4), el de VCC con ese valor: manda el valor."""
    order = {"x": o["at"][0], "y": o["at"][1], **({"rot": o["rot"]} if o.get("rot") else {})}
    try:
        return sheet.link.do("symbol", lib=o["lib"], **order, **({"value": o["value"]} if o.get("value") else {}))
    except (EditorBusy, EditorStopped, EditorTimeout):
        raise
    except EditorError:
        return sheet.link.do("symbol", lib="power:GND" if spots.is_ground(o["value"]) else "power:VCC", **order, value=o["value"])


def create(sheet: LiveSheet, part: dict, n: int) -> dict:
    """Una pieza nueva, aparte de la hoja hasta saber dónde va."""
    order = {k: part[k] for k in ("ref", "value", "unit", "footprint", "fields") if part.get(k) not in (None, "")}
    done = sheet._new(part["lib"], sheet.state["page"][0] + 25 + 25 * (n % 8), 30 + 30 * (n // 8), order)
    if part.get("ref") and done["ref"] != part["ref"]:
        raise SheetError(f"{part['ref']} ya existe en otra parte del esquema: usa otra referencia.")
    sheet.link.ours[done["id"]] = tuple(done["at"])
    return done


def single(sheet: LiveSheet, ref: str) -> dict:
    [s, *more] = sheet.symbols(ref)
    if more:
        raise SheetError(f"{ref} tiene varias unidades en esta hoja: esto no la coloca bien. Muévela con move.")
    return s


def match(a: dict, b: dict) -> dict[str, str]:
    """Qué patilla de la gemela es cada una de la pieza: por número y nombre, o solo por nombre si están numeradas de otra forma."""
    pa, pb = ({p["num"]: p["name"].strip("~").upper() for p in s["pins"]} for s in (a, b))
    if pa == pb:
        return {n: n for n in pa}
    if all(pa.values()) and sorted(pa.values()) == sorted(pb.values()) and len(set(pa.values())) == len(pa):
        back = {name: n for n, name in pb.items()}
        return {n: back[name] for n, name in pa.items()}
    raise SheetError(f"{a['ref']} y {b['ref']} no tienen las mismas patillas: no pueden ser gemelas.")


def mirror(sheet: LiveSheet, refs: list[str], axis: str = "y", twins: dict[str, str] | None = None,
           words: dict[str, str] | None = None, at: float | None = None) -> dict:
    """Refleja unas piezas con sus cables. `axis` como en KiCad: «y» cambia izquierda por derecha, «x» arriba por abajo.

    Con `twins` (pieza -> gemela, ya puesta o por crear) el original se queda y su espejo se dibuja al lado; sin él,
    las piezas se reflejan en su sitio. `words` dice cómo se llama en el espejo cada red con nombre."""
    if axis not in ("x", "y"):
        raise SheetError("El eje del espejo es «y» (izquierda y derecha) o «x» (arriba y abajo).")
    start = sheet.refresh()
    k = 0 if axis == "y" else 1
    model = [single(sheet, r) for r in dict.fromkeys(refs)]
    mine = {s["id"] for s in model}
    group, _leaves = sheet._group([s["ref"] for s in model])
    box = sheet._extent(group)
    if axis == "x":
        rails = {spots.is_ground(spots.net_name(s)) for o in model for p in o["pins"]
                 for s, _q in wiring.cluster_at(start, cell(p["at"])).pins if s["power"]}
        if len(rails) > 1:
            raise SheetError("Con el eje x la masa quedaría arriba y la alimentación abajo: usa el eje y, que cambia izquierda por derecha.")
    given = {a.lower(): b for a, b in (twins or {}).items()}
    words = {a.lower(): b for a, b in (words or {}).items()}
    if unknown := given.keys() - {s["ref"].lower() for s in model}:
        raise SheetError(f"En el mapa hay piezas que no están en refs: {', '.join(sorted(unknown))}.")
    if len({b.lower() for b in given.values()}) < len(given) or {b.lower() for b in given.values()} & {s["ref"].lower() for s in model}:
        raise SheetError("Cada pieza necesita su propia gemela, distinta de las originales.")
    ours, tags = dict(sheet.link.ours), dict(sheet.link.named)
    fresh: list[str] = []
    try:
        twin: dict[str, dict] = {}
        for n, s in enumerate(model):
            if twins is None:
                twin[s["id"]] = s
                continue
            ref = given.get(s["ref"].lower(), "")
            if ref and any(o["ref"].lower() == ref.lower() for o in start["symbols"]):
                twin[s["id"]] = single(sheet, ref)
            else:
                skip = ("Reference", "Value", "Footprint", "Datasheet", "Description")
                twin[s["id"]] = create(sheet, {"lib": s["lib"], "ref": ref, "value": s["value"], "footprint": s["fields"].get("Footprint"),
                                               "fields": {a: b for a, b in s["fields"].items() if a not in skip and b}, "unit": s.get("unit")}, n)
                fresh.append(twin[s["id"]]["ref"])
        if fresh:
            sheet.refresh()
        pins = {s["id"]: match(s, twin[s["id"]]) for s in model}
        # Qué une cada red del original y cómo se llama la del espejo.
        plan, open_, seen = Plan(), [], set()
        inside_wires, inside_labels, powers = [], [], []
        held = {s["id"]: s for s in twin.values()}
        for s in model:
            for p in s["pins"]:
                net = wiring.cluster_at(start, cell(p["at"]))
                if (s["id"], p["num"]) in seen:
                    continue
                here = {(o["id"], q["num"]) for o, q in net.pins if o["id"] in mine}
                seen |= here
                out = [(o, q) for o, q in net.pins if not o["power"] and o["id"] not in mine]
                rails = {spots.net_name(o) for o, _q in net.pins if o["power"]}
                texts = {la["text"] for la in net.labels}
                there = {(twin[i]["id"], pins[i][num]) for i, num in here}
                if twins is None:
                    plan.nets.append((here, rails | texts))
                    new_words = {t: t for t in texts}
                else:
                    known = {la["text"] for i, num in there for q in held[i]["pins"] if q["num"] == num
                             for la in wiring.cluster_at(start, cell(q["at"])).labels}
                    new_words = {t: words.get(t.lower()) or (t if spots.is_rail(t) or t in known else next(iter(sorted(known)), "")) for t in texts}
                    if lost := [t for t, w in new_words.items() if not w]:
                        raise SheetError(f"Di en nets cómo se llama {lost[0]} en el espejo, o repite el mismo nombre si es la misma red.")
                    plan.nets += [(here, rails | texts), (there, rails | set(new_words.values()))]
                    common = any((o["id"], q["num"]) in there for o, q in out)
                    if common:
                        plan.nets[-1] = there | here, plan.nets[-1][1] | plan.nets[-2][1]
                        plan.nets.pop(-2)
                    elif out and not rails and not texts:
                        open_ += [named(sheet.state, ("pin", *t)) for t in sorted(there) if held[t[0]]["ref"] in fresh][:1]
                if out or net.ports:
                    if twins is None:               # lo que esa red tiene donde caerá el espejo se vuelve a tender
                        first = "{}.{}".format(s["ref"], p["num"])
                        plan.sweep |= {w["id"] for w in net.wires if _touch(spots.line(w["a"], w["b"]), box)}
                        inside = [la for la in net.labels if _touch((*la["at"], *la["at"]), box)]
                        rail = [o for o, _q in net.pins if o["power"] and _touch(o["body"], box)]
                        plan.sweep |= {o["id"] for o in (*inside, *rail)}
                        plan.tags += [(first, text, kind) for text, kind in sorted({(la["text"], la["kind"]) for la in inside})]
                        if axis == "y":
                            plan.hang += [(o["lib"] if o["lib"].split(":")[-1] in rails else spots.net_name(o), first) for o in rail[:1]]
                    if axis == "y" or not rails:
                        continue
                if rails and axis == "x":           # la masa sigue abajo: se vuelve a colgar de su pin
                    lib = next(o["lib"] for o, _q in net.pins if o["power"])
                    plan.hang += [(lib if lib.split(":")[-1] in rails else next(iter(rails)), f"{twin[i]['ref']}.{pins[i][num]}") for i, num in sorted(here)]
                    continue
                inside_wires += net.wires
                inside_labels += [(la, new_words[la["text"]]) for la in net.labels]
                powers += [o for o, _q in net.pins if o["power"]]
        near = spots.Occupied(start, {i for bag in group.values() for i in bag} | {s["id"] for s in twin.values()})
        line = _axis_at(sheet, box, k, near, at, twins is None)

        def go(p) -> list[float]:
            q = list(p)
            q[k] = round(2 * line - q[k], 4)
            return q

        sides = {"left": "right", "right": "left"} if axis == "y" else {"up": "down", "down": "up"}
        for s in model:
            t = twin[s["id"]]
            rot, flip = reflected(s, axis)
            spot = {pins[s["id"]][p["num"]]: go(p["at"]) for p in s["pins"]}
            for r, f in [(rot, flip), *POSES]:
                new = posed(t, r, f, go(s["at"]))
                if all(_near(p["at"], spot[p["num"]]) for p in new["pins"]):
                    break
            else:
                raise SheetError(f"El símbolo de {t['ref']} no es como el de {s['ref']}: sus patillas no caen en el mismo sitio.")
            plan.poses[t["id"]] = new
            if axis == "y" and len(s["texts"]) == 2:
                plan.spots[t["id"]] = _letters(s, go)
        plan.wires = [(go(w["a"]), go(w["b"])) for w in {w["id"]: w for w in inside_wires}.values()]
        for o in {o["id"]: o for o in powers}.values():
            plan.powers.append({"lib": o["lib"], "at": go(o["at"]), "rot": reflected(o, axis)[0],
                                "value": o["value"] if o["value"] != o["lib"].split(":")[-1] else ""})
        for la, text in inside_labels:
            side = la.get("side", "right")
            plan.labels.append({"text": text, "kind": la["kind"], "at": go(la["at"]), "side": sides.get(side, side)})
    except Exception:
        if fresh:
            sheet.roll_back(start, ours, tags)
        raise
    commit(sheet, plan, start)
    refs_ = [s["ref"] for s in model] + ([t["ref"] for t in twin.values()] if twins is not None else [])
    sheet.link.figures.append({r.lower() for r in refs_})
    sheet.refresh()
    return {"refs": [twin[s["id"]]["ref"] for s in model], "axis": line, "open": open_}


def _letters(s: dict, go) -> names.Names:
    """Las letras de la gemela, donde caen en el espejo."""
    out: names.Names = {}
    b = s["body"]
    for key, t in zip(("Reference", "Value"), s["texts"]):
        y = (t[1] + t[3]) / 2
        if t[0] >= (b[0] + b[2]) / 2:
            out[key] = (*go((t[0], y)), "right")
        elif t[2] <= (b[0] + b[2]) / 2:
            out[key] = (*go((t[2], y)), "left")
        else:
            out[key] = (*go(((t[0] + t[2]) / 2, y)), "center")
    return out


def _axis_at(sheet: LiveSheet, box, k: int, near: spots.Occupied, at: float | None, in_place: bool) -> float:
    """Por dónde pasa el espejo: donde lo piden, o el sitio más cercano en el que la copia no pisa nada."""
    middle = snap((box[k] + box[k + 2]) / 2)
    if in_place:
        return snap(at) if at is not None else middle

    def copy(line: float) -> tuple:
        b = list(box)
        b[k], b[k + 2] = 2 * line - box[k + 2], 2 * line - box[k]
        return tuple(b)

    def fits(line: float) -> bool:
        b = copy(line)
        return spots.on_page(b, sheet.state["page"]) and not any(_touch(b, o) for o in (*near.boxes, *near.wires))

    if at is not None:
        if _touch(copy(snap(at)), box):
            raise SheetError(f"Con el espejo en {at:g} la copia cae encima del original: aléjalo.")
        if not fits(snap(at)):
            raise SheetError(f"Con el espejo en {at:g} la copia pisa otra cosa o se sale de la hoja: pon otro sitio o quita x para que lo busque yo.")
        return snap(at)
    first, last = snap(box[k + 2] + 1.5 * GRID), snap(box[k] - 1.5 * GRID)
    line = next((v for n in range(60) for v in (first + n * GRID, last - n * GRID) if fits(v)), None)
    if line is None:
        raise SheetError("El espejo no cabe al lado: aparta lo que estorba o cambia el tamaño de la hoja con page.")
    return round(line, 4)


# ---- dibujos que el ordenador automático respeta ----

def keep(state: dict, figures: list[set[str]]) -> set[str]:
    """Las piezas de una figura o de un espejo ya dibujado: nadie las recoloca por separado."""
    known = {r for f in figures for r in f}
    out = {s["id"] for s in state["symbols"] if not s["power"] and s["ref"].lower() in known}
    parts = [s for s in state["symbols"] if not s["power"]]
    kinds: dict[str, list[dict]] = {}
    for s in parts:
        if 3 <= len(s["pins"]) <= 8:
            kinds.setdefault(s["lib"], []).append(s)
    lines = set()
    for some in kinds.values():
        for i, a in enumerate(some):
            for b in some[i + 1:]:
                for k, axis in ((0, "y"), (1, "x")):
                    if abs(a["at"][1 - k] - b["at"][1 - k]) < 0.02 and _axes(b["rot"], b["mirror"]) == tuple(flat(v, axis) for v in _axes(a["rot"], a["mirror"])) \
                            and _axes(a["rot"], a["mirror"]) != _axes(b["rot"], b["mirror"]) and abs(a["at"][k] - b["at"][k]) < 150:
                        lines.add((k, round((a["at"][k] + b["at"][k]) / 2, 2)))
    for k, line in lines:
        where = {(s["lib"], round(s["at"][0], 1), round(s["at"][1], 1)): s["id"] for s in parts}
        for s in parts:
            at = [round(v, 1) for v in s["at"]]
            at[k] = round(2 * line - s["at"][k], 1)
            if (twin := where.get((s["lib"], *at))) and twin != s["id"]:
                out |= {s["id"], twin}
    return out
