# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""El cobre: qué ancho pide cada red por su corriente, dónde hace falta un vertido y el cosido de la masa."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field

from ..route.steps import seg_key
from ..sim.board import Board, Seg, width_for_amps
from ..sim.stimulus import is_ground
from .huellas import number
from .model import BOX, Layout, is_rail, leaf, point_in_poly, poly_edge_dist, turn, turn_box

OUNCE = 0.035
RISE_C = 20.0               # lo que se deja calentar una pista de potencia
SIGNAL, WIDEST = 0.25, 1.5  # mm. De ahí en adelante, un vertido alrededor de la pista
VIA = (0.6, 0.3)
POWER_VIA = (0.8, 0.4)
VIA_AMPS = 1.5              # lo que se le pide a una vía de 0,4 mm
STITCH_MM = 9.0


@dataclass
class Copper:
    amps: dict[str, float]                          # red → A
    widths: dict[str, float]                        # red → mm de pista
    pours: dict[str, float]                         # red → mm de cobre que necesita en total
    guessed: set[str] = field(default_factory=set)

    def classes(self) -> list[dict]:
        out = []
        for w in sorted(set(self.widths.values()), reverse=True):
            via = POWER_VIA if w >= 0.6 else VIA
            out.append({"name": f"Potencia {w:g} mm".replace(".", ",") if w >= 0.6 else f"Alimentación {w:g} mm".replace(".", ","),
                        "width": w, "via": via[0], "drill": via[1], "nets": sorted(n for n, v in self.widths.items() if v == w)})
        return out


def currents(layout: Layout, known: dict[str, float] | None = None) -> tuple[dict[str, float], set[str]]:
    """Los amperios de cada red de potencia. Lo que no dice la IA sale del fusible, la bobina o el conector, y se cuenta."""
    known = {k.lower(): float(v) for k, v in (known or {}).items()}
    amps, guessed = {}, set()
    for net in sorted({n for p in layout.parts.values() for n in p.nets()}):
        if is_ground(net) or net.startswith("unconnected-"):
            continue
        said = known.get(net.lower(), known.get(leaf(net).lower()))
        if said is not None:
            amps[net] = said
            continue
        guess = 0.0
        for p in layout.parts.values():
            if net not in p.nets():
                continue
            if re.match(r"F\d", p.ref):
                guess = max(guess, number(p.value, "A") or 1.0)
            elif re.match(r"L\d", p.ref):
                guess = max(guess, (number(p.value, "A") or 1.0) * 0.6)     # la de saturación va sobrada
            elif "TerminalBlock" in p.lib:
                guess = max(guess, 2.0)
        if is_rail(net):
            guess = max(guess, 0.8)
        if guess:
            amps[net] = guess
            guessed.add(net)
    return amps, guessed


def copper_for(layout: Layout, known: dict[str, float] | None = None, ounce: float = OUNCE,
               inner: bool = False) -> Copper:
    amps, guessed = currents(layout, known)
    widths, pours = {}, {}
    for net, a in amps.items():
        need = width_for_amps(a, ounce, inner, RISE_C)
        widths[net] = next((w for w in (0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.2, WIDEST) if w >= need), WIDEST)
        if need > WIDEST:
            pours[net] = round(min(need, 12.0), 1)
    return Copper(amps, widths, pours, guessed)


def heavy_grounds(layout: Layout, copper: Copper) -> list[dict]:
    """Pads de masa por los que pasa potencia: enteros al plano. Los demás, con alivio, que se sueldan mejor."""
    out = []
    for p in layout.parts.values():
        if not any(copper.amps.get(n, 0) >= 1.5 for n in p.nets()):
            continue
        out += [{"id": p.id, "pad": q.n} for q in p.pads if is_ground(q.net) and q.w * q.h >= 1.2]
    return [dict(t) for t in {tuple(sorted(d.items())) for d in out}]


# ---------------------------------------------------------------- vías de masa

def _seg_gap(px, py, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    size = dx * dx + dy * dy
    t = 0.0 if size == 0 else max(0.0, min(1.0, ((px - a[0]) * dx + (py - a[1]) * dy) / size))
    return math.hypot(px - a[0] - t * dx, py - a[1] - t * dy)


def _box_gap(px, py, b: BOX) -> float:
    return math.hypot(max(b[0] - px, 0, px - b[2]), max(b[1] - py, 0, py - b[3]))


class _Free:
    """¿Cabe aquí una vía de masa?"""

    def __init__(self, layout: Layout, board: Board, outline: BOX, clearance: float, net: str = "",
                 edge_clearance: float = 1.0, poly: list[tuple[float, float]] | None = None) -> None:
        self.outline, self.clearance = outline, clearance
        self.edge_clearance = max(1.0, edge_clearance)
        self.poly = poly
        self.pads = []
        self.keep = []
        same = (lambda n: n == net) if net else is_ground
        for p in layout.parts.values():
            for q in p.pads:
                b = turn_box(q.box, p.rot)
                self.pads.append(((b[0] + p.x, b[1] + p.y, b[2] + p.x, b[3] + p.y), 0.15 if same(q.net) else max(0.2, clearance)))
            if p.antenna:
                b = turn_box(p.antenna, p.rot)
                self.keep.append((b[0] + p.x, b[1] + p.y, b[2] + p.x, b[3] + p.y))
        self.segs = [s for s in board.segs if not same(s.net)]
        self.vias = [(v.x, v.y, v.size_mm) for v in board.vias]
        self.voids = layout.voids()                 # recortes y muescas

    def ok(self, x: float, y: float, size: float) -> bool:
        r, o = size / 2, self.outline
        edge = self.edge_clearance + r
        if x - o[0] < edge or o[2] - x < edge or y - o[1] < edge or o[3] - y < edge:
            return False
        if self.poly is not None and (not point_in_poly(x, y, self.poly) or poly_edge_dist(x, y, self.poly) < edge):
            return False
        return all(_box_gap(x, y, b) >= r + gap for b, gap in self.pads) \
            and all(_box_gap(x, y, b) >= r + self.clearance for b in self.keep) \
            and all(_box_gap(x, y, b) >= edge for b in self.voids) \
            and all(math.hypot(x - a, y - b) >= r + s / 2 + 0.25 for a, b, s in self.vias) \
            and all(_seg_gap(x, y, s.a, s.b) >= r + s.width_mm / 2 + self.clearance for s in self.segs)


def bevel(board: Board, clearance: float, had: Board | None = None) -> None:
    """Las esquinas de 90° que dejó el enrutador, cortadas a 45° donde el corte respeta las demás redes."""
    old = {seg_key(s) for s in had.segs} if had else set()
    at: dict[tuple, list[tuple[Seg, str]]] = defaultdict(list)

    def key(s: Seg, end: str) -> tuple:
        x, y = getattr(s, end)
        return s.net, s.layer, round(x, 3), round(y, 3)

    for s in board.segs:
        for end in "ab":
            at[key(s, end)].append((s, end))
    vias = {(v.net, round(v.x, 3), round(v.y, 3)) for v in board.vias}
    for (net, layer, x, y), two in sorted(at.items()):
        if len(two) != 2 or two[0][0] is two[1][0] or (net, x, y) in vias or any(s.mid is not None or seg_key(s) in old for s, _e in two):
            continue
        spot, wide = getattr(two[0][0], two[0][1]), max(s.width_mm for s, _e in two)
        if any(p.net == net and max(abs(p.x - x), abs(p.y - y)) <= min(p.size) / 2 for p in board.pads):
            continue                    # dentro de su pad no se ve ni estorba
        ways, sizes = [], []
        for s, end in two:
            tip = s.b if end == "a" else s.a
            sizes.append(math.dist(tip, spot))
            ways.append(((tip[0] - spot[0]) / (sizes[-1] or 1), (tip[1] - spot[1]) / (sizes[-1] or 1)))
        cut = min(0.6, min(sizes) / 2)
        if cut < 0.03 or abs(ways[0][0] * ways[1][0] + ways[0][1] * ways[1][1]) > 0.05:
            continue
        a, b = (tuple(round(v + cut * w, 4) for v, w in zip(spot, way)) for way in ways)
        line = [(a[0] + (b[0] - a[0]) * k / 4, a[1] + (b[1] - a[1]) * k / 4) for k in range(5)]
        room = wide / 2 + clearance - 0.001
        if any(o.net != net and o.layer == layer and min([_seg_gap(*q, o.a, o.b) for q in line] + [_seg_gap(*q, a, b) for q in (o.a, o.b)])
               < room + o.width_mm / 2 for o in board.segs) \
                or any(v.net != net and _seg_gap(v.x, v.y, a, b) < room + v.size_mm / 2 for v in board.vias) \
                or any(p.net != net and (layer in p.layers or len(p.layers) > 1) and any(
                    _box_gap(*q, (p.x - max(p.size) / 2, p.y - max(p.size) / 2, p.x + max(p.size) / 2, p.y + max(p.size) / 2)) < room for q in line)
                    for p in board.pads):
            continue
        for (s, end), new in zip(two, (a, b)):
            setattr(s, end, new)
            s.length_mm = math.dist(s.a, s.b)
        board.segs.append(Seg(net, layer, a, b, wide, math.dist(a, b)))


def power_vias(layout: Layout, board: Board, copper: Copper, outline: BOX, clearance: float = 0.25,
               edge_clearance: float = 1.0, poly: list[tuple[float, float]] | None = None, had: Board | None = None) -> list[dict]:
    """Donde un vertido cambia de cara, las vías que piden sus amperios: el enrutador solo pone una.
    had: lo que ya había en la placa, que se queda como estaba."""
    old = {(v.x, v.y) for v in had.vias} if had else set()
    out = []
    for net in copper.pours:
        want = math.ceil(copper.amps[net] / VIA_AMPS)
        size, drill = POWER_VIA
        mine = [v for v in board.vias if v.net == net and (v.x, v.y) not in old]
        free = _Free(layout, board, outline, clearance, net=net, edge_clearance=edge_clearance, poly=poly)
        free.vias += [(v["x"], v["y"], v["size"]) for v in out]
        for v in mine:
            have = 1
            for ring in (size + 0.3, 2 * size + 0.6):
                for k in range(8):
                    if have >= want:
                        break
                    x, y = (round(c + ring * f(k * math.pi / 4), 3) for c, f in ((v.x, math.cos), (v.y, math.sin)))
                    if ring - size / 2 < copper.pours[net] / 2 + 0.5 and free.ok(x, y, size):
                        free.vias.append((x, y, size))
                        out.append({"net": net, "x": x, "y": y, "size": size, "drill": drill})
                        have += 1
    return out


def stitch(layout: Layout, board: Board, outline: BOX, net: str, clearance: float = 0.25,
           taken: list[dict] = (), edge_clearance: float = 1.0,
           poly: list[tuple[float, float]] | None = None, only: set[str] | None = None) -> list[dict]:
    """Une los dos planos de masa: una vía junto a cada pad de masa de superficie y una malla por toda la placa.
    only: solo junto a esas piezas, sin malla."""
    free = _Free(layout, board, outline, clearance, net=net, edge_clearance=edge_clearance, poly=poly)
    free.vias += [(v["x"], v["y"], v["size"]) for v in taken]
    out = []

    def put(x, y, size, drill) -> bool:
        x, y = round(x, 3), round(y, 3)
        if not free.ok(x, y, size):
            return False
        free.vias.append((x, y, size))
        out.append({"net": net, "x": x, "y": y, "size": size, "drill": drill})
        return True

    grounds = [(v.x, v.y) for v in board.vias if v.net == net]
    for p in sorted(layout.parts.values(), key=lambda p: p.ref):
        if only is not None and p.ref not in only:
            continue
        for q in p.pads:
            if q.net != net or q.drill:
                continue
            x, y = p.spot(q)
            half = turn_box(q.box, p.rot)
            w, h = half[2] - half[0], half[3] - half[1]
            if w * h > 6 and len(p.pads) > 4:               # la aleta de un chip ya trae sus vías
                continue
            have = sum(math.hypot(x - a, y - b) < max(w, h) / 2 + 1.2 for a, b in grounds)
            size, drill = VIA
            want = 2 if w * h >= 3 else 1
            off = size / 2 + 0.2
            around = [(x + sx * (w / 2 + off), y + k) for sx in (1, -1) for k in (0, h / 3, -h / 3)] \
                + [(x + k, y + sy * (h / 2 + off)) for sy in (1, -1) for k in (0, w / 3, -w / 3)]
            for spot in around:
                if have >= want:
                    break
                have += put(*spot, size, drill)
    if only is not None:
        return out
    nx, ny = max(1, round((outline[2] - outline[0]) / STITCH_MM)), max(1, round((outline[3] - outline[1]) / STITCH_MM))
    for i in range(nx + 1):
        for j in range(ny + 1):
            x = outline[0] + 1.6 + (outline[2] - outline[0] - 3.2) * i / nx
            y = outline[1] + 1.6 + (outline[3] - outline[1] - 3.2) * j / ny
            if any(math.hypot(x - a, y - b) < STITCH_MM * 0.45 for a, b, _s in free.vias):
                continue
            for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1.5, 1.5), (-1.5, -1.5)):
                if put(x + dx, y + dy, *VIA):
                    break
    return out
