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
HOME_VIA = 1.3, 0.6         # lo mínimo que se taladra a mano y deja cobre alrededor
VIA_AMPS = 1.5              # lo que se le pide a una vía de 0,4 mm
STITCH_MM = 9.0
RETURN_MM = 2.0             # de la vía de una señal a la de masa por la que vuelve su corriente


@dataclass
class Copper:
    amps: dict[str, float]                          # red → A
    widths: dict[str, float]                        # red → mm de pista
    pours: dict[str, float]                         # red → mm de cobre que necesita en total
    guessed: set[str] = field(default_factory=set)
    home: bool = False                              # hecha en casa: por sus vías pasa un cable

    def classes(self) -> list[dict]:
        out = []
        for w in sorted(set(self.widths.values()), reverse=True):
            via = HOME_VIA if self.home else POWER_VIA if w >= 0.6 else VIA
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


def bevel(board: Board, clearance: float, had: Board | None = None, layout: Layout | None = None) -> None:
    """Las esquinas de 90° que dejó el enrutador, cortadas a 45° donde el corte respeta las demás redes; y los ramales que
    salen a 90° de otra pista, con su entrada también a 45°. layout: de ahí sale la forma de verdad de cada pad."""
    old = {seg_key(s) for s in had.segs} if had else set()
    if layout:
        pads = [(q.net, _moved_box(turn_box(q.box, p.rot), p.x, p.y), set() if q.drill or "*.Cu" in q.layers else {"B.Cu" if p.bottom else "F.Cu"})
                for p in layout.parts.values() for q in p.pads]
    else:
        pads = [(p.net, (p.x - max(p.size) / 2, p.y - max(p.size) / 2, p.x + max(p.size) / 2, p.y + max(p.size) / 2),
                 set() if len(p.layers) > 1 else set(p.layers)) for p in board.pads]
    at: dict[tuple, list[tuple[Seg, str]]] = defaultdict(list)
    for s in board.segs:
        if math.dist(s.a, s.b) > 0.001:
            for end in "ab":
                x, y = getattr(s, end)
                at[s.net, s.layer, round(x, 3), round(y, 3)].append((s, end))
    vias = {(v.net, round(v.x, 3), round(v.y, 3)) for v in board.vias}

    def clear(net: str, layer: str, a, b, wide: float) -> bool:
        line = [(a[0] + (b[0] - a[0]) * k / 4, a[1] + (b[1] - a[1]) * k / 4) for k in range(5)]
        room = wide / 2 + clearance - 0.001
        return not (any(o.net != net and o.layer == layer and min([_seg_gap(*q, o.a, o.b) for q in line] + [_seg_gap(*q, a, b) for q in (o.a, o.b)])
                        < room + o.width_mm / 2 for o in board.segs)
                    or any(v.net != net and _seg_gap(v.x, v.y, a, b) < room + v.size_mm / 2 for v in board.vias)
                    or any(n != net and (not on or layer in on) and any(_box_gap(*q, box) < room for q in line) for n, box, on in pads))

    for (net, layer, x, y), ends in sorted(at.items()):
        if len(ends) not in (2, 3) or len({id(s) for s, _e in ends}) != len(ends) or (net, x, y) in vias \
                or any(s.mid is not None or seg_key(s) in old for s, _e in ends):
            continue
        spot = getattr(*ends[0])
        if any(n == net and (not on or layer in on) and _box_gap(x, y, b) == 0 for n, b, on in pads):
            continue                    # dentro de su pad no se ve ni estorba
        arms = []
        for s, end in ends:
            tip = s.b if end == "a" else s.a
            size = math.dist(tip, spot)
            arms.append((s, end, size, ((tip[0] - spot[0]) / (size or 1), (tip[1] - spot[1]) / (size or 1))))
        square = lambda a, b: abs(a[3][0] * b[3][0] + a[3][1] * b[3][1]) < 0.05
        if len(arms) == 3:              # un ramal: solo se corre su final, la pista de la que sale sigue igual
            branch = [a for a in arms if all(square(a, b) for b in arms if b is not a)]
            if len(branch) != 1:
                continue
            tries = [(branch[0], b) for b in sorted((b for b in arms if b is not branch[0]), key=lambda b: -b[2])]
        elif square(*arms):
            tries = [tuple(arms)]
        else:
            continue
        for one, two in tries:
            most = min(one[2], two[2]) / 2
            wide = one[0].width_mm if len(arms) == 3 else max(one[0].width_mm, two[0].width_mm)
            cut = next((c for c in (min(0.6, most), 0.4, 0.25, 0.15) if 0.03 <= c <= most and clear(
                net, layer, *(tuple(v + c * w for v, w in zip(spot, arm[3])) for arm in (one, two)), wide)), None)
            if cut is None:
                continue
            a, b = (tuple(round(v + cut * w, 4) for v, w in zip(spot, arm[3])) for arm in (one, two))
            for (s, end, *_), new in ((one, a), (two, b)):
                setattr(s, end, new)
                s.length_mm = math.dist(s.a, s.b)
            if len(arms) == 3:
                board.segs.append(Seg(net, layer, tuple(spot), b, two[0].width_mm, math.dist(spot, b)))
            board.segs.append(Seg(net, layer, a, b, wide, math.dist(a, b)))
            break


def _moved_box(b: BOX, x: float, y: float) -> BOX:
    return b[0] + x, b[1] + y, b[2] + x, b[3] + y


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
        spots = [(v.x, v.y) for v in mine]
        for v in mine:
            group = [(v.x, v.y)]                # las que ya tiene al lado cuentan: acabar otra vez no pone más
            for at in group:
                group += [s for s in spots if s not in group and math.dist(s, at) <= 2 * size + 0.1]
            have = len(group)
            for ring in (size + 0.3, 2 * size + 0.6):
                for k in range(8):
                    if have >= want:
                        break
                    x, y = (round(c + ring * f(k * math.pi / 4), 3) for c, f in ((v.x, math.cos), (v.y, math.sin)))
                    if ring - size / 2 < copper.pours[net] / 2 + 0.5 and free.ok(x, y, size):
                        free.vias.append((x, y, size))
                        spots.append((x, y))
                        out.append({"net": net, "x": x, "y": y, "size": size, "drill": drill})
                        have += 1
    return out


def stitch(layout: Layout, board: Board, outline: BOX, net: str, clearance: float = 0.25,
           taken: list[dict] = (), edge_clearance: float = 1.0,
           poly: list[tuple[float, float]] | None = None, only: set[str] | None = None, ink: list[BOX] = (),
           pours: dict[str, float] | None = None) -> list[dict]:
    """Une los dos planos de masa: una vía junto a cada pad de masa de superficie, otra junto a cada cambio de cara de una señal
    (por ella vuelve su corriente) y una malla por toda la placa.
    only: solo junto a esas piezas, sin malla. ink: letras y cuadros; solo la vía de un pad sin otro sitio cae encima.
    pours: los vertidos de potencia y su ancho; dentro de uno, una vía de masa no se une a nada."""
    free = _Free(layout, board, outline, clearance, net=net, edge_clearance=edge_clearance, poly=poly)
    free.vias += [(v["x"], v["y"], v["size"]) for v in taken]
    out = []

    flows = [(s.a, s.b, max(pours[s.net], s.width_mm) / 2) for s in board.segs if s.net in (pours or {})] \
        + [((v.x, v.y), (v.x, v.y), v.size_mm / 2 + 0.5) for v in board.vias if v.net in (pours or {})] \
        + [((v["x"], v["y"]), (v["x"], v["y"]), v["size"] / 2 + 0.5) for v in taken]
    lands = [_moved_box(turn_box(q.box, p.rot), p.x, p.y) for p in layout.parts.values() for q in p.pads if q.net in (pours or {})]

    def in_pour(x, y, r) -> bool:               # el vertido rellena rincones de hasta 1 mm: se deja ese margen
        return any(_seg_gap(x, y, a, b) < half + r + clearance + 0.5 for a, b, half in flows) \
            or any(_box_gap(x, y, b) < 0.5 + r + clearance + 0.5 for b in lands)

    def put(x, y, size, drill, anywhere=False) -> bool:
        x, y = round(x, 3), round(y, 3)
        if not anywhere and any(_box_gap(x, y, b) < size / 2 + 0.1 for b in ink) or in_pour(x, y, size / 2) or not free.ok(x, y, size):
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
            for anywhere in (False, True):
                for spot in around:
                    if have >= want or anywhere and have:
                        break
                    have += put(*spot, size, drill, anywhere)
    if only is not None:
        return out
    for v in sorted(board.vias, key=lambda v: (v.x, v.y)):
        if is_ground(v.net) or v.net in (pours or {}) or any(math.hypot(v.x - a, v.y - b) < RETURN_MM for a, b in grounds + [(o["x"], o["y"]) for o in out]):
            continue
        near = (v.size_mm + VIA[0]) / 2 + 0.3
        any(put(v.x + ring * math.cos(k * math.pi / 8), v.y + ring * math.sin(k * math.pi / 8), *VIA)
            for ring in (near, near + 0.3, near + 0.7, RETURN_MM - 0.1) for k in range(16))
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
