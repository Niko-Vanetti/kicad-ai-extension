# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Las huellas de una placa con sus medidas propias (sin girar), para poder colocarlas de otra manera."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from ..fab.pcbfile import _child, _children, parse_sexpr
from ..modules.sexpr import without_fill
from ..sim.stimulus import is_ground

BOX = tuple[float, float, float, float]
_SHAPES = ("fp_line", "fp_rect", "fp_poly", "fp_arc", "fp_circle")
_PLUG = re.compile(r"(?i)USB|JST|Molex|TerminalBlock|Barrel|Horizontal|RJ45|HDMI|Jack|SMA_|BNC|SD_|FFC|FPC")


def turn(x: float, y: float, rot: float) -> tuple[float, float]:
    """Gira como KiCad: al revés que las agujas, con la Y hacia abajo."""
    quarter = round(rot / 90) % 4 if abs(rot / 90 - round(rot / 90)) < 1e-9 else None
    if quarter is not None:
        return ((x, y), (y, -x), (-x, -y), (-y, x))[quarter]
    a = math.radians(rot)
    return x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a)


def turn_box(b: BOX, rot: float) -> BOX:
    pts = [turn(x, y, rot) for x in (b[0], b[2]) for y in (b[1], b[3])]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def box_of(points) -> BOX:
    return min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points)


@dataclass
class Pad:
    n: str
    net: str
    x: float
    y: float
    w: float
    h: float
    name: str = ""
    drill: float = 0.0
    shape: str = "rect"
    turn: float = 0.0           # respecto a la huella
    layers: tuple[str, ...] = ()

    @property
    def box(self) -> BOX:
        w, h = (self.h, self.w) if round(self.turn / 90) % 2 else (self.w, self.h)
        return self.x - w / 2, self.y - h / 2, self.x + w / 2, self.y + h / 2


@dataclass
class Part:
    id: str
    ref: str
    value: str
    lib: str
    x: float
    y: float
    rot: float
    bottom: bool
    locked: bool
    sheet: str
    court: BOX                          # lo que ocupa, sin girar
    body: BOX
    pads: list[Pad] = field(default_factory=list)
    mouth: tuple[int, int] | None = None    # hacia dónde se enchufa o apunta su antena, sin girar
    lip: float = 0.0                    # distancia del origen a la línea que va en el borde de la placa
    antenna: BOX | None = None          # donde no puede haber cobre ni piezas
    away: BOX | None = None             # ni nada de lo que asome por el borde (con el hueco que pide el fabricante)
    texts: list[dict] = field(default_factory=list)
    silk: list[tuple] = field(default_factory=list)     # trazos de serigrafía sin girar: (x0, y0, x1, y1, grueso)

    @property
    def hole(self) -> bool:
        """Un taladro de fijación: sin nada conectado."""
        return bool(re.match(r"(H|MH|MK)\d", self.ref) or "MountingHole" in self.lib) and not self.nets() - {""}

    def nets(self) -> set[str]:
        return {p.net for p in self.pads if p.net}

    def spot(self, pad: Pad) -> tuple[float, float]:
        x, y = turn(pad.x, pad.y, self.rot)
        return self.x + x, self.y + y


def _xy(node, name) -> tuple[float, float]:
    at = _child(node, name)
    return (float(at[1]), float(at[2])) if at else (0.0, 0.0)


def _points(g) -> list[tuple[float, float]]:
    if g[0] == "fp_circle":
        c, e = _xy(g, "center"), _xy(g, "end")
        r = math.dist(c, e)
        return [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)]
    if g[0] == "fp_poly":
        return [(float(p[1]), float(p[2])) for p in _children(_child(g, "pts") or ["pts"], "xy")]
    return [_xy(g, "start"), _xy(g, "end")] + ([_xy(g, "mid")] if g[0] == "fp_arc" else [])


def _layer(node) -> str:
    return str((_child(node, "layer") or ["", ""])[1])


def _drawn(node, ends: str) -> list[tuple[float, float]]:
    return [p for kind in _SHAPES for g in _children(node, kind) if _layer(g).endswith(ends) for p in _points(g)]


def _edge_line(node) -> tuple | None:
    """La línea «PCB Edge» que algunos fabricantes dibujan en su plano."""
    text = next((t for t in _children(node, "fp_text") if len(t) > 2 and re.search(r"PCB\s*edge", str(t[2]), re.I)), None)
    if text is None:
        return None
    tx, ty = _xy(text, "at")
    best = None
    for g in _children(node, "fp_line"):
        if _layer(g) != _layer(text):
            continue
        a, b = _points(g)[:2]
        size = math.dist(a, b)
        if size < 1:
            continue
        off = abs((b[0] - a[0]) * (a[1] - ty) - (a[0] - tx) * (b[1] - a[1])) / size
        if off < 3 and (best is None or (off, -size) < best[0]):
            best = ((off, -size), a, b)
    return best and best[1:]


def _aim(part: Part, node) -> None:
    """Hacia dónde mira un conector o una antena, y qué línea suya va en el borde."""
    middle = box_of([(p.x, p.y) for p in part.pads]) if part.pads else part.body
    cx, cy = (middle[0] + middle[2]) / 2, (middle[1] + middle[3]) / 2
    target, line = None, _edge_line(node)
    body = ((part.body[0] + part.body[2]) / 2, (part.body[1] + part.body[3]) / 2)
    if part.antenna:
        a = part.antenna
        target = ((a[0] + a[2]) / 2, (a[1] + a[3]) / 2)
    elif line:
        target = ((line[0][0] + line[1][0]) / 2, (line[0][1] + line[1][1]) / 2)
    elif _PLUG.search(part.lib) and "Vertical" not in part.lib and re.match(r"(J|P|X|CN|CON|USB|TB|BT)\d", part.ref):
        if "TerminalBlock" in part.lib or "Barrel" in part.lib:
            target = (cx, cy + 9) if "TerminalBlock" in part.lib else (cx - 9, cy)
        else:
            target = body
    elif part.lib.startswith("RF_Module") and math.dist(body, (cx, cy)) > 3:
        target = body               # un módulo de radio sobre pines: su antena está en la otra punta
    if target is None:
        return
    dx, dy = target[0] - cx, target[1] - cy
    if max(abs(dx), abs(dy)) < 0.3:
        return
    part.mouth = (int(math.copysign(1, dx)), 0) if abs(dx) > abs(dy) else (0, int(math.copysign(1, dy)))
    mx, my = part.mouth
    if part.antenna:
        # La antena queda fuera de la placa, como la recomienda Espressif: el borde pasa por donde empieza su zona.
        a = part.antenna
        part.lip = min(a[0] * mx, a[2] * mx) + min(a[1] * my, a[3] * my)
        part.away = a
        part.court = tuple(v + d for v, d in zip(part.body, (-0.5, -0.5, 0.5, 0.5)))
    elif line:
        part.lip = target[0] * mx + target[1] * my
    else:
        b = part.body
        part.lip = max(b[0] * mx, b[2] * mx) + max(b[1] * my, b[3] * my)


def _part(node) -> Part | None:
    fields = {p[1]: p[2] for p in _children(node, "property") if len(p) > 2}
    ref = str(fields.get("Reference") or "")
    if not ref:
        return None
    at = _child(node, "at") or ["at", "0", "0"]
    x, y, rot = float(at[1]), float(at[2]), float(at[3]) if len(at) > 3 else 0.0
    ident = _child(node, "uuid")
    pads = []
    for p in _children(node, "pad"):
        pa, size, net, func, drill = (_child(p, k) for k in ("at", "size", "net", "pinfunction", "drill"))
        holes = [float(v) for v in (drill or [])[1:] if isinstance(v, str) and re.fullmatch(r"[\d.]+", v)]
        shift = _xy(drill, "offset") if drill else (0.0, 0.0)       # el agujero no siempre va en medio del cobre
        shift = turn(*shift, (float(pa[3]) if len(pa) > 3 else 0.0) - rot)
        pads.append(Pad(str(p[1]), str(net[-1]) if net and len(net) > 1 else "", float(pa[1]) + shift[0], float(pa[2]) + shift[1],
                        float(size[1]), float(size[2]), str(func[1]) if func and len(func) > 1 else "", max(holes, default=0.0),
                        str(p[3]), ((float(pa[3]) if len(pa) > 3 else 0.0) - rot) % 360,
                        tuple(str(v) for v in (_child(p, "layers") or [""])[1:])))
    corners = [c for p in pads for c in (p.box[:2], p.box[2:])] or [(-0.5, -0.5), (0.5, 0.5)]
    fab, court = _drawn(node, ".Fab"), _drawn(node, ".CrtYd")
    body = box_of(fab + corners) if fab else box_of(_drawn(node, ".SilkS") + corners)
    part = Part(str(ident[1]) if ident else "", ref, str(fields.get("Value") or ""), str(node[1]), x, y, rot,
                _layer(node).startswith("B."), _child(node, "locked") is not None and "no" not in _child(node, "locked"),
                str((_child(node, "sheetname") or ["", ""])[1]),
                box_of(court) if court else tuple(v + d for v, d in zip(body, (-0.25, -0.25, 0.25, 0.25))), body, pads)
    for zone in _children(node, "zone"):        # las zonas van en coordenadas de la placa
        rule = _child(zone, "keepout")
        if rule and (_child(rule, "copperpour") or ["", ""])[1] == "not_allowed":
            points = _children(_child(_child(zone, "polygon") or [""], "pts") or [""], "xy")
            if points:
                part.antenna = box_of([turn(float(q[1]) - x, float(q[2]) - y, -rot) for q in points])
    for p in _children(node, "property"):
        if p[1] in ("Reference", "Value"):
            pa, effects = _child(p, "at"), _child(p, "effects") or [""]
            size = _child(_child(effects, "font") or [""], "size") or ["", "1", "1"]
            hide = _child(p, "hide")
            part.texts.append({"what": p[1], "text": str(p[2]), "x": float(pa[1]), "y": float(pa[2]), "size": float(size[1]),
                               "rot": float(pa[3]) if len(pa) > 3 else 0.0, "layer": _layer(p), "hidden": bool(hide and hide[1] == "yes")})
    for kind in _SHAPES:
        for g in _children(node, kind):
            if _layer(g).endswith(".SilkS"):
                stroke = _child(_child(g, "stroke") or [""], "width")
                part.silk.append((*box_of(_points(g)), float(stroke[1]) if stroke else 0.12))
    _aim(part, node)
    return part


def _arc_points(a: tuple[float, float], mid: tuple[float, float], b: tuple[float, float], steps: int = 8) -> list[tuple[float, float]]:
    """Trocea un arco por tres puntos en una polilínea."""
    (ax, ay), (mx, my), (bx, by) = a, mid, b
    d = 2 * (ax * (my - by) + mx * (by - ay) + bx * (ay - my))
    if abs(d) < 1e-9:
        return [a, b]
    ux = ((ax * ax + ay * ay) * (my - by) + (mx * mx + my * my) * (by - ay) + (bx * bx + by * by) * (ay - my)) / d
    uy = ((ax * ax + ay * ay) * (bx - mx) + (mx * mx + my * my) * (ax - bx) + (bx * bx + by * by) * (mx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    ang = lambda p: math.atan2(p[1] - uy, p[0] - ux)
    a0, am, a1 = ang(a), ang(mid), ang(b)
    norm = lambda t: (t + 2 * math.pi) % (2 * math.pi)
    span = norm(a1 - a0)
    if norm(am - a0) > span:
        span -= 2 * math.pi
    return [(ux + r * math.cos(a0 + span * k / steps), uy + r * math.sin(a0 + span * k / steps)) for k in range(steps + 1)]


def _seg_dist(px: float, py: float, a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    size = dx * dx + dy * dy
    t = 0.0 if size == 0 else max(0.0, min(1.0, ((px - a[0]) * dx + (py - a[1]) * dy) / size))
    return math.hypot(px - a[0] - t * dx, py - a[1] - t * dy)


def point_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def poly_edge_dist(x: float, y: float, poly: list[tuple[float, float]]) -> float:
    n = len(poly)
    return min(_seg_dist(x, y, poly[i], poly[(i + 1) % n]) for i in range(n))


@dataclass
class Layout:
    """Lo que hace falta de una placa para dibujarla."""

    parts: dict[str, Part]
    tree: list

    @classmethod
    def read(cls, text: str) -> "Layout":
        tree = parse_sexpr(without_fill(text))
        parts = [p for p in map(_part, _children(tree, "footprint")) if p]
        return cls({p.ref: p for p in parts}, tree)

    @property
    def outline(self) -> BOX | None:
        points = [q for kind in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly") for g in _children(self.tree, kind)
                  if _layer(g) == "Edge.Cuts" for q in _points(["fp" + g[0][2:], *g[1:]])]
        return box_of(points) if points else None

    def edge_polygon(self) -> list[tuple[float, float]] | None:
        """El contorno cerrado como polígono (segmentos y arcos), o None si no cierra."""
        segs: list[list[tuple[float, float]]] = []
        for g in _children(self.tree, "gr_rect"):
            if _layer(g) == "Edge.Cuts":
                (x0, y0), (x1, y1) = _xy(g, "start"), _xy(g, "end")
                return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        for g in _children(self.tree, "gr_circle"):
            if _layer(g) == "Edge.Cuts":
                c, e = _xy(g, "center"), _xy(g, "end")
                r = math.dist(c, e)
                return [(c[0] + r * math.cos(2 * math.pi * k / 32), c[1] + r * math.sin(2 * math.pi * k / 32)) for k in range(32)]
        for g in _children(self.tree, "gr_poly"):
            if _layer(g) == "Edge.Cuts":
                pts = [(float(p[1]), float(p[2])) for p in _children(_child(g, "pts") or ["pts"], "xy")]
                if len(pts) >= 3:
                    return pts
        for kind in ("gr_line", "gr_arc"):
            for g in _children(self.tree, kind):
                if _layer(g) != "Edge.Cuts":
                    continue
                if kind == "gr_arc":
                    segs.append(_arc_points(_xy(g, "start"), _xy(g, "mid"), _xy(g, "end")))
                else:
                    segs.append([_xy(g, "start"), _xy(g, "end")])
        if not segs:
            return None
        loop = list(segs.pop(0))
        while segs:
            tail = loop[-1]
            idx = next((i for i, s in enumerate(segs) if math.dist(s[0], tail) < 0.05 or math.dist(s[-1], tail) < 0.05), None)
            if idx is None:
                return None
            seg = segs.pop(idx)
            if math.dist(seg[-1], tail) < 0.05:
                seg = list(reversed(seg))
            loop.extend(seg[1:])
        if len(loop) < 4 or math.dist(loop[0], loop[-1]) >= 0.05:
            return None
        return loop[:-1]

    def contains(self, x: float, y: float, margin: float = 0.0) -> bool:
        """Si (x, y) cae dentro del contorno real (positivo = holgura hacia fuera; negativo = hacia dentro)."""
        poly = self.edge_polygon()
        if poly is not None:
            inside = point_in_poly(x, y, poly)
            if margin >= 0:
                return inside or poly_edge_dist(x, y, poly) <= margin
            return inside and poly_edge_dist(x, y, poly) >= -margin
        o = self.outline
        if not o:
            return False
        return o[0] - margin <= x <= o[2] + margin and o[1] - margin <= y <= o[3] + margin

    def copper_layers(self) -> tuple[str, ...]:
        """Capas de cobre definidas en la placa; por defecto F.Cu y B.Cu."""
        node = _child(self.tree, "layers")
        if not node:
            return ("F.Cu", "B.Cu")
        out = [str(entry[1]) for entry in node[1:] if isinstance(entry, list) and len(entry) >= 3
               and str(entry[1]).endswith(".Cu") and str(entry[2]) in ("signal", "power", "mixed")]
        return tuple(out) if len(out) >= 2 else ("F.Cu", "B.Cu")


def leaf(net: str) -> str:
    return net.rsplit("/", 1)[-1]


_RAIL = re.compile(r"(?i)^[+-]?\d+(?:[.,]\d+|V\d+)?\s?V\d*\w*$|^\+|V(CC|DD|IN|OUT|BUS|BAT|M|SYS|S)\b|^(PWR|VBAT|BAT|12V|5V|3V3)")


def is_rail(net: str) -> bool:
    name = leaf(net)        # BAT_ADC mide la batería, no la reparte
    return bool(_RAIL.search(name)) and not is_ground(net) and not re.search(r"(?i)(ADC|SENSE?|MEAS|MON|_EN|_FB|_PG|DET)$", name)
