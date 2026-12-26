# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Antes de la placa, la compra: cada pieza del esquema queda con su número de la tienda y la huella de esa pieza."""

from __future__ import annotations

import re

from ..draw.link import EditorError, EditorLink
from ..fab import choose
from ..fab.profile import available_fabs, load_fab
from ..fab.service import stock_source
from ..fab.stock import valid_part_number

APART = "Compra"            # campo de lo que no se compra en la tienda: un módulo suelto, algo que ya se tiene
_NOT_BOUGHT = re.compile(r"(Mechanical:|Graphic|Connector:TestPoint|Jumper:SolderJumper|.*:(MountingHole|Fiducial|TestPoint))")


def pending(parts: list[dict]) -> list[str]:
    """Las piezas que todavía no han pasado por la tienda."""
    out = []
    for p in parts:
        fields = {k.lower(): str(v).strip() for k, v in (p.get("fields") or {}).items()}
        bought = any(valid_part_number(fields.get(k, "").upper()) for k in ("lcsc", "jlcpcb part #", "lcsc part #", "lcsc part"))
        if not (_NOT_BOUGHT.match(p["lib"]) or fields.get(APART.lower()) or bought and p.get("footprint")):
            out.append(p["ref"])
    return out


def shop(link: EditorLink, boards: int = 5, volts: dict | None = None, amps: dict | None = None, picks: dict | None = None,
         searches: dict | None = None, skip: list[str] = (), again: bool = False, smallest: str = "0603", store: str = "jlcpcb") -> dict:
    known = [f["id"] for f in available_fabs()]
    if store.lower() not in known:
        raise ValueError(f"No tengo acceso al catálogo de {store}. Con precio y existencias en vivo están: {', '.join(known)}.")
    fab = load_fab(store)
    fee = float(fab.data["assembly"].get("extended_fee_usd", 0))
    parts = link.do("parts", 60.0)["parts"]
    if not parts:
        raise EditorError("El esquema no tiene piezas.")
    here = {p["ref"] for p in parts}
    if lost := sorted(({*(picks or {}), *(searches or {}), *skip}) - here):
        raise ValueError("En el esquema no están: " + ", ".join(lost))
    parts = [p for p in parts if not _NOT_BOUGHT.match(p["lib"])]
    waiting = set(pending(parts)) | set(picks or {}) | set(searches or {})
    needs = [n for n in choose.needs_of(parts, volts, amps)]
    if again:                                   # se vuelve a mirar todo, también lo que ya tenía número
        for need in needs:
            need.part = ""
    apart = {p["ref"] for p in parts if (p.get("fields") or {}).get(APART)} - set(picks or {}) - set(searches or {})
    todo = [n for n in needs if (again or n.ref in waiting) and n.ref not in apart]
    out = choose.shop(todo, stock_source(), boards, fee, picks, searches, skip, smallest, say=link.progress)

    wanted = {ref: {"footprint": p.footprint, "fields": {"LCSC": p.info.lcsc, "MPN": p.info.mfr, **({"Fabricante": p.maker} if p.maker else {}), APART: ""}}
              for ref, p in out.chosen.items()}
    wanted |= {ref: {"fields": {APART: "aparte"}} for ref in skip}
    result: dict = {}
    if any(w.get("footprint", "").startswith("KiCad_AI:") for w in wanted.values()):
        from ..parts.tools import refresh
        if note := refresh(link):
            result["aviso"] = note
    if wanted:
        link.progress("Poniendo las huellas y los números de compra en el esquema")
        link.do("assign", 60.0, parts=wanted)
        link.do("finish")
    left = [r for q in out.ask for r in q["refs"]]
    result |= {"tienda": fab.data["name"], "cuenta": choose.bill(out, boards, fee), "elegidas": len(out.chosen)}
    given = {n.ref: n for n in todo}
    if guessed := sorted(r for r, p in out.chosen.items() if given[r].kind in ("C", "CP", "F") and not given[r].volts_known):
        result["tension_supuesta"] = {"refs": guessed, "nota": "No sé la tensión de alguna de sus redes y usé la más alta de la placa: dila en volts si no es esa."}
    if drawn := sorted({p.footprint for p in out.chosen.values() if p.footprint.startswith("KiCad_AI:")}):
        result["huellas_de_la_tienda"] = {"huellas": drawn, "nota": "KiCad no las trae: compáralas con el plano de su datasheet antes de darlas por buenas."}
    if out.notes:
        result["ahorro"] = {"piezas": out.notes, "nota": f"Cada una de estas resistencias paga {fee:g} USD de cargo. Si con valores básicos sale la misma "
                                                         "salida o frecuencia dentro de tolerancia, recalcula, cambia el valor en el esquema y repite."}
    if out.ask:
        result["por_elegir"] = out.ask
        if any("en un minuto" in q["por_que"] for q in out.ask):
            result["aviso_tienda"] = "La tienda pidió ir más despacio: repite pcb_shop tal cual en un minuto y se resuelven esas."
        result["next"] = ("Elige tú en por_elegir la más barata que cumpla, comprobando su datasheet, y repite con picks. Si ninguna sirve, busca otra cosa con "
                          "searches. En skip, solo lo que no se compra en la tienda.")
    else:
        result["next"] = "Todas tienen número y huella: ya se puede hacer la placa con pcb_make."
    result["quedan"] = sorted(left)
    return result
