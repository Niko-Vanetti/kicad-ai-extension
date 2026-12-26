"""Convierte una recomendación aprobada en pasos concretos sobre la placa.

Regla de Niko: no se crean componentes ni bibliotecas nuevas. Si la pieza
que hace falta todavía no está en la placa, el camino correcto es ponerla en
el esquemático (con un símbolo de una biblioteca que ya existe) y pasarla a
la PCB con "Actualizar PCB desde el esquemático" (F8). En KiCad 10 la API no
edita el esquemático ni coloca huellas desde biblioteca, así que el plan
devuelve ese paso como pendiente; cuando la huella aparece en la placa, la
sesión la detecta y la coloca donde se recomendó.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .model import Operation, Recommendation
from .snapshot import BoardSnapshot

PART_KINDS = {"capacitor", "inductor", "ferrite", "tvs", "resistor", "diode"}
REF_PREFIX = {"capacitor": "C", "inductor": "L", "ferrite": "FB", "tvs": "D",
              "resistor": "R", "diode": "D"}
CLEARANCE_MM = 0.3          # separación mínima entre cajas de huellas al colocar
MAX_AUTO_TRACK_MM = 6.0     # solo se propone una pista recta si es así de corta


@dataclass
class CompiledPlan:
    operations: list[Operation] = field(default_factory=list)
    pending_schematic: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)
    watch_refs: list[str] = field(default_factory=list)   # items cuya firma debe seguir igual


def _bbox(fp: dict[str, Any]) -> tuple[float, float, float, float]:
    if fp.get("bbox_mm"):
        return tuple(fp["bbox_mm"])  # type: ignore[return-value]
    x, y = fp.get("x_mm", 0.0), fp.get("y_mm", 0.0)
    return (x - 1.0, y - 0.6, x + 1.0, y + 0.6)


def _overlaps(a, b, gap=CLEARANCE_MM) -> bool:
    return not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def find_free_spot(snap: BoardSnapshot, ref: str, x: float, y: float,
                   step: float = 0.25, max_radius: float = 6.0) -> tuple[float, float]:
    """Punto libre más cercano a (x, y) para la huella `ref`, buscando en
    espiral. Usa las cajas de las huellas (bbox_mm) de la foto."""
    found = snap.by_ref(ref)
    fp = found[1] if found else {"x_mm": x, "y_mm": y}
    bx = _bbox(fp)
    half_w, half_h = (bx[2] - bx[0]) / 2, (bx[3] - bx[1]) / 2
    others = [_bbox(it) for iid, it in snap.items.items()
              if it.get("type") == "footprint" and it.get("ref") != ref]

    def free(cx, cy):
        box = (cx - half_w, cy - half_h, cx + half_w, cy + half_h)
        return not any(_overlaps(box, o) for o in others)

    if free(x, y):
        return x, y
    r = step
    while r <= max_radius:
        n = max(8, int(2 * math.pi * r / step))
        for k in range(n):
            ang = 2 * math.pi * k / n
            cx, cy = x + r * math.cos(ang), y + r * math.sin(ang)
            if free(cx, cy):
                return round(cx, 3), round(cy, 3)
        r += step
    return x, y


def _pad_on_net(fp: dict[str, Any], net: str | None):
    for pad in fp.get("pads", []):
        if net and pad.get("net") == net:
            return pad
    return None


def candidate_for(rec: Recommendation, snap: BoardSnapshot) -> str | None:
    """Huella ya presente que puede cumplir la recomendación: la que nombra
    target_ref, o una pieza nueva del mismo tipo y valor que llegó desde el
    esquemático y está fuera de la placa o sin colocar."""
    if rec.target_ref and snap.by_ref(rec.target_ref):
        return rec.target_ref
    if rec.kind not in PART_KINDS or not rec.part or not rec.part.value:
        return None
    prefix = REF_PREFIX.get(rec.kind, "")
    wanted = rec.part.value.replace(" ", "").lower()
    for _, item in snap.items.items():
        if item.get("type") != "footprint" or not str(item.get("ref", "")).startswith(prefix):
            continue
        if item.get("value", "").replace(" ", "").lower() != wanted:
            continue
        if item.get("unplaced") or _outside(item, snap):
            return item["ref"]
    return None


def _outside(item: dict[str, Any], snap: BoardSnapshot) -> bool:
    if not snap.outline_mm:
        return False
    xs = [p[0] for p in snap.outline_mm]
    ys = [p[1] for p in snap.outline_mm]
    x, y = item.get("x_mm", 0.0), item.get("y_mm", 0.0)
    return not (min(xs) <= x <= max(xs) and min(ys) <= y <= max(ys))


def compile_recommendation(rec: Recommendation, snap: BoardSnapshot,
                           route_short: bool = False) -> CompiledPlan:
    plan = CompiledPlan()
    a = rec.anchor

    if rec.kind == "via":
        plan.operations.append(Operation("add_via", {"x_mm": a.x_mm, "y_mm": a.y_mm,
                                                     "net": a.net or a.to_net,
                                                     "diameter_mm": 0.6, "drill_mm": 0.3}))
        return plan

    if rec.kind == "track_width":
        width = None
        for ev in rec.evidence:
            if ev.limit is not None and ev.unit == "mm":
                width = ev.limit
        if width is None or not a.net:
            plan.notes.append("Falta el net o el ancho mínimo para cambiar las pistas.")
            return plan
        ids = [iid for iid, it in snap.items.items()
               if it.get("type") in ("track", "arc") and it.get("net") == a.net
               and (it.get("width_mm") or 0) < width]
        if ids:
            plan.operations.append(Operation("set_track_width",
                                             {"ids": ids, "width_mm": width, "net": a.net}))
        else:
            plan.notes.append(f"Todas las pistas de {a.net} ya miden {width} mm o más.")
        return plan

    if rec.kind in PART_KINDS or rec.kind == "move":
        ref = candidate_for(rec, snap)
        if ref is None:
            plan.pending_schematic = schematic_request(rec)
            plan.notes.append("La pieza todavía no está en la placa: primero va en el esquemático.")
            return plan
        x, y = find_free_spot(snap, ref, a.x_mm, a.y_mm)
        plan.operations.append(Operation("move_footprint", {"ref": ref, "x_mm": x, "y_mm": y,
                                                            "layer": a.layer}))
        plan.watch_refs.append(ref)
        if a.near_ref:
            plan.watch_refs.append(a.near_ref)
        if route_short and a.near_ref:
            plan.operations.extend(_short_track(snap, ref, (x, y), rec))
        if (x, y) != (a.x_mm, a.y_mm):
            plan.notes.append(f"Moví el punto {math.hypot(x - a.x_mm, y - a.y_mm):.2f} mm "
                              "para no pisar otra huella.")
        return plan

    plan.notes.append("Esta recomendación no tiene un cambio automático; es solo un aviso.")
    return plan


def _short_track(snap: BoardSnapshot, ref: str, new_xy, rec: Recommendation) -> list[Operation]:
    a = rec.anchor
    near = snap.by_ref(a.near_ref) if a.near_ref else None
    mine = snap.by_ref(ref)
    if not near or not mine or not a.net:
        return []
    target = next((p for p in near[1].get("pads", [])
                   if (a.near_pad is None or str(p.get("number")) == a.near_pad)
                   and p.get("net") == a.net), None)
    pad = _pad_on_net(mine[1], a.net)
    if not target or not pad:
        return []
    # El pad se desplaza con la huella
    dx = new_xy[0] - mine[1].get("x_mm", 0.0)
    dy = new_xy[1] - mine[1].get("y_mm", 0.0)
    start = (round(pad["x_mm"] + dx, 4), round(pad["y_mm"] + dy, 4))
    end = (target["x_mm"], target["y_mm"])
    if math.hypot(end[0] - start[0], end[1] - start[1]) > MAX_AUTO_TRACK_MM:
        return []
    return [Operation("add_track", {"net": a.net, "layer": a.layer, "width_mm": 0.25,
                                    "points": [start, end]})]


def schematic_request(rec: Recommendation) -> dict[str, Any]:
    """Qué hay que añadir al esquemático, con piezas de bibliotecas existentes."""
    a = rec.anchor
    part = rec.part
    return {
        "recommendation": rec.id,
        "symbol_lib_id": (part.symbol_lib_id if part and part.symbol_lib_id
                          else {"capacitor": "Device:C", "inductor": "Device:L",
                                "ferrite": "Device:FerriteBead", "resistor": "Device:R",
                                "tvs": "Device:D_TVS", "diode": "Device:D"}.get(rec.kind)),
        "footprint_lib_id": part.footprint_lib_id if part else None,
        "value": part.value if part else "",
        "criteria": part.criteria if part else "",
        "nets": [n for n in (a.net, a.to_net) if n],
        "near_ref": a.near_ref,
        "steps": [
            "Añadir el símbolo en la misma hoja jerárquica que " + (a.near_ref or "el circuito")
            + ", unido a " + " y ".join(n for n in (a.net, a.to_net) if n) + ".",
            "Traer la pieza a la placa con pcb_make (stages=[\"piezas\"]) o, sin esa herramienta, con F8 en el editor de placas.",
            "La IA ve llegar la huella nueva y la coloca en el punto marcado, en un solo paso; para deshacerlo, pídeselo a Trace PCB.",
        ],
    }
