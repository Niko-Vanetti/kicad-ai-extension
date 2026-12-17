"""Marcas visuales sobre la placa real.

Dos caminos, y los dos se ven dentro del editor de PCB de KiCad:

1. Dibujo en una capa de usuario (por defecto Cmts.User, que el editor llama
   User.Comments): un círculo en
   el punto exacto, una flecha hasta el pad que lo motiva y una etiqueta con
   el valor y el motivo corto. Todo va en un grupo llamado "kicad-ai:marcas"
   y se crea o se borra en un solo commit, así que ensucia el historial de
   deshacer lo mínimo y se quita con un botón. KiCad pinta la capa con el
   color que tenga asignado: el color exacto (rojo para lo crítico) se ve en
   la vista previa de la ventana del chat.
2. Marcador de DRC (InjectDrcError): la flecha roja o amarilla nativa de
   KiCad, enlazada a los items. Cada uno es un paso de deshacer, por eso se
   reserva para lo crítico y se puede desactivar.

Este archivo solo calcula qué dibujar (en mm). Quien lo dibuja es el
adaptador de KiCad (kipy_board.py).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .model import Recommendation

GROUP_NAME = "kicad-ai:marcas"
DEFAULT_LAYER = "Cmts.User"   # la capa "User.Comments" del editor

RADIUS_MM = {"info": 0.8, "warning": 1.2, "critical": 1.6}
STROKE_MM = {"info": 0.1, "warning": 0.15, "critical": 0.25}
TEXT_MM = 0.8


@dataclass
class Primitive:
    shape: str                       # circle | line | text
    layer: str
    points: list[tuple[float, float]]  # circle: [centro, punto del radio]; line: [a, b]; text: [pos]
    width_mm: float = 0.15
    text: str = ""
    severity: str = "warning"        # para la vista previa (rojo, ámbar, azul)
    rec_id: str | None = None


@dataclass
class Mark:
    """Una marca suelta que no es recomendación: una medición del simulador
    (multímetro, osciloscopio, diferencia entre capas) que se quiere ver en la
    placa. La tarea del simulador produce estos datos; aquí solo se pintan."""

    x_mm: float
    y_mm: float
    text: str
    layer: str = DEFAULT_LAYER
    severity: str = "info"
    id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def short_label(rec: Recommendation) -> str:
    value = rec.part.value if rec.part and rec.part.value else ""
    head = {"capacitor": "C", "inductor": "L", "ferrite": "FB", "tvs": "TVS",
            "resistor": "R", "diode": "D", "via": "Vía", "track_width": "Ancho",
            "move": "Mover", "keepout": "Zona prohibida",
            "measurement": "Medida"}.get(rec.kind, "IA")
    ev = rec.evidence[0] if rec.evidence else None
    why = ""
    if ev and ev.value is not None:
        why = f" · {ev.quantity} {ev.value:g} {ev.unit}".rstrip()
    return f"[{rec.id}] {head} {value}{why}".replace("  ", " ").strip()


def primitives_for(recs: list[Recommendation], pads_lookup=None, layer: str = DEFAULT_LAYER,
                   marks: list[Mark] | None = None) -> list[Primitive]:
    """Qué dibujar para cada recomendación abierta y cada medición.

    pads_lookup(ref, pad) -> (x_mm, y_mm) o None: posición del pad que
    motiva la recomendación, para dibujar la flecha hasta él."""
    out: list[Primitive] = []
    for rec in recs:
        a = rec.anchor
        r = RADIUS_MM.get(rec.severity, 1.2)
        w = STROKE_MM.get(rec.severity, 0.15)
        center = (a.x_mm, a.y_mm)
        out.append(Primitive("circle", layer, [center, (a.x_mm + r, a.y_mm)], w,
                             severity=rec.severity, rec_id=rec.id))
        if rec.severity == "critical":  # doble anillo: se distingue aunque la capa no sea roja
            out.append(Primitive("circle", layer, [center, (a.x_mm + r * 1.5, a.y_mm)], w / 2,
                                 severity=rec.severity, rec_id=rec.id))
        target = pads_lookup(a.near_ref, a.near_pad) if (pads_lookup and a.near_ref) else None
        if target:
            out.extend(_arrow(center, target, r, layer, w, rec))
        out.append(Primitive("text", layer, [(a.x_mm + r + 0.4, a.y_mm - r - 0.4)], w,
                             text=short_label(rec), severity=rec.severity, rec_id=rec.id))
    for mark in marks or []:
        out.append(Primitive("circle", mark.layer, [(mark.x_mm, mark.y_mm),
                                                    (mark.x_mm + 0.5, mark.y_mm)], 0.1,
                             severity=mark.severity))
        out.append(Primitive("text", mark.layer, [(mark.x_mm + 0.8, mark.y_mm - 0.8)], 0.1,
                             text=mark.text, severity=mark.severity))
    return out


def _arrow(start, end, r, layer, w, rec) -> list[Primitive]:
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = math.hypot(dx, dy)
    if dist <= r + 0.2:
        return []
    ux, uy = dx / dist, dy / dist
    a = (start[0] + ux * r, start[1] + uy * r)
    b = (end[0] - ux * 0.3, end[1] - uy * 0.3)
    head = 0.6
    left = (b[0] - head * (ux * math.cos(0.5) - uy * math.sin(0.5)),
            b[1] - head * (uy * math.cos(0.5) + ux * math.sin(0.5)))
    right = (b[0] - head * (ux * math.cos(-0.5) - uy * math.sin(-0.5)),
             b[1] - head * (uy * math.cos(-0.5) + ux * math.sin(-0.5)))
    return [Primitive("line", layer, [a, b], w, severity=rec.severity, rec_id=rec.id),
            Primitive("line", layer, [b, left], w, severity=rec.severity, rec_id=rec.id),
            Primitive("line", layer, [b, right], w, severity=rec.severity, rec_id=rec.id)]


def marker_message(rec: Recommendation) -> str:
    """Texto del marcador de DRC nativo (corto: KiCad lo muestra en una línea)."""
    return f"IA {rec.id}: {rec.title}. {rec.reason}"[:240]
