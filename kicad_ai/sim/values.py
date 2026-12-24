"""Valores de resistencias, condensadores y bobinas tal como los escribe la gente.

ngspice lee «1F» como un femtofaradio, se atraganta con «100nF/50V» y toma por cortocircuito
una resistencia que todavía se llama «R». Aquí se entiende lo que se puede entender y lo demás
se dice con el nombre de la pieza."""

from __future__ import annotations

import re

from .circuit import Circuit
from .stimulus import is_ground

_EXAMPLE = {"r": "10k", "c": "100n", "l": "10u"}
# Tamaños de encapsulado, que también son números: «0805 10k».
_SIZES = {"0201", "0402", "0603", "0805", "1206", "1210", "1812", "2010", "2512"}
_ABSENT = re.compile(r"(?:DNP|DNF|DNI|NC|NM|no montar)", re.I)
_PLAIN = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?(?:meg|[tgkmunpf])?", re.I)
_QUANTITY = re.compile(r"([-+]?(?:\d+(?:[.,]\d+)?|[.,]\d+))(?:e([-+]?\d+))?"
                       r"(meg|[pnuµμmkKMGR])?(\d*)(?:Ω|ohm(?:s|ios?)?|[FfHh])?", re.I)
_POWER = {"p": -12, "n": -9, "u": -6, "µ": -6, "μ": -6, "m": -3, "": 0, "R": 0, "r": 0,
          "k": 3, "K": 3, "M": 6, "G": 9, "P": -12, "N": -9, "U": -6}


def quantity(text: str) -> float | None:
    """La primera cantidad de un texto: «100nF/50V» → 1e-7, «0805 4k7 1%» → 4700."""
    words = [w for w in re.split(r"[\s/;|_()±]+", text.strip()) if w and w not in _SIZES]
    for word in words:
        m = _QUANTITY.fullmatch(word)
        if not m:
            continue
        number, exp, unit, tail = m[1].replace(",", "."), m[2], m[3] or "", m[4]
        if tail:
            if not unit or "." in number:
                continue
            number += "." + tail
        power = 6 if unit.lower() == "meg" else _POWER.get(unit, 0)
        return float(f"{number}e{int(exp or 0) + power}")
    return None


def tidy_values(circuit: Circuit, components: dict) -> tuple[list[str], list[str]]:
    """Arregla en el circuito los valores que ngspice leería mal. Devuelve lo que se hizo y las
    piezas cuyo valor no se entiende, dichos para la persona."""
    names = {w.lower() for line in circuit.directives if line.lower().startswith((".param", ".model"))
             for w in re.findall(r"[A-Za-z_]\w*", line)}
    done, wrong = [], []
    for part in list(circuit.parts):
        piece = components.get(part.ref)
        kind = part.kind
        if kind not in _EXAMPLE or piece is None or part.template or len(part.nodes) != 2:
            continue
        text = part.rest.strip()
        if any(c in text for c in "={}'\"") or text.split(" ")[0].lower() in names:
            continue                            # expresión o modelo propio: lo entiende ngspice
        said = piece.value.strip().strip("~")
        if _ABSENT.fullmatch(text):
            circuit.parts.remove(part)
            done.append(f"{part.ref} sin montar")
            continue
        plain = _PLAIN.fullmatch(text) and not (kind == "c" and text[-1:] in "fF")
        value = quantity(text)
        if value is None and not plain:
            wrong.append(f"{part.ref} (pone «{said}»)" if said else f"{part.ref} (vacío)")
        elif text.startswith("-"):
            wrong.append(f"{part.ref} (pone «{said}», en negativo)")
        elif not plain:
            part.rest = f"{value:g}"
    return done, wrong


def wrong_values(wrong: list[str]) -> str:
    kinds = {w[0].lower() for w in wrong}
    example = " o ".join(_EXAMPLE[k] for k in "rcl" if k in kinds) or "10k"
    what = ", ".join(wrong[:6]) + (f" y {len(wrong) - 6} más" if len(wrong) > 6 else "")
    return f"No entiendo el valor de {what}. Escribe un número con su prefijo, por ejemplo {example}."


def without_ground(circuit: Circuit) -> bool:
    """Un circuito sin ninguna tierra no tiene voltajes: ngspice inventa millones de voltios."""
    return not any(is_ground(node) for part in circuit.parts for node in part.nodes) \
        and not any(line.lower().startswith(".global") for line in circuit.directives)


NO_GROUND = ("El circuito no tiene tierra, así que no hay contra qué medir los voltajes. Pon un "
             "símbolo GND en el negativo de la alimentación.")
