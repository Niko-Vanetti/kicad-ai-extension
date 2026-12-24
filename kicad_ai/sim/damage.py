# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Piezas que se queman cuando reciben más de lo que aguantan.

- Integrados: la tensión de cada alimentación contra el máximo absoluto de su ficha
  (kicad_ai/fichas), que sale de la hoja de datos.
- Resistencias, LED y condensadores: su potencia, corriente o tensión nominal. Si el esquema no la
  dice, se toma la habitual del tamaño y el mensaje lo cuenta.

`static_faults` avisa mirando solo los nombres de las redes, sin simular. `Damage` vigila la
simulación viva: la pieza quemada deja de conducir y el ESP32 quemado deja de mover sus pines.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from ..fichas import Ficha, Rail, find, load, pin_name
from .circuit import Circuit, Part, spice_node
from .controls import SWITCH_MODEL, Level
from .stimulus import is_ground, supply_volts

# Yageo RC_L, potencia nominal a 70 °C por tamaño.
CHIP_W = {"0201": 0.05, "0402": 0.0625, "0603": 0.1, "0805": 0.125, "1206": 0.25, "1210": 0.5,
          "2010": 0.75, "2512": 1.0}
LEADED_W = 0.25                 # la resistencia de patas más común
LED_A = 0.030                   # Kingbright WP7113 y la mayoría de los LED de 3 y 5 mm
# Criterio propio: por encima del límite se estropea poco a poco; a partir de aquí se quema ya.
BURN_W, BURN_A, BURN_CAP = 2.0, 1.5, 1.2
REVERSE_V = 1.5                 # un electrolítico al revés
TAU_SCREENS = 1 / 20            # lo que tarda en calentarse, en pantallas de señal

_LED = re.compile(r"^(?:LED|IR\d|WS28)", re.I)
_WATTS = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?|\d+/\d+)\s*(m?)W\b", re.I)
_VOLTS = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*V\b", re.I)
_GROUND_PIN = re.compile(r"^(?:[ADP]?GND|VSS|EP|PAD)", re.I)


def say(value: float, unit: str) -> str:
    """12 V, 3,6 V, 450 mA."""
    if unit != "V" and abs(value) < 1:
        value, unit = value * 1000, "m" + unit
    digits = 0 if abs(value) >= 100 else 1 if abs(value) >= 10 else 2
    return f"{value:.{digits}f}".rstrip("0").rstrip(".").replace(".", ",") + " " + unit \
        if digits else f"{value:.0f} {unit}"


@dataclass
class Fault:
    ref: str
    text: str
    burned: bool = True
    nets: list[str] = field(default_factory=list)
    source: str = ""
    limit: float = 0.0
    value: float = 0.0

    def to_dict(self) -> dict:
        return {"ref": self.ref, "text": self.text, "burned": self.burned}


# ------------------------------------------------------------------ integrados

@dataclass
class Feed:
    """Una alimentación de un integrado con su límite y las redes de sus dos lados."""
    ref: str
    ficha: Ficha
    rail: Rail
    net: str
    ground: str

    @property
    def source(self) -> str:
        return f"Hoja de datos de {self.ficha.name} ({self.ficha.maker}): {self.ficha.url}"

    def fault(self, volts: float) -> Fault | None:
        if volts <= self.rail.max_v * 1.001:
            return None
        doubt = "" if self.ficha.validated else " según una ficha tuya sin validar"
        return Fault(self.ref, f"{self.ref} se quemó: le llegan {say(volts, 'V')} y aguanta "
                               f"{say(self.rail.max_v, 'V')}{doubt}",
                     nets=[self.net], source=self.source, limit=self.rail.max_v, value=volts)


def feeds(components, fichas: list[Ficha] | None = None) -> list[Feed]:
    """Las alimentaciones de los integrados que tienen ficha. `components`: con `ref`, `value`,
    `part` y `pins` (cada pin, con `function` y `net`)."""
    fichas = load() if fichas is None else fichas
    out = []
    for c in components:
        if not re.match(r"(?:U|IC|A|MOD|VR|Q)\d", c.ref, re.I):
            continue
        ficha = find([c.part, c.value], fichas)
        if ficha is None:
            continue
        pins = [p for p in c.pins.values() if p.net and not p.net.startswith("unconnected-")]
        minus = next((p.net for p in pins if pin_name(p.function) in ("V-", "VEE")), "")
        ground = minus or next((p.net for p in pins if _GROUND_PIN.match(pin_name(p.function))
                                and "ADJ" not in p.function.upper()), "GND")
        seen = set()
        for rail in ficha.rails:
            for p in pins:
                if rail.has(p.function) and p.net not in seen and p.net != ground:
                    seen.add(p.net)
                    out.append(Feed(c.ref, ficha, rail, p.net, ground))
    return out


def without_ficha(components, fichas: list[Ficha] | None = None) -> list:
    """Los integrados con alimentación de los que no se sabe cuánta tensión aguantan."""
    fichas = load() if fichas is None else fichas
    return [c for c in components if re.match(r"(?:U|IC)\d", c.ref, re.I)
            and any(pin_name(p.function).startswith(("VDD", "VCC", "VIN", "3V3", "AVDD", "DVDD", "V+"))
                    for p in c.pins.values())
            and find([c.part, c.value], fichas) is None]


def static_faults(components, fichas: list[Ficha] | None = None) -> list[Fault]:
    """Lo que se quemaría al encender, por el nombre de las redes de alimentación."""
    out: dict[str, Fault] = {}
    for feed in feeds(components, fichas):
        plus = supply_volts(feed.net)
        minus = 0.0 if is_ground(feed.ground) else supply_volts(feed.ground)
        if plus is None or minus is None:
            continue
        fault = feed.fault(plus - minus)
        if fault and (feed.ref not in out or fault.value > out[feed.ref].value):
            fault.text = fault.text.replace("se quemó", "se quemaría")
            out[feed.ref] = fault
    return list(out.values())


# ------------------------------------------------------------------ piezas sueltas

def _number(text: str) -> float:
    if "/" in text:
        a, b = text.split("/")
        return float(a) / max(float(b), 1.0)
    return float(text.replace(",", "."))


def resistor_watts(component) -> tuple[float, bool]:
    """(potencia nominal, si lo dice el esquema)."""
    texts = [component.value, *(component.fields.get(k, "") for k in
                                ("Power", "Potencia", "Power Rating", "Wattage", "P"))]
    for text in texts:
        if m := _WATTS.search(text):
            return _number(m.group(1)) * (1e-3 if m.group(2) else 1), True
    if m := re.search(r"_(\d{4})_\d{4}Metric", component.footprint):
        return CHIP_W.get(m.group(1), LEADED_W), False
    return LEADED_W, False


def capacitor_volts(component) -> float | None:
    texts = [component.value, *(component.fields.get(k, "") for k in
                                ("Voltage", "Voltaje", "Tensión", "Voltage Rating", "V"))]
    return next((_number(m.group(1)) for t in texts if (m := _VOLTS.search(t))), None)


@dataclass
class Watch:
    """Una medida que se promedia: el calor no salta de golpe."""
    ref: str
    kind: str                       # volts | watts | amps | cap
    nodes: tuple[str, str]
    limit: float
    burn: float
    known: bool = True              # el límite sale del esquema o de una ficha
    feed: Feed | None = None
    ohms: float = 0.0
    polar: bool = False
    level: float = 0.0
    now: float = 0.0
    over: float | None = None       # desde cuándo está pasada

    def measure(self, values: dict[str, float]) -> float | None:
        a, b = (0.0 if n == "0" else values.get(f"v({n.lower()})") for n in self.nodes)
        if self.kind == "amps":
            now = values.get(f"i({self.ref.lower()})")
            return None if now is None else abs(now)
        if a is None or b is None:
            return None
        return (a - b) ** 2 / self.ohms if self.kind == "watts" else a - b

    def fault(self) -> Fault | None:
        x = self.level
        if x and 0.9 < self.now / x < 1.1:
            x = self.now                    # ya no cambia: se dice el valor exacto
        if self.feed:
            return self.feed.fault(x)
        guess = "" if self.known else " (lo normal; el esquema no lo dice)"
        if self.kind == "watts" and x > self.burn:
            return Fault(self.ref, f"{self.ref} se quemó: disipa {say(x, 'W')} y es de "
                                   f"{say(self.limit, 'W')}{guess}")
        if self.kind == "amps" and x > self.burn:
            return Fault(self.ref, f"{self.ref} se quemó: le pasan {say(x, 'A')} y aguanta "
                                   f"{say(self.limit, 'A')}{guess}. Ponle una resistencia en serie")
        if self.kind == "cap":
            if self.polar and x < -REVERSE_V:
                return Fault(self.ref, f"{self.ref} explotó: tiene la polaridad al revés "
                                       f"({say(-x, 'V')})")
            if self.limit and abs(x) > self.burn:
                return Fault(self.ref, f"{self.ref} explotó: tiene {say(abs(x), 'V')} y es de "
                                       f"{say(self.limit, 'V')}")
        return None


class Damage:
    """Vigila las piezas de un circuito en marcha y corta las que se queman."""

    def __init__(self, circuit: Circuit, components: dict, edge_s: float, window: float,
                 fichas: list[Ficha] | None = None) -> None:
        self.tau = window * TAU_SCREENS
        self.faults: dict[str, Fault] = {}
        self._last: float | None = None
        self.watches: list[Watch] = []
        self.fuses: dict[str, Level] = {}           # {fuente de ngspice: mando}
        for feed in feeds(components.values(), fichas):
            nodes = (spice_node(feed.net), spice_node(feed.ground))
            self.watches.append(Watch(feed.ref, "volts", nodes, feed.rail.max_v, feed.rail.max_v,
                                      feed=feed))
        highest = max([24.0] + [2 * abs(v) for net in circuit.nets()
                                if (v := supply_volts(net)) is not None])
        for part in list(circuit.parts):
            watch = self._passive(part, components.get(part.ref), highest)
            if watch:
                self.watches.append(watch)
                self._fuse(circuit, part, watch, edge_s)

    @staticmethod
    def _passive(part: Part, c, highest: float) -> Watch | None:
        from .panel import spice_number
        if c is None or part.component != part.ref or len(part.nodes) != 2:
            return None
        nodes = (part.nodes[0], part.nodes[1])
        if part.kind == "r":
            ohms = spice_number(part.rest)
            watts, known = resistor_watts(c)
            # Las que ni con el doble de la tensión del circuito se calientan no se vigilan.
            if not ohms or ohms <= 0 or highest ** 2 / ohms < BURN_W * watts:
                return None
            return Watch(part.ref, "watts", nodes, watts, BURN_W * watts, known, ohms=ohms)
        if part.kind == "d" and _LED.match(c.part):
            return Watch(part.ref, "amps", nodes, LED_A, BURN_A * LED_A, False)
        if part.kind == "c":
            volts, polar = capacitor_volts(c), "polarized" in c.part.lower()
            if volts or polar:
                plus = next((p.net for p in c.pins.values() if p.number == "1"), "")
                if polar and spice_node(plus) == nodes[1]:
                    nodes = (nodes[1], nodes[0])
                return Watch(part.ref, "cap", nodes, volts or 0.0, BURN_CAP * (volts or 0.0),
                             polar=polar)
        return None

    def _fuse(self, circuit: Circuit, part: Part, watch: Watch, edge_s: float) -> None:
        """Un interruptor cerrado en serie, que se abre al quemarse la pieza."""
        inner, control = f"{part.ref}_f_mando".lower(), f"{part.ref}_fc_mando".lower()
        outer = part.nodes[0]
        part.nodes = [inner, part.nodes[1]]
        watch.nodes = tuple(inner if n == outer else n for n in watch.nodes)
        if SWITCH_MODEL not in circuit.directives:
            circuit.directives.append(SWITCH_MODEL)
        name = f"{part.ref}_fus"
        circuit.parts += [Part(f"S{name}", [outer, inner, control, "0"], "kicad_ai_sw",
                               owner=name),
                          Part(f"V{name}", [control, "0"], "dc 0 external", owner=name)]
        self.fuses[f"v{name}".lower()] = Level(part.ref, 1.0, "fuse", edge_s=edge_s)

    def source(self, name: str, t: float) -> float | None:
        fuse = self.fuses.get(name)
        return fuse.at(t) if fuse else None

    def step(self, t: float, values: dict[str, float]) -> bool:
        """Un punto calculado. True si se acaba de quemar algo."""
        dt = t - self._last if self._last is not None else 0.0
        self._last = t
        weight = 1 - math.exp(-dt / self.tau) if dt > 0 else 0.0
        new = False
        for watch in self.watches:
            if watch.ref in self.faults:
                continue
            now = watch.measure(values)
            if now is None:
                continue
            watch.now = now
            watch.level += weight * (now - watch.level)
            fault = watch.fault()
            watch.over = None if fault is None else t if watch.over is None else watch.over
            # Un poco más tarde la media ya se asentó y el mensaje dice el valor de verdad.
            if fault and t - watch.over >= 3 * self.tau:
                self.faults[watch.ref] = fault
                new = True
                for fuse in self.fuses.values():
                    if fuse.ref == watch.ref:
                        fuse.set(t, {"value": 0.0})
        return new

    def burned(self, ref: str) -> bool:
        return ref in self.faults

    def events(self) -> list[dict]:
        return [f.to_dict() for f in self.faults.values()]
