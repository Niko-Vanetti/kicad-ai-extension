# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Junta un dibujo que quedó suelto sin cambiar ninguna conexión.

Busca lo que cuelga de cada pin y acaba en masa o en una alimentación (desacoplos, divisores,
filtros, pull-ups, compensaciones) y lo pega a ese pin con attach, si así queda más cerca."""

from __future__ import annotations

import math
import re

from . import spots, tree, wiring
from .attach import attach
from .sheet import Broken, LiveSheet, NoRoom, SheetError
from .squeeze import squeeze, squeeze_plan
from .wiring import cell

_SMALL = re.compile(r"^(R|C|D|LED)\d")
FAR, EACH = 25.0, 8.0       # mm hasta el pin que ya se ven lejos, y lo que suma cada pieza de la fila

Group = tuple[str, str, list[dict], float]      # pin, a qué va, piezas para attach, lo más lejos que está una


def _is_small(s: dict) -> bool:
    return not s["power"] and len(s["pins"]) == 2 and bool(_SMALL.match(s["ref"]))


def _away(s: dict, at) -> float:
    return abs(s["at"][0] - at[0]) + abs(s["at"][1] - at[1])


def groups(state: dict, only: set[str] | None = None) -> list[Group]:
    """Lo que cuelga de cada pin. `only`: ids de las piezas que se pueden mover."""
    nets: dict[tuple, wiring.Cluster] = {}

    def net(p: dict) -> wiring.Cluster:
        c = cell(p["at"])
        if c not in nets:
            found = wiring.cluster_at(state, c)
            nets.update({cell(q["at"]): found for _s, q in found.pins})
            nets.setdefault(c, found)
        return nets[c]

    def rail(p: dict) -> str:
        return next((spots.net_name(o) for o, _q in net(p).pins if o["power"]), "")

    hung: dict[str, tuple[str, dict]] = {}      # pieza -> a qué va y su pin libre
    small = [s for s in state["symbols"] if _is_small(s)]
    for s in small:
        a, b = s["pins"]
        ra, rb = rail(a), rail(b)
        for to, free, other in ((ra, b, rb), (rb, a, ra)):
            if to and spots.is_rail(to) and (not other or (spots.is_ground(to) and not spots.is_ground(other))):
                hung[s["id"]] = to, free
    frames = [o["box"] for o in state["others"] if o["kind"] == "frame"]

    def together(a: dict, b: dict) -> bool:
        return any(f[0] <= s["at"][0] <= f[2] and f[1] <= s["at"][1] <= f[3] and
                   f[0] <= t["at"][0] <= f[2] and f[1] <= t["at"][1] <= f[3] for f in frames for s, t in [(a, b)])

    held: set[str] = set()                      # de ellas cuelga algo: no se mueven
    out: dict[tuple[str, str], list[tuple[float, list[dict]]]] = {}
    # Primero lo que va a masa: en un divisor la de arriba se queda y la de abajo se le pega.
    for s in sorted(small, key=lambda s: s["id"] in hung and not spots.is_ground(hung[s["id"]][0])):
        if s["id"] not in hung or s["id"] in held or (only is not None and s["id"] not in only):
            continue
        to, free = hung[s["id"]]
        chain, ways = [s], {s["id"]: free["num"]}
        while True:
            near = [(o, q) for o, q in net(free).pins if not o["power"] and o["id"] not in {c["id"] for c in chain}]
            fixed = [(o, q) for o, q in near if o["id"] not in hung]
            if len(near) == 1 and not net(free).labels and fixed and _is_small(fixed[0][0]) \
                    and len(chain) < 3 and (only is None or fixed[0][0]["id"] in only):
                o, q = fixed[0]
                after = next(p for p in o["pins"] if p["num"] != q["num"])
                if any(not t["power"] and t["id"] != o["id"] and t["id"] not in hung for t, _q in net(after).pins):
                    chain.append(o)
                    free = after
                    ways[o["id"]] = after["num"]
                    continue
            break
        name = rail(free)
        if name and not any(len(o["pins"]) > 2 for o, _q in fixed):
            # Un desacoplo suelto: su chip está en el mismo marco, unido solo por el nombre.
            fixed = [(o, q) for o in state["symbols"] if len(o["pins"]) > 2 and together(o, s)
                     for q in o["pins"] if rail(q) == name] or fixed
        fixed = fixed or [(o, q) for o, q in near if hung[o["id"]][0] != to and o["id"] not in
                          {i for v in out.values() for _d, c in v for i in (p["id"] for p in c)}]
        if not fixed or any(c["id"] in held for c in chain):
            continue
        o, q = min(fixed, key=lambda f: (len(f[0]["pins"]) <= 2, _away(s, f[1]["at"])))
        held.add(o["id"])
        out.setdefault((f"{o['ref']}.{q['num']}", to), []).append((max(_away(c, q["at"]) for c in chain), [{**c, "near": ways[c["id"]]} for c in chain[::-1]]))
    found = []
    for (pin, to), chains in out.items():
        parts = [{"ref": c["ref"], "near": c["near"], **({"under": chain[i - 1]["ref"]} if i else {})}
                 for _d, chain in sorted(chains, key=lambda c: c[0]) for i, c in enumerate(chain)]
        found.append((pin, to, parts, max(d for d, _c in chains)))
    return found


def far(state: dict) -> list[str]:
    """Lo que cuelga de un pin y quedó lejos de él."""
    return [f"{ref} tiene la masa arriba: va abajo, y la señal o la alimentación arriba; arréglalo con compact"
            for ref in upside_down(state)] + [f"{', '.join(p['ref'] for p in parts)} {'está' if len(parts) == 1 else 'están'} lejos de {pin}: júntalo con compact"
            for pin, _to, parts, away in groups(state, {s["id"] for s in state["symbols"]} - state.get("fixed", set())) if away > FAR + EACH * len(parts)]


def upside_down(state: dict) -> list[str]:
    """Conectores con la masa por encima de su señal o de su alimentación."""
    out = []
    for s in state["symbols"]:
        if not re.match(r"^(J|P|CN|CON|TB|X)\d", s["ref"]) or not 2 <= len(s["pins"]) <= 6 \
                or len({p["at"][0] for p in s["pins"]}) > 1:
            continue
        low, high = [], []
        for p in s["pins"]:
            net = wiring.cluster_at(state, cell(p["at"]))
            if any(o["power"] and spots.is_ground(spots.net_name(o)) for o, _q in net.pins):
                low.append(p["at"][1])
            elif net.labels or len(net.pins) > 1:
                high.append(p["at"][1])
        if low and high and max(low) < min(high):
            out.append(s["ref"])
    return out


def stand_up(sheet: LiveSheet, can: set[str]) -> list[str]:
    """La masa siempre abajo: voltea los conectores que la tienen arriba."""
    done = []
    for ref in upside_down(sheet.state):
        if not all(s["id"] in can for s in sheet.symbols(ref)):
            continue
        try:
            sheet.keeping_nets(lambda ref=ref: sheet.move(ref, None, None, None, "x"))
            done.append(ref)
        except SheetError:
            continue
    return done


def tidy(sheet: LiveSheet, refs: list[str] | None = None, force: bool = False) -> list[str]:
    """Junta las piezas y ajusta los marcos; los que se quedaron vacíos se van. Si al final cambió
    alguna conexión, la hoja vuelve a como estaba."""
    return sheet.keeping_nets(lambda: _tidy(sheet, refs, force))


def _adopt(sheet: LiveSheet) -> None:
    """Una pieza de la IA sin marco, unida por cable a un solo bloque suyo, es de ese bloque."""
    while True:
        frames = {t: refs for t, refs in tree.titles_of(sheet.state).items() if refs and t in sheet.link.blocks and not by_hand(sheet, refs)}
        home = {r.lower(): t for t, refs in tree.titles_of(sheet.state).items() for r in refs}
        new: dict[str, list[str]] = {}
        for s in sheet.state["symbols"]:
            if s["power"] or s["ref"].lower() in home or not sheet._is_ours(s):
                continue
            near = {home.get(o["ref"].lower()) for p in s["pins"] for net in [wiring.cluster_at(sheet.state, cell(p["at"]))]
                    if not any(o["power"] for o, _p in net.pins) for o, _p in net.pins if not o["power"]} - {None}
            if len(near) == 1 and near <= frames.keys():
                new.setdefault(near.pop(), []).append(s["ref"])
        if not new:
            return
        for title, more in new.items():
            sheet.block(title, [*frames[title], *more])
        if not {r for more in new.values() for r in more} & {r for refs in tree.titles_of(sheet.state).values() for r in refs}:
            return                          # el marco no pudo abarcarlas


def _tidy(sheet: LiveSheet, refs: list[str] | None, force: bool) -> list[str]:
    from .tools import tidiness_report
    sheet.refresh()
    if not refs:
        _adopt(sheet)
    frames = tree.titles_of(sheet.state)
    near = compact(sheet, refs, force=force)
    for title, inside in frames.items():
        if inside and (force or not by_hand(sheet, inside)):
            sheet.block(title, inside)
    if not refs and any(frames.values()) and (gone := tree.empty_frames(sheet.state)):
        sheet.link.do("delete", ids=gone)
        sheet.refresh()
    # Lo que ya no cabe más cerca no se vuelve a pedir.
    sheet.link.settled.update(m for m in tidiness_report(sheet.state) if m.endswith("con compact"))
    return near


def tidy_all(sheet: LiveSheet, titles: list) -> tuple[list[str], list[str], list[str]]:
    """Ordena las hojas que se acaban de montar con piezas dentro, y vuelve a la que se veía. Deja para
    el final la que esté tocando la persona. Devuelve las ordenadas, las que siguen ocupadas y las que no se pudieron ordenar."""
    from .tools import theirs
    want = {str(t).strip().lower() for t in titles} - sheet.link.tidied
    back, done, held, bad = sheet.state["sheet"], [], [], []
    paths = list(sheet.state.get("sheets", []))
    many = len(paths)
    for i, path in enumerate(paths):        # la lista crece con las que se dejan para el final
        title = path.strip("/").split("/")[-1]
        if title.lower() not in want:
            continue
        sheet.open(title)
        if (sheet.state.get("person") or {}).get("here"):
            if i < many:
                paths.append(path)
            else:
                held.append(f"«{title}»")
            continue
        if any(not s["power"] for s in sheet.state["symbols"]):
            busy_at = theirs(sheet.state)
            sheet.link.progress((f"{sheet.link.name} está trabajando {busy_at} · " if busy_at else "") + f"Ordenando {title}")
            try:
                tidy(sheet)
            except SheetError as err:
                bad.append(f"«{title}»: {err}")
                continue
            sheet.link.tidied.add(title.lower())
            done.append(f"«{title}»")
    if sheet.state["sheet"] != back:
        sheet.open(back.strip("/").split("/")[-1] or "/")
    return done, held, bad


def _owner(group: Group) -> str:
    return group[0].rpartition(".")[0].lower()


def by_hand(sheet: LiveSheet, refs: list[str]) -> bool:
    """Si la persona colocó algo de ese bloque: su dibujo manda y no se reordena."""
    hand = sheet.state.get("hand")
    here = [r for r in refs if any(s["ref"].lower() == r.strip().lower() for s in sheet.state["symbols"])]
    return bool(hand and here) and any(i in hand for bag in sheet._group(here)[0].values() for i in bag)


def compact(sheet: LiveSheet, refs: list[str] | None = None, only_ours: bool = False, force: bool = False) -> list[str]:
    """Junta esas piezas, o las de toda la hoja, menos los bloques que tocó la persona (salvo `force`).
    Devuelve las que cambió de sitio."""
    names = {r.strip().lower() for r in refs} if refs else None
    state = sheet.refresh()
    if tree.only_boxes(state):
        return []               # la hoja principal ya la mide sch_hierarchy
    can = {s["id"] for s in state["symbols"] if (names is None or s["ref"].lower() in names)
           and (not only_ours or sheet._is_ours(s))}
    if refs:
        blocks = [refs]
    else:
        blocks = [some for some in tree.titles_of(state).values() if some] or [[s["ref"] for s in state["symbols"] if not s["power"]]]
    if not force:
        left = {r.lower() for some in blocks if by_hand(sheet, some) for r in some}
        can -= {s["id"] for s in state["symbols"] if s["ref"].lower() in left} | state.get("hand", set())
        blocks = [some for some in blocks if not left & {r.lower() for r in some}]
    fixed = state["fixed"]
    can -= fixed
    blocks = [some for some in blocks if not any(s["id"] in fixed for r in some for s in sheet.symbols(r))]
    # Los circuitos repetidos de un bloque, cada uno por su cuenta: con su propia alimentación y su cuadro.
    from . import cells
    split: list[list[str]] = []
    for some in blocks:
        if not (parts := cells.repeated(sheet, some)):
            split.append(some)
        elif not cells.alike(sheet, parts):         # los que ya están iguales se quedan como están
            if cells.shared(sheet, parts) and not by_hand(sheet, some):
                try:
                    sheet.keeping_nets(lambda parts=parts: cells.part(sheet, parts))
                except Broken:
                    raise
                except SheetError:
                    pass
            split += parts if not cells.shared(sheet, parts) else [some]
    blocks = split
    moved = [] if state["sheet"] == "/" and any(o["kind"] == "sheet" for o in state["others"]) else stand_up(sheet, can)
    state = sheet.state
    # Primero los desacoplos: son los que tienen que quedar más cerca.
    def last(g: Group) -> bool:
        s, p = sheet.pin(g[0])
        return not any(o["power"] for o, _p in wiring.cluster_at(state, cell(p["at"])).pins)

    hung = [g for g in sorted(groups(state, can), key=last) if names is None or _owner(g) in names]
    if refs:
        whole = {o["id"] for r in refs for s in sheet.symbols(r) for p in s["pins"]
                 for net in [wiring.cluster_at(state, cell(p["at"]))] for o in (*(o for o, _p in net.pins), *net.labels)}
        items = [i for key in ("symbols", "labels") for i in state[key] if i["id"] in whole]
        blocks = blocks if not only_ours or all(map(sheet._is_ours, items)) else []

    def closer(some: list[Group], tight: list[Group]) -> list[str]:
        out = []
        for g in some:
            pin, to, parts, _away_now = g
            try:
                out += sheet.keeping_nets(lambda pin=pin, parts=parts, to=to: attach(sheet, pin, parts, to, closer=True))["refs"]
            except NoRoom:
                tight.append(g)
            except Broken:
                raise
            except SheetError:
                continue        # no queda mejor: se queda como estaba
        return out

    framed = {r.lower() for some in blocks for r in some}
    moved += closer([g for g in hung if _owner(g) not in framed], [])
    # Y ahora cada bloque entero: huecos, cables con escalones y letras. Acercar las piezas antes no
    # siempre compensa: se prueba de las dos maneras y queda la que se ve mejor.
    for some in filter(None, blocks):
        mine, plan = [g for g in hung if _owner(g) in {r.lower() for r in some}], squeeze_plan(sheet, some)
        found, best, orders = plan, plan.mess if plan else math.inf, [mine] if mine else []
        again = [*mine]
        while orders:
            order, tight = orders.pop(0), []

            def good(some=some, order=order, tight=tight) -> bool:
                nonlocal found, best
                found = squeeze_plan(sheet, some)
                if found is None:
                    return True
                better, best = found.mess < best - 0.5 or order is again, min(best, found.mess)
                if tight and order is mine and len(mine) > 1:
                    # Alguna no cupo: se prueba a ponerla antes que su vecina, y si no mejora, así.
                    orders.append(tight + [g for g in mine if g not in tight])
                    if better:
                        orders.append(again)
                    return False
                return better

            try:
                moved += sheet.keeping_nets(lambda order=order, tight=tight: closer(order, tight), good)
                break
            except Broken:
                raise
            except SheetError:
                found = plan
        try:
            sheet.keeping_nets(lambda some=some, found=found: squeeze(sheet, some, found))
        except Broken:
            raise
        except SheetError:
            continue
    return moved
