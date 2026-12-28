"""Lista de problemas de la placa para el asistente de KiCad AI.

Junta en una sola lista lo que revisa el simulador (desacoplo, corriente,
ESD, ferritas, pares) y dos revisiones de geometría que se hacen aquí:

- **Separación entre pistas:** tramos paralelos de nets distintas en la misma
  capa. Da la separación, la longitud en paralelo, la capacidad mutua y la
  diafonía estimada. Si la separación es menor que la mínima de la fábrica
  es un error; si la diafonía es alta, un problema de señal.
- **Distancia al borde:** cobre más cerca del borde de lo que fabrica la
  fábrica.

Cada problema lleva su tipo y su color (los mismos que dibuja el lienzo, ver
docs/DISENO_INTERFAZ.md), un título corto, el sitio, el detalle con las
medidas y de dónde sale cada una, y la zona en mm que hay que iluminar.
Son datos: nada se coloca ni se mueve en la placa.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable

from .sim.board import _point_seg  # noqa: F401  (distancia de punto a tramo)
from .sim.board import (SEVERITY_ORDER, Board, CopperLayer, Seg, line_params, rail_voltage,
                        review)

CATEGORIES = {
    "error": {"name": "Error", "color": "#FF4D4D", "order": 0},
    "senal": {"name": "Problema de señal", "color": "#FFD23F", "order": 1},
    "pieza": {"name": "Falta una pieza", "color": "#3DDC84", "order": 2},
    "mejora": {"name": "Mejora opcional", "color": "#5AA9FF", "order": 3},
}

# Reglas de JLCPCB para placas de 2 y 4 capas (las más comunes y baratas).
DEFAULT_MIN_CLEARANCE_MM = 0.127
DEFAULT_EDGE_CLEARANCE_MM = 0.3

# Diafonía a partir de la cual se avisa, y longitud en paralelo mínima.
CROSSTALK_LIMIT = 0.05
MIN_PARALLEL_MM = 3.0
MAX_ANGLE_DEG = 10.0

PART_TITLES = {
    "tvs": "Diodo TVS",
    "capacitor": "Condensador de desacople",
    "ferrita": "Ferrita",
    "bobina": "Bobina",
    "resistencia": "Resistencia",
}

EVIDENCE_LABELS = {
    "gap_mm": ("Separación", "mm"),
    "parallel_mm": ("En paralelo", "mm"),
    "mutual_pf": ("Capacidad mutua", "pF"),
    "crosstalk_pct": ("Diafonía estimada", "%"),
    "min_clearance_mm": ("Mínimo de la fábrica", "mm"),
    "edge_mm": ("Distancia al borde", "mm"),
    "min_edge_mm": ("Mínimo de la fábrica", "mm"),
    "height_mm": ("Altura sobre el plano", "mm"),
    "droop_mv": ("Caída de tensión", "mV"),
    "droop_pct": ("Caída", "%"),
    "rail_v": ("Alimentación", "V"),
    "load_a": ("Corriente de la carga", "A"),
    "rise_ns": ("Subida de la corriente", "ns"),
    "current_a": ("Corriente", "A"),
    "limit_a": ("Máximo de la pista", "A"),
    "width_mm": ("Ancho de la pista", "mm"),
    "drop_mv": ("Caída", "mV"),
    "v_load": ("Tensión en la carga", "V"),
    "a_mm": ("Longitud de la primera", "mm"),
    "b_mm": ("Longitud de la segunda", "mm"),
    "skew_ps": ("Desfase", "ps"),
    "kv": ("Descarga", "kV"),
    "peak_v": ("Pico en el pin", "V"),
    "pin_v": ("Pico en el pin", "V"),
    "hbm_v": ("Aguante del pin (HBM)", "V"),
}


@dataclass
class Problem:
    id: str
    category: str
    title: str
    summary: str
    detail: str
    x_mm: float
    y_mm: float
    layer: str
    area: tuple[float, float, float, float]   # x0, y0, x1, y1 en mm
    nets: list[str] = field(default_factory=list)
    near: dict = field(default_factory=dict)
    part: dict = field(default_factory=dict)
    evidence: list[dict] = field(default_factory=list)
    source: str = ""
    place: str = ""
    search: str = ""

    def to_dict(self) -> dict:
        cat = CATEGORIES[self.category]
        x0, y0, x1, y1 = self.area
        return {"id": self.id, "category": self.category, "category_name": cat["name"],
                "color": cat["color"], "title": self.title, "summary": self.summary,
                "detail": self.detail, "place": self.place, "x_mm": round(self.x_mm, 4),
                "y_mm": round(self.y_mm, 4), "layer": self.layer,
                "area": {"x0": round(x0, 4), "y0": round(y0, 4),
                         "x1": round(x1, 4), "y1": round(y1, 4)},
                "nets": self.nets, "near": self.near, "part": self.part,
                "evidence": self.evidence, "source": self.source, "search": self.search}


# ---------------------------------------------------------------------------
# Geometría


def _is_quiet(net: str) -> bool:
    """Nets que no sufren diafonía: tierra y alimentaciones."""
    name = net.rsplit("/", 1)[-1].upper()
    if re.search(r"(^|[^A-Z])(GND|AGND|DGND|PGND|VSS|EARTH|SHIELD)([^A-Z]|$)", name):
        return True
    return rail_voltage(net) is not None


def _seg_dir(s: Seg) -> tuple[float, float, float]:
    dx, dy = s.b[0] - s.a[0], s.b[1] - s.a[1]
    ln = math.hypot(dx, dy)
    if ln < 1e-9:
        return 0.0, 0.0, 0.0
    return dx / ln, dy / ln, ln


def _parallel(s1: Seg, s2: Seg, max_angle_deg: float = MAX_ANGLE_DEG):
    """Si dos tramos rectos corren en paralelo, devuelve (distancia entre ejes,
    longitud en paralelo, punto medio del tramo común sobre s1)."""
    ux, uy, l1 = _seg_dir(s1)
    vx, vy, l2 = _seg_dir(s2)
    if l1 == 0 or l2 == 0:
        return None
    if abs(ux * vy - uy * vx) > math.sin(math.radians(max_angle_deg)):
        return None
    # Proyección de s2 sobre la recta de s1.
    def along(p):
        return (p[0] - s1.a[0]) * ux + (p[1] - s1.a[1]) * uy

    def across(p):
        return (p[0] - s1.a[0]) * -uy + (p[1] - s1.a[1]) * ux

    t0, t1 = sorted((along(s2.a), along(s2.b)))
    lo, hi = max(0.0, t0), min(l1, t1)
    overlap = hi - lo
    if overlap <= 0:
        return None
    d = (abs(across(s2.a)) + abs(across(s2.b))) / 2
    mid_t = (lo + hi) / 2
    mid = (s1.a[0] + ux * mid_t, s1.a[1] + uy * mid_t)
    return d, overlap, mid


def _layer_of(board: Board, name: str) -> CopperLayer:
    return board.layers.get(name) or CopperLayer(name)


def _height(lay: CopperLayer) -> float:
    if lay.inner and lay.b_mm > 0:
        return lay.b_mm / 2
    return max(lay.h_mm, 0.02)


def coupling(center_mm: float, height_mm: float) -> float:
    """Coeficiente de acoplo de dos pistas sobre un plano (regla de Johnson y
    Graham, «High-Speed Digital Design»): 1 / (1 + (D/H)^2). Es la fracción
    de la capacidad propia que es mutua, y la diafonía cercana aproximada."""
    return 1.0 / (1.0 + (center_mm / max(height_mm, 1e-3)) ** 2)


def _buckets(segs: list[Seg], cell: float):
    grid: dict[tuple[str, int, int], list[int]] = defaultdict(list)
    for i, s in enumerate(segs):
        x0, x1 = sorted((s.a[0], s.b[0]))
        y0, y1 = sorted((s.a[1], s.b[1]))
        pad = s.width_mm / 2 + cell
        for gx in range(int(math.floor((x0 - pad) / cell)), int(math.floor((x1 + pad) / cell)) + 1):
            for gy in range(int(math.floor((y0 - pad) / cell)), int(math.floor((y1 + pad) / cell)) + 1):
                grid[(s.layer, gx, gy)].append(i)
    return grid


def check_spacing(board: Board, min_clearance_mm: float | None = None,
                  limit: float = CROSSTALK_LIMIT, min_parallel_mm: float = MIN_PARALLEL_MM,
                  reach_mm: float = 1.5) -> list[Problem]:
    """Pistas paralelas de nets distintas: separación y capacidad parásita."""
    min_clear = (min_clearance_mm if min_clearance_mm is not None
                 else float(board.fab.get("min_clearance_mm", DEFAULT_MIN_CLEARANCE_MM)))
    segs = [s for s in board.segs if s.net]
    grid = _buckets(segs, reach_mm)
    seen: set[tuple[int, int]] = set()
    pairs: dict[tuple[str, str, str], dict] = {}
    seg_nets = [s.net for s in segs]
    sin_max = math.sin(math.radians(MAX_ANGLE_DEG))
    dirs = [_seg_dir(s) for s in segs]
    c_cache: dict[tuple[float, str], float] = {}

    for idx in grid.values():
        for a_pos, i in enumerate(idx):
            net_i = seg_nets[i]
            for j in idx[a_pos + 1:]:
                # La misma net no cuenta: se descarta antes de mirar nada más.
                if seg_nets[j] == net_i:
                    continue
                key = (i, j) if i < j else (j, i)
                if key in seen:
                    continue
                seen.add(key)
                s1, s2 = segs[key[0]], segs[key[1]]
                if s1.layer != s2.layer:
                    continue
                # Lo mismo que hace _parallel con el ángulo, sin repetir las raíces.
                ux, uy, l1 = dirs[key[0]]
                vx, vy, l2 = dirs[key[1]]
                if l1 == 0 or l2 == 0 or abs(ux * vy - uy * vx) > sin_max:
                    continue
                hit = _parallel(s1, s2)
                if hit is None:
                    continue
                d, overlap, mid = hit
                gap = d - (s1.width_mm + s2.width_mm) / 2
                if gap > reach_mm:
                    continue
                nets = tuple(sorted((s1.net, s2.net)))
                rec = pairs.setdefault((nets[0], nets[1], s1.layer), {
                    "parallel": 0.0, "gap": math.inf, "center": d, "mid": mid,
                    "mid_len": 0.0, "width": (s1.width_mm + s2.width_mm) / 2,
                    "pts": [], "mutual_pf": 0.0, "k": 0.0})
                lay = _layer_of(board, s1.layer)
                ckey = (rec["width"], s1.layer)
                c_pf = c_cache.get(ckey)
                if c_pf is None:
                    c_pf = c_cache[ckey] = line_params(rec["width"], lay)["c_pf_per_mm"]
                k = coupling(d, _height(lay))
                rec["parallel"] += overlap
                rec["mutual_pf"] += k * c_pf * overlap
                rec["k"] = max(rec["k"], k)
                if gap < rec["gap"]:
                    rec["gap"], rec["center"] = gap, d
                if overlap > rec["mid_len"]:
                    rec["mid"], rec["mid_len"] = mid, overlap
                rec["pts"] += [s1.a, s1.b, s2.a, s2.b]

    out: list[Problem] = []
    for (n1, n2, layer), rec in pairs.items():
        gap = rec["gap"]
        too_close = gap < min_clear - 1e-6
        quiet = _is_quiet(n1) or _is_quiet(n2)
        noisy = (rec["k"] >= limit and rec["parallel"] >= min_parallel_mm and not quiet)
        if not (too_close or noisy):
            continue
        lay = _layer_of(board, layer)
        xs = [p[0] for p in rec["pts"]]
        ys = [p[1] for p in rec["pts"]]
        evidence = [
            _ev("gap_mm", gap, "geometría de las pistas"),
            _ev("parallel_mm", rec["parallel"], "geometría de las pistas"),
            _ev("mutual_pf", rec["mutual_pf"], "capacidad por mm de la línea × acoplo"),
            _ev("crosstalk_pct", rec["k"] * 100, "regla 1/(1+(D/H)²)"),
            _ev("height_mm", _height(lay), "stackup de la placa"),
        ]
        name = f"{_short(n1)} y {_short(n2)}"
        if too_close:
            evidence.insert(1, _ev("min_clearance_mm", min_clear,
                                   board.fab.get("name") or "reglas de JLCPCB"))
            category, title = "error", "Pistas más juntas de lo que se fabrica"
            summary = (f"{name} quedan a {gap:.3f} mm y la fábrica pide al menos "
                       f"{min_clear:.3f} mm.")
            detail = (f"En {layer}, {name} corren a {gap:.3f} mm de borde a borde durante "
                      f"{rec['parallel']:.1f} mm. Por debajo de {min_clear:.3f} mm la fábrica "
                      "no garantiza que no queden unidas. Sepáralas o estrecha un poco las pistas.")
        else:
            category, title = "senal", "Pistas paralelas con diafonía"
            summary = (f"{name}: {rec['parallel']:.1f} mm en paralelo, "
                       f"{rec['mutual_pf']:.2f} pF entre ellas.")
            detail = (f"En {layer}, {name} corren juntas {rec['parallel']:.1f} mm a "
                      f"{gap:.3f} mm. Se acoplan unos {rec['mutual_pf']:.2f} pF y cerca del "
                      f"{rec['k'] * 100:.0f} % de un flanco pasa de una a otra. Sepáralas hasta "
                      "unas tres veces la altura sobre el plano o pon tierra entre ellas.")
        out.append(Problem(
            id=f"sep-{layer}-{_slug(n1)}-{_slug(n2)}", category=category, title=title,
            summary=summary, detail=detail, x_mm=rec["mid"][0], y_mm=rec["mid"][1],
            layer=layer, area=_grow((min(xs), min(ys), max(xs), max(ys)), 0.3),
            nets=[n1, n2], evidence=evidence, source="geometría de la placa",
            search=(f"Revisa la separación entre {n1} y {n2} en {layer} y propón cómo "
                    "separarlas sin romper el ruteo.")))
    return out


class _EdgeIndex:
    """Distancia al borde como `Board.edge_distance`, mirando solo los tramos
    del borde cercanos. Si ninguno está a menos de `reach`, devuelve `reach`
    (el punto está lejos y no importa cuánto). Dentro de `reach` da la misma
    distancia que `Board.edge_distance`."""

    def __init__(self, board: Board, reach: float, cell: float = 2.0) -> None:
        self.board = board
        self.reach = reach
        self.cell = max(cell, reach)
        self.grid: dict[tuple[int, int], list[tuple]] = defaultdict(list)
        for a, b in board.edges or ():
            gx0, gx1 = sorted((self._c(a[0]), self._c(b[0])))
            gy0, gy1 = sorted((self._c(a[1]), self._c(b[1])))
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    self.grid[(gx, gy)].append((a, b))

    def _c(self, v: float) -> int:
        return int(math.floor(v / self.cell))

    def distance(self, x: float, y: float) -> float | None:
        board = self.board
        if not board.outline:
            return None
        x0, x1, y0, y1 = board.outline
        box = min(x - x0, x1 - x, y - y0, y1 - y)
        if not board.edges or box < 0:
            return box
        best = None
        seen: set[int] = set()
        r = self.reach
        for gx in range(self._c(x - r), self._c(x + r) + 1):
            for gy in range(self._c(y - r), self._c(y + r) + 1):
                for seg in self.grid.get((gx, gy), ()):
                    if id(seg) in seen:
                        continue
                    seen.add(id(seg))
                    d = _point_seg((x, y), seg[0], seg[1])
                    if best is None or d < best:
                        best = d
        return r if best is None or best > r else best


def check_edge(board: Board, min_edge_mm: float | None = None) -> list[Problem]:
    """Cobre más cerca del borde de lo que fabrica la fábrica."""
    if not board.outline:
        return []
    limit = (min_edge_mm if min_edge_mm is not None
             else float(board.fab.get("edge_clearance_mm", DEFAULT_EDGE_CLEARANCE_MM)))
    worst: dict[str, tuple[float, tuple[float, float], str, list]] = {}

    def note(net: str, dist: float, xy, layer: str, pts) -> None:
        if dist >= limit - 1e-6:
            return
        prev = worst.get(net)
        if prev is None or dist < prev[0]:
            worst[net] = (dist, xy, layer, list(pts))
        else:
            prev[3].extend(pts)

    widest = max([s.width_mm / 2 for s in board.segs] + [max(p.size) / 2 for p in board.pads]
                 + [0.0])
    edge = _EdgeIndex(board, reach=limit + widest + 0.01)
    for s in board.segs:
        for p in (s.a, s.b):
            d = edge.distance(*p)
            if d is not None:
                note(s.net or "(sin net)", d - s.width_mm / 2, p, s.layer, [s.a, s.b])
    for p in board.pads:
        d = edge.distance(p.x, p.y)
        if d is not None and p.net:
            note(p.net, d - max(p.size) / 2, (p.x, p.y), p.layers[0] if p.layers else "F.Cu",
                 [(p.x, p.y)])

    out = []
    for net, (dist, xy, layer, pts) in worst.items():
        xs = [q[0] for q in pts]
        ys = [q[1] for q in pts]
        out.append(Problem(
            id=f"borde-{_slug(net)}", category="error", title="Cobre muy cerca del borde",
            summary=f"{_short(net)} queda a {max(dist, 0):.2f} mm del borde; el mínimo es {limit:.2f} mm.",
            detail=(f"El cobre de {_short(net)} en {layer} llega a {max(dist, 0):.2f} mm del borde "
                    f"de la placa. La fábrica pide {limit:.2f} mm para que el corte no lo "
                    "toque. Mueve la pista o el pad hacia dentro."),
            x_mm=xy[0], y_mm=xy[1], layer=layer, area=_grow((min(xs), min(ys), max(xs), max(ys)), 0.4),
            nets=[net],
            evidence=[_ev("edge_mm", max(dist, 0), "borde de la placa"),
                      _ev("min_edge_mm", limit, board.fab.get("name") or "reglas de JLCPCB")],
            source="geometría de la placa",
            search=f"Propón cómo alejar del borde el cobre de {net} en {layer}."))
    return out


# ---------------------------------------------------------------------------
# Recomendaciones del simulador


def _category_of(rec: dict) -> str:
    if rec.get("kind") in PART_TITLES:
        return "pieza"
    sev = rec.get("severity", "info")
    if rec.get("check") == "longitud":
        return "senal"
    if sev == "rojo":
        return "error"
    if sev == "amarillo":
        return "senal"
    return "mejora"


def _title_of(rec: dict, category: str) -> str:
    if category == "pieza":
        return PART_TITLES[rec["kind"]]
    if rec.get("kind") == "mover" and rec.get("check") == "esd":
        return "Protección lejos del conector"
    return {"corriente": "Pista estrecha para su corriente", "longitud": "Par desigualado",
            "desacoplo": "Desacople lejos del integrado"}.get(rec.get("check", ""),
                                                             rec.get("message", "Revisar"))


def from_recommendation(rec: dict) -> Problem:
    category = _category_of(rec)
    title = _title_of(rec, category)
    ev_src = str(rec.get("evidence", {}).get("source", ""))
    evidence = [_ev(k, v, ev_src) for k, v in rec.get("evidence", {}).items()
                if k in EVIDENCE_LABELS and isinstance(v, (int, float)) and not isinstance(v, bool)]
    part = rec.get("part") or {}
    near = rec.get("near") or {}
    x, y = rec.get("x_mm", 0.0), rec.get("y_mm", 0.0)
    r = 1.2 if category == "pieza" else 1.0
    where = f" cerca de {near['ref']}" if near.get("ref") else ""
    if category == "pieza":
        value = part.get("value") or ""
        search = (f"Busca en mis bibliotecas de KiCad el {title.lower()} adecuado para "
                  f"{rec.get('net', '')}{where}" + (f" ({value})" if value else "") +
                  ". Explica por qué lo eliges y no lo coloques hasta que te lo diga.")
    else:
        search = f"Explícame cómo resolver esto en la placa: {rec.get('message', title)}{where}."
    return Problem(
        id=str(rec.get("id")), category=category, title=title,
        summary=str(rec.get("message", "")), detail=str(rec.get("reason", "")),
        x_mm=x, y_mm=y, layer=str(rec.get("layer", "")), area=(x - r, y - r, x + r, y + r),
        nets=[n.strip() for n in str(rec.get("net", "")).split(" / ") if n.strip()],
        near=near, part=part, evidence=evidence, source=ev_src, search=search)


# ---------------------------------------------------------------------------


# Lo que ya cubre otra revisión de esta lista, o no es un sitio de la placa.
_AUDIT_SKIP = {"desacoplo", "bom", "silk_visible", "silk_legible", "puntos_prueba"}


def from_audit(board: Board) -> list[Problem]:
    """Un problema por comprobación de kicad_ai/audit que no se cumple, en su primer
    sitio; el detalle lista los demás. Así una placa con cien vías iguales no
    llena el panel."""
    from .audit import FAIL, WARN, audit_board
    out = []
    for chk in audit_board(board)["checks"]:
        if chk["status"] not in (FAIL, WARN) or not chk["spots"] or chk["id"] in _AUDIT_SKIP:
            continue
        spot = chk["spots"][0]
        x, y = spot["x_mm"], spot["y_mm"]
        category = ("error" if chk["status"] == FAIL else
                    "senal" if chk["row"] == 15 else "mejora")
        more = [f"{s['text']} en ({s['x_mm']:.1f}, {s['y_mm']:.1f})" for s in chk["spots"][1:]]
        detail = f"{spot['text']}. Límite: {chk['limit']}. Fuente ({chk['kind']}): {chk['source']}."
        if more:
            detail += f" También: {'; '.join(more)}."
        if chk["total"] > len(chk["spots"]):
            detail += f" Hay {chk['total']} en total."
        out.append(Problem(
            id=f"audit-{chk['id']}", category=category, title=chk["title"], summary=chk["result"],
            detail=detail, x_mm=x, y_mm=y, layer=spot["layer"], area=(x - 1, y - 1, x + 1, y + 1),
            nets=spot["nets"], near={"ref": spot["ref"]} if spot["ref"] else {},
            source=chk["source"],
            search=f"Explícame cómo resolver esto en la placa: {chk['title']}. {spot['text']}."))
    return out


def from_layout(board: Board, board_path: str | None = None) -> list[Problem]:
    """Reglas de colocación y ruteo de los datasheets que no se cumplen."""
    from .layout import evaluate, rules_of
    out = []
    for f in evaluate(board, rules_of(board, board_path)):
        if f.ok is not False:
            continue
        detail = f"{f.measured}. Se pide: {f.limit}. Fuente: {f.source}."
        if not f.verified:
            detail += " La cita no se comprobó contra el PDF."
        if f.suggestion:
            spot = f.suggestion
            detail += f" Sitio sugerido: ({spot['x_mm']}, {spot['y_mm']}) mm"
            detail += f", girada a {spot['rotation_deg']:g}°." if spot.get("turns") else "."
        out.append(Problem(
            id=f.id, category=f.severity, title=f.title, summary=f.measured, detail=detail,
            x_mm=f.x, y_mm=f.y, layer=f.layer, area=(f.x - 1, f.y - 1, f.x + 1, f.y + 1),
            nets=f.nets, near={"ref": f.ref}, source=f.source,
            search=f"Explícame cómo resolver esto en la placa: {f.title}. {f.measured}."))
    return out


@dataclass
class _Chip:
    """Una pieza de la placa con sus pines, como la da el esquema."""
    ref: str
    value: str
    part: str
    pins: dict


def board_chips(board: Board) -> list[_Chip]:
    out = {ref: _Chip(ref, p.value, p.footprint.rsplit(":", 1)[-1], {})
           for ref, p in board.parts.items()}
    for pad in board.pads:
        if pad.ref in out:
            out[pad.ref].pins[pad.pad] = pad
    return list(out.values())


def from_faults(components, board: Board | None = None) -> list[Problem]:
    """Integrados con más tensión de la que aguantan, según su ficha, y los que no la tienen."""
    from .sim.damage import say, static_faults, without_ficha
    components = list(components)
    out = []
    if missing := without_ficha(components):
        names = ", ".join(f"{c.ref} ({c.value})" for c in missing[:4])
        names += f" y {len(missing) - 4} más" if len(missing) > 4 else ""
        part = board.parts.get(missing[0].ref) if board else None
        x, y = (part.x, part.y) if part else (0.0, 0.0)
        out.append(Problem(
            id="sin-ficha", category="mejora", title="No sé cuánta tensión aguantan algunos chips",
            summary=names, detail=f"Sin ficha de funcionamiento: {names}. La IA la hace leyendo la "
            "hoja de datos oficial y sirve también para los demás.",
            x_mm=x, y_mm=y, layer=part.layer if part else "", area=(x - 1, y - 1, x + 1, y + 1),
            near={"ref": missing[0].ref}, source="Fichas de KiCad AI",
            search=f"Haz la ficha de tensiones de {names} con su hoja de datos oficial."))
    for f in static_faults(components):
        part = board.parts.get(f.ref) if board else None
        x, y = (part.x, part.y) if part else (0.0, 0.0)
        out.append(Problem(
            id=f"tension-{f.ref}", category="error", title=f"{f.ref} se quemaría",
            summary=f"Le llegan {say(f.value, 'V')} y aguanta {say(f.limit, 'V')}",
            detail=f"{f.text}. Está conectado a {_short(f.nets[0])}. {f.source}",
            x_mm=x, y_mm=y, layer=part.layer if part else "", near={"ref": f.ref},   # el aviso va en la pieza
            area=(x - 1, y - 1, x + 1, y + 1), source=f.source,
            search=f"{f.text}. ¿Cómo lo alimento bien?"))
    return out


def from_missing(components: dict) -> list[Problem]:
    """Piezas externas que el datasheet de un integrado exige y el esquema no tiene."""
    from .parts.board import missing
    return [Problem(id=f"externa-{m['ref']}-{_slug(m['text'])}", category="error", title="Falta una pieza que pide el datasheet",
                    summary=m["text"], detail=f"{m['text']}. Datasheet, pág. {m['page']}: «{m['quote']}».",
                    near={"ref": m["ref"]}, source=f"Datasheet, pág. {m['page']}",
                    search=f"{m['text']}. Ponlo tú.") for m in missing(components)]


def schematic_problems(schematic: str, kicad_cli: str | None = None) -> list[Problem]:
    """Lo que se puede saber del esquema sin placa y sin simular."""
    from .sim.panel import components_of
    components = components_of(schematic, kicad_cli)
    problems = from_faults(components.values()) + from_missing(components)
    for p in problems:
        p.place = f"esquema · {p.near['ref']}"
    return problems


def merge(found: dict, extra: list[Problem]) -> dict:
    """Suma los problemas del esquema a los de la placa, sin repetir."""
    known = {p["id"] for p in found["problems"]}
    new = [p for p in extra if p.id not in known]
    for p in new:
        found["counts"][p.category] += 1
    found["problems"] = sorted([p.to_dict() for p in new] + found["problems"],
                               key=lambda p: CATEGORIES[p["category"]]["order"])
    return found


def no_board(problems: list[Problem], source: str) -> dict:
    """La lista cuando el proyecto todavía no tiene placa."""
    return merge({"source": source, "problems": [],
                  "board_state": ["El proyecto todavía no tiene placa: revisé solo la alimentación "
                                  "del esquema."],
                  "counts": dict.fromkeys(CATEGORIES, 0),
                  "categories": {k: {"name": v["name"], "color": v["color"]}
                                 for k, v in CATEGORIES.items()}}, problems)


def board_problems(board: Board, checks: Iterable[str] | None = None,
                   board_path: str | None = None, **review_args) -> dict:
    """Todos los problemas de la placa, ordenados por tipo y gravedad."""
    problems: list[Problem] = []
    state: list[str] = []
    wanted = set(checks) if checks is not None else None

    def on(name: str) -> bool:
        return wanted is None or name in wanted

    if on("separacion"):
        problems += check_spacing(board)
    if on("borde"):
        problems += check_edge(board)
    if on("tension") and board.parts:
        problems += from_faults(board_chips(board), board)
    if on("datasheet") and board.tree is not None:
        try:
            problems += from_layout(board, board_path)
        except Exception as exc:
            state.append(f"No pude comprobar las reglas de los datasheets: {exc}")
    if on("auditoria") and board.tree is not None and board.parts:
        try:
            problems += from_audit(board)
        except Exception as exc:   # un archivo raro no debe tapar las demás revisiones
            state.append(f"No pude completar la auditoría: {exc}")
    sim_checks = [c for c in ("desacoplo", "corriente", "esd", "ferrita", "longitud") if on(c)]
    if sim_checks and board.parts:
        try:
            out = review(board, checks=sim_checks, **review_args)
            state += out.get("board_state", [])
            problems += [from_recommendation(r) for r in out["recommendations"]]
        except Exception as exc:   # el simulador puede faltar; la geometría sigue sirviendo
            state.append(f"No pude simular la placa: {exc}")
    elif not board.parts:
        state.append("La placa no tiene huellas todavía, así que no hay nada que revisar.")

    for p in problems:
        p.place = _place(board, p)
    problems.sort(key=lambda p: (CATEGORIES[p.category]["order"], p.layer, p.id))
    counts = {c: sum(1 for p in problems if p.category == c) for c in CATEGORIES}
    return {"source": board.source, "board_state": state,
            "problems": [p.to_dict() for p in problems], "counts": counts,
            "categories": {k: {"name": v["name"], "color": v["color"]}
                           for k, v in CATEGORIES.items()}}


# ---------------------------------------------------------------------------


def _ev(key: str, value: float, source: str) -> dict:
    label, unit = EVIDENCE_LABELS[key]
    digits = 3 if unit == "mm" and abs(value) < 1 else (2 if abs(value) < 10 else 1)
    return {"key": key, "label": label, "value": round(float(value), digits), "unit": unit,
            "text": f"{value:.{digits}f} {unit}", "source": source}


def _grow(box, by: float):
    x0, y0, x1, y1 = box
    return (x0 - by, y0 - by, x1 + by, y1 + by)


def _short(net: str) -> str:
    return net.rsplit("/", 1)[-1] or net


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9+_-]+", "_", text.strip("/")) or "net"


def _place(board: Board, p: Problem) -> str:
    layer = p.layer or "placa"
    if p.near.get("ref"):
        return f"{layer} · junto a {p.near['ref']}"
    best, dist = None, math.inf
    for part in board.parts.values():
        d = math.hypot(part.x - p.x_mm, part.y - p.y_mm)
        if d < dist:
            best, dist = part.ref, d
    return f"{layer} · cerca de {best}" if best else layer


__all__ = ["CATEGORIES", "Problem", "board_problems", "check_edge", "check_spacing",
           "coupling", "from_recommendation", "SEVERITY_ORDER"]
