"""Comprueba cada pieza contra el dibujo que usa la fábrica y calcula su giro y su centro exactos.

JLCPCB coloca cada número de LCSC según la huella que esa pieza tiene en su biblioteca (EasyEDA).
Superponer sus patillas, por número o por nombre, con las de la placa dice cuánto hay que girarla
y dónde está su centro; y descubre una huella de otro tamaño o un diodo al revés, que una tabla de
correcciones por nombre de paquete no puede ver.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .pcbfile import Footprint, Pad

SLACK = 0.12              # mm que una patilla puede salirse de la otra y seguir siendo la misma
_SAME = {"k": "k", "c": "k", "cathode": "k", "-": "-", "a": "a", "anode": "a", "+": "+",
         "g": "g", "gate": "g", "s": "s", "source": "s", "d": "d", "drain": "d",
         "b": "b", "base": "b", "e": "e", "emitter": "e"}
_DIODE = re.compile(r"^(D|LED|Diode)_", re.I)                         # en KiCad, la patilla 1 es el cátodo
_CAP = re.compile(r"^(CP|C_Elec|C_Tant)", re.I)                       # y en estos, la 1 es el positivo
_BAND = re.compile(r"-(R|F)D(?=[-_]|$)")                               # su encapsulado: cátodo a la izquierda o a la derecha
_PLUG = re.compile(r"^(Pin(Header|Socket)|JST|Molex|Conn|TerminalBlock|Jumper)", re.I)


@dataclass
class Fit:
    """Cómo cae la pieza de la fábrica sobre la huella de la placa."""
    turn: float = 0.0                 # grados antihorarios que hay que sumar al giro de KiCad
    dx: float = 0.0                   # centro de la pieza respecto al ancla de la huella (Y hacia arriba)
    dy: float = 0.0
    state: str = "ok"                 # ok | bad | unknown
    problems: list[str] = field(default_factory=list)
    unsure: list[str] = field(default_factory=list)


def _spin(x: float, y: float, deg: float) -> tuple[float, float]:
    a = math.radians(deg)
    c, s = round(math.cos(a), 12), round(math.sin(a), 12)
    return x * c - y * s, x * s + y * c


def _theirs(part: dict) -> list[Pad]:
    names = {p["num"]: p["name"] for p in part.get("pins", [])}
    out = []
    for p in part["pads"]:
        w, h = p["w"], p["h"]
        if abs(float(p.get("rot") or 0) % 180 - 90) < 45:
            w, h = h, w
        out.append(Pad(str(p["num"]), names.get(p["num"], ""), p["x"], -p["y"], w, h, bool(p.get("drill"))))
    return out


def _box(pads: list[Pad]) -> tuple[float, float]:
    """Centro del rectángulo que encierra las patillas."""
    return ((min(p.x - p.w / 2 for p in pads) + max(p.x + p.w / 2 for p in pads)) / 2,
            (min(p.y - p.h / 2 for p in pads) + max(p.y + p.h / 2 for p in pads)) / 2)


def middle(pads: list[Pad]) -> tuple[float, float]:
    """El centro que se da a una pieza sin comprobar: el de sus patillas, o el ancla si no tiene."""
    return _box(pads) if pads else (0.0, 0.0)


def _polar(pad: Pad) -> str:
    """Lo que la patilla es, si su nombre lo dice. KiCad repite a veces el número detrás: «K_1»."""
    name = pad.name.strip()
    if name.endswith("_" + pad.num):
        name = name[:-len(pad.num) - 1]
    return _SAME.get(name.lower(), "")


def _keys(package: str, ours: list[Pad], theirs: list[Pad]) -> tuple[list[str], list[str], bool]:
    """Con qué se emparejan: lo que cada patilla es (ánodo, puerta…) si los dos lo dicen, y si no el número."""
    a, b = [_polar(p) for p in ours], [_polar(p) for p in theirs]
    if not all(a) and _DIODE.match(package) and {p.num for p in ours} == {"1", "2"}:
        a = ["k" if p.num == "1" else "a" for p in ours]
    # «IN», drenador y surtidor: la que queda solo puede ser la puerta.
    left, dumb = set(b) - set(a), {p.num for p, k in zip(ours, a) if not k}
    if all(b) and len(left) == len(dumb) == 1 and len(set(a)) > 2:
        a = [k or next(iter(left)) for k in a]
    if all(a) and all(b) and set(a) == set(b) and len(set(a)) > 1:
        return a, b, True
    return [p.num for p in ours], _split([p.num for p in ours], theirs), False


def _band(package: str, theirs: list[Pad]) -> str:
    """La patilla del cátodo según el nombre de su encapsulado. Su símbolo a veces está mal dibujado; esto no."""
    side = _BAND.search(package)
    if not side or len(theirs) != 2:
        return ""
    return (min if side[1] == "R" else max)(theirs, key=lambda p: p.x).num


def _split(ours: list[str], theirs: list[Pad]) -> list[str]:
    """Sus números con los nuestros: un USB-C junta patillas («A1B12» es A1) y una pestaña puede ser la 4 o repetir la 2."""
    have = set(ours)
    out = []
    for pad in theirs:
        same = re.findall(r"[AB]\d+", pad.num) + [p.num for p in theirs if p.name and p.name == pad.name]
        out.append(pad.num if pad.num in have else next((n for n in same if n in have), pad.num))
    return out


def _try(ours: list[Pad], ka: list[str], theirs: list[Pad], kb: list[str], turn: int):
    """(patillas que coinciden, error, desplazamiento, las que no) con ese giro."""
    swap = turn % 180 == 90
    moved = [(*_spin(p.x, p.y, turn), *((p.h, p.w) if swap else (p.w, p.h))) for p in theirs]
    mine: dict[str, list] = {}
    its: dict[str, list] = {}
    for p, k in zip(ours, ka):
        mine.setdefault(k, []).append((p.x, p.y))
    for m, k in zip(moved, kb):
        its.setdefault(k, []).append(m)
    pairs = [(mine[k][0], its[k][0]) for k in mine if k and k in its and len(mine[k]) == len(its[k]) == 1]
    # Mandan las patillas finas: el tamaño de una pestaña de disipar cambia de un dibujo a otro. Sin pareja, centro con centro.
    (cx, cy), (bx, by) = _box(ours), _spin(*_box(theirs), turn)
    places = [(cx - bx, cy - by)]
    if len(pairs) >= 2:
        weights = [1 / max(b[2] * b[3], 0.01) for _, b in pairs]
        places.insert(0, tuple(sum(w * (a[i] - b[i]) for w, (a, b) in zip(weights, pairs)) / sum(weights) for i in (0, 1)))
    return max((_land(ours, ka, moved, kb, set(mine), set(its), at) for at in places), key=lambda r: r[0])


def _land(ours, ka, moved, kb, mine: set, its: set, at: tuple[float, float]):
    """Las patillas que caen en su sitio con ese desplazamiento, y lo que se aparta la peor."""
    (dx, dy), err, lost = at, 0.0, []
    for i, ((x, y, w, h), k) in enumerate(zip(moved, kb)):
        # Las que uno de los dos llama de otra forma (blindaje, disipador) cuentan si caen en su sitio.
        near_ = [math.hypot(p.x - x - dx, p.y - y - dy) for p, q in zip(ours, ka)
                 if (q == k or (k not in mine and q not in its))
                 and abs(p.x - x - dx) <= max(p.w, w) / 2 + SLACK and abs(p.y - y - dy) <= max(p.h, h) / 2 + SLACK]
        if near_:
            err = max(err, min(near_))
        else:
            lost.append(i)
    return len(moved) - len(lost), err, at, lost


def fit(fp: Footprint, part: dict) -> Fit:
    ours, theirs = fp.pads, _theirs(part)
    if not ours or not theirs:
        return Fit(state="unknown", unsure=["no hay patillas con que comparar"])
    clash = False
    if _DIODE.match(fp.package) and (band := _band(part.get("package") or "", theirs)):
        said = {p.num: _polar(p) for p in theirs}
        clash = said[band] == "a"
        for p in theirs:
            p.name = "K" if p.num == band else "A"
    ka, kb, named = _keys(fp.package, ours, theirs)

    def best(a: list[str], b: list[str]):
        return max(((*_try(ours, a, theirs, b, t), t) for t in (0, 180, 90, 270)), key=lambda r: (r[0], -round(r[1], 2)))

    found = best(ka, kb)
    state, problems, unsure = "ok", [], []
    if found[0] < len(theirs):
        shape = best([""] * len(ours), [""] * len(theirs))
        if shape[0] < len(theirs):
            state = "bad"
            problems.append(f"la huella no es la de esta pieza ({part.get('package') or 'otro encapsulado'}): "
                            f"solo {max(found[0], shape[0])} de sus {len(theirs)} patillas caen en su sitio")
        elif _PLUG.match(fp.package):
            found = shape
            unsure.append("JLCPCB numera sus patillas en otro orden; el cuerpo cae en su sitio")
        else:
            state = "bad"
            lost = ", ".join(sorted({theirs[i].num for i in found[3]}, key=lambda n: (len(n), n))[:6])
            problems.append(f"las patillas {lost} están en otro sitio que en la pieza real: "
                            + ("lo que hace cada una no coincide" if named else "la numeración no coincide"))
    if clash:
        unsure.append("su ficha se contradice sobre cuál es el cátodo; se siguió la marca del encapsulado")
    _, _, (dx, dy), _, turn = found
    # La fábrica pone en Mid X/Y el origen de su huella, que no siempre es el centro de las patillas (TO-252).
    x, y = (dx, dy) if math.hypot(dx, dy) >= 0.05 else (0.0, 0.0)
    if state == "ok" and not named and len({p.num for p in ours}) == 2:
        if _DIODE.match(fp.package) or _CAP.match(fp.package):
            what = "el cátodo" if _DIODE.match(fp.package) else "el positivo"
            unsure.append(f"su ficha no dice con letras cuál es {what}; se tomó la patilla 1")
    return Fit(float(turn), round(x, 3), round(y, 3), state, problems, unsure)
