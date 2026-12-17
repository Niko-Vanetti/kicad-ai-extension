"""Propiedades por net: longitud, retraso e impedancia de las pistas.

Cada net puede llevar una línea de transmisión entre el componente que maneja
la señal y cada componente que la recibe. La longitud sale de la PCB real
(API IPC de KiCad 10) o la escribe la persona o el agente, por ejemplo
"CLK_A a 15 mm y CLK_B a 16 mm", para ver cuánto se desfasan.

Modelo usado: línea sin pérdidas de ngspice (elemento T) con
TD = longitud × retraso por mm y Z0 = impedancia de la pista.
Para pérdidas (pistas largas, frecuencias altas) ngspice tiene LTRA y TXL;
quedan para una fase siguiente.
"""

from __future__ import annotations

import heapq
import math
import re
from dataclasses import dataclass, field

from .circuit import Circuit, spice_node

C_MM_PER_PS = 0.299792458  # luz en el vacío


def delay_ps_per_mm(er: float, outer_layer: bool = True, width_mm: float | None = None,
                    height_mm: float | None = None) -> float:
    """Retraso de propagación por mm.

    Capa interna (stripline): todo el campo va por el dieléctrico, er_eff = er.
    Capa externa (microcinta): parte del campo va por el aire; con ancho y
    altura se usa la fórmula de Hammerstad, y sin ellos una estimación
    típica de er_eff ≈ 0.75·er + 0.25.
    """
    if not outer_layer:
        eeff = er
    elif width_mm and height_mm:
        eeff = (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 * height_mm / width_mm)
    else:
        eeff = 0.75 * er + 0.25
    return math.sqrt(eeff) / C_MM_PER_PS


@dataclass
class NetLine:
    net: str
    driver: str                                  # referencia del que maneja la señal
    length_mm: float | None = None               # igual para todos los receptores
    branches: dict[str, float] = field(default_factory=dict)  # {ref receptor: mm}
    delay_ps_per_mm: float = field(default_factory=lambda: delay_ps_per_mm(4.3))
    z0_ohm: float = 50.0
    source: str = "manual"                       # "manual" o "pcb"

    def length_for(self, ref: str) -> float | None:
        if ref in self.branches:
            return self.branches[ref]
        return self.length_mm

    def delay_s(self, ref: str) -> float:
        length = self.length_for(ref) or 0.0
        return length * self.delay_ps_per_mm * 1e-12

    def to_dict(self) -> dict:
        return {"net": self.net, "driver": self.driver, "length_mm": self.length_mm,
                "branches": self.branches, "delay_ps_per_mm": round(self.delay_ps_per_mm, 3),
                "z0_ohm": self.z0_ohm, "source": self.source}


def apply_lines(circuit: Circuit, lines: list[NetLine]) -> tuple[dict, list[str]]:
    """Intercala una línea T entre el que maneja la señal y cada receptor.
    Devuelve (renombres de nodos por componente, líneas de SPICE nuevas)."""
    rename: dict[str, dict[str, str]] = {}
    extra: list[str] = []
    for line in lines:
        node = spice_node(line.net)
        components = {part.component for part, _ in circuit.pins_on(node)}
        if not any(c.lower() == line.driver.lower() for c in components):
            raise ValueError(f"{line.driver} no está conectado al net {line.net}")
        for comp in sorted(components):
            if comp.lower() == line.driver.lower():
                continue
            length = line.length_for(comp)
            if not length:
                continue
            far = f"{node}__{comp}"
            rename.setdefault(comp, {})[node] = far
            td = line.delay_s(comp)
            safe = re.sub(r"\W", "_", f"{node}_{comp}")
            extra.append(f"T_{safe} {node} {circuit.ground} {far} {circuit.ground} "
                         f"Z0={line.z0_ohm:g} TD={td:.6g}")
    return rename, extra


# ---------------------------------------------------------------------------
# Longitud de cada ramal a partir de la geometría de la PCB

@dataclass
class Segment:
    start: tuple[float, float]  # mm
    end: tuple[float, float]
    length_mm: float            # longitud real (un arco no es su cuerda)
    layer: str = ""


@dataclass
class PadPoint:
    ref: str
    pad: str
    position: tuple[float, float]  # mm
    reach_mm: float = 0.8          # radio en el que una pista toca el pad


def branch_lengths(segments: list[Segment], pads: list[PadPoint], driver: str,
                   via_points: list[tuple[float, float]] | None = None,
                   via_length_mm: float = 0.0) -> dict[str, float]:
    """Longitud de pista desde el pad del que maneja la señal hasta cada
    receptor, siguiendo las pistas (camino más corto). Una vía une las capas
    en su punto y suma `via_length_mm` (el grosor de la placa entre capas)."""

    def key(p: tuple[float, float]) -> tuple[int, int]:
        return (round(p[0] * 1000), round(p[1] * 1000))  # 1 µm

    graph: dict[tuple, list[tuple[tuple, float]]] = {}

    def link(a, b, w):
        graph.setdefault(a, []).append((b, w))
        graph.setdefault(b, []).append((a, w))

    vias = {key(v) for v in (via_points or [])}
    for seg in segments:
        a = (key(seg.start), seg.layer)
        b = (key(seg.end), seg.layer)
        link(a, b, seg.length_mm)
    # vías: unen el mismo punto en capas distintas
    by_point: dict[tuple, list] = {}
    for node in list(graph):
        by_point.setdefault(node[0], []).append(node)
    for point, nodes in by_point.items():
        cost = via_length_mm if point in vias else 0.0
        for i in range(len(nodes)):
            for j in range(i + 1, len(nodes)):
                link(nodes[i], nodes[j], cost)
    # pads: se unen a los extremos de pista que caen dentro de su alcance
    for pad in pads:
        pnode = ("pad", pad.ref, pad.pad)
        for node in list(graph):
            if node[0] == "pad":
                continue
            x, y = node[0][0] / 1000, node[0][1] / 1000
            dist = math.hypot(x - pad.position[0], y - pad.position[1])
            if dist <= pad.reach_mm:
                link(pnode, node, 0.0)

    starts = [("pad", p.ref, p.pad) for p in pads if p.ref == driver]
    if not starts:
        raise ValueError(f"No encontré los pads de {driver} en este net")
    dist: dict = {}
    heap = [(0.0, s) for s in starts if s in graph]
    for _, s in heap:
        dist[s] = 0.0
    while heap:
        d, node = heapq.heappop(heap)
        if d > dist.get(node, math.inf):
            continue
        for nxt, w in graph.get(node, []):
            nd = d + w
            if nd < dist.get(nxt, math.inf):
                dist[nxt] = nd
                heapq.heappush(heap, (nd, nxt))
    result: dict[str, float] = {}
    for pad in pads:
        if pad.ref == driver:
            continue
        d = dist.get(("pad", pad.ref, pad.pad))
        if d is not None:
            result[pad.ref] = round(min(d, result.get(pad.ref, math.inf)), 3)
    return result
