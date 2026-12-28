# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fuentes que el esquemático no detalla, puestas solo para simular.

La persona dibuja el circuito, no el banco de pruebas: no tiene que escribir la señal de
una fuente ni añadir una fuente a «+5V». Aquí se deducen del dibujo y se dice qué se puso.
El esquemático no se toca.
"""

from __future__ import annotations

import re
from pathlib import Path

from .circuit import Circuit, Part, spice_node

SINE = "DC 0 AC 1 SIN(0 1 1k)"
PULSE = "DC 0 AC 1 PULSE(0 3.3 0 1u 1u 0.5m 1m)"

_EMPTY_WAVE = re.compile(r"^(?:dc\s+0?\s*)?(sin|pulse|exp|sffm|am|pwl)?\s*(?:\(\s*\))?\s*$", re.I)
_VOLTS = re.compile(r"^([+-]?)(\d+(?:\.\d+)?)V(\d*)(?![A-Za-z0-9])", re.I)
_NAMED = (("VBUS", 5.0), ("VUSB", 5.0), ("VDD", 3.3), ("VCC", 5.0))
_GROUND = re.compile(r"^(?:0|[ADP]?GND[AD]?|VSS)$", re.I)


# Alimentaciones que no dicen su tensión: solo cuentan si entran por un conector.
_INPUT = re.compile(r"^(?:VM|VMOT(?:OR)?|VIN|VS|VSYS|VPWR|VDC|V?BATT?|V\+|PWR|POWER)\+?$", re.I)
_IN_TEXT = re.compile(r"(?<![\d.,])(\d{1,2}(?:[.,]\d)?)\s*V(?![A-Za-z])", re.I)


def _leaf(net: str) -> str:
    return net.rsplit("/", 1)[-1]


def is_ground(net: str) -> bool:
    return bool(_GROUND.match(_leaf(net)))


def supply_volts(net: str) -> float | None:
    """Lo que dice el nombre de una red de alimentación: «+5V», «3V3», «-12V», «VCC»."""
    name = _leaf(net)
    m = _VOLTS.match(name.replace("_", " "))
    if m:
        whole, tail = m.group(2), m.group(3)
        volts = float(f"{whole}.{tail}" if tail and "." not in whole else whole)
        return -volts if m.group(1) == "-" else volts
    return next((v for word, v in _NAMED if name.upper() == word), None)


def _say(volts: float) -> str:
    return f"{volts:g}".replace(".", ",") + " V"


def input_volts(net: str, components: dict) -> float | None:
    """La tensión de una entrada como «VM» o «VBAT»: la menor que diga su conector («VM 5-9V»), o la
    habitual. None si la red no parece una alimentación que venga de fuera."""
    if not _INPUT.match(_leaf(net)):
        return None
    ends = [c for c in components.values() if re.match(r"(?:J|P|CN|CON|X|BT)\d", c.ref, re.I)
            and any(spice_node(p.net) == net for p in c.pins.values() if p.net)]
    if not ends:
        return None
    said = [float(v.replace(",", ".")) for c in ends for v in _IN_TEXT.findall(c.value.replace("_", " "))]
    return min((v for v in said if v), default=3.7 if "BAT" in net.upper() else 5.0)


def _fed_by_circuit(circuit: Circuit, net: str, volts: float, live: dict[str, float]) -> bool:
    """Si la red sale de otra ya alimentada (un regulador, un diodo o un transistor)."""
    for part, _ in circuit.pins_on(net):
        if part.kind in "xqmjdlbeghs":
            if any(abs(live[n]) >= abs(volts) and live[n] * volts > 0
                   for n in part.nodes if n != net and n in live):
                return True
    return False


def fill_stimulus(circuit: Circuit, also: list[str] = (), components: dict | None = None) -> list[str]:
    """Completa las fuentes vacías y alimenta las redes con nombre de tensión. `also` son redes
    que aún no están en el circuito porque solo llegan a un interruptor. Con `components` se
    alimentan también las entradas que no dicen su tensión (`input_volts`).

    Cambia `circuit` y devuelve, en palabras, lo que puso."""
    done: list[str] = []
    live: dict[str, float] = {}
    ground = next((n for n in circuit.nets() if is_ground(n)), "0")

    for part in circuit.parts:
        if part.kind != "v" or part.template is not None or len(part.nodes) < 2:
            continue
        plus, minus = part.nodes[:2]
        m = _EMPTY_WAVE.match(part.rest.strip())
        if m:
            volts = supply_volts(plus) if is_ground(minus) else None
            if volts is not None and not m.group(1):
                part.rest = f"DC {volts:g}"
                done.append(f"{part.ref}: {_say(volts)}")
            elif (m.group(1) or "").lower() == "pulse":
                part.rest = PULSE
                done.append(f"{part.ref}: pulsos de 3,3 V a 1 kHz")
            else:
                part.rest = SINE
                done.append(f"{part.ref}: seno de 1 V a 1 kHz")
        for net in (plus, minus):
            if not is_ground(net):
                live[net] = supply_volts(net) or 0.0

    rails = [(net, v) for net in dict.fromkeys([*circuit.nets(), *also])
             if not is_ground(net) and net not in live
             and (v := supply_volts(net) or input_volts(net, components or {})) is not None]
    for net, volts in sorted(rails, key=lambda rail: -abs(rail[1])):
        if not _fed_by_circuit(circuit, net, volts, live):
            circuit.parts.append(Part(f"Vauto{len(done) + 1}", [net, ground], f"DC {volts:g}"))
            done.append(f"{_leaf(net)}: {_say(volts)}")
        live[net] = volts
    return done


# Lo que la IA puso en cada esquema: {archivo: {red o referencia: (valor, lo que decía)}}. Así el
# osciloscopio en vivo del panel simula con las mismas señales que ella.
ADDED = ("Vauto", "Vsim")       # fuentes que no están en el dibujo
_CHOSEN: dict[str, dict[str, tuple[str, str | None]]] = {}


def _key(schematic: str | Path) -> str:
    return str(Path(schematic).resolve()).lower()


def _words(value: str) -> str:
    """«DC 12» → «12 V», «PULSE(0 3.3 0 1n 1n 25u 50u)» → «pulsos de 3,3 V a 20 kHz»."""
    from .instruments import fmt_si
    from .panel import spice_number
    kind, _, inside = value.partition("(")
    args = [spice_number(a) for a in inside.rstrip(") ").replace(",", " ").split()]
    if m := re.fullmatch(r"(?:DC\s+)?(\S+)", value.strip(), re.I):
        volts = spice_number(m.group(1))
        return value if volts is None else _say(volts)
    word = kind.split()[-1].upper() if kind.split() else ""
    if word == "PULSE" and len(args) >= 7 and args[1] is not None and args[6]:
        return f"pulsos de {_say(args[1])} a {fmt_si(1 / args[6], 'Hz')}".replace('.', ',')
    if word == "SIN" and len(args) >= 3 and args[1] is not None and args[2]:
        return f"seno de {_say(args[1])} a {fmt_si(args[2], 'Hz')}".replace('.', ',')
    return value


def put_source(circuit: Circuit, net: str, value: str) -> Part:
    """Una fuente entre `net` y tierra. Dos en la misma red chocan: si ya la hay, se cambia."""
    ground = next((n for n in circuit.nets() if is_ground(n)), "0")
    part = next((p for p in circuit.parts if p.kind == "v" and len(p.nodes) == 2
                 and p.nodes[0] == net and is_ground(p.nodes[1])), None)
    if part is not None:
        part.rest = value
        return part
    used = {p.ref for p in circuit.parts}
    ref = next(f"Vsim{i}" for i in range(1, 999) if f"Vsim{i}" not in used)
    return circuit.add(ref, [net, ground], value)


def remember_source(schematic: str | Path, where: str, value: str, before: str | None = None) -> None:
    """`before` es lo que decía una fuente dibujada; None si la fuente es de una red."""
    chosen = _CHOSEN.setdefault(_key(schematic), {})
    if before is not None and where in chosen:
        before = chosen[where][1]
    chosen[where] = (value, before)


def said_once(done: list[str]) -> list[str]:
    """Cada red una vez, con lo último que se le puso."""
    return list({line.split(": ")[0]: line for line in done}.values())


def apply_chosen(circuit: Circuit, schematic: str | Path) -> list[str]:
    """Pone las señales que eligió la IA para este esquema y dice cuáles. Si la persona dibujó
    después su propia fuente, o cambió la suya, manda lo dibujado."""
    done: list[str] = []
    for where, (value, before) in _CHOSEN.get(_key(schematic), {}).items():
        if before is not None:
            part = next((p for p in circuit.parts if p.ref == where), None)
            if part is None or part.rest != before:
                continue
            part.rest = value
        else:
            drawn = any(p.kind == "v" and where in p.nodes and
                        not p.ref.startswith(ADDED) for p in circuit.parts)
            if drawn or where not in circuit.nets():
                continue
            put_source(circuit, where, value)
        done.append(f"{_leaf(where)}: {_words(value)}")
    return done
