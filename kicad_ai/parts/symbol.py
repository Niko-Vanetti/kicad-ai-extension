"""Símbolo de KiCad 10 a partir de la tabla de pines del datasheet."""

from __future__ import annotations

import math
import re

from ..modules.sexpr import quote

TYPES = ("input", "output", "bidirectional", "tri_state", "passive", "power_in", "power_out",
         "open_collector", "open_emitter", "no_connect", "unspecified", "free")
SIDES = ("left", "right", "top", "bottom")
STEP, LENGTH, CHAR = 2.54, 2.54, 1.1
_GROUND = re.compile(r"(?i)^(A|D|P|S)?GND|^V(SS|EE)|^(EP|PAD|THERMAL)")


def clean_pins(pins: list[dict]) -> list[dict]:
    """[{num: "1" o ["5","6"], name, type, side}] revisado: cada número una sola vez."""
    out, seen = [], set()
    for pin in pins or []:
        nums = pin.get("num")
        nums = nums if isinstance(nums, list) else re.split(r"[,\s]+", str(nums or "").strip())
        nums = [str(n).strip() for n in nums if str(n).strip()]
        name, kind = str(pin.get("name") or "").strip(), pin.get("type")
        if not nums or not name:
            raise ValueError("Cada pin lleva su número (num) y su nombre (name)")
        if kind not in TYPES:
            raise ValueError(f"Tipo del pin {name}: {kind}. Valen: {', '.join(TYPES)}")
        if again := [n for n in nums if n in seen]:
            raise ValueError(f"El pin {again[0]} está dos veces")
        seen.update(nums)
        side = pin.get("side") or _side(name, kind)
        if side not in SIDES:
            raise ValueError(f"side de {name}: vale {', '.join(SIDES)}")
        out.append({"num": nums, "name": name, "type": kind, "side": side})
    if not out:
        raise ValueError("Faltan los pines")
    return out


def _side(name: str, kind: str) -> str:
    if kind in ("power_in", "passive") and _GROUND.search(name):
        return "bottom"
    if kind == "power_in":
        return "top"
    return "right" if kind in ("output", "power_out", "open_collector", "open_emitter",
                               "tri_state") else "left"


def _grid(value: float) -> float:
    """Hacia arriba, a la rejilla de 2,54 mm: así todos los pines caen en ella."""
    return math.ceil(value / STEP - 1e-6) * STEP


def _text(text: str, x: float, y: float, name: str, hide: bool = False, just: str = "") -> str:
    return (f'\t\t(property {quote(name)} {quote(text)}\n\t\t\t(at {x:g} {y:g} 0)\n'
            + ("\t\t\t(hide yes)\n" if hide else "")
            + "\t\t\t(effects (font (size 1.27 1.27))" + (f" (justify {just})" if just else "")
            + ")\n\t\t)\n")


def symbol_text(name: str, pins: list[dict], prefix: str = "U", footprint: str = "",
                datasheet: str = "", description: str = "", fields: dict | None = None) -> str:
    """El bloque (symbol …) listo para una biblioteca .kicad_sym."""
    pins = clean_pins(pins)
    sides = {s: [p for p in pins if p["side"] == s] for s in SIDES}
    wide = {s: max((len(p["name"].replace("~{", "").replace("}", "")) for p in sides[s]),
                   default=0) * CHAR for s in SIDES}
    rows = max(len(sides["left"]), len(sides["right"]), 1)
    cols = max(len(sides["top"]), len(sides["bottom"]))
    half_w = _grid(max(wide["left"] + wide["right"] + 2 * STEP, (cols + 1) * STEP, 4 * STEP) / 2)
    # Los nombres de arriba y abajo van en vertical: se deja sitio para que no pisen a los otros.
    top, bottom = _grid(wide["top"] + STEP / 2), _grid(wide["bottom"] + STEP / 2)
    first = _grid((rows - 1) * STEP / 2)
    up, down = first + max(top, STEP), first - (rows - 1) * STEP - max(bottom, STEP)

    lines = []
    for side, group in sides.items():
        start = -round((len(group) - 1) / 2) * STEP
        for k, pin in enumerate(group):
            x, y, turn = {
                "left": (-half_w - LENGTH, first - k * STEP, 0),
                "right": (half_w + LENGTH, first - k * STEP, 180),
                "top": (start + k * STEP, up + LENGTH, 270),
                "bottom": (start + k * STEP, down - LENGTH, 90)}[side]
            for i, num in enumerate(pin["num"]):
                # Pines del mismo nombre: uno a la vista y los demás debajo, como en KiCad.
                kind = pin["type"] if i == 0 or pin["type"] == "no_connect" else "passive"
                lines.append(
                    f"\t\t\t(pin {kind} line\n\t\t\t\t(at {x:g} {y:g} {turn})\n"
                    f"\t\t\t\t(length {LENGTH})\n" + ("\t\t\t\t(hide yes)\n" if i else "")
                    + f"\t\t\t\t(name {quote(pin['name'])} (effects (font (size 1.27 1.27))))\n"
                    f"\t\t\t\t(number {quote(num)} (effects (font (size 1.27 1.27))))\n\t\t\t)\n")
    props = _text(prefix, -half_w, up + 1.27 + (LENGTH if sides["top"] else 0), "Reference",
                  just="left")
    props += _text(name, half_w, up + 1.27 + (LENGTH if sides["top"] else 0), "Value", just="right")
    for key, value in {"Footprint": footprint, "Datasheet": datasheet, "Description": description,
                       **(fields or {})}.items():
        props += _text(str(value), 0, 0, key, hide=True)
    return (f"\t(symbol {quote(name)}\n\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n"
            f"\t\t(on_board yes)\n{props}"
            f"\t\t(symbol {quote(name + '_0_1')}\n\t\t\t(rectangle\n"
            f"\t\t\t\t(start {-half_w:g} {up:g})\n\t\t\t\t(end {half_w:g} {down:g})\n"
            "\t\t\t\t(stroke (width 0.254) (type default))\n"
            "\t\t\t\t(fill (type background))\n\t\t\t)\n\t\t)\n"
            f"\t\t(symbol {quote(name + '_1_1')}\n{''.join(lines)}\t\t)\n"
            "\t\t(embedded_fonts no)\n\t)\n")
