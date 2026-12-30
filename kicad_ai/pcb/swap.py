# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cambia la huella y el número de compra de piezas ya colocadas: en el esquema y en la placa, sin moverlas ni rehacer el resto."""

from __future__ import annotations

import hashlib
import math
import tempfile

from ..draw.link import EditorError
from ..fab import review
from ..fab.pcbfile import read_board
from ..fab.profile import load_fab
from .model import Layout, Part, Track, turn_box

PINS = review.PINS
TOUCH = 0.02            # mm


def swap(maker, wanted: list[dict], amps: dict | None = None, libs=None) -> dict:
    """wanted: [{ref, lcsc?, footprint?, pads?: {pad de la huella: patilla del símbolo}}]"""
    from ..modules.kicad_libs import LibIndex
    from ..parts.tools import refresh
    link = maker.link
    parts = {p["ref"]: p for p in link.do("parts", 60.0)["parts"]}
    if lost := sorted({w["ref"] for w in wanted} - set(parts)):
        raise ValueError("En el esquema no están: " + ", ".join(lost))
    libs = libs or LibIndex()
    fab = load_fab("jlcpcb")
    link.progress("Buscando la huella de la pieza real")
    orders, notes = {}, {}
    for w in wanted:
        orders[w["ref"]], notes[w["ref"]] = _order(parts[w["ref"]], w, libs, fab)
    if any(o.get("footprint", "").startswith("KiCad_AI:") for o in orders.values()):
        if trouble := refresh(link):
            raise EditorError(trouble)
    link.progress("Cambiando " + ", ".join(list(orders)[:4]))
    try:
        link.do("assign", 60.0, parts=orders)
    finally:
        link.do("finish")
    out = maker.renew(list(orders), amps)
    out["cambiadas"] = notes
    out["encaje"] = _look(maker, set(orders), fab)
    out["next"] = ("Polaridad sin confirmar: abre el datasheet, compara el pad grande con polaridad y, si la numeración nueva es la equivocada, "
                   "repite con pads. No lo des por hecho sin eso." if out.get("polaridad") else "Queda por arreglar lo de encaje: compara el datasheet con los pads y repite con pads, o elige otra pieza." if out["encaje"].get("problems")
                   else "Encajan con la pieza real. No se guardó: lo decide la persona.")
    return out


def _order(part: dict, want: dict, libs, fab) -> tuple[dict, dict]:
    """(lo que se escribe en el símbolo, lo que se cuenta)"""
    from ..parts import easyeda, shelf
    ref, fields = part["ref"], part.get("fields") or {}
    keys = [k for k in fields if k.strip().lower() in {f.lower() for f in fab.assembly["part_fields"]}]
    had = next((fields[k] for k in keys if review.assembly.valid_part_number(fields[k].strip().upper())), "")
    code = str(want.get("lcsc") or had).strip().upper()
    footprint, pads = str(want.get("footprint") or ""), {str(k): str(v) for k, v in (want.get("pads") or {}).items()}
    if want.get("lcsc") and not review.assembly.valid_part_number(code):
        raise ValueError(f"{ref}: «{code}» no es un número de la tienda (C seguido de cifras).")
    if footprint and pads:
        raise ValueError(f"{ref}: pads cambia la numeración de la huella que publica la fábrica; no se da junto a footprint.")
    new = {k: code for k in keys or ["LCSC"]} if code else {}
    new[PINS] = note = ""
    pins = {str(n): net for n, net in part["nets"]}
    if footprint:
        info = libs.footprint(footprint)
        if info is None:
            raise ValueError(f"{ref}: no existe la huella {footprint}.")
        have = {p["number"] for p in info.pads if p["number"]}
        spots = [{"pad": p["number"]} for p in info.pads]
    else:
        if not code:
            raise ValueError(f"{ref}: hace falta su número de la tienda (lcsc) o una huella (footprint).")
        got = easyeda.fetch(code)
        names = {p["num"]: p["name"] for p in got["pins"]}
        spots = [{"pad": p["num"], "nombre": names.get(p["num"], ""), "x": round(p["x"], 2), "y": round(p["y"], 2)} for p in got["pads"]]
        if strange := sorted(set(pads) - {p["num"] for p in got["pads"]}):
            raise ValueError(f"{ref}: la huella de {code} no tiene los pads {', '.join(strange)}. Tiene: {spots}")
        for p in got["pads"]:
            p["num"] = pads.get(p["num"], p["num"])
        have = {p["num"] for p in got["pads"] if p["num"]}
    # Lo conectado tiene que tener pad; sin eso la placa saldría con una conexión de menos y sin avisar.
    need = {n for n, net in pins.items() if net and not net.startswith("unconnected-")}
    if need - have:
        raise ValueError(f"{ref}: las patillas {', '.join(sorted(need - have))} del símbolo no tienen pad en esa huella. Di cuál es cuál en pads "
                         f"({{pad de la huella: patilla del símbolo}}), según el datasheet. Símbolo: {pins}. Pads: {spots}")
    spare = sorted(have - set(pins))
    if spare and not footprint and not pads:
        told = [s for s in spots if s["pad"] in spare]
        note = (f"Los pads {', '.join(spare)} quedan sin patilla del símbolo: {told}. Si según el datasheet alguno está conectado por dentro "
                "o la numeración es otra, repite con pads.")
    if not footprint:
        name = got["title"] or code
        if pads:
            order = ",".join(f"{k}={v}" for k, v in sorted(pads.items()))
            name += "_" + hashlib.sha1(order.encode()).hexdigest()[:6]
            new[PINS] = " ".join(f"{k}={v}" for k, v in sorted(pads.items()))
        if f"{shelf.NICK}:{shelf.safe_name(name)}" == part.get("footprint"):
            name += f"_{code}"              # con el mismo nombre KiCad no la cambiaría
        footprint = shelf.keep_footprint(name, got, got.get("package") or "")
        if want.get("lcsc") and got["title"]:
            new["MPN"] = got["title"]
    return {"footprint": footprint, "fields": new}, {"antes": part.get("footprint", ""), "ahora": footprint, **({"lcsc": code} if code else {}),
                                                        **({"ojo": note} if note else {})}


def _look(maker, refs: set[str], fab) -> dict:
    """Cómo encajan ahora con la pieza de la fábrica, y si alguna no llegó a cambiar."""
    with tempfile.TemporaryDirectory(prefix="kicad-ai-placa-") as folder:
        board = read_board(maker.copy(folder))
    board.footprints = [f for f in board.footprints if f.ref in refs]
    seen = review.check_parts(board, fab, patience=60.0)
    seen.pop("fits")
    return {k: v for k, v in seen.items() if v}


def loose(before: dict[str, Part], after: Layout, refs: set[str]) -> list[str]:
    """Las pistas que iban a un pad que ya no está ahí, hasta el primer cruce: sin quitarlas quedarían colgando."""
    tracks = [t for t in after.tracks() if t.id]
    old = [(q.net, _pad_box(p, q)) for r in refs if (p := before.get(r)) for q in p.pads if q.net]
    pads = [(q.net, _pad_box(p, q)) for p in after.parts.values() for q in p.pads if q.net]
    doubt = [t for t in tracks if any(n == t.net and _on(end, b) for n, b in old for end in (t.a, t.b))]
    gone: set[str] = set()

    def held(t: Track, end) -> bool:
        return any(n == t.net and _on(end, b) for n, b in pads) or any(
            o.id not in gone and o.id != t.id and o.net == t.net and (not o.layer or not t.layer or o.layer == t.layer)
            and o.hits((*end, *end), TOUCH) for o in tracks)

    while doubt:
        t = doubt.pop()
        if t.id in gone or t.locked or not t.layer or all(held(t, e) for e in (t.a, t.b)):
            continue
        gone.add(t.id)
        doubt += [o for o in tracks if o.id not in gone and o.net == t.net and any(o.hits((*e, *e), TOUCH) for e in (t.a, t.b))]
    return sorted(gone)


def onto(old: Part, new: Part) -> tuple[float, float, float] | None:
    """(x, y, giro) que deja cada red de la huella nueva lo más cerca de donde la tenía la anterior; None si ya está así.
    Cada fabricante dibuja su huella con otro giro y otro centro: sin esto la pieza entraría torcida sobre sus pistas."""
    was, now = _nets_at(old, old.rot), {turned: _nets_at(new, (new.rot + turned) % 360) for turned in (0, 90, 180, 270)}
    shared = sorted(set(was) & set(now[0]))
    if new.locked or len(shared) < 2:
        return None
    best = None
    for turned, at in now.items():
        gaps = [(old.x + was[n][0] - new.x - at[n][0], old.y + was[n][1] - new.y - at[n][1]) for n in shared]
        dx, dy = (sum(g[i] for g in gaps) / len(gaps) for i in (0, 1))
        off = sum((gx - dx) ** 2 + (gy - dy) ** 2 for gx, gy in gaps)
        if best is None or off < best[0] - 0.01:
            best = off, turned, dx, dy
    _, turned, dx, dy = best
    if not turned and math.hypot(dx, dy) < 0.1:
        return None
    return round(new.x + dx, 4), round(new.y + dy, 4), (new.rot + turned) % 360


def crossed(old: Part, new: Part) -> str:
    """Aviso si el pad grande cambió de red: así se ve una numeración mal leída, que el DRC da por buena y quema la pieza."""
    was, now = _big(old), _big(new)
    if not was or not now or was == now or was not in new.nets() or now not in old.nets():
        return ""
    return (f"{old.ref}: el pad grande llevaba {was} y ahora lleva {now}. Una de las dos numeraciones está al revés: mira en el datasheet qué "
            "patilla es el pad grande antes de darla por buena.")


def _big(p: Part) -> str:
    """La red del pad claramente mayor que los de las demás redes, o nada."""
    size: dict[str, float] = {}
    for q in p.pads:
        b = q.box
        size[q.net] = max(size.get(q.net, 0.0), (b[2] - b[0]) * (b[3] - b[1]))
    order = sorted(size, key=size.get, reverse=True)
    return order[0] if len(order) > 1 and size[order[0]] >= 1.5 * size[order[1]] else ""


def _nets_at(p: Part, rot: float) -> dict[str, tuple[float, float]]:
    """El centro de los pads de cada red, contado desde el origen de la pieza."""
    found: dict[str, list] = {}
    for q in p.pads:
        if q.net:
            b = turn_box(q.box, rot)
            found.setdefault(q.net, []).append(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))
    return {n: (sum(x for x, _ in at) / len(at), sum(y for _, y in at) / len(at)) for n, at in found.items()}


def _pad_box(p: Part, q) -> tuple[float, float, float, float]:
    b = turn_box(q.box, p.rot)
    return b[0] + p.x, b[1] + p.y, b[2] + p.x, b[3] + p.y


def _on(at, box) -> bool:
    return box[0] - TOUCH <= at[0] <= box[2] + TOUCH and box[1] - TOUCH <= at[1] <= box[3] + TOUCH


__all__ = ["swap", "loose", "onto", "crossed"]
