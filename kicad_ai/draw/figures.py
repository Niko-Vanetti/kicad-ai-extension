# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Los circuitos de siempre, dibujados como en los libros: puente H, medio puente, buck, boost, divisor…

Cada figura es una función corta que dice hacia dónde mira cada patilla (por su nombre, nunca por su número) y por
qué fila o columna va cada red. Las medidas salen del símbolo real; `mirror.commit` dibuja y comprueba pin a pin."""

from __future__ import annotations

import math
import re
from typing import Callable

from . import names, spots, wiring
from .mirror import POSES, Plan, commit, create, plain, posed, reflected, single
from .sheet import NoRoom, LiveSheet, SheetError, _touch, _union
from .wiring import GRID, Cell, cell, mm

WAYS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
FLIP = {"left": "right", "right": "left"}
# Cómo se puede llamar cada patilla en los símbolos de KiCad.
ALIAS = {"G": ("G", "B", "GATE", "BASE"), "D": ("D", "C", "DRAIN", "COLLECTOR"), "S": ("S", "E", "SOURCE", "EMITTER"),
         "VIN": ("VIN", "VI", "IN", "PVIN", "VCC"), "VOUT": ("VOUT", "VO", "OUT"), "GND": ("GND", "VSS", "PGND", "ADJ/GND", "GND/ADJ"),
         "SW": ("SW", "LX", "PH", "OUT"), "FB": ("FB", "VFB", "ADJ"), "V+": ("V+", "VCC", "VDD", "VCC+"), "V-": ("V-", "VSS", "GND", "VEE", "VCC-")}
OPTO = {"A": "1", "K": "2", "E": "3", "C": "4"}        # el orden de todos los de cuatro patillas


def _is_p(s: dict) -> bool:
    """Si un transistor es de canal P o PNP. Si el símbolo no lo dice, no se adivina: al revés sería un corto."""
    words = f"{s['lib']} {s['value']} {s['fields'].get('Description', '')} {s['fields'].get('Canal', '')}".upper()
    p, n = (bool(re.search(rf"PNP|\bP[- ]?(CH|MOS|JFET)|P-?MOSFET|_PMOS|\bPIGBT" if k == "P" else
                           r"NPN|\bN[- ]?(CH|MOS|JFET)|N-?MOSFET|_NMOS|IGBT", words)) for k in "PN")
    if p == n:
        raise SheetError(f"No sé si {s['ref']} ({s['value'] or s['lib']}) es N o P: dilo en su pieza con canal: «N» o «P», según su datasheet.")
    return p


def gap(s: dict, more: float = 0.0) -> int:
    """Pasos que piden las letras de una pieza a su lado."""
    return math.ceil((max(names.wide(s["ref"]), names.wide(s["value"])) + 2 * names.GAP + 0.6 + more) / GRID)


class Figure:
    """Un dibujo a medias, en pasos de rejilla alrededor de (0, 0)."""

    def __init__(self, parts: dict[str, dict], words: dict[str, list[str]], own: dict[str, str], before: dict) -> None:
        self.s, self.words, self.own = parts, words, own        # papel -> pieza; red -> nombres; número de patilla dicho a mano
        self.before = before                                    # (id, número) -> con qué estaba unida
        self.put: dict[str, dict] = {}
        self.runs: dict[str, list[tuple[Cell, Cell]]] = {}
        self.nets: dict[str, set] = {}
        self.powers: list[tuple[str, str, Cell, int]] = []
        self.labels: list[tuple[str, str, Cell, str]] = []
        self.spots: dict[str, str] = {}
        self.ends: dict[str, tuple[str, str]] = {}
        self.route: list[tuple[str, str]] = []

    def has(self, *roles: str) -> bool:
        return all(r in self.s for r in roles)

    def many(self, role: str) -> list[str]:
        return [r for r in self.s if r.partition("#")[0] == role]

    # ---- patillas ----

    def pin(self, role: str, want: str) -> dict:
        s, pins = self.s[role], self.s[role]["pins"]
        num = self.own.get(f"{role}.{want}") or (OPTO.get(want) if len(pins) == 4 and s["lib"].startswith("Isolator:") else None)
        if num:
            found = [p for p in pins if p["num"] == str(num)]
        else:
            called = {p["num"]: re.sub(r"[~{}]", "", p["name"]).upper() for p in pins}
            found = next(filter(None, ([p for p in pins if called[p["num"]] == a] for a in ALIAS.get(want, (want,)))), None) \
                or [p for p in pins if p["num"] == want]
            if not found and want == "SALIDA":
                found = [p for p in pins if called[p["num"]] in ("", "OUT", "VOUT", p["num"])]
        if not found:
            has = ", ".join(f"{p['num']}={p['name']}" for p in pins)
            raise SheetError(f"No sé cuál es la patilla {want} de {s['ref']} ({has}): dilo en su pieza con pins: {{\"{want}\": \"número\"}}.")
        return found[0]

    def maybe(self, role: str, want: str) -> bool:
        try:
            return bool(self.pin(role, want))
        except SheetError:
            return False

    def at(self, role: str, want: str) -> Cell:
        num = self.pin(role, want)["num"]
        return cell(next(p for p in self.put[role]["pins"] if p["num"] == num)["at"])

    def out(self, role: str, want: str) -> Cell:
        num = self.pin(role, want)["num"]
        s = self.put[role]
        return wiring.outward(next(p for p in s["pins"] if p["num"] == num)["at"], s["body"])

    # ---- colocar ----

    def stand(self, role: str, faces: dict[str, str], pin: str, at: Cell, letters: str = "", like: str = "") -> None:
        """Pone una pieza con cada patilla mirando a donde se dice, y esa patilla en `at`. `like`: la gemela, de la que
        será el espejo."""
        s = self.s[role]
        nums = {self.pin(role, k)["num"]: WAYS[v] for k, v in faces.items()}
        tries = [*([reflected(self.put[like], "y")] if like else []), *POSES]
        for rot, flip in tries:
            t = posed(s, rot, flip, (0, 0))
            if all(wiring.outward(p["at"], t["body"]) == nums[p["num"]] for p in t["pins"] if p["num"] in nums):
                break
        else:
            raise SheetError(f"El símbolo de {s['ref']} no tiene las patillas donde esta figura las necesita: dibújala con place y connect.")
        here = next(p for p in t["pins"] if p["num"] == self.pin(role, pin)["num"])["at"]
        x, y = mm(at)
        self.put[role] = posed(s, rot, flip, (round(x - here[0], 4), round(y - here[1], 4)))
        self.spots[role] = letters
        for p in self.put[role]["pins"]:
            if not wiring.on_grid(p["at"]):
                raise SheetError(f"Las patillas de {s['ref']} no caen en la rejilla de 1,27 mm.")

    def over(self, role: str, axis: str, pin: str) -> None:
        """Espeja una pieza ya puesta sin mover esa patilla."""
        s, at = self.put[role], self.at(role, pin)
        t = posed(s, *reflected(s, axis), (0, 0))
        num, (x, y) = self.pin(role, pin)["num"], mm(at)
        here = next(p for p in t["pins"] if p["num"] == num)["at"]
        self.put[role] = posed(t, t["rot"], t["mirror"], (round(x - here[0], 4), round(y - here[1], 4)))

    def pair(self, role: str, at: Cell, way: str = "down", net: tuple[str, str] = ("", ""), pins: tuple[str, str] = ("1", "2"),
             letters: str = "", like: str = "") -> Cell:
        """Una pieza de dos patillas en línea: la primera en `at`, y el resto hacia `way`. Devuelve la otra punta.

        Una resistencia ya puesta puede estar unida del revés: no tiene polaridad, así que se gira."""
        a, b = pins
        if plain(self.s[role]) and self._crossed(role, a, b, net):
            a, b = b, a
        back = {"down": "up", "up": "down", "left": "right", "right": "left"}[way]
        self.stand(role, {a: back, b: way}, a, at, letters, like)
        self.join(net[0], f"{role}.{a}")
        self.join(net[1], f"{role}.{b}")
        self.ends[role] = a, b
        return self.at(role, b)

    def _crossed(self, role: str, a: str, b: str, net: tuple[str, str]) -> bool:
        def tie(pin: str, name: str) -> int:
            mates = self.before.get((self.s[role]["id"], self.pin(role, pin)["num"]), set())
            return len(mates & {("pin", *p) for p in self.nets.get(name, set())}) + 2 * len(mates & {("red", w) for w in self.words.get(name, [])})
        return tie(a, net[1]) + tie(b, net[0]) > tie(a, net[0]) + tie(b, net[1])

    # ---- cables ----

    def join(self, net: str, *pins: str) -> None:
        """Esos pines son de esa red, con los que se dibujan encima de ellos (las tres S de un SO-8)."""
        for name in pins:
            role, _dot, pin = name.partition(".")
            at = self.at(role, pin)
            self.nets.setdefault(net, set()).update((self.s[role]["id"], p["num"]) for p in self.put[role]["pins"] if cell(p["at"]) == at)

    def wire(self, net: str, *points: Cell) -> None:
        self.runs.setdefault(net, []).extend((a, b) for a, b in zip(points, points[1:]) if a != b)

    def bus(self, net: str, axis: str, v: int, *taps: str | Cell) -> None:
        """Un cable recto por la fila («y») o la columna («x») `v`, con cada patilla unida a él en ángulo recto."""
        k = 1 if axis == "y" else 0
        feet = []
        for t in taps:
            if isinstance(t, str):
                role, _dot, pin = t.partition(".")
                self.join(net, t)
                at, d = self.at(role, pin), self.out(role, pin)
                if at[k] != v and d[k] == 0:        # sale de lado: un paso recto antes de doblar
                    step = at[0] + d[0], at[1] + d[1]
                    self.wire(net, at, step)
                    at = step
            else:
                at = t
            foot = (v, at[1]) if axis == "x" else (at[0], v)
            self.wire(net, at, foot)
            feet.append(foot)
        feet.sort()
        self.wire(net, *feet)

    def power(self, net: str, at: Cell, way: str = "down") -> None:
        """El símbolo de alimentación de la red. GND siempre hacia abajo, o acostado en la línea de su patilla."""
        name = self.words[net][0]
        rot = 0 if way in ("up", "down") else (270 if way == "left" else 90) if spots.is_ground(name) else (90 if way == "left" else 270)
        self.powers.append((net, name, at, rot))

    def label(self, net: str, at: Cell, way: str, side: int = 0) -> None:
        """El nombre de la red en la punta de un cable corto que sale de `at`. Sin nombre no se dibuja nada."""
        name = next(iter(self.words.get(net, [])), "")
        if not name:
            return
        d = WAYS[way]
        tip = at[0] + 2 * d[0], at[1] + 2 * d[1]
        self.wire(net, at, tip)
        if spots.is_rail(name):
            self.power(net, tip, way)
        else:
            self.labels.append((net, name, tip, way))

    def supply(self, net: str, at: Cell, way: str = "up") -> None:
        """Una alimentación: su símbolo si es una tensión con nombre propio, o una etiqueta si es una red como VM."""
        if not self.words.get(net):
            return
        if spots.is_rail(self.words[net][0]) or spots.is_ground(self.words[net][0]):
            tip = at[0] + 2 * WAYS[way][0], at[1] + 2 * WAYS[way][1]
            self.wire(net, at, tip)
            self.power(net, tip, way)
        else:
            self.label(net, at, "left")

    def ground(self, net: str, role: str, pin: str, row: int | None = None) -> None:
        """La masa propia de una patilla, justo debajo."""
        at, d = self.at(role, pin), self.out(role, pin)
        self.join(net, f"{role}.{pin}")
        if d[1] == 0:
            tip = at[0] + 2 * d[0], at[1]
            self.wire(net, at, tip)
            self.power(net, tip, "left" if d[0] < 0 else "right")
            return
        tip = at[0], row if row is not None else at[1] + 2
        self.wire(net, at, tip)
        self.power(net, tip)

    # ---- acabar ----

    def segments(self) -> list[tuple[Cell, Cell]]:
        """Los cables, sin tramos repetidos y cortados en cada nudo y cada patilla."""
        out = []
        for net, runs in self.runs.items():
            steps = {frozenset(two) for a, b in runs for line in [wiring.between(a, b)] for two in zip(line, line[1:])}
            touch: dict[Cell, list[Cell]] = {}
            for a, b in map(tuple, steps):
                touch.setdefault(a, []).append(b)
                touch.setdefault(b, []).append(a)
            pins = {cell(p["at"]) for s in self.put.values() for p in s["pins"]} | {at for _n, _w, at, _r in self.powers}
            stops = {c for c, near in touch.items() if len(near) != 2 or c in pins or near[0][0] + near[1][0] != 2 * c[0] or near[0][1] + near[1][1] != 2 * c[1]}
            for c in sorted(stops):
                for n in touch[c]:
                    d = n[0] - c[0], n[1] - c[1]
                    end = n
                    while end not in stops:
                        end = end[0] + d[0], end[1] + d[1]
                    if c < end:
                        out.append((c, end))
        return out


# ---- las figuras ----

def _gate(f: Figure, sx: int, cur: int, row: int, net: str, tag: str, twin: str, chain: list[tuple[str, tuple]]) -> tuple[int, str]:
    """De la puerta hacia fuera: la resistencia que la sujeta y la que va en serie. Devuelve dónde sigue la red y cuál es."""
    out = "right" if sx < 0 else "left"
    for role, (other, up) in chain:
        name = role + tag
        if name not in f.s:
            continue
        like = role if twin and role in f.put else ""
        if role.startswith("pull"):
            cur -= 2
            f.pair(name, (sx * cur, row + (-1 if up else 1)), "up" if up else "down", (net, other), letters="right" if sx > 0 else "left", like=like)
            f.bus(net, "x", sx * cur, f"{name}.{f.ends[name][0]}", (sx * cur, row))
            f.wire(net, (sx * (cur + 2), row), (sx * cur, row))
        else:
            after = net + "'"
            f.wire(net, (sx * cur, row), (sx * (cur - 2), row))
            f.words.setdefault(after, f.words.get(net.replace("g_", "in_"), []))
            end = f.pair(name, (sx * (cur - 2), row), out, (net, after), like=like)
            cur, net = sx * end[0], after
    return cur, net


def _half(f: Figure, sx: int, tag: str) -> dict:
    """Media H: dos transistores en columna, sus diodos hacia dentro y las puertas hacia fuera. `sx` -1 la dibuja en espejo."""
    twin = "si" if sx < 0 else ""
    hi, lo, side, inner = "alto" + tag, "bajo" + tag, "left" if sx > 0 else "right", "right" if sx > 0 else "left"
    out = "salida" + tag
    p_hi, p_lo = _is_p(f.s[hi]), _is_p(f.s[lo])
    tops = [("S", "D") if p else ("D", "S") for p in (p_hi, p_lo)]
    f.stand(hi, {tops[0][0]: "up", tops[0][1]: "down", "G": side}, tops[0][0], (0, 2), inner, "alto" if twin else "")
    mid = f.at(hi, tops[0][1])[1] + 2
    f.stand(lo, {tops[1][0]: "up", tops[1][1]: "down", "G": side}, tops[1][0], (0, mid + 2), inner, "bajo" if twin else "")
    low = f.at(lo, tops[1][1])[1] + 2
    f.bus("vcc", "y", 0, f"{hi}.{tops[0][0]}")
    f.bus("gnd", "y", low, f"{lo}.{tops[1][1]}")
    f.bus(out, "x", 0, f"{hi}.{tops[0][1]}", f"{lo}.{tops[1][0]}")
    x = 0
    if f.has("d_alto" + tag) or f.has("d_bajo" + tag):
        x = max(math.ceil((max(p["body"][2] if sx > 0 else -p["body"][0] for p in (f.put[hi], f.put[lo]))) / GRID)
                + max(gap(f.s[hi], 0.6), gap(f.s[lo], 0.6)), 4)
        for role, top, end, nets in (("d_alto", 0, mid, ("vcc", out)), ("d_bajo", mid, low, (out, "gnd"))):
            if role + tag not in f.s:
                continue
            f.pair(role + tag, (sx * x, (top + end) // 2 - 2), "down", nets, ("K", "A"), inner, role if twin else "")
            f.bus(nets[0], "x", sx * x, f"{role}{tag}.K", (sx * x, top))
            f.bus(nets[1], "x", sx * x, f"{role}{tag}.A", (sx * x, end))
            f.wire(nets[0], (0, top), (sx * x, top))
            f.wire(nets[1], (0, end), (sx * x, end))
    # Las puertas.
    ends = []
    for role, pull in ((hi, (("vcc", True) if p_hi else (out, False))), (lo, ("gnd", False) if not p_lo else (out, True))):
        word = role[:4]
        at = f.at(role, "G")
        net = f"g_{word}{tag}"
        f.join(net, f"{role}.G")
        cur, last = _gate(f, sx, sx * at[0], at[1], net, tag, twin, [(f"pull_{word}", pull), (f"r_{word}", ("", False))])
        rail = {"vcc": 0, "gnd": low, out: mid}[pull[0]]
        if (name := f"pull_{word}{tag}") in f.s:
            px, _y = f.at(name, "1")
            f.bus(pull[0], "x", px, f"{name}.{f.ends[name][1]}", (px, rail))
            f.wire(pull[0], (0, rail), (px, rail))
        ends.append((cur, at[1], last))
    (c1, y1, n1), (c2, y2, n2) = ends
    mates = f.before.get((f.s[hi]["id"], f.pin(hi, "G")["num"]), set())
    tied = f.has("previo" + tag) or f.has("r_in" + tag) or f.has("r_gnd" + tag) or f.words.get("in" + tag) \
        or ("pin", f.s[lo]["id"], f.pin(lo, "G")["num"]) in mates
    if not tied:
        f.words.setdefault(n1, f.words.get("in_alto" + tag, []))
        f.words.setdefault(n2, f.words.get("in_bajo" + tag, []))
        f.label(n1, (sx * c1, y1), side)
        f.label(n2, (sx * c2, y2), side)
        return {"x": x, "mid": mid, "low": low, "out": out}
    # Una sola señal mueve las dos puertas: una columna las une y de ella sale lo que las manda.
    tx = min(c1, c2) - 2
    f.wire(n1, (sx * c1, y1), (sx * tx, y1), (sx * tx, y2), (sx * c2, y2))
    if n1 != n2:
        f.nets[n1] |= f.nets.pop(n2)
        f.runs[n1] += f.runs.pop(n2, [])
    cur, net = tx, n1
    if f.has("previo" + tag):
        name = "previo" + tag
        q = f.s[name]
        if _is_p(q):
            raise SheetError(f"{q['ref']} tiene que ser N (o NPN): tira de las puertas hacia GND.")
        px = tx - gap(q, 0.6) - 2
        f.stand(name, {"D": "up", "S": "down", "G": side}, "D", (sx * px, mid - 4), inner, "previo" if twin else "")
        f.bus(net, "x", sx * px, f"{name}.D", (sx * px, y1))
        f.wire(net, (sx * tx, y1), (sx * px, y1))
        if (r := "r_previo" + tag) in f.s:
            f.pair(r, (sx * px, y1 - 1), "up", (net, "vcc"), letters=inner, like="r_previo" if twin else "")
            f.bus(net, "x", sx * px, f"{r}.{f.ends[r][0]}", (sx * px, y1))
            f.bus("vcc", "x", sx * px, f"{r}.{f.ends[r][1]}", (sx * px, 0))
            f.wire("vcc", (0, 0), (sx * px, 0))
        f.ground("gnd", name, "S", mid + 7)
        net = "in" + tag
        g = f.at(name, "G")
        f.join(net, f"{name}.G")
        cur = sx * g[0]
    else:
        f.words.setdefault(n1, f.words.get("in" + tag, []))
    if (r := "r_gnd" + tag) in f.s:
        f.wire(net, (sx * cur, mid), (sx * (cur - 2), mid))
        cur -= 2
        f.pair(r, (sx * cur, mid + 1), "down", (net, "gnd"), letters=side, like="r_gnd" if twin else "")
        f.bus(net, "x", sx * cur, f"{r}.{f.ends[r][0]}", (sx * cur, mid))
        f.ground("gnd", r, f.ends[r][1], mid + 7)
    if (r := "r_in" + tag) in f.s:
        f.wire(net, (sx * cur, mid), (sx * (cur - 2), mid))
        f.words.setdefault("orden" + tag, f.words.get("in" + tag, []))
        if net == "in" + tag:
            f.words = {**f.words, net: []}
        end = f.pair(r, (sx * (cur - 2), mid), side, (net, "orden" + tag), like="r_in" if twin else "")
        cur, net = sx * end[0], "orden" + tag
    f.label(net, (sx * cur, mid), side)
    return {"x": x, "mid": mid, "low": low, "out": out}


def _slide(f: Figure, by: int, had: dict) -> None:
    """Corre a la derecha lo dibujado desde `had`: la segunda mitad, a su sitio."""
    def go(c: Cell) -> Cell:
        return c[0] + by, c[1]

    for role, s in f.put.items():
        if role not in had["put"]:
            f.put[role] = posed(s, s["rot"], s["mirror"], (round(s["at"][0] + by * GRID, 4), s["at"][1]))
    for net, runs in f.runs.items():
        n = had["runs"].get(net, 0)
        runs[n:] = [(go(a), go(b)) for a, b in runs[n:]]
    f.powers[had["powers"]:] = [(n, w, go(at), r) for n, w, at, r in f.powers[had["powers"]:]]
    f.labels[had["labels"]:] = [(n, w, go(at), s) for n, w, at, s in f.labels[had["labels"]:]]


def _caps(f: Figure, x: int, role: str = "c") -> None:
    """Los condensadores de la alimentación, colgados del riel de arriba a los dos lados de `x`, con su masa."""
    for r, off in _offsets(f, f.many(role)):
        cx = x + off
        f.pair(r, (cx, 1), "down", ("vcc", "gnd"), letters="right")
        f.bus("vcc", "x", cx, f"{r}.{f.ends[r][0]}", (cx, 0))
        f.wire("vcc", (x, 0), (cx, 0))
        f.ground("gnd", r, f.ends[r][1])


def _offsets(f: Figure, every: list[str]) -> list[tuple[str, int]]:
    """Uno a la derecha del centro, otro a la izquierda y así: en el centro va el símbolo de la alimentación."""
    half = max([(gap(f.s[r]) + 4) // 2 for r in every] or [0])
    return [(r, half * (2 * (n // 2) + 1) * (-1 if n % 2 else 1)) for n, r in enumerate(every)]


def puente_h(f: Figure) -> None:
    a = _half(f, 1, "")
    had = {"put": set(f.put), "runs": {n: len(r) for n, r in f.runs.items()}, "powers": len(f.powers), "labels": len(f.labels)}
    b = _half(f, -1, "_2")
    mid = a["mid"]
    if (b["mid"], b["low"], b["x"]) != (mid, a["low"], a["x"]):
        raise SheetError("Los transistores de las dos ramas no tienen el mismo dibujo: usa el mismo símbolo a los dos lados.")
    letters = max([gap(f.s[r]) + 1 for r in ("d_alto", "d_bajo", "d_alto_2", "d_bajo_2") if r in f.s]
                  or [max(gap(f.s[r]) for r in ("alto", "bajo")) + 3])
    wide = letters + 1
    load, row, half = f.s.get("carga"), mid, 0
    if load:
        first, second = ("1", "2") if len(load["pins"]) == 2 else (None, None)
        if first is None:
            raise SheetError(f"{load['ref']}: la carga del puente tiene dos patillas.")
        right = {("pin", f.s[r]["id"], p["num"]) for r in ("alto_2", "bajo_2") for p in f.s[r]["pins"]}
        left = {("pin", f.s[r]["id"], p["num"]) for r in ("alto", "bajo") for p in f.s[r]["pins"]}
        mates = f.before.get((load["id"], "1"), set())
        if mates & right - {k for k in mates if mates & left}:
            first, second = second, first
        try:
            f.stand("carga", {first: "left", second: "right"}, first, (0, mid))
        except SheetError:              # un conector, con las dos patillas al mismo lado
            f.stand("carga", {first: "up", second: "up"}, first, (0, mid + 3), "down")
            if f.at("carga", second)[0] < 0:
                f.over("carga", "y", first)
        half = abs(f.at("carga", second)[0] - f.at("carga", first)[0])
        body = f.put["carga"]["body"]
        wide = max(wide, math.ceil(half / 2) + 3, math.ceil((body[2] - body[0]) / GRID / 2) + 2)
    else:
        wide = max(wide, max([math.ceil((names.wide(w) + 2) / GRID) for n in ("salida", "salida_2") for w in f.words.get(n, [])[:1]] or [0]) + 4)
    for r, off in _offsets(f, f.many("c")):
        wide = max(wide, abs(off) + max(gap(f.s[r]), letters + 2))
    line = a["x"] + wide
    span = 2 * line
    if half % 2:
        span += 1                       # patillas a un número impar de pasos: el centro cae a media rejilla
    _slide(f, span, had)
    f.wire("vcc", (0, 0), (span, 0))
    f.wire("gnd", (0, a["low"]), (span, a["low"]))
    if load:
        s = f.put["carga"]
        by = ((span - half) // 2) - f.at("carga", first)[0]
        f.put["carga"] = posed(s, s["rot"], s["mirror"], (round(s["at"][0] + by * GRID, 4), s["at"][1]))
        for pin, net, x in ((first, "salida", 0), (second, "salida_2", span)):
            f.bus(net, "y", mid, f"carga.{pin}", (x, mid))
            f.label(net, (x, mid), "left" if x == 0 else "right")
    else:
        f.wire("salida", (0, mid), (a["x"], mid))
        f.wire("salida_2", (span, mid), (span - a["x"], mid))
        f.label("salida", (a["x"], mid), "right")
        f.label("salida_2", (span - a["x"], mid), "left")
    middle = span // 2
    f.supply("vcc", (middle, 0)) if spots.is_rail(f.words["vcc"][0]) else f.label("vcc", (min(c[0] for r in f.runs["vcc"] for c in r), 0), "left")
    f.supply("gnd", (middle, a["low"]), "down")
    _caps(f, middle)


def medio_puente(f: Figure) -> None:
    a = _half(f, 1, "")
    x = a["x"]
    f.wire("salida", (0, a["mid"]), (x, a["mid"]))
    f.label("salida", (x, a["mid"]), "right")
    f.supply("vcc", (0, 0)) if spots.is_rail(f.words["vcc"][0]) else f.label("vcc", (min(c[0] for r in f.runs["vcc"] for c in r), 0), "left")
    f.supply("gnd", (0, a["low"]), "down")
    if every := f.many("c"):
        far = x + (max(gap(f.s[r]) for r in ("d_alto", "d_bajo") if r in f.s) if x else gap(f.s["alto"]) + 3) + 2
        for r in every:
            f.pair(r, (far, 1), "down", ("vcc", "gnd"), letters="right")
            f.bus("vcc", "y", 0, f"{r}.{f.ends[r][0]}", (0, 0))
            f.ground("gnd", r, f.ends[r][1])
            far += gap(f.s[r]) + 3


def _chain(f: Figure, x: int, top: str, mid: str, y: int = 0) -> tuple[int, int]:
    """Dos resistencias en columna entre `top` y masa, con el punto medio. Devuelve su fila y la de abajo."""
    m = f.pair("r1", (x, y + 2), "down", (top, mid), letters="right")[1] + 2
    end = f.pair("r2", (x, m + 2), "down", (mid, "gnd"), letters="right")[1]
    f.wire(top, (x, y), f.at("r1", f.ends["r1"][0]))
    f.wire(mid, f.at("r1", f.ends["r1"][1]), f.at("r2", f.ends["r2"][0]))
    return m, end


def divisor(f: Figure) -> None:
    m, end = _chain(f, 0, "vcc", "salida")
    f.supply("vcc", f.at("r1", f.ends["r1"][0]))
    x = 0
    if f.has("c"):
        x = max(gap(f.s["r1"]), gap(f.s["r2"])) + 2
        f.pair("c", (x, m + 2), "down", ("salida", "gnd"), letters="right")
        f.bus("salida", "y", m, f"c.{f.ends['c'][0]}", (0, m))
        f.ground("gnd", "c", f.ends["c"][1])
    f.label("salida", (x, m), "right")
    f.ground("gnd", "r2", f.ends["r2"][1])


def _opamp(f: Figure) -> tuple[Cell, Cell, Cell, int]:
    f.stand("op", {"+": "left", "-": "left", "SALIDA": "right", **({"V+": "up"} if f.maybe("op", "V+") else {})}, "SALIDA", (0, 0))
    plus, minus = f.at("op", "+"), f.at("op", "-")
    if f.maybe("op", "V+"):
        f.words.setdefault("vcc", ["VCC"])
        f.join("vcc", "op.V+")
        x, y = f.at("op", "V+")
        f.supply("vcc", (x, y))
    if f.maybe("op", "V-"):
        f.words.setdefault("vee", ["GND"])
        f.join("vee", "op.V-")
        f.supply("vee", f.at("op", "V-"), "down")
    way = 1 if minus[1] > plus[1] else -1
    return plus, minus, (0, 0), (f.at("op", "V-")[1] + 6 if way > 0 and f.maybe("op", "V-") else minus[1] + way * 5)


def _loop(f: Figure, minus: Cell, row: int) -> int:
    """La realimentación: de la salida a la entrada menos, por fuera del triángulo."""
    x = minus[0] - 2
    f.join("menos", "op.-")
    f.join("salida", "op.SALIDA")
    f.wire("menos", minus, (x, minus[1]), (x, row))
    f.wire("salida", (0, 0), (2, 0), (2, row))
    for n, r in enumerate(["rf", *f.many("cf")]):
        if r not in f.s:
            raise SheetError("Falta la pieza rf: la resistencia de realimentación.")
        y = row + (4 * n if row > 0 else -4 * n)
        at = (x + 2) // 2 - 2
        end = f.pair(r, (at, y), "right", ("menos", "salida"))
        f.wire("menos", (x, row), (x, y), (at, y))
        f.wire("salida", end, (2, y), (2, row))
    f.label("salida", (2, 0), "right")
    return x


def inversor(f: Figure) -> None:
    plus, minus, _out, row = _opamp(f)
    x = _loop(f, minus, row)
    f.wire("menos", (x, minus[1]), (x - 2, minus[1]))
    end = f.pair("rin", (x - 2, minus[1]), "left", ("menos", "in"))
    f.label("in", end, "left")
    f.words.setdefault("ref", ["GND"])
    f.join("ref", "op.+")
    f.label("ref", plus, "left")


def no_inversor(f: Figure) -> None:
    plus, minus, _out, row = _opamp(f)
    x = _loop(f, minus, row)
    f.wire("menos", (x, row), (x - 2, row))
    end = f.pair("rg", (x - 2, row), "left", ("menos", "gnd"))
    f.wire("gnd", end, (end[0] - 2, row))
    f.power("gnd", (end[0] - 2, row), "left")
    f.join("in", "op.+")
    f.label("in", plus, "left")


def cristal(f: Figure) -> None:
    y = f.s["y"]
    nums = [p["num"] for p in y["pins"]]
    case = [p["num"] for p in y["pins"] if p["name"].upper() in ("G", "GND", "SHIELD")]
    a, b = [n for n in nums if n not in case][:2]
    f.stand("y", {a: "left", b: "right", **({case[0]: "down"} if case else {})}, a, (-2, 0))
    left, right = f.at("y", a), f.at("y", b)
    far = max(3, gap(f.s["c1"]) - 2)
    xs = left[0] - 3, right[0] + far
    low = 0
    for role, x, pin, net, side in (("c1", xs[0], a, "xin", "left"), ("c2", xs[1], b, "xout", "right")):
        low = f.pair(role, (x, 2), "down", (net, "gnd"), letters=side)[1] + 2
        f.bus(net, "y", 0, f"{role}.{f.ends[role][0]}", f"y.{pin}")
        f.label(net, (x, 0), side)
    f.bus("gnd", "y", low, *(f"{r}.{f.ends[r][1]}" for r in ("c1", "c2")), *([f"y.{case[0]}"] if case else []))
    middle = f.at("y", case[0])[0] if case else (left[0] + right[0]) // 2
    f.supply("gnd", (middle, low), "down")
    if f.has("r"):
        f.pair("r", (left[0], -4), "right", ("xin", "xout"))
        f.bus("xin", "x", left[0] - 1, f"r.{f.ends['r'][0]}", (left[0] - 1, 0))
        f.bus("xout", "x", right[0] + 1, f"r.{f.ends['r'][1]}", (right[0] + 1, 0))


def optoacoplador(f: Figure) -> None:
    f.stand("u", {"A": "left", "K": "left", "C": "right", "E": "right"}, "A", (0, 0))
    f.words.setdefault("gnd_in", ["GND"])
    f.join("led", "u.A")
    end = (0, 0)
    if f.has("r_in"):
        f.wire("led", (0, 0), (-2, 0))
        end = f.pair("r_in", (-2, 0), "left", ("led", "in"))
        f.label("in", end, "left")
    else:
        f.words.setdefault("led", f.words.get("in", []))
        f.label("led", end, "left")
    f.ground("gnd_in", "u", "K")
    c = f.at("u", "C")
    f.join("salida", "u.C")
    f.wire("salida", c, (c[0] + 3, c[1]))
    if f.has("r_out"):
        top = f.pair("r_out", (c[0] + 3, c[1] - 2), "up", ("salida", "vcc"), letters="right")
        f.wire("salida", (c[0] + 3, c[1]), f.at("r_out", f.ends["r_out"][0]))
        f.supply("vcc", top)
    f.label("salida", (c[0] + 3, c[1]), "right")
    f.ground("gnd", "u", "E")


def low_side(f: Figure) -> None:
    if _is_p(f.s["q"]):
        raise SheetError(f"{f.s['q']['ref']} es P: en el lado bajo va un N (o NPN), con la fuente a GND.")
    load = f.s["carga"]
    if len(load["pins"]) != 2:
        raise SheetError(f"{load['ref']}: la carga tiene dos patillas; un relé o un conector mayor se une con connect.")
    try:
        f.stand("carga", {"1": "up", "2": "down"}, "1", (0, 2), "right")
        end = f.at("carga", "2")[1] + 2
        x = 0
        f.wire("vcc", (0, 0), (0, 2))
        f.wire("drenador", (0, end - 2), (0, end))
    except SheetError:
        x = 3 + (gap(f.s["d"]) + 1 if f.has("d") else 0)
        try:
            f.stand("carga", {"1": "left", "2": "left"}, "1", (x, 3))
        except SheetError:
            raise SheetError(f"El símbolo de {load['ref']} no cabe en esta figura: dibújala con place y connect.") from None
        if f.at("carga", "2")[1] < 3:       # el 1 arriba, con la alimentación
            f.over("carga", "x", "1")
        end = 8
        f.bus("vcc", "y", 0, "carga.1", (0, 0))
        f.bus("drenador", "y", end, "carga.2", (0, end))
    f.join("vcc", "carga.1")
    f.join("drenador", "carga.2")
    if f.has("d"):
        dx = 0 if x else -(math.ceil(-f.put["carga"]["body"][0] / GRID) + 2)
        f.pair("d", (dx, end // 2 - 2), "down", ("vcc", "drenador"), ("K", "A"), "left" if dx else "right")
        f.bus("vcc", "x", dx, "d.K", (dx, 0))
        f.bus("drenador", "x", dx, "d.A", (dx, end))
        f.wire("vcc", (0, 0), (dx, 0))
        f.wire("drenador", (0, end), (dx, end))
    f.supply("vcc", (0, 0))
    f.stand("q", {"D": "up", "S": "down", "G": "left"}, "D", (0, end + 2), "right")
    f.bus("drenador", "x", 0, "q.D", (0, end))
    f.ground("gnd", "q", "S")
    g = f.at("q", "G")
    f.join("puerta", "q.G")
    cur = g[0]
    if f.has("r_gnd"):
        cur -= 2
        f.wire("puerta", g, (cur, g[1]))
        f.pair("r_gnd", (cur, g[1] + 1), "down", ("puerta", "gnd"), letters="left")
        f.wire("puerta", (cur, g[1]), (cur, g[1] + 1))
        f.ground("gnd", "r_gnd", f.ends["r_gnd"][1], f.at("q", "S")[1] + 2)
    if f.has("r_g"):
        f.wire("puerta", (cur, g[1]), (cur - 2, g[1]))
        end_ = f.pair("r_g", (cur - 2, g[1]), "left", ("puerta", "in"))
        f.label("in", end_, "left")
    else:
        f.words.setdefault("puerta", f.words.get("in", []))
        f.label("puerta", (cur, g[1]), "left")


def _row_caps(f: Figure, role: str, x: int, row: int, net: str, way: int) -> int:
    """Condensadores en paralelo colgados de una fila, uno al lado de otro. Devuelve dónde acaba."""
    every = f.many(role)
    for n, r in enumerate(every):
        if n:
            x += way * (gap(f.s[every[n - 1]]) + 2)
        f.pair(r, (x, row + 2), "down", (net, "gnd"), letters="right" if way > 0 else "left")
        f.bus(net, "y", row, f"{r}.{f.ends[r][0]}", (x - way, row))
        f.ground("gnd", r, f.ends[r][1])
    return x


def ldo(f: Figure) -> None:
    f.stand("u", {"VIN": "left", "VOUT": "right", "GND": "down"}, "VIN", (0, 0))
    f.ground("gnd", "u", "GND")
    out = f.at("u", "VOUT")
    f.join("vin", "u.VIN")
    f.join("vout", "u.VOUT")
    for role, x, row, net, way in (("cin", -3, 0, "vin", -1), ("cout", out[0] + 3, out[1], "vout", 1)):
        far = _row_caps(f, role, x, row, net, way)
        f.wire(net, (0 if way < 0 else out[0], row), (far, row))
        f.supply(net, (far, row)) if spots.is_rail((f.words.get(net) or [""])[0]) else f.label(net, (far, row), "left" if way < 0 else "right")
    if f.maybe("u", "EN") and f.out("u", "EN") == (-1, 0):
        en = f.at("u", "EN")
        f.join("en", "u.EN")
        if f.words.get("en"):
            f.label("en", en, "left")
        else:
            f.nets["vin"] |= f.nets.pop("en")
            f.wire("vin", en, (-1, en[1]), (-1, 0))


def _output(f: Figure, x: int, row: int) -> None:
    """La salida de una fuente: condensadores, divisor de realimentación y su nombre."""
    far = _row_caps(f, "cout", x, row, "vout", 1)
    if f.has("r1", "r2"):
        far += (gap(f.s[f.many("cout")[-1]]) + 2) if f.many("cout") else 0
        m, _end = _chain(f, far, "vout", "fb", row)
        f.ground("gnd", "r2", f.ends["r2"][1])
        if f.has("u"):
            f.join("fb", "u.FB")
            f.route.append(("u.FB", f"r1.{f.ends['r1'][1]}"))
        else:
            f.label("fb", (far, m), "left")
    f.wire("vout", (x - 1, row), (far, row))
    rail = spots.is_rail((f.words.get("vout") or [""])[0])
    f.supply("vout", (far, row)) if rail else f.label("vout", (far, row), "right")


def _input(f: Figure, x: int, row: int) -> None:
    far = _row_caps(f, "cin", x, row, "vin", -1)
    f.wire("vin", (x + 1, row), (far, row))
    f.supply("vin", (far, row)) if spots.is_rail(f.words["vin"][0]) else f.label("vin", (far, row), "left")


def buck(f: Figure) -> None:
    if f.has("u"):
        f.stand("u", {"VIN": "left", "SW": "right"}, "SW", (0, 0))
        a = f.at("u", "VIN")
        f.join("vin", "u.VIN")
        f.join("sw", "u.SW")
        if f.maybe("u", "GND"):
            f.ground("gnd", "u", "GND")
    else:
        p = _is_p(f.s["q"])
        f.stand("q", {("S" if p else "D"): "left", ("D" if p else "S"): "right", "G": "down"}, "D" if p else "S", (0, 0))
        a = f.at("q", "S" if p else "D")
        f.join("vin", "q.S" if p else "q.D")
        f.join("sw", "q.D" if p else "q.S")
        f.join("puerta", "q.G")
        f.words.setdefault("puerta", f.words.get("in", []))
        g = f.at("q", "G")
        if f.words["puerta"]:
            f.wire("puerta", g, (g[0], g[1] + 2))
            f.label("puerta", (g[0], g[1] + 2), "left")
    x = 3
    if f.has("d"):
        f.pair("d", (x, 2), "down", ("sw", "gnd"), ("K", "A"), "right")
        f.bus("sw", "y", 0, "d.K", (0, 0))
        f.ground("gnd", "d", "A")
    end = f.pair("l", (x + 2, 0), "right", ("sw", "vout"))
    f.wire("sw", (0, 0), (x + 2, 0))
    f.wire("vout", end, (end[0] + 2, 0))
    _output(f, end[0] + 3, 0)
    f.wire("vin", a, (a[0] - 2, a[1]))
    _input(f, a[0] - 3, a[1])


def boost(f: Figure) -> None:
    if f.has("u"):
        f.stand("u", {"VIN": "left", "SW": "right"}, "SW", (0, 0))
        a = f.at("u", "VIN")
        f.join("vin", "u.VIN")
        f.join("sw", "u.SW")
        if f.maybe("u", "GND"):
            f.ground("gnd", "u", "GND")
        row = math.floor(f.put["u"]["body"][1] / GRID) - 5
        x, left = 2, a[0] - 2
        f.wire("sw", (0, 0), (x, 0), (x, row))
        start = (left + x) // 2 - 2
        end = f.pair("l", (start, row), "right", ("vin", "sw"))
        f.wire("vin", a, (left, a[1]), (left, row), (start, row))
        f.wire("sw", end, (x, row))
        _input(f, left - 3, a[1])
        f.wire("vin", (left - 3, a[1]), (left, a[1]))
    else:
        if _is_p(f.s["q"]):
            raise SheetError(f"{f.s['q']['ref']} es P: en un boost el interruptor va a GND y es N (o NPN).")
        row, x = 0, 0
        f.stand("q", {"D": "up", "S": "down", "G": "left"}, "D", (0, 2), "right")
        f.join("sw", "q.D")
        f.wire("sw", (0, 0), (0, 2))
        f.ground("gnd", "q", "S")
        f.join("puerta", "q.G")
        f.words.setdefault("puerta", f.words.get("in", []))
        f.label("puerta", f.at("q", "G"), "left")
        end = f.pair("l", (-6, 0), "right", ("vin", "sw"))
        f.wire("sw", end, (0, 0))
        f.wire("vin", (-6, 0), (-8, 0))
        _input(f, -9 - (gap(f.s["l"]) if f.many("cin") else 0), 0)
        f.wire("vin", (-6, 0), (-9 - (gap(f.s["l"]) if f.many("cin") else 0), 0))
    f.wire("sw", (x, row), (x + 2, row))
    end = f.pair("d", (x + 2, row), "right", ("sw", "vout"), ("A", "K"))
    f.wire("vout", end, (end[0] + 2, row))
    _output(f, end[0] + 3, row)


HALF = "alto bajo d_alto d_bajo r_alto r_bajo pull_alto pull_bajo previo r_previo r_in r_gnd"
# nombre -> (dibujo, papeles que hacen falta, los demás, redes con nombre)
FIGURES: dict[str, tuple[Callable[[Figure], None], str, str, str]] = {
    "puente_h": (puente_h, "alto bajo", HALF + " carga c", "vcc gnd in_alto in_bajo in salida"),
    "medio_puente": (medio_puente, "alto bajo", HALF + " c", "vcc gnd in_alto in_bajo in salida"),
    "buck": (buck, "l", "u q d cin cout r1 r2", "vin vout gnd in fb sw"),
    "boost": (boost, "l d", "u q cin cout r1 r2", "vin vout gnd in fb sw"),
    "ldo": (ldo, "u", "cin cout", "vin vout gnd en"),
    "divisor": (divisor, "r1 r2", "c", "vcc salida gnd"),
    "inversor": (inversor, "op rin rf", "cf", "in salida ref vcc vee"),
    "no_inversor": (no_inversor, "op rg rf", "cf", "in salida gnd vcc vee"),
    "cristal": (cristal, "y c1 c2", "r", "xin xout gnd"),
    "optoacoplador": (optoacoplador, "u", "r_in r_out", "in salida vcc gnd gnd_in"),
    "low_side": (low_side, "q carga", "d r_g r_gnd", "vcc gnd in"),
}
SUPPLIED = {"puente_h": "vcc", "medio_puente": "vcc", "divisor": "vcc", "buck": "vin", "boost": "vin", "ldo": "vin", "low_side": "vcc"}


def guide() -> str:
    """Las figuras y sus papeles, para la descripción de la herramienta."""
    return "Figuras (papeles; entre paréntesis los que son opcionales; redes): " + "; ".join(
        f"{name}: {need} ({more}); {nets}" for name, (_d, need, more, nets) in FIGURES.items()) \
        + ". alto y bajo son los transistores, d_ sus diodos, r_ la resistencia en serie con la puerta, pull_ la que la sujeta, previo el que " \
          "baja las dos puertas, r_previo su pull-up, y r_in y r_gnd su entrada; c se repite. En un puente_h con driver, in_alto e in_bajo son las cuatro salidas del driver."


def _roles(name: str, parts: list[dict]) -> dict[str, dict]:
    """papel -> pieza pedida. La gemela de cada una en un puente H lleva «_2»."""
    _draw, need, more, _nets = FIGURES[name]
    out: dict[str, dict] = {}
    for p in parts:
        role = str(p.get("role") or "").strip().lower()
        if role not in {*need.split(), *more.split()}:
            raise SheetError(f"En {name} no hay papel «{role}». Valen: {need} {more}.")
        many = role in ("c", "cin", "cout", "cf")
        if role in out and not many:
            raise SheetError(f"El papel {role} está repetido.")
        key = role if role not in out else f"{role}#{sum(k.partition('#')[0] == role for k in out) + 1}"
        out[key] = p
        if name == "puente_h" and role not in ("carga", "c"):
            if not p.get("twin"):
                raise SheetError(f"A {p.get('ref') or role} le falta twin: la referencia de su gemela en la otra rama.")
            out[f"{role}_2"] = {**p, "ref": p["twin"]}
    if lost := [r for r in need.split() if r not in out]:
        raise SheetError(f"A {name} le falta: {', '.join(lost)}.")
    if name in ("buck", "boost") and ("u" in out) == ("q" in out):
        raise SheetError(f"{name}: pon el regulador (u) o el transistor (q), uno de los dos.")
    return out


def figure(sheet: LiveSheet, name: str, parts: list[dict], nets: dict | None = None, x: float | None = None, y: float | None = None,
           kind: str = "local") -> dict:
    """Dibuja un circuito de libro con piezas nuevas o ya puestas, y comprueba cada pin antes de darlo por bueno."""
    name = name.strip().lower().replace(" ", "_").replace("-", "_")
    if name not in FIGURES:
        raise SheetError(f"No conozco la figura «{name}». Hay: {', '.join(FIGURES)}.")
    draw_, _need, _more, known = FIGURES[name]
    roles = _roles(name, parts)
    start = sheet.refresh()
    refs = [str(p.get("ref") or "").lower() for p in roles.values()]
    if twice := {r for r in refs if r and refs.count(r) > 1}:
        raise SheetError(f"{', '.join(sorted(twice)).upper()} sale en dos papeles.")
    words: dict[str, list[str]] = {}
    for key, value in (nets or {}).items():
        if key not in known.split():
            raise SheetError(f"En {name} no hay red «{key}». Valen: {known}.")
        both = [str(v) for v in value] if isinstance(value, list) else [str(value)]
        if name == "puente_h" and key not in ("vcc", "gnd"):
            if len(both) != 2 or both[0] == both[1]:
                raise SheetError(f"nets.{key} lleva dos nombres distintos: [izquierda, derecha].")
            words[key], words[f"{key}_2"] = both[:1], both[1:]
        else:
            words[key] = both[:1]
    ours, tags = dict(sheet.link.ours), dict(sheet.link.named)
    fresh = False
    try:
        have = {s["ref"].lower() for s in start["symbols"]}
        s_: dict[str, dict] = {}
        for n, (role, p) in enumerate(roles.items()):
            ref = str(p.get("ref") or "")
            if ref.lower() in have:
                s_[role] = single(sheet, ref)
            else:
                if not p.get("lib"):
                    raise SheetError(f"{ref or role} no está en la hoja: dale lib.")
                fresh = True
                s_[role] = create(sheet, p, n)
            if p.get("canal"):
                s_[role] = {**s_[role], "fields": {**s_[role]["fields"], "Canal": f"{p['canal']}-CH"}}
        if fresh:
            sheet.refresh()
        own = {f"{role}.{k}": str(v) for role, p in roles.items() for k, v in (p.get("pins") or {}).items()}
        before = {k[1:]: g for g in LiveSheet.pins_joined(start) for k in g if k[0] == "pin"}
        labels = {la["text"]: la["kind"] for la in start["labels"]}
        fig = Figure(s_, _words(name, s_, words, own, before), own, before)
        draw_(fig)
        fig, plan = _settle(sheet, start, fig, draw_, s_, own, before, words, labels, kind, x, y)
    except Exception:
        if fresh:
            sheet.roll_back(start, ours, tags)
        raise
    commit(sheet, plan, start)
    done = [s["ref"] for s in s_.values()]
    sheet.link.figures = [f for f in sheet.link.figures if not f & {r.lower() for r in done}] + [{r.lower() for r in done}]
    sheet.refresh()
    used = {w for _p, has in plan.nets for w in has}
    return {"refs": done, "unused": sorted({w for some in words.values() for w in some} - used)}


def _words(name: str, parts: dict, words: dict, own: dict, before: dict) -> dict[str, list[str]]:
    """El nombre de cada red: el que se pide o, si las piezas ya estaban unidas, el que tenía."""
    out = {k: list(v) for k, v in words.items()}
    out.setdefault("gnd", ["GND"])
    need = SUPPLIED.get(name)
    if need and need not in out:
        look = Figure(parts, {}, own, before)
        role, pin = next((r, p) for r, p in (("alto", "SD"), ("u", "VIN"), ("d", "K"), ("q", "SD"), ("carga", "1"), ("l", "1"), ("r1", "1")) if r in parts
                         and not (r == "d" and name != "low_side") and not (r == "q" and name != "buck"))
        ends = [("S" if _is_p(parts[role]) else "D") if pin == "SD" else pin]
        if plain(parts[role]) or role == "carga":
            ends = ["1", "2"]
        found = sorted({w[1] for e in ends for w in before.get((parts[role]["id"], look.pin(role, e)["num"]), ())
                        if w[0] == "red" and not spots.is_ground(w[1]) and (len(ends) == 1 or spots.is_rail(w[1]))})
        if not found:
            raise SheetError(f"Di en nets cómo se llama la alimentación: {need}.")
        out[need] = found[:1]
    return out


def _settle(sheet: LiveSheet, start: dict, fig: Figure, draw_: Callable, parts: dict, own: dict, before: dict, words: dict, labels: dict,
            kind: str, x: float | None, y: float | None) -> tuple[Figure, Plan]:
    """Con el dibujo ya hecho: nombres que las redes ya tenían, sitio libre en la hoja y paso a milímetros."""
    lost = {}
    for net, pins in fig.nets.items():
        had = {w[1] for p in pins for w in before.get(p, ()) if w[0] == "red"}
        if had and not fig.words.get(net):
            lost[net] = sorted(had)
    if lost:                                # se dibuja otra vez, ahora con esos nombres en su sitio
        fig = Figure(parts, {**_same(fig.words), **lost}, own, before)
        draw_(fig)
    ids = {s["id"] for s in parts.values()}
    mine = set(ids)
    for s in start["symbols"]:
        if s["id"] in ids:
            for p in s["pins"]:
                net = wiring.cluster_at(start, cell(p["at"]))
                if all(o["id"] in ids or o["power"] for o, _p in net.pins):
                    mine |= {i["id"] for i in (*net.wires, *net.labels, *(o for o, _p in net.pins if o["power"]))}
    # Las letras de cada pieza, con la que sale en el espejo al otro lado.
    letters: dict[str, names.Names] = {}
    for role, side in fig.spots.items():
        s = fig.put[role]
        if side == "down":
            low = s["body"][3] + names.GAP + names.SMALL * 0.65
            mid = (s["body"][0] + s["body"][2]) / 2
            letters[role] = {"Reference": (mid, low, "center"), "Value": (mid, low + names.SMALL * 1.6, "center")}
        elif side:
            letters[role] = names.beside(s, side)
        elif names.two_pins(s) and not names.upright(s):
            top = s["body"][1] - names.GAP - names.SMALL * 0.65
            mid = (s["body"][0] + s["body"][2]) / 2
            letters[role] = {"Reference": (mid, top - names.SMALL * 1.6, "center"), "Value": (mid, top, "center")}
    segs = [(mm(a), mm(b)) for a, b in fig.segments()]
    boxes = [spots.room(s) for s in fig.put.values()] + [spots.line(a, b) for a, b in segs] \
        + [b for role, at in letters.items() for b in names.boxes(fig.put[role], at, names.SMALL)] \
        + [b for _n, w, at, rot in fig.powers for b in spots.power_boxes(mm(at), w, 1 if spots.is_ground(w) else -1)] \
        + [spots.label_box(mm(at), w, labels.get(w, kind), side) for _n, w, at, side in fig.labels]
    box = _union(boxes)
    if x is None or y is None:
        here = [spots.room(s) for s in start["symbols"] if s["id"] in ids]
        around = _union(here) if here else (0, 0, start["page"][0], start["page"][1])
        x, y = (around[0] + around[2]) / 2, (around[1] + around[3]) / 2
    by = _free(sheet, start, box, mine, ids, x, y)

    def go(p) -> tuple[float, float]:
        return round(p[0] + by[0], 4), round(p[1] + by[1], 4)

    plan = Plan()
    for role, s in fig.put.items():
        plan.poses[s["id"]] = posed(s, s["rot"], s["mirror"], go(s["at"]))
        if role in letters:
            plan.spots[s["id"]] = {k: (*go(v[:2]), v[2]) for k, v in letters[role].items()}
    plan.wires = [(go(a), go(b)) for a, b in segs]
    libs = {spots.net_name(s): s["lib"] for s in start["symbols"] if s["power"]}
    for _net, w, at, rot in fig.powers:
        plan.powers.append({"lib": libs.get(w, f"power:{w}"), "at": go(mm(at)), "rot": rot, "value": w})
    for _net, w, at, side in fig.labels:
        plan.labels.append({"text": w, "kind": labels.get(w, kind), "at": go(mm(at)), "side": side})
    drawn = {n for n, _w, _a, _r in fig.powers} | {n for n, _w, _a, _s in fig.labels}
    plan.nets = [(pins, {fig.words[net][0]} if net in drawn else set()) for net, pins in fig.nets.items() if pins]
    refs = {r: s["ref"] for r, s in parts.items()}
    at = {s["id"]: s["ref"] for s in parts.values()}
    for net, pins in fig.nets.items():          # nombres que esta figura no dibuja en ningún sitio
        had = {w[1] for p in pins for w in before.get(p, ()) if w[0] == "red"} | set(fig.words.get(net, [])[:1])
        for w in sorted(had - ({fig.words[net][0]} if net in drawn else set())):
            i, num = min(pins)
            plan.tags.append((f"{at[i]}.{num}", w, labels.get(w, kind)))
            next(n for n in plan.nets if n[0] is pins)[1].add(w)
    for a, b in fig.route:
        plan.route.append(tuple(f"{refs[r]}.{fig.pin(r, p)['num']}" for r, _dot, p in (a.partition("."), b.partition("."))))
    return fig, plan


def _same(words: dict[str, list[str]]) -> dict[str, list[str]]:
    return {k: list(v) for k, v in words.items() if v}


def _free(sheet: LiveSheet, start: dict, box, mine: set[str], ids: set[str], x: float, y: float) -> tuple[float, float]:
    """Cuánto correr la figura para que quede centrada ahí, o en el hueco más cercano."""
    seen = spots.Occupied({**start, "page": sheet.state["page"]}, mine)
    held = [o["box"] for o in start["others"] if o["kind"] == "frame" and not any(
        o["box"][0] <= s["at"][0] <= o["box"][2] and o["box"][1] <= s["at"][1] <= o["box"][3] for s in start["symbols"] if s["id"] in ids)]
    solid = [*seen.boxes, *seen.wires, *held]
    want = [round((v - (box[k] + box[k + 2]) / 2) / GRID) * GRID for k, v in ((0, x), (1, y))]
    step = 2 * GRID
    around = sorted(((i * step, j * step) for i in range(-90, 91) for j in range(-70, 71)), key=lambda d: d[0] ** 2 + d[1] ** 2)
    while True:
        for dx, dy in around:
            b = box[0] + want[0] + dx, box[1] + want[1] + dy, box[2] + want[0] + dx, box[3] + want[1] + dy
            if spots.on_page(b, sheet.state["page"]) and not any(_touch(spots.grow(b, GRID), o) for o in solid):
                return want[0] + dx, want[1] + dy
        if not sheet.grow_page():
            raise NoRoom("La figura no cabe en la hoja: aparta algo o ábrela en otra.")
