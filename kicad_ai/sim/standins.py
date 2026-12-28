# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Piezas sin modelo de simulación: un modelo sencillo si son corrientes, o fuera del cálculo.

Una pieza sin modelo no impide simular el resto. Un regulador lineal, un LED, un fusible o una
protección ESD hacen siempre lo mismo y se ponen con un modelo genérico. Un chip cuyo
funcionamiento no se sabe no se inventa: se quita, y se dice. El esquemático no se toca.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..fichas import pin_name
from .circuit import Circuit, spice_node
from .stimulus import is_ground, supply_volts
from .values import quantity

DROP_LIBS = ("connector", "mountinghole", "mechanical", "testpoint", "graphic", "fiducial")
_ESP32 = re.compile(r"ESP32", re.I)
_IN = {"VI", "VIN", "IN", "INPUT", "V+IN"}
_OUT = {"VO", "VOUT", "OUT", "OUTPUT", "V+OUT"}
_GND = {"GND", "GND/ADJ", "ADJ/GND", "VSS"}
_ADJ = {"ADJ", "ADJ/GND", "GND/ADJ"}
_ON = {"EN", "CE", "ON", "ENABLE", "~{SHDN}", "~{SHUTDOWN}"}
_OTHER_REG = {"SW", "LX", "PH", "BST", "BOOT", "FB", "VFB"}
_VOLTS = re.compile(r"(?<![\d.,])(\d{1,2}(?:[.,]\d{1,2})?)\s*V(?![A-Za-z])", re.I)
_AMPS = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(m?)A\b")

# El regulador solo entrega corriente, así no pelea con otra fuente en la misma red.
_LDO = """.subckt {name} in out gnd en
Rin in gnd 1Meg
Ren en gnd 100Meg
Bout {a} {b} I={{v(en,gnd)*{s} > 0.8 ? min({amps:g}, max(0, (min({volts:g}, {s}*v(in,gnd)-{drop:g})-{s}*v(out,gnd))*20)) : 0}}
.ends {name}"""


@dataclass
class StandIns:
    """Lo que se puso y lo que se quitó, dicho para la persona."""
    simple: list[str] = field(default_factory=list)
    out: list[str] = field(default_factory=list)        # referencias que no se simulan
    names: dict[str, str] = field(default_factory=dict)
    mcus: list[str] = field(default_factory=list)       # los ESP32: los mueve su programa, en la simulación viva

    def lines(self) -> list[str]:
        """Primero lo que falta: es lo que cambia cómo se leen los resultados."""
        if not self.out:
            return list(self.simple)
        said = [f"{r} ({self.names[r]})" if self.names.get(r) else r for r in self.out[:4]]
        more = f" y {len(self.out) - 4} más" if len(self.out) > 4 else ""
        return [f"fuera, por no tener modelo, {', '.join(said)}{more}", *self.simple]


def empty_refs(circuit: Circuit) -> set[str]:
    """Las piezas que KiCad exporta sin modelo: «U8 __U8»."""
    return {p.ref for p in circuit.parts if p.to_line() == f"{p.ref} __{p.ref}"}


def _words(c) -> str:
    return " ".join((c.part, c.value, c.fields.get("Description", ""), c.fields.get("ki_keywords", "")))


def _by_name(c) -> dict[str, list[str]]:
    """{nombre del pin: redes distintas}, sin los pines al aire."""
    out: dict[str, list[str]] = {}
    for p in c.pins.values():
        nets = out.setdefault(pin_name(p.function) or p.number, [])
        if p.net and not p.net.startswith("unconnected-") and spice_node(p.net) not in nets:
            nets.append(spice_node(p.net))
    return out


def _first(pins: dict[str, list[str]], names) -> str | None:
    return next((nets[0] for name, nets in pins.items() if name in names and nets), None)


def _set_volts(c, out_net: str) -> float | None:
    """Tensión fija de un regulador: por su nombre, su descripción o la red que alimenta."""
    for name in (c.value, c.part):
        if m := re.search(r"(?:78|79)[LMTS]?(05|06|08|09|10|12|15|18|24)(?!\d)", name, re.I):
            return float(m[1])
        if m := re.search(r"[-_](\d[.,]\d{1,2})(?!\d)", name):      # AMS1117-3.3
            return float(m[1].replace(",", "."))
    if m := _VOLTS.search(c.fields.get("Description", "")):
        if re.search(r"fixed", c.fields.get("Description", ""), re.I):
            return float(m[1].replace(",", "."))
    volts = supply_volts(out_net)
    return abs(volts) if volts else None


def _regulator(circuit: Circuit, c, pins: dict[str, list[str]]) -> str | None:
    """Regulador lineal: la tensión que promete menos la caída, y nunca más de su corriente."""
    text = _words(c)
    into, out = _first(pins, _IN), _first(pins, _OUT)
    if not into or not out or into == out or _OTHER_REG & set(pins) or \
            c.lib.lower().startswith(("regulator_switching", "converter")) or \
            re.search(r"switching|buck|boost|step[- ]?(?:down|up)", text, re.I):
        return None
    if not (c.lib.lower().startswith("regulator") or re.search(r"\bLDO\b|regulator|dropout|1117|LM317", text, re.I)):
        return None
    adjust = _first(pins, _ADJ)
    volts = _set_volts(c, out)
    ground = _first(pins, _GND) or adjust
    if adjust and not is_ground(adjust) and re.search(r"1117|317|1085|1086", text):
        volts, ground = 1.25, adjust            # mantiene 1,25 V entre la salida y ADJ
    if not volts or not ground:
        return None
    negative = bool(re.search(r"negative|79[LM]?\d\d", text, re.I)) or (supply_volts(out) or 0) < 0
    drop = 1.1 if "1117" in text else 0.3 if re.search(r"low[- ]?drop|LDO", text, re.I) else 1.7
    m = _AMPS.search(c.fields.get("Description", ""))
    amps = float(m[1].replace(",", ".")) * (1e-3 if m[2] else 1) if m else 1.0
    name = f"kicad_ai_reg_{c.ref}".lower()
    circuit.directives += _LDO.format(name=name, volts=volts, drop=drop, amps=amps, s="-1" if negative else "1",
                                      a="out" if negative else "in", b="in" if negative else "out").splitlines()
    circuit.add(f"X{c.ref}", [into, out, ground, _first(pins, _ON) or into], name, owner=c.ref)
    return f"{c.ref} regulador ideal de {volts:g} V".replace(".", ",")


def _esd(circuit: Circuit, c, pins: dict[str, list[str]]) -> str | None:
    """Protección ESD de líneas de datos: diodos a tierra y a su alimentación."""
    if not re.search(r"\bESD\b|\bTVS\b", _words(c), re.I) or c.lib.lower().startswith("device"):
        return None
    ground = next((nets[0] for nets in pins.values() for n in nets if is_ground(n)), None)
    lines = {name: nets for name, nets in pins.items() if re.match(r"(?:I/?O|D|CH|LINE)[\d+-]", name) and nets}
    if not ground or not lines:
        return None
    supply = _first(pins, {"VBUS", "VCC", "VP", "VDD", "V+"})
    model = f"kicad_ai_esd_{c.ref}".lower()
    circuit.directives.append(f".model {model} D(IS=1e-14 RS=0.5 CJO=1p)")
    for i, nets in enumerate(lines.values(), 1):
        for j, other in enumerate(nets[1:], 1):         # la línea entra por una pata y sale por otra
            circuit.add(f"R{c.ref}_{i}_{j}", [nets[0], other], "10m", owner=c.ref)
        circuit.add(f"D{c.ref}_{i}a", [ground, nets[0]], model, owner=c.ref)
        if supply:
            circuit.add(f"D{c.ref}_{i}b", [nets[0], supply], model, owner=c.ref)
    return f"{c.ref} protección ESD como diodos"


def _transistor(circuit: Circuit, c, pins: dict[str, list[str]]) -> str | None:
    text, model = _words(c), f"kicad_ai_{c.ref}".lower()
    p_type = bool(re.search(r"\bP-?(?:Ch|MOS|FET)|\bPNP\b", text, re.I))
    if not p_type and not re.search(r"\bN-?(?:Ch|MOS|FET)|\bNPN\b", text, re.I):
        return None
    if {"B", "C", "E"} == set(pins):
        order, kind = "CBE", "PNP" if p_type else "NPN"
        circuit.directives.append(f".model {model} {kind}(IS=1e-14 BF=150 VAF=100 RB=10 CJE=10p CJC=5p TF=0.5n)")
    elif {"G", "D", "S"} == set(pins) and "deplet" not in text.lower():
        order, kind = "DGS", "PCHAN" if p_type else "NCHAN"
        circuit.directives.append(f".model {model} VDMOS {kind}(VTO={'-' if p_type else ''}1.5 KP=20 RD=30m RS=5m RG=5 "
                                  "CGS=500p CGDMIN=40p CGDMAX=200p CJO=100p IS=1e-12)")
    else:
        return None
    if not all(pins[k] for k in order):
        return None
    circuit.add(f"{'Q' if order == 'CBE' else 'M'}{c.ref}", [pins[k][0] for k in order], model, owner=c.ref)
    return f"{c.ref} transistor genérico"


def _diode_model(c) -> tuple[str, str] | None:
    """(parámetros, cómo se llama) de un diodo según su símbolo; None si no se sabe qué tensión corta."""
    text = _words(c)
    if re.search(r"\bLED\b|light emitting", text, re.I) or c.part.upper().startswith("LED"):
        blue = re.search(r"blue|white|azul|blanc", text, re.I)
        return ("IS=1e-27 N=2 RS=5" if blue else "IS=1e-18 N=2 RS=5"), "LED genérico"
    if re.search(r"zener|\bTVS\b", text, re.I):
        m = re.search(r"SM[ABCF]J?(\d+(?:\.\d+)?)", c.value, re.I)
        volts = float(m[1]) * 1.15 if m else None
        if volts is None and (m := re.search(r"(\d{1,2})V(\d?)", c.value, re.I)):
            volts = float(f"{m[1]}.{m[2] or 0}")
        return (f"IS=1e-14 RS=1 BV={volts:g} IBV=1m", f"zener de {volts:g} V".replace(".", ",")) if volts else None
    if re.search(r"schottky", text, re.I):
        return "IS=1e-8 N=1.05 RS=50m", "Schottky genérico"
    return "IS=4e-9 N=1.9 RS=0.5 CJO=4p", "diodo genérico"


def _diode(circuit: Circuit, c, pins: dict[str, list[str]]) -> str | None:
    if set(pins) != {"A", "K"} or not (pins["A"] and pins["K"]):
        return None
    found = _diode_model(c)
    if found is None:
        return None
    model = f"kicad_ai_{c.ref}".lower()
    circuit.directives.append(f".model {model} D({found[0]})")
    # Con su propia referencia, si empieza por D, se sigue vigilando si se quema.
    ref = c.ref if c.ref[0] in "Dd" else f"D{c.ref}"
    circuit.add(ref, [pins["A"][0], pins["K"][0]], model, owner=c.ref)
    return f"{c.ref} {found[1]}"


def _passive(circuit: Circuit, c, pins: dict[str, list[str]]) -> str | None:
    """Lo que solo tiene dos o tres patas: fusibles, ferritas, puentes, pilas y potenciómetros."""
    text = f"{c.lib} {c.part}"
    nets = [spice_node(p.net) for _n, p in sorted(c.pins.items()) if p.net]
    value = quantity(c.value)
    if re.search(r"potentiometer|R_Trim|R_Variable", text, re.I) and len(nets) == 3 and value:
        circuit.add(f"R{c.ref}_a", [nets[0], nets[1]], f"{value / 2:g}", owner=c.ref)
        circuit.add(f"R{c.ref}_b", [nets[1], nets[2]], f"{value / 2:g}", owner=c.ref)
        return f"{c.ref} a la mitad"
    if len(nets) != 2:
        return None
    if re.search(r"fuse|ferrite", text, re.I):
        circuit.add(f"R{c.ref}_s", nets, "50m", owner=c.ref)
        return f"{c.ref} como un cable"
    if re.search(r"jumper", text, re.I):
        if re.search(r"bridged|_NC|closed", text, re.I):
            circuit.add(f"R{c.ref}_s", nets, "10m", owner=c.ref)
            return f"{c.ref} cerrado"
        return f"{c.ref} abierto"
    if re.search(r"thermistor|photores|LDR", text, re.I) and value:
        circuit.add(f"R{c.ref}_s", nets, f"{value:g}", owner=c.ref)
        return f"{c.ref} con su valor nominal"
    if re.search(r"battery", text, re.I):
        m = _VOLTS.search(c.value.replace("_", " "))
        plus, minus = _first(pins, {"+"}) or nets[0], _first(pins, {"-"}) or nets[1]
        volts = float(m[1].replace(",", ".")) if m else abs(supply_volts(plus) or 3.7)
        circuit.add(f"V{c.ref}", [plus, minus], f"DC {volts:g}", owner=c.ref)
        return f"{c.ref} de {volts:g} V".replace(".", ",")
    return None


def _undefined(circuit: Circuit) -> list:
    """Semiconductores que citan un modelo que nadie escribió: KiCad pone ahí el valor de la pieza."""
    known = set()
    for line in circuit.directives:
        words = line.split()
        if words and words[0].lower() in (".include", ".inc", ".lib"):
            return []                           # puede venir en ese archivo
        if words and words[0].lower() in (".model", ".subckt") and len(words) > 1:
            known.add(words[1].lower())
    return [p for p in circuit.parts if p.kind in "dqmj" and p.template is None and not p.owner and
            known.isdisjoint(p.to_line().lower().split()[1:])]


def fill_missing(circuit: Circuit, components: dict, skip: set[str] = frozenset()) -> StandIns:
    """Deja `circuit` listo para ngspice aunque haya piezas sin modelo. `skip`: las que ya entendió otro."""
    done = StandIns()
    lost = [(p, components.get(p.ref)) for p in circuit.parts if p.ref in empty_refs(circuit) - skip]
    lost += [(p, c) for p in _undefined(circuit) if all(p is not q for q, _ in lost)
             and (c := components.get(p.ref) or components.get(p.ref[1:]))]     # LED1 sale como «DLED1»
    for part, c in lost:
        circuit.parts = [p for p in circuit.parts if p is not part]
        if c is None or c.lib.lower().startswith(DROP_LIBS):
            if c is None:
                done.out.append(part.ref)
            continue
        if _ESP32.search(f"{c.part} {c.value}"):
            done.mcus.append(c.ref)
            continue
        pins = _by_name(c)
        said = next((s for make in (_regulator, _esd, _transistor, _diode, _passive)
                     if (s := make(circuit, c, pins))), None)
        if said:
            done.simple.append(said)
        else:
            done.out.append(c.ref)
            done.names[c.ref] = c.value or c.part
    # Integrados y transistores primero: dicen más que un cristal.
    done.out.sort(key=lambda r: (r[0] not in "UQ", r[0], int(re.sub(r"\D", "", r) or 0)))
    if lost:                                    # lo que tocaba una pieza que ya no está queda al aire
        circuit.directives.append(".options rshunt=1e12")
    return done
