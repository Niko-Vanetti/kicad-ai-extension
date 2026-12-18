"""Lee una PCB terminada (.kicad_pcb) y saca las redes que el cobre une de verdad.

En el esquema dos pines están en la misma red porque comparten nombre. En la
placa fabricada solo están unidos si hay cobre entre ellos: pistas, arcos,
vías o zonas rellenas. Si a una red le falta una pista, en la placa real hay
dos trozos de cobre separados, y lo que dependa de esa red (el USB, la UART,
EN...) no funciona.

`read_pcb` devuelve los mismos nodos que la netlist del esquema (ref, pin,
pinfunction, pintype, net), pero cada trozo de cobre aislado es su propia red:
el trozo principal conserva el nombre y los demás se llaman "<red>#isla2",
"<red>#isla3"... Así la revisión de la subida falla sola cuando falta una pista.

Los pads de KiCad ya traen el nombre del pin del símbolo (pinfunction) y su
tipo (pintype), así que no hace falta el esquema ni ninguna biblioteca nueva.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .netlist import parse_sexpr

ISLAND_MARK = "#isla"
_TOL = 1e-3          # mm


def is_island(net: str) -> bool:
    return ISLAND_MARK in (net or "")


# ---------------------------------------------------------------- geometría

Point = tuple[float, float]


def _rot(x: float, y: float, deg: float) -> Point:
    """Giro como lo hace KiCad (eje Y hacia abajo, ángulo antihorario en pantalla)."""
    if not deg:
        return x, y
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return x * c + y * s, -x * s + y * c


def _dist_point_seg(p: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 == 0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _cross(o: Point, a: Point, b: Point) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _segments_cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    d1, d2 = _cross(c, d, a), _cross(c, d, b)
    d3, d4 = _cross(a, b, c), _cross(a, b, d)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 * d2 < 0 and d3 * d4 < 0


def _dist_seg_seg(a: Point, b: Point, c: Point, d: Point) -> float:
    if _segments_cross(a, b, c, d):
        return 0.0
    return min(_dist_point_seg(a, c, d), _dist_point_seg(b, c, d),
               _dist_point_seg(c, a, b), _dist_point_seg(d, a, b))


@dataclass
class Shape:
    """Una cápsula (segmento con radio: pistas, vías, pads redondos u ovalados)
    o un rectángulo girado (pads rectangulares)."""
    kind: str                     # "cap" o "rect"
    a: Point = (0.0, 0.0)         # cap: extremos; rect: a = centro
    b: Point = (0.0, 0.0)
    r: float = 0.0                # cap: radio
    hw: float = 0.0               # rect: medio ancho y medio alto
    hh: float = 0.0
    angle: float = 0.0            # rect: giro en grados (convención de KiCad)

    def bbox(self) -> tuple[float, float, float, float]:
        if self.kind == "cap":
            return (min(self.a[0], self.b[0]) - self.r, min(self.a[1], self.b[1]) - self.r,
                    max(self.a[0], self.b[0]) + self.r, max(self.a[1], self.b[1]) + self.r)
        e = math.hypot(self.hw, self.hh)
        return self.a[0] - e, self.a[1] - e, self.a[0] + e, self.a[1] + e

    def corners(self) -> list[Point]:
        cx, cy = self.a
        out = []
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            dx, dy = _rot(sx * self.hw, sy * self.hh, self.angle)
            out.append((cx + dx, cy + dy))
        return out

    def samples(self) -> list[Point]:
        """Puntos dentro de la forma para ver si tocan una zona rellena."""
        if self.kind == "cap":
            pts = [self.a, self.b, ((self.a[0] + self.b[0]) / 2, (self.a[1] + self.b[1]) / 2)]
            for k in range(8):
                ang = k * math.pi / 4
                for base in (self.a, self.b):
                    pts.append((base[0] + 0.95 * self.r * math.cos(ang),
                                base[1] + 0.95 * self.r * math.sin(ang)))
            return pts
        pts = [self.a]
        for sx in (-0.95, 0, 0.95):
            for sy in (-0.95, 0, 0.95):
                dx, dy = _rot(sx * self.hw, sy * self.hh, self.angle)
                pts.append((self.a[0] + dx, self.a[1] + dy))
        return pts


def _to_local(p: Point, rect: Shape) -> Point:
    return _rot(p[0] - rect.a[0], p[1] - rect.a[1], -rect.angle)


def _dist_point_box(p: Point, hw: float, hh: float) -> float:
    dx, dy = max(abs(p[0]) - hw, 0.0), max(abs(p[1]) - hh, 0.0)
    return math.hypot(dx, dy)


def _seg_hits_box(a: Point, b: Point, hw: float, hh: float) -> bool:
    """Liang-Barsky: ¿el segmento entra en la caja centrada en el origen?"""
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] + hw), (dx, hw - a[0]), (-dy, a[1] + hh), (dy, hh - a[1])):
        if p == 0:
            if q < 0:
                return False
        else:
            t = q / p
            if p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return False
    return True


def _dist_seg_shape(a: Point, b: Point, s: Shape) -> float:
    if s.kind == "cap":
        return max(0.0, _dist_seg_seg(a, b, s.a, s.b) - s.r)
    la, lb = _to_local(a, s), _to_local(b, s)
    if _seg_hits_box(la, lb, s.hw, s.hh):
        return 0.0
    corners = [(x * s.hw, y * s.hh) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    return min([_dist_point_box(la, s.hw, s.hh), _dist_point_box(lb, s.hw, s.hh)]
               + [_dist_point_seg(c, la, lb) for c in corners])


def shape_distance(x: Shape, y: Shape) -> float:
    if x.kind == "cap":
        return max(0.0, _dist_seg_shape(x.a, x.b, y) - x.r)
    if y.kind == "cap":
        return max(0.0, _dist_seg_shape(y.a, y.b, x) - y.r)
    cs = x.corners()
    edges = [(cs[i], cs[(i + 1) % 4]) for i in range(4)]
    return min([_dist_seg_shape(p, q, y) for p, q in edges]
               + [_dist_seg_shape(y.a, y.a, x)])


def _point_in_polygon(p: Point, poly: list[Point]) -> bool:
    inside = False
    x, y = p
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


class _PolyIndex:
    """Un polígono de relleno con sus lados repartidos en franjas horizontales, para
    saber si un punto cae dentro sin recorrer los miles de puntos de un plano de masa."""

    __slots__ = ("y0", "y1", "step", "bins")

    def __init__(self, poly: list[Point]) -> None:
        ys = [p[1] for p in poly]
        self.y0, self.y1 = min(ys), max(ys)
        n = max(1, min(512, len(poly) // 4))
        self.step = (self.y1 - self.y0) / n or 1.0
        self.bins: list[list[tuple[Point, Point]]] = [[] for _ in range(n)]
        for i in range(len(poly)):
            a, b = poly[i - 1], poly[i]
            lo, hi = sorted((a[1], b[1]))
            for k in range(self._bin(lo), self._bin(hi) + 1):
                self.bins[k].append((b, a))

    def _bin(self, y: float) -> int:
        return min(len(self.bins) - 1, max(0, int((y - self.y0) / self.step)))

    def contains(self, p: Point) -> bool:
        x, y = p
        if y < self.y0 or y > self.y1:
            return False
        inside = False
        for (xi, yi), (xj, yj) in self.bins[self._bin(y)]:
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
        return inside


def _bbox_overlap(a, b, tol: float = _TOL) -> bool:
    return not (a[2] + tol < b[0] or b[2] + tol < a[0] or a[3] + tol < b[1] or b[3] + tol < a[1])


def _arc_points(start: Point, mid: Point, end: Point, steps: int = 8) -> list[Point]:
    ax, ay = start
    bx, by = mid
    cx, cy = end
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [start, end]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    a0 = math.atan2(ay - uy, ax - ux)
    a1 = math.atan2(by - uy, bx - ux)
    a2 = math.atan2(cy - uy, cx - ux)

    def sweep(f, t):
        return (t - f) % (2 * math.pi)

    total = sweep(a0, a2)
    if sweep(a0, a1) > total:          # el punto medio dice que va por el otro lado
        total -= 2 * math.pi
    return [(ux + r * math.cos(a0 + total * k / steps), uy + r * math.sin(a0 + total * k / steps))
            for k in range(steps + 1)]


# ---------------------------------------------------------------- archivo

def _child(node: list, key: str) -> list | None:
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == key:
            return item
    return None


def _children(node: list, key: str) -> list[list]:
    return [i for i in node[1:] if isinstance(i, list) and i and i[0] == key]


def _floats(node: list | None, n: int) -> list[float]:
    out = []
    for item in (node or [])[1:]:
        if isinstance(item, str):
            try:
                out.append(float(item))
            except ValueError:
                continue
        if len(out) == n:
            break
    return out + [0.0] * (n - len(out))


def _layers(node: list | None) -> list[str]:
    return [x for x in (node or [])[1:] if isinstance(x, str)]


def _copper_order(name: str) -> int:
    if name == "F.Cu":
        return 0
    if name == "B.Cu":
        return 1000
    m = re.match(r"In(\d+)\.Cu$", name)
    return int(m.group(1)) if m else 500


@dataclass
class Item:
    kind: str                       # "pad", "track", "via", "zone"
    shapes: list[Shape]
    layers: frozenset[str]
    pad: tuple[str, str] | None = None      # (ref, número de pad)
    polygon: list[Point] | None = None
    box: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    index: _PolyIndex | None = None

    def __post_init__(self) -> None:
        boxes = [s.bbox() for s in self.shapes]
        if self.polygon:
            xs = [p[0] for p in self.polygon]
            ys = [p[1] for p in self.polygon]
            boxes.append((min(xs), min(ys), max(xs), max(ys)))
            self.index = _PolyIndex(self.polygon)
        self.box = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes))


@dataclass
class PcbData:
    comps: dict[str, dict]
    nodes: list[dict]
    islands: dict[str, list[list[str]]] = field(default_factory=dict)   # red -> trozos ("U1.7")
    warnings: list[str] = field(default_factory=list)

    def unrouted(self) -> dict[str, list[list[str]]]:
        """Redes cuyo cobre está partido en más de un trozo con pads."""
        return {net: parts for net, parts in self.islands.items() if len(parts) > 1}


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def _touch(x: Item, y: Item) -> bool:
    if not (x.layers & y.layers) or not _bbox_overlap(x.box, y.box):
        return False
    if x.polygon is not None or y.polygon is not None:
        zone, other = (x, y) if x.polygon is not None else (y, x)
        if other.polygon is not None:
            return (any(zone.index.contains(p) for p in other.polygon)
                    or any(other.index.contains(p) for p in zone.polygon))
        if any(zone.index.contains(p) for s in other.shapes for p in s.samples()):
            return True
        # radios térmicos: las puntas del relleno entran en el pad; solo cuentan los
        # puntos del relleno que caen en la caja del pad
        x0, y0, x1, y1 = other.box
        near = [p for p in zone.polygon
                if x0 - _TOL <= p[0] <= x1 + _TOL and y0 - _TOL <= p[1] <= y1 + _TOL]
        return any(shape_distance(Shape("cap", p, p), s) <= _TOL
                   for p in near for s in other.shapes)
    return any(shape_distance(a, b) <= _TOL for a in x.shapes for b in y.shapes)


def read_pcb(text: str) -> PcbData:
    """Componentes, nodos e islas de cobre de un .kicad_pcb (formato de KiCad 10)."""
    tree = parse_sexpr(text)
    root = next((t for t in tree if isinstance(t, list) and t and t[0] == "kicad_pcb"), None)
    if root is None:
        raise ValueError("No es un archivo .kicad_pcb de KiCad.")

    code_name: dict[str, str] = {}
    for net in _children(root, "net"):
        vals = [x for x in net[1:] if isinstance(x, str)]
        if len(vals) >= 2:
            code_name[vals[0]] = vals[1]
    layer_table = _child(root, "layers")
    copper = sorted({x for row in (layer_table or [])[1:] if isinstance(row, list)
                     for x in row if isinstance(x, str) and x.endswith(".Cu")},
                    key=_copper_order)
    if not copper:
        copper = ["F.Cu", "B.Cu"]

    def net_of(node: list) -> str:
        n = _child(node, "net")
        if n is not None:
            vals = [x for x in n[1:] if isinstance(x, str)]
            if len(vals) >= 2:
                return vals[1]
            if vals:
                return code_name.get(vals[0], vals[0] if not vals[0].isdigit() else "")
        name = _child(node, "net_name")
        return name[1] if name and len(name) > 1 else ""

    def expand(layers: list[str]) -> frozenset[str]:
        out = set()
        for lay in layers:
            if lay == "*.Cu":
                out |= set(copper)
            elif lay == "F&B.Cu":
                out |= {"F.Cu", "B.Cu"}
            elif lay.endswith(".Cu"):
                out.add(lay)
        return frozenset(out)

    comps: dict[str, dict] = {}
    pads: list[tuple[dict, Item]] = []
    items_by_net: dict[str, list[Item]] = {}
    warnings: list[str] = []

    for fp in _children(root, "footprint"):
        fp_id = next((x for x in fp[1:] if isinstance(x, str)), "")
        fx, fy, frot = _floats(_child(fp, "at"), 3)
        props: dict[str, str] = {}
        for prop in _children(fp, "property"):
            vals = [x for x in prop[1:] if isinstance(x, str)]
            if len(vals) >= 2:
                props[vals[0]] = vals[1]
        for txt in _children(fp, "fp_text"):     # archivos viejos
            vals = [x for x in txt[1:] if isinstance(x, str)]
            if len(vals) >= 2 and vals[0] in ("reference", "value"):
                props.setdefault(vals[0].capitalize(), vals[1])
        ref = props.get("Reference", "")
        if not ref:
            continue
        lib, _, name = fp_id.partition(":")
        comps[ref] = {"value": props.get("Value", ""), "footprint": fp_id,
                      "lib": lib if name else "", "part": name or lib,
                      "description": props.get("Description", "")}
        for pad in _children(fp, "pad"):
            words = [x for x in pad[1:] if isinstance(x, str)]
            number = words[0] if words else ""
            ptype = words[1] if len(words) > 1 else "smd"
            pshape = words[2] if len(words) > 2 else "rect"
            px, py, prot = _floats(_child(pad, "at"), 3)
            dx, dy = _rot(px, py, frot)
            cx, cy = fx + dx, fy + dy
            w, h = _floats(_child(pad, "size"), 2)
            layers = expand(_layers(_child(pad, "layers")))
            if ptype == "np_thru_hole" or not layers:
                continue
            if pshape == "circle":
                shape = Shape("cap", (cx, cy), (cx, cy), r=w / 2)
            elif pshape == "oval":
                core = abs(w - h) / 2
                ox, oy = _rot(core, 0, prot) if w >= h else _rot(0, core, prot)
                shape = Shape("cap", (cx - ox, cy - oy), (cx + ox, cy + oy), r=min(w, h) / 2)
            else:
                shape = Shape("rect", (cx, cy), hw=w / 2, hh=h / 2, angle=prot)
            net = net_of(pad)
            fn = _child(pad, "pinfunction")
            pt = _child(pad, "pintype")
            node = {"ref": ref, "pin": number,
                    "pinfunction": fn[1] if fn and len(fn) > 1 else None,
                    "pintype": pt[1] if pt and len(pt) > 1 else None,
                    "net": net or f"unconnected-({ref}-Pad{number})"}
            item = Item("pad", [shape], layers, pad=(ref, number))
            pads.append((node, item))
            if net and not net.lower().startswith("unconnected-"):
                items_by_net.setdefault(net, []).append(item)

    for seg in _children(root, "segment"):
        net = net_of(seg)
        if not net:
            continue
        a = tuple(_floats(_child(seg, "start"), 2))
        b = tuple(_floats(_child(seg, "end"), 2))
        width = _floats(_child(seg, "width"), 1)[0]
        items_by_net.setdefault(net, []).append(
            Item("track", [Shape("cap", a, b, r=width / 2)], expand(_layers(_child(seg, "layer")))))
    for arc in _children(root, "arc"):
        net = net_of(arc)
        if not net:
            continue
        pts = _arc_points(tuple(_floats(_child(arc, "start"), 2)),
                          tuple(_floats(_child(arc, "mid"), 2)),
                          tuple(_floats(_child(arc, "end"), 2)))
        width = _floats(_child(arc, "width"), 1)[0]
        shapes = [Shape("cap", pts[i], pts[i + 1], r=width / 2) for i in range(len(pts) - 1)]
        items_by_net.setdefault(net, []).append(
            Item("track", shapes, expand(_layers(_child(arc, "layer")))))
    for via in _children(root, "via"):
        net = net_of(via)
        if not net:
            continue
        c = tuple(_floats(_child(via, "at"), 2))
        size = _floats(_child(via, "size"), 1)[0]
        ends = [x for x in _layers(_child(via, "layers")) if x in copper] or ["F.Cu", "B.Cu"]
        lo, hi = sorted(copper.index(x) for x in (ends[0], ends[-1]))
        items_by_net.setdefault(net, []).append(
            Item("via", [Shape("cap", c, c, r=size / 2)], frozenset(copper[lo:hi + 1])))
    empty_zones = set()
    for zone in _children(root, "zone"):
        net = net_of(zone)
        if not net:
            continue
        filled = _children(zone, "filled_polygon")
        if not filled:
            empty_zones.add(net)
        for poly in filled:
            lay = _layers(_child(poly, "layer"))
            pts_node = _child(poly, "pts")
            pts = [tuple(_floats(xy, 2)) for xy in _children(pts_node or ["pts"], "xy")]
            if len(pts) >= 3:
                items_by_net.setdefault(net, []).append(
                    Item("zone", [], expand(lay), polygon=pts))
    if empty_zones:
        warnings.append("Hay zonas de cobre sin rellenar (" + ", ".join(sorted(empty_zones))
                        + "): en KiCad pulsa B (rellenar zonas) y guarda, o esas zonas no unen nada.")

    # islas por red: solo se une cobre de la misma red (cobre de redes distintas
    # tocándose sería un corto, y eso lo avisa el DRC de KiCad)
    island_of: dict[int, str] = {}
    islands: dict[str, list[list[str]]] = {}
    for net, items in items_by_net.items():
        uf = _UnionFind(len(items))
        order = sorted(range(len(items)), key=lambda k: items[k].box[0])   # barrido en X
        for pos, i in enumerate(order):
            right = items[i].box[2] + _TOL
            for j in order[pos + 1:]:
                if items[j].box[0] > right:
                    break
                if uf.find(i) != uf.find(j) and _touch(items[i], items[j]):
                    uf.union(i, j)
        groups: dict[int, list[Item]] = {}
        for i, item in enumerate(items):
            if item.kind == "pad":
                groups.setdefault(uf.find(i), []).append(item)
        ordered = sorted(groups.values(), key=lambda g: (-len(g), sorted(i.pad for i in g)))
        islands[net] = [sorted(f"{i.pad[0]}.{i.pad[1]}" for i in g) for g in ordered]
        # Si nada está unido (cada pad solo), ningún trozo merece el nombre de la red.
        keep = len(ordered) == 1 or len(ordered[0]) > 1
        for k, group in enumerate(ordered):
            name = net if k == 0 and keep else f"{net}{ISLAND_MARK}{k + 1}"
            for item in group:
                island_of[id(item)] = name

    nodes = []
    for node, item in pads:
        node = dict(node)
        node["net"] = island_of.get(id(item), node["net"])
        nodes.append(node)
    return PcbData(comps, nodes, islands, warnings)


def is_pcb_text(text: str) -> bool:
    return text.lstrip().startswith("(kicad_pcb")
