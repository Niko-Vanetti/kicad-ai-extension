"""Cuentas de posición: del marco del módulo al de la placa y ajuste de cada
footprint para que sus pads caigan justo debajo de los pines del módulo.

Todo en mm con el eje y hacia abajo, como KiCad. Un ángulo positivo gira en
sentido antihorario en pantalla, igual que la orientación de un footprint.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable

Point = tuple[float, float]


def rotate(p: Point, deg: float) -> Point:
    """Giro antihorario en pantalla con y hacia abajo (igual que KiCad)."""
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    x, y = p
    return (x * c + y * s, y * c - x * s)


def _clean(v: float) -> float:
    r = round(v, 6)
    return 0.0 if r == 0 else r


@dataclass(frozen=True)
class Placement:
    """Dónde va el módulo: origen de su dibujo en la placa, giro y cara.

    side = "top": el módulo va encima de nuestra placa y lo vemos igual que en
    su vista superior. side = "bottom": va debajo, así que su vista superior
    se ve espejada desde arriba.
    """
    x: float
    y: float
    rotation: float = 0.0
    side: str = "top"

    def to_board(self, p: Point) -> Point:
        px, py = p
        if self.side == "bottom":
            px = -px
        rx, ry = rotate((px, py), self.rotation)
        return (_clean(self.x + rx), _clean(self.y + ry))

    def to_board_many(self, pts: Iterable[Point]) -> list[Point]:
        return [self.to_board(p) for p in pts]


def placement_for_center(spec, cx: float, cy: float, rotation: float = 0.0,
                         side: str = "top") -> Placement:
    """Placement que deja el centro del contorno del módulo en (cx, cy)."""
    x1, y1, x2, y2 = spec.bbox()
    center = ((x1 + x2) / 2, (y1 + y2) / 2)
    probe = Placement(0, 0, rotation, side).to_board(center)
    return Placement(cx - probe[0], cy - probe[1], rotation, side)


@dataclass
class Pad:
    number: str
    x: float
    y: float
    drill: float | None = None


@dataclass
class Fit:
    x: float
    y: float
    orientation: float
    mapping: dict[str, str]          # número de pad -> número de pin del módulo
    residual: float                  # peor distancia pad-pin, mm
    ambiguous: bool = False          # hay otra orientación igual de buena
    alternatives: list[float] = field(default_factory=list)


def pad_on_board(pad: Point, fp_x: float, fp_y: float, orientation: float,
                 back: bool = False) -> Point:
    """Posición en la placa de un pad dado en el marco de la biblioteca.
    En la cara de abajo KiCad guarda el footprint espejado en y y luego lo
    gira con su orientación (así lo hace FOOTPRINT::Flip)."""
    px, py = pad
    if back:
        py = -py
    rx, ry = rotate((px, py), orientation)
    return (_clean(fp_x + rx), _clean(fp_y + ry))


def _centroid(pts: list[Point]) -> Point:
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def _match(a: list[Point], b: list[Point]) -> tuple[list[int], float]:
    """Empareja cada punto de a con el más cercano de b sin repetir.
    Con pines en rejilla los vecinos están a un paso, así que el más cercano
    es único cuando el ajuste es bueno; si no, el residuo lo delata."""
    pairs = sorted(((math.hypot(p[0] - q[0], p[1] - q[1]), i, j)
                    for i, p in enumerate(a) for j, q in enumerate(b)))
    used_a: set[int] = set()
    used_b: set[int] = set()
    out = [-1] * len(a)
    worst = 0.0
    for d, i, j in pairs:
        if i in used_a or j in used_b:
            continue
        out[i] = j
        used_a.add(i)
        used_b.add(j)
        worst = max(worst, d)
    return out, worst


def fit_footprint(pads: list[Pad], targets: dict[str, Point], base_rotation: float = 0.0,
                  back: bool = False, tol: float = 0.01,
                  require_mapping: dict[str, str] | None = None) -> Fit:
    """Busca posición y orientación del footprint para que sus pads con
    número caigan sobre los pines del módulo (ya en coordenadas de placa).

    Prueba los cuatro giros de 90° alrededor del giro del módulo. Entre los
    que encajan, prefiere el que deja el pad 1 sobre el pin 1. Con
    require_mapping solo vale el giro que da esa correspondencia (la que ya
    se usó en el esquema)."""
    numbered = [p for p in pads if p.number and p.number.upper() != "MP"]
    if len(numbered) != len(targets):
        raise ValueError(f"el footprint tiene {len(numbered)} pads con número y el conector "
                         f"del módulo {len(targets)} pines")
    tnames = list(targets)
    tpts = [targets[n] for n in tnames]
    tc = _centroid(tpts)
    candidates = []
    for k in range(4):
        orient = (base_rotation + 90 * k) % 360
        local = [pad_on_board((p.x, p.y), 0, 0, orient, back) for p in numbered]
        lc = _centroid(local)
        dx, dy = tc[0] - lc[0], tc[1] - lc[1]
        moved = [(x + dx, y + dy) for x, y in local]
        match, worst = _match(moved, tpts)
        mapping = {numbered[i].number: tnames[j] for i, j in enumerate(match)}
        same = sum(1 for a, b in mapping.items() if a == b)
        if require_mapping is not None and mapping != require_mapping:
            worst = max(worst, 1e6)
        # posición del footprint: su origen (0,0) desplazado igual
        candidates.append((round(worst, 4), -same, k, Fit(
            x=_clean(dx), y=_clean(dy), orientation=_clean(orient if orient <= 180 else orient - 360),
            mapping=mapping, residual=round(worst, 4))))
    candidates.sort(key=lambda c: (c[0] > tol, c[0] if c[0] > tol else 0, c[1], c[2]))
    best = candidates[0][3]
    good = [c[3] for c in candidates if c[0] <= tol]
    if len(good) > 1:
        best.alternatives = [g.orientation for g in good[1:]]
        best.ambiguous = any(g.mapping != best.mapping for g in good[1:])
    return best


def mounting_hole_position(hole, placement: Placement) -> Point:
    return placement.to_board((hole.x, hole.y))


def outside_point_near(poly: list[Point], target: Point, margin: float) -> tuple[Point, float]:
    """Punto fuera del contorno (ya en placa), frente al borde más cercano a
    target, a margin mm del borde. Devuelve el punto y el ángulo hacia fuera."""
    best = None
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        ln = math.hypot(dx, dy)
        if ln == 0:
            continue
        t = max(0.0, min(1.0, ((target[0] - x1) * dx + (target[1] - y1) * dy) / (ln * ln)))
        qx, qy = x1 + t * dx, y1 + t * dy
        d = math.hypot(target[0] - qx, target[1] - qy)
        if best is None or d < best[0]:
            best = (d, (qx, qy), (dx / ln, dy / ln))
    _, (qx, qy), (ux, uy) = best
    # normal hacia fuera: probamos los dos lados
    cx, cy = _centroid(poly)
    nx, ny = uy, -ux
    if (qx + nx - cx) ** 2 + (qy + ny - cy) ** 2 < (qx - nx - cx) ** 2 + (qy - ny - cy) ** 2:
        nx, ny = -nx, -ny
    out = (_clean(qx + nx * margin), _clean(qy + ny * margin))
    angle = math.degrees(math.atan2(-ny, nx))  # y hacia abajo
    return out, _clean(angle)


def polygon_area(poly: list[Point]) -> float:
    return abs(sum(poly[i][0] * poly[(i + 1) % len(poly)][1] -
                   poly[(i + 1) % len(poly)][0] * poly[i][1] for i in range(len(poly)))) / 2
