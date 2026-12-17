"""Foto de la placa y diferencias entre dos fotos.

La API de KiCad 10 no avisa cuando algo cambia: solo responde a preguntas.
Por eso la sesión en vivo saca una foto cada poco y la compara con la
anterior. La foto es un diccionario de items por su KIID, en mm, con solo
los campos que importan para entender qué hizo la persona.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any

from .model import ChangeEvent

# Campos que se comparan por tipo de item
TRACKED = {
    "footprint": ("ref", "value", "x_mm", "y_mm", "rot_deg", "layer", "locked"),
    "track": ("net", "layer", "start", "end", "width_mm"),
    "arc": ("net", "layer", "start", "mid", "end", "width_mm"),
    "via": ("net", "x_mm", "y_mm", "diameter_mm", "drill_mm"),
    "zone": ("net", "layers", "outline_hash", "name"),
    "shape": ("layer", "geometry"),
    "text": ("layer", "text", "x_mm", "y_mm"),
    "group": ("name", "items"),
}

# Movimientos más pequeños que esto se toman como iguales (redondeo de nm a mm)
EPS_MM = 0.0005


@dataclass
class BoardSnapshot:
    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    selection: list[str] = field(default_factory=list)
    nets: list[str] = field(default_factory=list)
    board_name: str = ""
    outline_mm: list[tuple[float, float]] = field(default_factory=list)  # contorno, si se conoce
    taken_at: float = 0.0

    def signature(self, item_id: str) -> str:
        """Huella corta de un item: sirve para saber si cambió desde que la IA
        hizo una recomendación sobre él."""
        item = self.items.get(item_id)
        if item is None:
            return "borrado"
        keys = TRACKED.get(item.get("type", ""), tuple(sorted(item)))
        payload = json.dumps({k: item.get(k) for k in keys}, sort_keys=True, default=str)
        return hashlib.sha1(payload.encode()).hexdigest()[:12]

    def by_ref(self, ref: str) -> tuple[str, dict[str, Any]] | None:
        for item_id, item in self.items.items():
            if item.get("type") == "footprint" and item.get("ref") == ref:
                return item_id, item
        return None

    def pads_of(self, ref: str) -> list[dict[str, Any]]:
        found = self.by_ref(ref)
        return list(found[1].get("pads", [])) if found else []

    def label(self, item_id: str) -> str:
        return describe(self.items.get(item_id, {"type": "?"}))


def describe(item: dict[str, Any]) -> str:
    kind = item.get("type")
    if kind == "footprint":
        return f"{item.get('ref', '?')} ({item.get('value', '')})".strip()
    if kind in ("track", "arc"):
        return f"pista {item.get('net') or 'sin net'} {item.get('width_mm', '?')} mm en {item.get('layer')}"
    if kind == "via":
        return f"vía {item.get('net') or 'sin net'}"
    if kind == "zone":
        return f"zona {item.get('net') or item.get('name') or ''}".strip()
    if kind == "group":
        return f"grupo {item.get('name', '')}".strip()
    return kind or "item"


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, abs_tol=EPS_MM)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b):
        return all(_close(x, y) for x, y in zip(a, b))
    return a == b


def diff(before: BoardSnapshot | None, after: BoardSnapshot,
         ai_ids: set[str] | frozenset[str] = frozenset()) -> list[ChangeEvent]:
    """Lista de cambios entre dos fotos. Los items que tocó la IA en ese
    intervalo (ai_ids) se marcan como suyos; el resto los hizo la persona."""
    if before is None:
        return []
    events: list[ChangeEvent] = []

    def origin(item_id: str) -> str:
        return "ia" if item_id in ai_ids else "persona"

    for item_id, item in after.items.items():
        old = before.items.get(item_id)
        if old is None:
            events.append(ChangeEvent(origin(item_id), "añadido", item.get("type", "?"),
                                      item_id, describe(item)))
            continue
        changed = {}
        for key in TRACKED.get(item.get("type", ""), ()):
            if not _close(old.get(key), item.get(key)):
                changed[key] = {"antes": old.get(key), "ahora": item.get(key)}
        if changed:
            events.append(ChangeEvent(origin(item_id), "modificado", item.get("type", "?"),
                                      item_id, describe(item), changed))
    for item_id, item in before.items.items():
        if item_id not in after.items:
            events.append(ChangeEvent(origin(item_id), "borrado", item.get("type", "?"),
                                      item_id, describe(item)))
    if before.selection != after.selection:
        labels = [after.label(i) for i in after.selection]
        events.append(ChangeEvent("persona", "seleccion", "seleccion", ",".join(after.selection),
                                  ", ".join(labels) or "nada",
                                  {"antes": before.selection, "ahora": after.selection}))
    return events


_VERBS = {  # (quién, verbo) según quién lee el resumen
    "persona": {"ui": ("Tú", {"añadido": "añadiste", "borrado": "borraste",
                             "modificado": "cambiaste", "seleccion": "seleccionaste"}),
                "ia": ("La persona", {"añadido": "añadió", "borrado": "borró",
                                      "modificado": "cambió", "seleccion": "seleccionó"})},
    "ia": {"ui": ("La IA", {"añadido": "añadió", "borrado": "borró",
                            "modificado": "cambió", "seleccion": "seleccionó"}),
           "ia": ("Tú", {"añadido": "añadiste", "borrado": "borraste",
                         "modificado": "cambiaste", "seleccion": "seleccionaste"})},
}


def summarize_events(events: list[ChangeEvent], limit: int = 12,
                     reader: str = "ui") -> list[str]:
    """Frases cortas de lo que pasó. reader="ui" habla a la persona ("Tú moviste
    C12", "La IA añadió..."); reader="ia" habla a la IA ("La persona movió C12")."""
    lines = []
    for ev in events[-limit:]:
        who, verbs = _VERBS.get(ev.origin, _VERBS["persona"])[reader]
        extra = ""
        if ev.kind == "modificado" and {"x_mm", "y_mm"} & set(ev.fields):
            dx = _delta(ev.fields.get("x_mm"))
            dy = _delta(ev.fields.get("y_mm"))
            extra = f" (se movió {math.hypot(dx, dy):.2f} mm)"
        elif ev.kind == "modificado":
            extra = " (" + ", ".join(sorted(ev.fields)) + ")"
        lines.append(f"{who} {verbs[ev.kind]} {ev.label}{extra}")
    return lines


def _delta(change: dict[str, Any] | None) -> float:
    if not change:
        return 0.0
    try:
        return float(change["ahora"]) - float(change["antes"])
    except (TypeError, ValueError, KeyError):
        return 0.0
