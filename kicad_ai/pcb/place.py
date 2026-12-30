# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Dónde va cada pieza en la placa.

Se hace como a mano. Primero cada bloque por separado: el integrado en medio, sus condensadores pegados a la patilla que
desacoplan y lo demás con el cable más corto. Después los bloques en la placa: los conectores en el borde mirando hacia
fuera, las antenas también, los bloques iguales con el mismo dibujo y en fila, y juntos los que se hablan. Lo que
decide es una suma de distancias y estorbos que se va bajando a base de probar movimientos (recocido simulado), siempre
con la misma semilla: la misma placa sale siempre igual.
"""

from __future__ import annotations

import math
import random
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from ..sim.stimulus import is_ground
from .model import BOX, Layout, Part, Track, is_rail, turn, turn_box
from ..route.guide import SENSITIVE_RE
from .silk import SIZES, WIDE, framed, function_of, labels, named_pads, text_box, title_fits

GRID = 0.25
GAP = 0.25                  # entre los contornos de dos piezas, además del que ya traen
CHIP_GAP = 0.6              # alrededor de un integrado, para poder sacar sus pistas
RIM = 0.6                   # del borde de la placa a la pieza más cercana
BLOCK_GAP = 1.0             # entre dos cuadros: sus letras ya van dentro
CELL_GAP = 0.5              # entre las copias de un circuito repetido, con sus letras dentro
TITLE_ROOM = 1.7            # encima de cada bloque, para el título de su cuadro
NAME_ROOM = 1.3
NAME_GAP = 0.9
TREAD = 0.2                 # de un pad a una pista de otra red
_MOUTH = {0: (1, 1), 90: (0, 1), 180: (1, -1), 270: (0, -1)}    # giro → (eje, sentido) hacia el que mira la boca
SIDES = {(0, 1): 0, (1, 0): 90, (0, -1): 180, (-1, 0): 270}     # cuánto hay que girar para que lo que mira ahí mire abajo

_BUTTON = re.compile(r"(SW|S|BTN)\d")
_PROBE = re.compile(r"TP\d")


@dataclass
class Item:
    """Algo que se mueve entero: una pieza o un bloque ya montado."""

    name: str
    box: BOX
    pads: list[tuple[str, float, float]]        # (red, x, y), sin girar
    rim: float | None = None                    # línea que va en el borde, hacia abajo (sin girar)
    gap: float = GAP
    fixed: bool = False
    away: list[BOX] = field(default_factory=list)       # antenas: ahí no entra nadie, ni por fuera de la placa
    x: float = 0.0
    y: float = 0.0
    rot: int = 0
    turns: tuple[int, ...] = (0, 90, 180, 270)
    head: float = 0.0                           # sitio para el título: arriba, o abajo si arriba está el borde
    feet: list[tuple[str, BOX, str]] = field(default_factory=list)      # sus pads: (red, caja, capa; sin capa, taladrado)
    boxes: dict = field(default_factory=dict)
    spots: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        for r in (0, 90, 180, 270):
            x0, y0, x1, y1 = turn_box(self.box, r)
            down = self.rim is not None and r == 180
            self.boxes[r] = x0, y0 - (0 if down else self.head), x1, y1 + (self.head if down else 0)
            self.spots[r] = [(n, *turn(x, y, r)) for n, x, y in self.pads]
        self.aways = {r: [turn_box(b, r) for b in self.away] for r in self.boxes}
        self.steps = {r: [(n, turn_box(b, r), face) for n, b, face in self.feet] for r in self.boxes}

    @property
    def at(self) -> BOX:
        b = self.boxes[self.rot]
        return b[0] + self.x, b[1] + self.y, b[2] + self.x, b[3] + self.y


@dataclass
class Tie:
    """Dos patillas que van juntas: `a` y `b` son (pieza, índice de pad)."""

    a: tuple[str, int]
    b: tuple[str, int]
    weight: float


class Table:
    """Las piezas de un tablero y lo que cuesta tenerlas así. Mover una solo rehace lo suyo."""

    def __init__(self, items: list[Item], weights: dict[str, float], ties: list[Tie] = (), frame: BOX | None = None,
                 squeeze: float = 0.0, rim_y: bool = False, voids: list[BOX] = (), tracks: list[Track] = ()) -> None:
        """voids: lo que no es placa dentro del marco. tracks: cobre que ya hay; un pad de otra red mejor no lo pisa."""
        self.items = items
        self.stern = 1.0                            # cuánto pesa chocar frente a lo demás
        self.voids = voids
        self.rows = defaultdict(list)               # los mismos, por franjas de 4 mm
        for v in voids:
            for j in range(int((v[1] - RIM) // 4), int((v[3] + RIM) // 4) + 1):
                self.rows[j].append(v)
        # Dónde empieza a faltar placa yendo hacia cada lado: (línea por el sentido, desde, hasta)
        self.ends = {r: sorted((way * (v[k] if way > 0 else v[k + 2]), v[1 - k], v[3 - k]) for v in voids)
                     for r, (k, way) in _MOUTH.items()} if voids else {}
        self.near = defaultdict(list)               # cuadrículas de 5 mm
        for t in tracks:
            for i in range(int((min(t.a[0], t.b[0]) - 1) // 5), int((max(t.a[0], t.b[0]) + 1) // 5) + 1):
                for j in range(int((min(t.a[1], t.b[1]) - 1) // 5), int((max(t.a[1], t.b[1]) + 1) // 5) + 1):
                    self.near[i, j].append(t)
        self.by = {it.name: it for it in items}
        self.frame, self.squeeze, self.rim_y = frame, squeeze, rim_y
        self.weights = weights
        self.on = defaultdict(list)                 # red → [(pieza, pads)]
        for it in items:
            found = defaultdict(list)
            for k, (n, _x, _y) in enumerate(it.pads):
                if weights.get(n):
                    found[n].append(k)
            for n, ks in found.items():
                self.on[n].append((it, ks))
        self.on = {n: v for n, v in self.on.items() if len(v) > 1}
        self.nets_of = {it.name: [n for n, v in self.on.items() if any(o is it for o, _ in v)] for it in items}
        self.ties = defaultdict(list)
        self.tie_list = [t for t in ties if t.a[0] in self.by and t.b[0] in self.by]
        for t in self.tie_list:
            self.ties[t.a[0]].append(t)
            self.ties[t.b[0]].append(t)
        self.net_cost = {n: self._net(n) for n in self.on}

    # ---- lo que cuesta
    def _net(self, net: str) -> float:
        """El árbol más corto entre las piezas de la red, por sus pads más cercanos."""
        groups = []
        for it, ks in self.on[net]:
            spots, x, y = it.spots[it.rot], it.x, it.y
            groups.append([(spots[k][1] + x, spots[k][2] + y) for k in ks])
        total, reached = 0.0, groups[0]
        rest = groups[1:]
        best = [min(abs(a - c) + abs(b - d) for a, b in g for c, d in reached) for g in rest]
        while rest:
            k = min(range(len(rest)), key=best.__getitem__)
            total += best.pop(k)
            new = rest.pop(k)
            for i, g in enumerate(rest):
                d = min(abs(a - c) + abs(b - d) for a, b in g for c, d in new)
                if d < best[i]:
                    best[i] = d
        return total * self.weights[net]

    def _tie(self, t: Tie) -> float:
        a, b = self.by[t.a[0]], self.by[t.b[0]]
        p, q = a.spots[a.rot][t.a[1]], b.spots[b.rot][t.b[1]]
        return t.weight * math.hypot(p[1] + a.x - q[1] - b.x, p[2] + a.y - q[2] - b.y)

    def _clash(self, it: Item) -> float:
        x0, y0, x1, y1 = it.at
        cost = 0.0
        for o in self.items:
            if o is it:
                continue
            g = max(it.gap, o.gap)
            b, x, y = o.boxes[o.rot], o.x, o.y
            if b[0] + x < x1 + g and b[2] + x > x0 - g and b[1] + y < y1 + g and b[3] + y > y0 - g:     # casi siempre está lejos
                w, h = min(x1, b[2] + x) - max(x0, b[0] + x) + g, min(y1, b[3] + y) - max(y0, b[1] + y) + g
                if w > 0.001 and h > 0.001:
                    cost += 12 + 6 * min(w, h) + 0.8 * w * h
            if not (it.away or o.away):
                continue
            for one, other in ((it, o), (o, it)):
                if one.away:
                    p = other.at
                    for b in one.aways[one.rot]:
                        w = min(p[2], b[2] + one.x) - max(p[0], b[0] + one.x)
                        h = min(p[3], b[3] + one.y) - max(p[1], b[1] + one.y)
                        if w > 0.001 and h > 0.001:
                            cost += 12 + 6 * w
        if self.frame:
            f = self.frame
            for over in self._outside(it, (x0, y0, x1, y1), f):
                if over > 0.001:
                    cost += 15 + 12 * over
        if self.voids:
            x0, y0, x1, y1 = self._inner(it)
            for a0, b0, a1, b1 in {v for j in range(int(y0 // 4), int(y1 // 4) + 1) for v in self.rows.get(j, ())}:
                if b1 < y0 - RIM or b0 > y1 + RIM or a1 < x0 - RIM or a0 > x1 + RIM:
                    continue
                w, h = min(x1, a1) - max(x0, a0) + RIM, min(y1, b1) - max(y0, b0) + RIM
                if w > 0.001 and h > 0.001:
                    cost += 15 + 12 * min(w, h) + 0.8 * w * h
        return cost * self.stern

    def _inner(self, it: Item) -> BOX:
        """Lo que tiene que caer sobre la placa: de una pieza de borde, sin lo que asoma por su boca."""
        b = list(it.at)
        if it.rim is not None:
            k, way = _MOUTH[it.rot]
            line = (it.y if k else it.x) + way * (it.rim - RIM - 0.01)
            side = k + 2 if way > 0 else k
            b[side] = min(b[side], line) if way > 0 else max(b[side], line)
        return tuple(b)

    def _tread(self, it: Item) -> float:
        """Lo que estorba pisar pistas de otra red. No impide ponerla: esas pistas se rehacen."""
        if not self.near or it.fixed:
            return 0.0
        return 4.0 * len(self.trodden(it))

    def trodden(self, it: Item) -> set[tuple]:
        out = set()
        for net, b, face in it.steps[it.rot]:
            b = b[0] + it.x, b[1] + it.y, b[2] + it.x, b[3] + it.y
            for i in range(int(b[0] // 5), int(b[2] // 5) + 1):
                for j in range(int(b[1] // 5), int(b[3] // 5) + 1):
                    for t in self.near.get((i, j), ()):
                        if t.net != net and (not face or not t.layer or t.layer == face) and t.hits(b, TREAD):
                            out.add((t.id, t.a, t.b))
        return out

    def _outside(self, it: Item, at: BOX, f: BOX):
        sides = [f[0] + RIM - at[0], f[1] + RIM - at[1], at[2] + RIM - f[2], at[3] + RIM - f[3]]
        if it.rim is not None:                      # por su boca toca el borde, así que ese lado no cuenta
            sides[{0: 3, 90: 2, 180: 1, 270: 0}[it.rot]] = 0
        return sides

    def _size(self) -> float:
        if not self.squeeze:
            return 0.0
        boxes = [it.at for it in self.items]
        w = max(b[2] for b in boxes) - min(b[0] for b in boxes)
        h = max(b[3] for b in boxes) - min(b[1] for b in boxes)
        return self.squeeze * (w + h + 2 * abs(w - h) * 0.15 + 0.06 * w * h)

    def _rim_align(self) -> float:
        if not self.rim_y:
            return 0.0
        rims = [o for o in self.items if o.rim is not None]
        if not rims:
            return 0.0
        line = min(o.y + o.rim for o in rims)
        return 40 * sum(abs(o.y + o.rim - line) for o in rims)

    def _below(self, it: Item) -> float:
        """En un bloque con conector, nada más puede asomar por el lado del borde."""
        if not self.rim_y:
            return 0.0
        rims = [o for o in self.items if o.rim is not None]
        if not rims:
            return 0.0
        line = min(o.y + o.rim for o in rims)
        if it.rim is None:
            over = it.at[3] + RIM - line
            return 15 + 12 * over if over > 0.001 else 0.0
        return sum(15 + 12 * (o.at[3] + RIM - line) for o in self.items if o.rim is None and o.at[3] + RIM - line > 0.001) \
            + self._rim_align()

    def own(self, it: Item) -> float:
        return sum(self.net_cost[n] for n in self.nets_of[it.name]) + sum(map(self._tie, self.ties[it.name])) \
            + self._clash(it) + self._below(it) + self._tread(it)

    def total(self) -> float:
        return sum(self.net_cost.values()) + sum(map(self._tie, self.tie_list)) + sum(map(self._clash, self.items)) / 2 \
            + sum(self._below(it) for it in self.items if it.rim is None) + self._rim_align() + self._size() \
            + (sum(map(self._tread, self.items)) if self.near else 0)

    def clear(self) -> bool:
        return all(self._clash(it) == 0 and self._below(it) < 0.5 for it in self.items if not it.fixed)

    # ---- probar movimientos
    def anneal(self, rounds: int, hot: float, cold: float, seed: int = 1, reach: float = 12.0) -> float:
        rnd = random.Random(seed)
        free = [it for it in self.items if not it.fixed]
        if not free:
            return self.total()
        size = self._size()
        best, best_at, now = None, None, self.total()
        for step in range(rounds):
            heat = hot * (cold / hot) ** (step / rounds)
            far = max(GRID, reach * (heat / hot) ** 0.6)
            it = rnd.choice(free)
            pick = rnd.random()
            other = None
            if pick < 0.12 and len(free) > 1:       # dos se cambian el sitio
                other = rnd.choice(free)
                if other is it or (it.rim is None) != (other.rim is None):
                    continue
            old = (it.x, it.y, it.rot), other and (other.x, other.y, other.rot)
            touched = set(self.nets_of[it.name]) | set(self.nets_of[other.name] if other else ())
            was = {n: self.net_cost[n] for n in touched}
            before = self.own(it) + (self.own(other) if other else 0)
            if other:
                it.x, it.y, other.x, other.y = other.x, other.y, it.x, it.y
            elif pick < 0.3 and len(it.turns) > 1:
                it.rot = rnd.choice([r for r in it.turns if r != it.rot])
            elif pick < 0.42 and self.nets_of[it.name]:
                self._jump(it, rnd)
            else:
                it.x += rnd.gauss(0, far)
                it.y += rnd.gauss(0, far)
            for one in (it, other) if other else (it,):
                self._settle(one, rnd)
            for n in touched:
                self.net_cost[n] = self._net(n)
            new_size = self._size()
            change = self.own(it) + (self.own(other) if other else 0) - before + new_size - size
            if change <= 0 or rnd.random() < math.exp(-change / heat):
                size, now = new_size, now + change
                if step > rounds * 0.5 and (best is None or now < best - 1e-6) and step % 5 == 0:
                    best, best_at = now, [(o.x, o.y, o.rot) for o in self.items]
            else:
                self.net_cost.update(was)
                it.x, it.y, it.rot = old[0]
                if other:
                    other.x, other.y, other.rot = old[1]
        if best_at:
            for o, at in zip(self.items, best_at):
                o.x, o.y, o.rot = at
            self.net_cost = {n: self._net(n) for n in self.on}
        return self.total()

    def _jump(self, it: Item, rnd) -> None:
        """Se pone al lado de una pieza con la que se une."""
        net = rnd.choice(self.nets_of[it.name])
        mate, ks = rnd.choice([(o, ks) for o, ks in self.on[net] if o is not it])
        _, px, py = mate.spots[mate.rot][rnd.choice(ks)]
        mine = next(k for k, p in enumerate(it.pads) if p[0] == net)
        _, qx, qy = it.spots[it.rot][mine]
        ang = rnd.choice((0, 1, 2, 3))
        off = 1.5 + rnd.random() * 2.5
        it.x = mate.x + px - qx + (off, 0, -off, 0)[ang]
        it.y = mate.y + py - qy + (0, off, 0, -off)[ang]

    def _settle(self, it: Item, rnd) -> None:
        """A la rejilla; y lo que va en el borde, al borde."""
        it.x, it.y = round(it.x / GRID) * GRID, round(it.y / GRID) * GRID
        if it.rim is None or not self.frame:
            return
        f = self.frame
        if self.voids and (line := self._brink(it)) is not None:
            k, way = _MOUTH[it.rot]
            setattr(it, "y" if k else "x", line - way * it.rim)
            return
        if it.rot == 0:
            it.y = f[3] - it.rim
        elif it.rot == 90:
            it.x = f[2] - it.rim
        elif it.rot == 180:
            it.y = f[1] + it.rim
        else:
            it.x = f[0] + it.rim

    def _brink(self, it: Item) -> float | None:
        """El borde de verdad más cercano al que mira su boca: en una L, también el de la muesca."""
        k, way = _MOUTH[it.rot]
        at, f = it.at, self.frame
        a, b = max(at[1 - k], f[1 - k]), min(at[3 - k], f[3 - k])
        ends = [e for e in self.ends[it.rot] if e[1] < b and e[2] > a] + [(way * (f[k + 2] if way > 0 else f[k]), a, b)]
        here = way * (it.y if k else it.x) + it.rim
        bulge = 4.0 if it.away else 1.0             # en un borde curvo, lo que puede quedar de placa por delante: bajo una antena, más
        for line in sorted({e[0] for e in ends}, key=lambda v: abs(v - here)):
            covered, last = 0.0, a
            low = bisect_left(ends, (line - 0.01,))
            for _, x0, x1 in sorted(ends[low:bisect_right(ends, (line + bulge, math.inf))], key=lambda e: e[1]):
                covered += max(0.0, min(b, x1) - max(last, x0))
                last = max(last, min(b, x1))
            if covered >= 0.95 * (b - a) > 0:
                deep, mid = way * line - way * 1.2, (a + b) / 2             # y que antes de esa línea haya placa
                if f[k] < deep < f[k + 2] and not any(v[k] < deep < v[k + 2] and v[1 - k] < mid < v[3 - k] for v in self.voids):
                    return way * line
        return None


# ---------------------------------------------------------------- los bloques

@dataclass
class Block:
    """Unas piezas ya colocadas entre sí: {ref: (x, y, giro)}. Si lleva algo de borde, el borde va abajo, en y = rim."""

    title: str
    at: dict[str, tuple[float, float, int]]
    box: BOX = (0, 0, 0, 0)
    rim: float | None = None
    away: list[BOX] = field(default_factory=list)
    letters: list[BOX] = field(default_factory=list)    # sus referencias y nombres, que ya caben en box
    bare: BOX | None = None                             # lo que ocupa sin contarlas


def base_turn(part: Part) -> int:
    """El giro con el que la boca de una pieza de borde mira hacia abajo."""
    return next(r for r in (0, 90, 180, 270) if turn(*part.mouth, r) == (0, 1))


def _item(part: Part, weights: dict[str, float]) -> Item:
    chip = len(part.pads) >= 5
    pads = [(p.net, p.x, p.y) for p in part.pads]
    if not part.mouth:
        box = part.court
        if word := function_of(part):               # sitio encima para lo que hace el pulsador
            half, mid = len(word) * SIZES[0] * WIDE / 2, (box[0] + box[2]) / 2
            box = min(box[0], mid - half), box[1] - NAME_ROOM, max(box[2], mid + half), box[3]
        return Item(part.ref, box, pads, gap=CHIP_GAP if chip else GAP)
    # Se guarda ya girada, con la boca hacia abajo.
    r = base_turn(part)
    box = turn_box(part.court, r)
    if named_pads(part):                            # sitio detrás para el nombre de cada borne
        box = box[0], box[1] - NAME_ROOM, box[2], box[3]
    return Item(part.ref, box, [(n, *turn(x, y, r)) for n, x, y in pads], rim=part.lip,
                gap=CHIP_GAP if chip else GAP, away=[turn_box(part.away, r)] if part.away else [])


def weight_of(net: str, parts: list[Part]) -> float:
    """Cuánto importa que una red sea corta. La masa va por su plano y no cuenta."""
    if not net or is_ground(net) or net.startswith("unconnected-"):
        return 0.0
    used = [p for p in parts if net in p.nets()]
    if any(re.match(r"L\d", p.ref) for p in used) and any(re.match(r"[UQD]\d", p.ref) for p in used) and not is_rail(net):
        return 3.0                                  # el nodo que conmuta
    return 0.55 if is_rail(net) else 1.0


def _farads(value: str) -> float:
    from .huellas import number
    return number(value, "F") or 1e-7


def ties_of(parts: list[Part], rules: list[dict] = (), fixed: set[str] = frozenset(), home: dict[str, str] | None = None) -> list[Tie]:
    """Cada condensador, con la patilla que desacopla; y lo que el datasheet pide cerca.

    fixed: los que ya están puestos, que son de la patilla que tienen al lado. home: el bloque de cada pieza."""
    home = home or {}
    out = []
    chips = [p for p in parts
             if (len(p.pads) >= 5 and re.match(r"(U|IC|Q|M)\d", p.ref))
             or (len(p.pads) >= 3 and re.match(r"(U|IC|VR|REG)\d", p.ref)
                 and any(is_ground(q.net) for q in p.pads) and any(is_rail(q.net) for q in p.pads))]
    load = Counter()
    caps = sorted((p for p in parts if re.match(r"C\d", p.ref) and len(p.pads) == 2), key=lambda p: (p.ref not in fixed, _farads(p.value), p.ref))
    for cap in caps:
        ground = next((k for k, p in enumerate(cap.pads) if is_ground(p.net)), None)
        if ground is None or not cap.pads[1 - ground].net:
            continue
        net = cap.pads[1 - ground].net
        pins = [(c, k) for c in chips for k, p in enumerate(c.pads) if p.net == net] \
            or [(c, k) for c in parts if re.match(r"L\d", c.ref) for k, p in enumerate(c.pads) if p.net == net]    # el de salida, a su bobina
        if not pins:
            continue
        if cap.ref in fixed:
            at = cap.spot(cap.pads[1 - ground])
            chip, pin = min(pins, key=lambda cp: (math.dist(at, cp[0].spot(cp[0].pads[cp[1]])) if cp[0].ref in fixed else math.inf,
                                                  cp[0].ref, cp[1]))
        else:
            chip, pin = min(pins, key=lambda cp: (home.get(cp[0].ref) != home.get(cap.ref), load[cp[0].ref, cp[0].pads[cp[1]].n],
                                                  cp[0].ref, cp[1]))
        load[chip.ref, chip.pads[pin].n] += 1
        near = 3.2 if _farads(cap.value) <= 1.1e-6 else 1.6
        out.append(Tie((cap.ref, 1 - ground), (chip.ref, pin), near))
        back = [k for k, p in enumerate(chip.pads) if is_ground(p.net)]
        if back:
            px, py = chip.pads[pin].x, chip.pads[pin].y
            k = min(back, key=lambda i: math.hypot(chip.pads[i].x - px, chip.pads[i].y - py))
            out.append(Tie((cap.ref, ground), (chip.ref, k), near * 0.35))
    by = {p.ref: p for p in parts}
    for rule in rules:
        if rule.get("kind") == "near" and rule.get("ref") and rule.get("to"):
            ends = []
            for ref, pad in ((rule["ref"], str(rule.get("pad") or "")), (rule["to"], str(rule.get("to_pad") or ""))):
                part = by.get(ref)
                k = next((i for i, p in enumerate(part.pads) if p.n == pad), 0) if part and part.pads else None
                ends.append((ref, k) if k is not None else None)
            if all(ends):
                out.append(Tie(ends[0], ends[1], 4.0))
    return out


def groups_of(layout: Layout, named: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    """Qué piezas van juntas: las de cada hoja (o cada marco) del esquema, y si no hay, las de cada integrado."""
    parts = {r: p for r, p in layout.parts.items() if not p.locked}
    groups: dict[str, list[str]] = {}
    left = set(parts)
    for title, refs in (named or {}).items():
        here = [r for r in refs if r in left]
        if here:
            groups[title] = here
            left -= set(here)
    sheets = defaultdict(list)
    for r in sorted(left):
        sheets[parts[r].sheet.strip("/")].append(r)
    for sheet, refs in sheets.items():
        if len(sheets) > 1 and all(_PROBE.match(r) or parts[r].hole for r in refs):
            continue                                            # unos puntos de prueba o unos taladros no son una etapa
        if sheet and (len(sheets) > 1 or groups):               # con todo en una hoja, la hoja no separa nada
            groups[sheet.rsplit("/", 1)[-1]] = refs
            left -= set(refs)
    loose = sorted(left)
    hubs = [r for r in loose if len(parts[r].pads) >= 5]
    if len(hubs) > 1 or (hubs and not groups):
        for r in hubs:
            groups[r] = [r]
        loose = [r for r in loose if r not in hubs]
    # Lo suelto va con el bloque con el que más se une; una red de alimentación une poco.
    changed = True
    while loose and changed:
        changed = False
        for r in list(loose):
            pull = Counter()
            for title, refs in groups.items():
                for n in parts[r].nets():
                    if not is_ground(n) and any(n in parts[o].nets() for o in refs):
                        pull[title] += 0.2 if is_rail(n) else 1
            if pull:
                top = max(pull.values())
                title = min((t for t, v in pull.items() if v == top), key=lambda t: (len(groups[t]), t))
                groups[title].append(r)
                loose.remove(r)
                changed = True
    probed = next((t for t, refs in groups.items() if any(_PROBE.match(r) and r in left for r in refs)), "")
    for r in loose:                                             # el de masa, con los demás
        groups.setdefault(probed if probed and _PROBE.match(r) else "Otros", []).append(r)
    return groups


def _twin_key(parts: list[Part]) -> tuple:
    """Dos bloques con la misma clave son el mismo circuito repetido."""
    names: dict[str, str] = {}
    rows = []
    for p in parts:
        nets = []
        for q in p.pads:
            keep = q.net if is_rail(q.net) or is_ground(q.net) else names.setdefault(q.net, f"n{len(names)}")
            nets.append(keep)
        rows.append((p.lib, "" if p.mouth or _BUTTON.match(p.ref) else p.value, tuple(nets)))      # el valor de un pulsador es su función
    return tuple(rows)


def _natural(text: str) -> list:
    return [(0, int(w), "") if w.isdigit() else (1, 0, w) for w in re.split(r"(\d+)", text)]


def _order(parts: list[Part]) -> list[Part]:
    num = lambda r: int(re.search(r"\d+", r)[0]) if re.search(r"\d+", r) else 0
    return sorted(parts, key=lambda p: (re.match(r"\D*", p.ref)[0], num(p.ref)))


def cells_of(parts: list[Part]) -> list[list[list[Part]]]:
    """Los circuitos que se repiten dentro de un bloque: cada pulsador, LED o conector con lo suyo. Una lista por cada
    clase de circuito, con sus copias y las piezas de cada copia en el mismo orden."""
    seeds = defaultdict(list)
    for p in parts:
        if re.match(r"(SW|S|K|BTN|J|D|LED|Q)\d", p.ref) and 2 <= len(p.pads) <= 4 and not p.hole:
            seeds[p.lib, "" if p.mouth or _BUTTON.match(p.ref) else p.value].append(p)
    by_net = defaultdict(list)
    for p in parts:
        for n in p.nets():
            if n and not is_ground(n) and not is_rail(n) and not n.startswith("unconnected-"):
                by_net[n].append(p)
    probes = _order([p for p in parts if _PROBE.match(p.ref) and len(p.pads) == 1 and not SENSITIVE_RE.search(p.pads[0].net)])
    probes = [p for p in probes if p.lib == probes[0].lib]
    out = [[[p] for p in probes]] if len(probes) > 1 else []        # los puntos de prueba, en fila
    taken = {p.ref for p in probes} if out else set()
    for same in sorted(seeds.values(), key=lambda ps: (not _BUTTON.match(ps[0].ref), -len(ps), ps[0].ref)):
        same = [p for p in same if p.ref not in taken]
        if len(same) < 2:
            continue
        reach = {}
        for seed in same:
            mine, todo = [seed], [seed]
            while todo:                                     # hasta el integrado, que es de todos
                for n in sorted(todo.pop(0).nets()):
                    for q in by_net.get(n, ()):
                        if q not in mine and len(q.pads) <= 4 and q.ref not in taken:
                            mine.append(q)
                            todo.append(q)
            reach[seed.ref] = mine
        uses = Counter(p.ref for mine in reach.values() for p in mine)
        twins = defaultdict(list)
        for mine in reach.values():
            alone = len(mine) == 1 and not _BUTTON.match(mine[0].ref)
            if not alone and len(mine) <= 8 and all(uses[p.ref] == 1 for p in mine):
                mine = _order(mine)
                twins[_twin_key(mine)].append(mine)
        for copies in twins.values():
            if len(copies) > 1:
                out.append(copies)
                taken |= {p.ref for mine in copies for p in mine}
    return out


def _array(copies: list[list[Part]], rules: list[dict], effort: float) -> Block:
    """Las copias de un circuito, todas con el mismo dibujo y alineadas: en una fila, o en varias si saldría muy larga."""
    one = lay_block(copies[0][0].ref, copies[0], rules, effort, whole=True)
    same = [Block(c[0].ref, {p.ref: v for p, v in zip(c, one.at.values())}, one.box, one.rim, one.away) for c in copies]
    w, h = one.box[2] - one.box[0] + CELL_GAP, one.box[3] - one.box[1] + CELL_GAP
    rows = 1
    if one.rim is None:
        while rows < len(same) and w * math.ceil(len(same) / rows) > 2.5 * h * rows:
            rows += 1
    many = math.ceil(len(same) / rows)
    lines = [_joined("", same[k:k + many], CELL_GAP) for k in range(0, len(same), many)]
    down = math.ceil(h / 0.5) * 0.5
    at = {r: (x, y + down * k, t) for k, line in enumerate(lines) for r, (x, y, t) in line.at.items()}
    box = lines[0].box
    return Block("=" + copies[0][0].ref, at, (box[0], box[1], box[2], box[3] + down * (len(lines) - 1)), one.rim,
                 [(q[0], q[1] + down * k, q[2], q[3] + down * k) for k, line in enumerate(lines) for q in line.away])


def lay_block(title: str, parts: list[Part], rules: list[dict] = (), effort: float = 1.0, whole: bool = False) -> Block:
    """whole: es una sola copia de un circuito; dentro ya no se buscan repetidos."""
    airy: set[str] = set()
    for _ in range(3):                  # si a una pieza no le cabe la referencia al lado, se repite dejándole aire
        block = _lay_block(title, parts, rules, effort, whole, airy)
        b, lost, dots = block.box, [], []
        low = b[3] + 5 if block.rim is None else block.rim
        refs, names = labels(Layout({p.ref: p for p in parts}, []), block.at, (b[0] - 5, b[1] - 5, b[2] + 5, low), missing=lost, dots=dots)
        lost += [r["ref"] for r in refs if r["size"] < SIZES[1]]       # muy encogida, en la placa acaba sin sitio
        if set(lost) <= airy:
            break
        airy |= set(lost)
    ink = [*(text_box(r.get("text") or r["ref"], r["size"], r["x"], r["y"], r["rot"]) for r in refs + names),
           *((d["a"][0] - 0.35, d["a"][1] - 0.35, d["a"][0] + 0.35, d["a"][1] + 0.35) for d in dots)]
    every = [b, *ink]
    return replace(block, box=(min(q[0] for q in every), min(q[1] for q in every), max(q[2] for q in every), max(q[3] for q in every)),
                   letters=ink, bare=b)


def _lay_block(title: str, parts: list[Part], rules: list[dict], effort: float, whole: bool, airy: set[str]) -> Block:
    weights = {n: weight_of(n, parts) for p in parts for n in p.nets()}
    arrays = [] if whole else [_array(copies, rules, effort) for copies in cells_of(parts)]
    every, by = parts, {p.ref: p for p in parts}
    parts = [p for p in parts if not any(p.ref in a.at for a in arrays)]
    items = [_item(p, weights) for p in parts]
    for it, p in zip(items, parts):
        if p.mouth:
            it.turns = (0,)
        if p.ref in airy:
            it.gap = max(it.gap, NAME_GAP)
    items += [Item(a.title, a.box, _exits(a, by, None), rim=a.rim, away=a.away, gap=CHIP_GAP,
                   turns=(0, 90, 180, 270) if a.rim is None else (0,)) for a in arrays]
    if not whole and len(items) == 1 and arrays:
        return replace(arrays[0], title=title, at={p.ref: arrays[0].at[p.ref] for p in every})
    main = max(items, key=lambda it: (len(it.pads), (it.box[2] - it.box[0]) * (it.box[3] - it.box[1])))
    edge = any(it.rim is not None for it in items)
    best = None
    for seed in range(1, 4):
        spread = random.Random(seed)
        for it in items:
            it.x, it.y, it.rot = (0.0, 0.0, 0) if it is main else (spread.uniform(-8, 8), spread.uniform(-12, -4), it.turns[0])
        table = Table(items, weights, ties_of(parts, rules), squeeze=0.9, rim_y=edge)
        rounds = int(effort * (1500 + 1100 * len(items)))
        if len(items) > 1:
            table.anneal(rounds, 25.0, 0.15, seed)
            if not table.clear():                   # algo tira de una pieza más de lo que le pesa montarse en otra
                table.stern = 8.0
                table.anneal(rounds, 8.0, 0.15, seed)
        cost = (not table.clear(), table.total())
        if best is None or cost < best[0]:
            best = cost, {it.name: (it.x, it.y, it.rot) for it in items}
    for it in items:
        it.x, it.y, it.rot = best[1][it.name]
    table = Table(items, weights, ties_of(parts, rules), squeeze=0.9, rim_y=edge)
    table.stern = 8.0
    _tidy(table)
    boxes = [it.at for it in items]
    rims = [it.y + it.rim for it in items if it.rim is not None]
    at = {p.ref: (it.x, it.y, (it.rot + (base_turn(p) if p.mouth else 0)) % 360) for it, p in zip(items, parts)}
    for it, a in zip(items[len(parts):], arrays):
        for ref, (x, y, r) in a.at.items():
            dx, dy = turn(x, y, it.rot)
            at[ref] = it.x + dx, it.y + dy, (r + it.rot) % 360
    return Block(title, {p.ref: at[p.ref] for p in every},
                 (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)),
                 min(rims) if rims else None,
                 [(b[0] + it.x, b[1] + it.y, b[2] + it.x, b[3] + it.y) for it in items for b in it.aways[it.rot]])


def _tidy(table: Table) -> None:
    """Pone en línea lo que casi lo está: el mismo eje, sin que ninguna pista crezca de verdad."""
    for _ in range(3):
        for it in table.items:
            if it.fixed or it.rim is not None:
                continue
            for axis in ("x", "y"):
                here = getattr(it, axis)
                base = table.own(it) + table._size()
                options = sorted({getattr(o, axis) for o in table.items if o is not it and abs(getattr(o, axis) - here) <= 1.6},
                                 key=lambda v: abs(v - here))
                for value in options:
                    if value == here:
                        break
                    setattr(it, axis, value)
                    for n in table.nets_of[it.name]:
                        table.net_cost[n] = table._net(n)
                    if table.own(it) + table._size() <= base + 1.2:
                        break
                    setattr(it, axis, here)
                    for n in table.nets_of[it.name]:
                        table.net_cost[n] = table._net(n)


def _joined(title: str, blocks: list[Block], gap: float) -> Block:
    """Varios bloques iguales, en fila y con el mismo dibujo."""
    at, x, away = {}, 0.0, []
    first = blocks[0].box
    width = math.ceil((first[2] - first[0] + gap) / 0.5) * 0.5
    for b in blocks:
        for ref, (px, py, r) in b.at.items():
            at[ref] = (px + x, py, r)
        away += [(q[0] + x, q[1], q[2] + x, q[3]) for q in b.away]
        x += width
    return Block(title, at, (first[0], first[1], first[2] + x - width, first[3]), blocks[0].rim, away)


# ---------------------------------------------------------------- la placa

@dataclass
class Plan:
    at: dict[str, tuple[float, float, float]]       # ref → (x, y, giro)
    outline: BOX
    blocks: dict[str, list[str]]
    clear: bool = True
    need: tuple[float, float] | None = None         # si no cabe, unas medidas en las que sí


def in_order(at: dict[str, tuple], copies: list[list[str]]) -> None:
    """Las copias de un circuito, numeradas como se lee: de izquierda a derecha y de arriba abajo. Como son iguales, solo se
    cambian el sitio entre ellas."""
    spots = [[at[r] for r in one] for one in copies]
    if len({tuple(s[2] % 360 for s in one) for one in spots}) > 1:
        return                                  # giradas de otra manera: no son intercambiables
    middle = [(sum(s[0] for s in one) / len(one), sum(s[1] for s in one) / len(one)) for one in spots]
    rows: list[list[int]] = []
    for k in sorted(range(len(copies)), key=lambda k: middle[k][1]):
        if rows and middle[k][1] - middle[rows[-1][0]][1] < 1.5:
            rows[-1].append(k)
        else:
            rows.append([k])
    slots = [k for row in rows for k in sorted(row, key=lambda k: middle[k][0])]
    for one, k in zip(copies, slots):
        at.update(zip(one, spots[k]))


def _exits(block: Block, parts: dict[str, Part], outside: set[str] | None) -> list[tuple[str, float, float]]:
    out = []
    for ref, (x, y, r) in block.at.items():
        for p in parts[ref].pads:
            if outside is None or p.net in outside:
                px, py = turn(p.x, p.y, r)
                out.append((p.net, x + px, y + py))
    return out


def _voids(layout: Layout, size: BOX | None) -> list[BOX]:
    """Lo que no es placa, contado desde la esquina, si el contorno es el que ya tiene."""
    o = layout.outline
    if not o or not size or max(abs(a - b) for a, b in zip(o, size)) > 0.01:
        return []
    return [(v[0] - o[0], v[1] - o[1], v[2] - o[0], v[3] - o[1]) for v in layout.voids()]


def _feet(part: Part, rot: int) -> list[tuple[str, BOX, str]]:
    return [(q.net, turn_box(q.box, rot), "" if q.drill or "*.Cu" in q.layers else "B.Cu" if part.bottom else "F.Cu") for q in part.pads
            if not q.layers or any(v.endswith(".Cu") for v in q.layers)]        # una abertura de pasta no es cobre


def trodden(layout: Layout, at: dict[str, tuple[float, float, float]], tracks: list[Track]) -> list[str]:
    """Las pistas que quedan debajo de los pads de las piezas nuevas, o de una que se movió a mano: hay que quitarlas."""
    out = set()
    for ref, p in layout.parts.items():
        x, y, rot = at.get(ref, (p.x, p.y, p.rot))
        for net, b, face in _feet(p, rot):
            box = b[0] + x, b[1] + y, b[2] + x, b[3] + y
            if ref not in at:                       # en las que ya estaban, solo lo que cruza el pad por el medio
                w, h = (b[2] - b[0]) / 4, (b[3] - b[1]) / 4
                box = box[0] + w, box[1] + h, box[2] - w, box[3] - h
            out |= {t.id for t in tracks if t.net != net and not t.locked and (not face or not t.layer or t.layer == face)
                    and t.hits(box, TREAD if ref in at else 0)}
    return sorted(out)


def _nearest(it: Item, x: float, y: float, free, reach: float) -> bool:
    """Lo pone en el sitio libre más cercano a (x, y), hasta `reach` mm."""
    n = int(reach / 0.5)
    spots = sorted((math.hypot(i, j), i, j) for i in range(-n, n + 1) for j in range(-n, n + 1))
    for d, i, j in spots:
        if d > n:
            break
        it.x, it.y = x + i * 0.5, y + j * 0.5
        if free(it):
            return True
    it.x, it.y = x, y
    return False


def slot_in(layout: Layout, keep: set[str], size: BOX, rules: list[dict] = (), effort: float = 1.0,
            named: dict[str, list[str]] | None = None, tracks: list[Track] = ()) -> Plan:
    """Unas pocas piezas nuevas en una placa ya colocada: cada una junto a lo que se une, sin mover lo demás.

    tracks: el cobre que se queda; se evita poner un pad encima."""
    new_tht = any(q.drill > 0 for p in layout.parts.values() if p.ref not in keep and not p.locked and not p.bottom for q in p.pads)
    everyone = [p for p in layout.parts.values()
                if not p.bottom or new_tht or any(q.drill > 0 for q in p.pads)]
    weights = {n: weight_of(n, everyone) for p in everyone for n in p.nets()}
    x0, y0 = size[0], size[1]
    items, new = [], []
    for p in everyone:
        if p.ref in keep or p.locked:
            items.append(Item(p.ref, turn_box(p.court, p.rot), [(q.net, *turn(q.x, q.y, p.rot)) for q in p.pads], gap=0.3, fixed=True,
                              x=p.x - x0, y=p.y - y0, away=[turn_box(p.away, p.rot)] if p.away else []))
        else:
            items.append(_item(p, weights))
            items[-1].feet = _feet(p, base_turn(p) if p.mouth else 0)
            items[-1].__post_init__()
            new.append((items[-1], p))
    w, h = size[2] - x0, size[3] - y0
    voids = _voids(layout, size)
    tracks = [Track(t.id, t.net, (t.a[0] - x0, t.a[1] - y0), (t.b[0] - x0, t.b[1] - y0), t.half, t.layer) for t in tracks]
    home = {r: p.sheet for r, p in layout.parts.items()} | {r: t for t, refs in (named or {}).items() for r in refs}
    ties = ties_of(everyone, rules, {it.name for it in items if it.fixed}, home)
    _hole_spots([it for it, p in new if p.hole], items, w, h, voids, [it for it, p in zip(items, everyone) if it.fixed and p.hole])
    best = None
    for seed in range(1, 5):
        rnd = random.Random(seed)
        free = [it for it, _p in new if not it.fixed]
        for it in free:
            it.x, it.y, it.rot = rnd.uniform(0, w), rnd.uniform(0, h), rnd.choice(it.turns)
        table = Table(items, weights, ties, frame=(0.0, 0.0, w, h), voids=voids, tracks=tracks)
        for it in free:
            table._settle(it, rnd)
        table.net_cost = {n: table._net(n) for n in table.on}
        table.anneal(int(effort * 2500 * max(len(new), 1)), 40.0, 0.2, seed, reach=max(w, h) / 2)
        _tidy(table)
        clear = table.clear()
        cost = (not clear, table.total())
        if best is None or cost < best[0]:
            best = cost, {p.ref: (round(it.x + x0, 4), round(it.y + y0, 4), (it.rot + (base_turn(p) if p.mouth else 0)) % 360)
                          for it, p in new}
    return Plan(best[1], size, {"Piezas nuevas": [p.ref for _it, p in new]}, not best[0][0])


def _hole_spots(holes: list[Item], items: list[Item], w: float, h: float, voids: list[BOX], had: list[Item]) -> None:
    """Un taladro nuevo va a la esquina que no tiene, o a mitad del lado largo; si está ocupada, lo más cerca que se pueda."""
    for s in holes:
        table = Table([it for it in items if it is s or it.fixed], {}, frame=(0.0, 0.0, w, h), voids=voids)
        corners = [(x, y) for y in (RIM - s.box[1], h - RIM - s.box[3]) for x in (RIM - s.box[0], w - RIM - s.box[2])]
        corners += [(x, y) for x in ((w - s.box[0] - s.box[2]) / 2,) for y in (RIM - s.box[1], h - RIM - s.box[3])] if w >= h else \
            [(x, y) for y in ((h - s.box[1] - s.box[3]) / 2,) for x in (RIM - s.box[0], w - RIM - s.box[2])]
        corners.sort(key=lambda c: any(math.dist(c, (o.x, o.y)) < min(w, h) / 3 for o in had))
        s.fixed = any(_nearest(s, *c, lambda it: table._clash(it) == 0, min(w, h) / 4) for c in corners)
        if s.fixed:
            had.append(s)


def _piece_by_piece(at: dict, parts: dict[str, Part], stay: list[Part], screws: list[Item], ties: list[Tie], frame: BOX,
                    voids: list[BOX], effort: float) -> bool:
    """Los bloques enteros no caben: se parte de cómo quedaron y cada pieza busca su sitio. Deja en `at` lo que sale."""
    everyone = [*parts.values(), *stay]
    weights = {n: weight_of(n, everyone) for p in everyone for n in p.nets()}
    items = [_item(p, weights) for p in parts.values()]
    start = {}
    for it, p in zip(items, parts.values()):
        x, y, r = at[p.ref]
        start[p.ref] = x, y, int(r - (base_turn(p) if p.mouth else 0)) % 360
    w, h = frame[2], frame[3]
    best = None
    for seed in (1, 2, 3):
        for it in items:
            it.x, it.y, it.rot = start[it.name]
        table = Table(items + screws, weights, ties, frame=frame, voids=voids)
        table.anneal(int(effort * min(1600 * len(items), 120000)), 30.0, 0.2, seed, reach=max(w, h) / 3)
        _tidy(table)
        cost = (not table.clear(), table.total())
        if best is None or cost < best[0]:
            best = cost, {it.name: (it.x, it.y, (it.rot + (base_turn(p) if p.mouth else 0)) % 360) for it, p in zip(items, parts.values())}
        if not best[0][0] or sum(map(table._clash, items)) > 150:       # ya caben, o falta mucho sitio
            break
    at.update(best[1])
    return not best[0][0]


def _shrunk(got: list, attempt) -> list:
    """Recorta la placa, por el lado que se deje, desde lo que ya cabe."""
    turns, tight = 0, True
    while tight and turns < 50:
        tight = False
        w, h = got[1][2:]
        for dw, dh in sorted(((4, 0), (0, 4), (2, 0), (0, 2), (1, 0), (0, 1)), key=lambda d: (-max(d), (w >= h) != (d[0] > 0))):
            if max(w - dw, h - dh) > 1.8 * min(w - dw, h - dh) or min(w - dw, h - dh) < 5:
                continue
            turns += 1
            fit, *new = attempt(w - dw, h - dh, turns, {"at": got[2], "w": w, "h": h}, 600, 25.0)
            if fit:
                got, tight = new, True
                break
    return got


def plan_board(layout: Layout, named: dict[str, list[str]] | None = None, rules: list[dict] = (), effort: float = 1.0,
               ratio: float = 1.35, center: tuple[float, float] = (148.5, 105.0), say=lambda text: None,
               keep: set[str] = frozenset(), size: BOX | None = None, done: dict[tuple, Block] | None = None, snug: bool = False) -> Plan:
    """keep: piezas que se quedan donde están (las puso la persona). size: el contorno, si ya está decidido.
    done: los bloques ya montados. snug: sin guardar sitio para títulos ni letras, cuando el contorno no da para más."""
    stay = {r for r, p in layout.parts.items() if p.locked or r in keep}
    holes = sorted((p for p in layout.parts.values() if p.hole and p.ref not in stay), key=lambda p: p.ref)
    out = stay | {p.ref for p in holes}
    parts = {r: p for r, p in layout.parts.items() if r not in out}
    whole = groups_of(Layout({r: replace(p, locked=False) for r, p in layout.parts.items()}, layout.tree), named)
    groups = {t: left for t, refs in whole.items() if (left := [r for r in refs if r not in out])}
    ties = [t for refs in whole.values() for t in ties_of([layout.parts[r] for r in refs], rules, stay)]
    if not parts and not holes:
        return Plan({}, size or (0.0, 0.0, 0.0, 0.0), groups)
    done = {} if done is None else done
    blocks: list[tuple[str, Block, tuple]] = []
    single = set()
    for title, refs in groups.items():
        mine = _order([parts[r] for r in refs])
        if stay and max(whole[title], key=lambda r: (len(layout.parts[r].pads), r)) in stay:
            single |= set(refs)                             # su chip ya está puesto: cada una se arrima a él
            blocks += [(p.ref, lay_block(p.ref, [p]), (p.ref,)) for p in mine]
            continue
        key = _twin_key(mine)
        if key in done:                                     # el mismo circuito otra vez: el mismo dibujo
            block = Block(title, {p.ref: v for p, v in zip(mine, done[key].at.values())}, done[key].box, done[key].rim, done[key].away,
                          done[key].letters, done[key].bare)
        else:
            say(f"Colocando {title}")
            block = done[key] = lay_block(title, mine, rules, effort)
        blocks.append((title, block, key))
    twins = defaultdict(list)
    for title, block, key in blocks:
        twins[key].append(block)
    if snug:
        blocks = [(t, replace(b, box=b.bare or b.box), key) for t, b, key in blocks]
    heads = {t: 0.0 if snug or t in single or not framed(t, b.at) or title_fits(t, Layout({r: parts[r] for r in b.at}, []), b.at, b.box, b.letters)
             else TITLE_ROOM for t, b, _ in blocks}
    area = sum((b.box[2] - b.box[0] + BLOCK_GAP) * (b.box[3] - b.box[1] + BLOCK_GAP + heads[t]) for t, b, _ in blocks)
    side = math.sqrt(area)
    pieces: list[Block] = []
    for key, same in twins.items():
        if len(same) > 1 and any(heads[b.title] for b in same):          # en una fila el título va siempre del mismo lado: detrás
            same = [replace(b, box=(b.box[0], b.box[1] - TITLE_ROOM, *b.box[2:])) for b in same]
        width = same[0].box[2] - same[0].box[0] + BLOCK_GAP
        while len(same) > 1 and width * len(same) > 1.5 * side:         # una fila tan larga no cabe: dos
            half = math.ceil(len(same) / 2)
            pieces.append(_joined(" + ".join(b.title for b in same[:half]), same[:half], BLOCK_GAP))
            same = same[half:]
        pieces.append(_joined(" + ".join(b.title for b in same), same, BLOCK_GAP) if len(same) > 1 else same[0])

    where = defaultdict(set)
    for k, b in enumerate(pieces):
        for ref in b.at:
            for n in parts[ref].nets():
                where[n].add(k)
    for r in stay:
        for n in layout.parts[r].nets():
            where[n].add(r)
    outside = {n for n, ks in where.items() if len(ks) > 1 and not is_ground(n)}
    weights = {n: 0.35 if is_rail(n) else 1.0 for n in outside}
    # De las que van sueltas, todos los pads, que por su número se atan al chip.
    items = [Item(b.title, b.box, _exits(b, parts, None if b.title in single else outside), rim=b.rim, away=b.away, head=heads.get(b.title, 0.0),
                  gap=BLOCK_GAP if b.title not in single else CHIP_GAP if len(parts[b.title].pads) >= 5 else GAP) for b in pieces]
    loose = [t for t in ties if {t.a[0], t.b[0]} <= single | stay]
    screws = [Item(p.ref, p.court, [], gap=0.5, fixed=True) for p in holes]
    area += 0.6 * sum((s.box[2] - s.box[0] + 1) * (s.box[3] - s.box[1] + 1) for s in screws)
    corner = (size[0], size[1]) if size else (0.0, 0.0)
    if stay and not size:
        raise ValueError("Con piezas ya colocadas hace falta el contorno de la placa.")
    for r in sorted(stay):                          # lo que ya está puesto no se mueve: lo demás se reparte alrededor
        p = layout.parts[r]
        box = turn_box(p.court, p.rot)
        pads = [(q.net, *turn(q.x, q.y, p.rot)) for q in p.pads]
        screws.append(Item(r, box, pads, gap=0.4, fixed=True, x=p.x - corner[0], y=p.y - corner[1],
                           away=[turn_box(p.away, p.rot)] if p.away else []))
    voids = _voids(layout, size)
    say("Repartiendo los bloques en la placa")
    def _place_holes(w: float, h: float) -> None:
        n_extra = max(0, len(holes) - 4)
        for k, s in enumerate(screws[:len(holes)]):
            if k < 4:                                   # los 4 primeros, a las esquinas
                s.x = (w - RIM - s.box[2]) if k % 2 else RIM - s.box[0]
                s.y = (h - RIM - s.box[3]) if k in (1, 2) else RIM - s.box[1]
            else:                                       # los siguientes, en los bordes largos
                j = k - 4
                slot = j // 2 + 1
                total = (n_extra + 1) // 2 + 1
                s.x = w * slot / total - (s.box[0] + s.box[2]) / 2
                s.y = (h - RIM - s.box[3]) if j % 2 else RIM - s.box[1]
            if voids:
                on = Table([s], {}, frame=(0.0, 0.0, w, h), voids=voids)
                _nearest(s, s.x, s.y, lambda it: on._clash(it) == 0, max(w, h))

    def _holes_clear() -> bool:
        fixed_stay = screws[len(holes):]
        for h_item in screws[:len(holes)]:
            hx0, hy0, hx1, hy1 = h_item.at
            for st in fixed_stay:
                sx0, sy0, sx1, sy1 = st.at
                g = max(h_item.gap, st.gap)
                if min(hx1, sx1) - max(hx0, sx0) + g > 0.001 and min(hy1, sy1) - max(hy0, sy0) + g > 0.001:
                    return False
                for ab in st.aways[st.rot]:
                    if min(hx1, ab[2] + st.x) - max(hx0, ab[0] + st.x) > 0.001 and min(hy1, ab[3] + st.y) - max(hy0, ab[1] + st.y) > 0.001:
                        return False
        return True

    def attempt(w: float, h: float, seed: int, start: dict | None, rounds: int, hot: float) -> tuple:
        """Reparte los bloques en ese tamaño: al azar, o desde como estaban en uno un poco mayor. (cabe, coste, marco, sitios)"""
        rnd = random.Random(seed)
        for it in items:
            if start:
                x, y, it.rot = start["at"][it.name]
                it.x, it.y = x * w / start["w"], y * h / start["h"]
            else:
                it.x, it.y, it.rot = rnd.uniform(0, w), rnd.uniform(0, h), rnd.choice(it.turns)
        _place_holes(w, h)
        frame = (0.0, 0.0, float(w), float(h))
        table = Table(items + screws, weights, loose, frame=frame, voids=voids)
        for it in items:
            table._settle(it, rnd)
        table.net_cost = {n: table._net(n) for n in table.on}
        if items:
            table.anneal(int(effort * rounds * len(items)), hot, 0.4, seed, reach=max(w, h) / (3 if start else 2))
        return table.clear() and _holes_clear(), table.total(), frame, {it.name: (it.x, it.y, it.rot) for it in items + screws}

    best = worst = None
    area = max(area, 1.0)
    if size:                                        # el contorno es el que es
        for seed in range(1, 6 if items else 2):
            fit, *got = attempt(size[2] - size[0], size[3] - size[1], seed * 7, None, 1400, 60.0)
            if fit and (best is None or got[0] < best[0]):
                best = got
            elif not fit and (worst is None or got[0] < worst[0]):
                worst = got
    else:
        ends = []
        for k, shape in enumerate((ratio, 1 / ratio, 1.1, 1.6, 0.62)):       # de cada proporción, algo que quepa; de ahí se recorta
            for step in range(14):
                grow = 1.12 + 0.1 * step
                w = max(1, math.ceil(math.sqrt(area * grow * shape)))
                fit, *got = attempt(w, max(1, math.ceil(area * grow / w)), step * 7 + 1 + 31 * k, None, 1400, 60.0)
                if fit:
                    ends.append(_shrunk(got, attempt) if items else got)
                    break
                if worst is None or got[0] < worst[0]:
                    worst = got
        # La más pequeña; entre dos casi iguales, la de pistas más cortas.
        best = min(ends, key=lambda e: e[1][2] * e[1][3] * (1 + 0.0004 * e[0]), default=None)
    fits = best is not None
    if best is None:
        best = worst
    _, frame, spots = best
    at = {}
    for b in pieces:
        x, y, r = spots[b.title]
        for ref, (px, py, pr) in b.at.items():
            qx, qy = turn(px, py, r)
            at[ref] = (x + qx, y + qy, (pr + r) % 360)
    for refs in groups.values():
        for copies in cells_of([parts[r] for r in refs]):
            in_order(at, [[p.ref for p in _order(one)] for one in copies])
    for key, same in twins.items():
        if len(same) > 1:
            in_order(at, [[r for r in b.at] for b in sorted(same, key=lambda b: _natural(b.title))])
    for s in screws[:len(holes)]:
        at[s.name] = s.x, s.y, s.rot = spots[s.name]
    need = None
    if not fits and size and not snug and parts:
        tight = plan_board(layout, named, rules, effort, ratio, center, say, keep, size, done, True)
        return tight
    if not fits and size and parts and _holes_clear():
        say("Los bloques enteros no caben: colocando pieza a pieza")
        fits = _piece_by_piece(at, parts, [layout.parts[r] for r in sorted(stay)], screws, ties, frame, voids, effort)
    if not fits and size and not stay:
        say("No cabe: buscando la medida que hace falta")
        free = plan_board(layout, named, rules, effort, frame[2] / frame[3], center, keep=keep, done=done, snug=True)
        if free.clear:                              # tumbada o de pie, como se pidió
            a, b = free.outline[2] - free.outline[0], free.outline[3] - free.outline[1]
            need = (min(a, b), max(a, b)) if frame[2] < frame[3] else (max(a, b), min(a, b))
    if holes:
        groups = {**groups, "Fijación": [p.ref for p in holes]}
    dx = corner[0] if size else round((center[0] - frame[2] / 2) / 0.5) * 0.5
    dy = corner[1] if size else round((center[1] - frame[3] / 2) / 0.5) * 0.5
    at = {r: (round(x + dx, 4), round(y + dy, 4), a) for r, (x, y, a) in at.items()}
    return Plan(at, (dx, dy, dx + frame[2], dy + frame[3]), groups, fits, need)
