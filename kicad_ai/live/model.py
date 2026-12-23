"""Datos que comparten la persona, la IA y el simulador en la edición en vivo.

Todo está en mm y grados, con el eje Y hacia abajo como en KiCad. Ninguna
clase de este archivo habla con KiCad: así se prueban sin KiCad abierto.
"""

from __future__ import annotations

import itertools
import time
from dataclasses import asdict, dataclass, field
from typing import Any

# ---- Permiso para editar ---------------------------------------------------
#
# No hay modos fijos: el agente hace lo que la persona pida (revisar, ser
# copiloto, diseñar todo, simular, medir...). Lo único fijo es cómo se aprueba
# un cambio en la placa:
#   - EACH_CHANGE: cada cambio espera su "sí" en la ventana (lo normal).
#   - APPROVED_PLAN: la persona aprueba un plan con su lista de pasos, y ese
#     plan cubre esos pasos y nada más. Cualquier cosa fuera del plan vuelve a
#     preguntar.

EACH_CHANGE = "cada_cambio"
APPROVED_PLAN = "plan_aprobado"

# ---- Recomendaciones -------------------------------------------------------

KINDS = ("capacitor", "inductor", "ferrite", "tvs", "resistor", "diode",
         "via", "track_width", "move", "keepout", "measurement", "other")
SEVERITIES = ("info", "warning", "critical")
SOURCES = ("simulator", "rules", "ai", "user")

# Estados de una recomendación
PROPOSED = "propuesta"
APPROVED = "aprobada"
APPLIED = "aplicada"
DISMISSED = "descartada"
NEEDS_SCHEMATIC = "falta_en_esquematico"
CONFLICT = "conflicto"
UNDONE = "deshecha"

_ids = itertools.count(1)


def new_id(prefix: str) -> str:
    return f"{prefix}{next(_ids)}"


@dataclass
class Anchor:
    """Dónde va la recomendación en la placa real."""

    x_mm: float
    y_mm: float
    layer: str = "F.Cu"
    net: str | None = None          # net principal (VBUS, 3V3, USB_D+...)
    near_ref: str | None = None     # junto a qué componente (U3)
    near_pad: str | None = None     # junto a qué pad de ese componente ("12")
    to_net: str | None = None       # segundo extremo (GND para un desacoplo o un TVS)


@dataclass
class Evidence:
    """Por qué: lo que midió el simulador o la regla que se incumple."""

    quantity: str                   # "corriente pico", "rizado", "pico de ESD en el pin"
    value: float | None = None
    unit: str = ""
    limit: float | None = None
    source: str = "rules"           # simulator | rules | ai | user
    detail: str = ""


@dataclass
class PartHint:
    """Qué pieza poner, sin inventarla: se busca en las bibliotecas que ya
    existen (KiCad, extensiones o del usuario)."""

    value: str = ""                 # "100 nF", "10 µH", "SMAJ5.0A"
    symbol_lib_id: str | None = None      # "Device:C" si ya se sabe
    footprint_lib_id: str | None = None   # "Capacitor_SMD:C_0402_1005Metric"
    criteria: str = ""              # "X7R, 16 V o más", "Vrwm >= 5 V, Cj <= 5 pF"


@dataclass
class Recommendation:
    kind: str
    title: str                      # "Capacitor de desacoplo junto a U3"
    reason: str                     # en palabras de la persona
    anchor: Anchor
    severity: str = "warning"
    evidence: list[Evidence] = field(default_factory=list)
    part: PartHint | None = None
    target_ref: str | None = None   # componente ya existente que se movería o cambiaría
    status: str = PROPOSED
    id: str = field(default_factory=lambda: new_id("R"))
    created_at: float = field(default_factory=time.time)
    based_on: dict[str, str] = field(default_factory=dict)  # firma de los items al recomendar
    action_id: str | None = None    # cambio que la aplicó, para deshacer

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _f(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def recommendation_from_dict(data: dict[str, Any]) -> Recommendation:
    """Acepta una recomendación como JSON (de la IA, de una regla o del
    simulador) y la valida. Lanza ValueError si falta lo esencial."""
    kind = str(data.get("kind", "other"))
    if kind not in KINDS:
        kind = "other"
    severity = str(data.get("severity", "warning"))
    if severity not in SEVERITIES:
        severity = "warning"
    raw_anchor = data.get("anchor") or {}
    if "xy_mm" in data and not raw_anchor:
        x, y = data["xy_mm"]
        raw_anchor = {"x_mm": x, "y_mm": y}
    x, y = _f(raw_anchor.get("x_mm")), _f(raw_anchor.get("y_mm"))
    if x is None or y is None:
        raise ValueError("La recomendación necesita una posición en la placa (x_mm, y_mm).")
    anchor = Anchor(x_mm=x, y_mm=y,
                    layer=str(raw_anchor.get("layer") or "F.Cu"),
                    net=raw_anchor.get("net"), near_ref=raw_anchor.get("near_ref"),
                    near_pad=(None if raw_anchor.get("near_pad") is None
                              else str(raw_anchor.get("near_pad"))),
                    to_net=raw_anchor.get("to_net"))
    evidence = []
    for ev in data.get("evidence") or []:
        source = str(ev.get("source", "rules"))
        evidence.append(Evidence(quantity=str(ev.get("quantity", "")), value=_f(ev.get("value")),
                                 unit=str(ev.get("unit", "")), limit=_f(ev.get("limit")),
                                 source=source if source in SOURCES else "rules",
                                 detail=str(ev.get("detail", ""))))
    part = None
    if data.get("part"):
        p = data["part"]
        part = PartHint(value=str(p.get("value", "")), symbol_lib_id=p.get("symbol_lib_id"),
                        footprint_lib_id=p.get("footprint_lib_id"),
                        criteria=str(p.get("criteria", "")))
    title = str(data.get("title") or "").strip()
    reason = str(data.get("reason") or "").strip()
    if not title or not reason:
        raise ValueError("La recomendación necesita un título y un motivo.")
    return Recommendation(kind=kind, title=title, reason=reason, anchor=anchor,
                          severity=severity, evidence=evidence, part=part,
                          target_ref=data.get("target_ref"))


def from_esd_result(result: dict[str, Any], layer: str = "F.Cu") -> Recommendation | None:
    """Adapta el resultado de la prueba de ESD del simulador (kicad_ai/sim/esd.py,
    PR del simulador) a una recomendación. No importa ese módulo: solo lee el
    diccionario que devuelve."""
    rec = result.get("recommendation") or {}
    xy = rec.get("xy_mm")
    if not xy:
        return None
    entry = str(result.get("entry", ""))
    net = entry[entry.find("(") + 1:entry.rfind(")")] if "(" in entry else None
    entry_ref = entry.split(" ")[0] if entry else None
    no_tvs = result.get("without_tvs") or {}
    evidence = [Evidence(quantity="pico de corriente en el pin sin TVS",
                         value=_f(no_tvs.get("pin_peak_a")), unit="A",
                         limit=_f(result.get("victim_limit_a")), source="simulator",
                         detail=f"descarga de {result.get('kv')} kV al tocar {entry}"),
                Evidence(quantity="pico con el TVS en este punto",
                         value=_f(rec.get("pin_peak_a")), unit="A",
                         limit=_f(result.get("victim_limit_a")), source="simulator")]
    series = rec.get("series_resistor_ohm")
    reason = (f"Al tocar {entry} con la mano, la descarga llega a {result.get('victim')} "
              f"con más corriente de la que aguanta. Un TVS aquí la desvía a tierra")
    reason += f", con {series} Ω en serie." if series else "."
    return Recommendation(
        kind="tvs", severity="critical" if not no_tvs.get("ok", True) else "warning",
        title=f"TVS en {net or entry} junto a {entry_ref}",
        reason=reason,
        anchor=Anchor(x_mm=float(xy[0]), y_mm=float(xy[1]), layer=layer, net=net,
                      near_ref=entry_ref, to_net="GND"),
        evidence=evidence,
        part=PartHint(value=str(rec.get("tvs", "")), criteria=str(rec.get("part", ""))))


# ---- Historial compartido --------------------------------------------------

@dataclass
class ChangeEvent:
    """Una cosa que cambió en la placa, vista por el sondeo o hecha por la IA."""

    origin: str                     # "persona" | "ia"
    kind: str                       # "añadido" | "borrado" | "modificado" | "seleccion"
    item_type: str                  # footprint, track, via, zone, shape...
    item_id: str
    label: str                      # "C12", "pista GND 0,25 mm"
    fields: dict[str, Any] = field(default_factory=dict)  # antes/después de lo que cambió
    at: float = field(default_factory=time.time)


@dataclass
class Operation:
    """Un paso concreto sobre la placa. Las operaciones de un mismo cambio van
    juntas en un solo commit de KiCad, que se deshace con un Ctrl+Z."""

    op: str                         # move_footprint | add_track | add_via | set_track_width | delete
    args: dict[str, Any]


@dataclass
class AiAction:
    """Un cambio que hizo la IA, con lo necesario para deshacerlo."""

    title: str
    operations: list[Operation]
    recommendation_id: str | None = None
    created_ids: list[str] = field(default_factory=list)
    before: dict[str, dict[str, Any]] = field(default_factory=dict)  # id -> estado previo
    after: dict[str, str] = field(default_factory=dict)              # id -> firma al terminar
    status: str = "aplicado"        # aplicado | deshecho | fallido
    error: str = ""
    id: str = field(default_factory=lambda: new_id("A"))
    at: float = field(default_factory=time.time)


@dataclass
class Plan:
    """Un encargo grande ("diséñame la placa del dron") dividido en pasos.
    La persona lo aprueba en la ventana; mientras esté aprobado, la IA puede
    aplicar los pasos que nombra sin preguntar uno por uno."""

    goal: str                        # en palabras de la persona
    steps: list[str]                 # pasos legibles, en orden
    allowed_ops: list[str]           # operaciones que cubre: move_footprint, add_track...
    allowed_refs: list[str] = field(default_factory=list)   # vacío = cualquier referencia
    # Un plan con ámbito (por ejemplo "ruteo") solo lo usa quien lo pidió: no autoriza
    # recomendaciones ni otros cambios de la IA.
    scope: str = ""
    status: str = PROPOSED           # propuesta | aprobada | descartada | terminada
    id: str = field(default_factory=lambda: new_id("P"))
    created_at: float = field(default_factory=time.time)

    def covers(self, operation: "Operation") -> bool:
        if self.status != APPROVED or operation.op not in self.allowed_ops:
            return False
        ref = operation.args.get("ref")
        return not self.allowed_refs or ref is None or ref in self.allowed_refs
