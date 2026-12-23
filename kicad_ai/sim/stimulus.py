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

from .circuit import Circuit, Part

SINE = "DC 0 AC 1 SIN(0 1 1k)"
PULSE = "DC 0 AC 1 PULSE(0 3.3 0 1u 1u 0.5m 1m)"

_EMPTY_WAVE = re.compile(r"^(?:dc\s+0?\s*)?(sin|pulse|exp|sffm|am|pwl)?\s*(?:\(\s*\))?\s*$", re.I)
_VOLTS = re.compile(r"^([+-]?)(\d+(?:\.\d+)?)V(\d*)(?![A-Za-z0-9])", re.I)
_NAMED = (("VBUS", 5.0), ("VUSB", 5.0), ("VDD", 3.3), ("VCC", 5.0))
_GROUND = re.compile(r"^(?:0|[ADP]?GND[AD]?|VSS)$", re.I)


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


def _fed_by_circuit(circuit: Circuit, net: str, volts: float, live: dict[str, float]) -> bool:
    """Si la red sale de otra ya alimentada (un regulador, un diodo o un transistor)."""
    for part, _ in circuit.pins_on(net):
        if part.kind in "xqmjdlbeghs":
            if any(abs(live[n]) >= abs(volts) and live[n] * volts > 0
                   for n in part.nodes if n != net and n in live):
                return True
    return False


def fill_stimulus(circuit: Circuit, also: list[str] = ()) -> list[str]:
    """Completa las fuentes vacías y alimenta las redes con nombre de tensión. `also` son redes
    que aún no están en el circuito porque solo llegan a un interruptor.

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
             if not is_ground(net) and (v := supply_volts(net)) is not None and net not in live]
    for net, volts in sorted(rails, key=lambda rail: -abs(rail[1])):
        if not _fed_by_circuit(circuit, net, volts, live):
            circuit.parts.append(Part(f"Vauto{len(done) + 1}", [net, ground], f"DC {volts:g}"))
            done.append(f"{_leaf(net)}: {_say(volts)}")
        live[net] = volts
    return done
