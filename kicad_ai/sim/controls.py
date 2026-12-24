# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo que la persona mueve con la simulación en marcha: generadores, tensiones e interruptores.

Cada mando es una fuente `external` de ngspice. Los cambios entran en el instante actual y con un
flanco corto, porque un salto instantáneo haría fallar el paso de tiempo.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .circuit import Circuit, Part, spice_node

SWITCH_REF = re.compile(r"(?:SW|S|BTN|PB|KEY)\d+", re.I)
RELAY_REF = re.compile(r"(?:K|RL|RLY|RY|REL)\d+", re.I)
SHAPES = ("sine", "triangle", "square")
_CALL = re.compile(r"(sin|pulse)\s*\(([^)]*)\)", re.I)
_DC = re.compile(r"^(?:dc\s*=?\s*)?([-+]?[\d.][\w.+-]*)\s*(?:ac\s+\S+(?:\s+\S+)?)?\s*$", re.I)
SWITCH_MODEL = ".model kicad_ai_sw SW(VT=0.5 VH=0.1 RON=10m ROFF=100Meg)"


def _numbers(text: str) -> list[float] | None:
    from .panel import spice_number
    out = [spice_number(word) for word in text.replace(",", " ").split()]
    return None if None in out else out


@dataclass
class Wave:
    """Un generador: forma, frecuencia, amplitud y nivel medio cambian sin saltos de fase."""

    ref: str
    shape: str
    offset: float
    amp: float
    freq: float
    duty: float = 0.5
    edge_s: float = 0.0
    since: float = 0.0
    phase: float = 0.0
    delay: float = 0.0
    kind = "wave"

    def at(self, t: float) -> float:
        t = max(t, self.delay)
        turn = (self.phase + (t - self.since) * self.freq) % 1.0
        if self.shape == "sine":
            unit = math.sin(2 * math.pi * turn)
        elif self.shape == "triangle":
            unit = 4 * abs((turn - 0.25) % 1.0 - 0.5) - 1
        else:
            rise = min(max(self.edge_s * self.freq, 1e-4), 0.1)
            if turn < rise:
                unit = 2 * turn / rise - 1
            elif turn < self.duty:
                unit = 1.0
            elif turn < self.duty + rise:
                unit = 1 - 2 * (turn - self.duty) / rise
            else:
                unit = -1.0
        return self.offset + self.amp * unit

    def set(self, t: float, change: dict) -> None:
        self.delay = min(self.delay, t)
        self.phase = (self.phase + (t - self.since) * self.freq) % 1.0
        self.since = t
        if change.get("shape") in SHAPES:
            self.shape = change["shape"]
        if "freq" in change and 0 < float(change["freq"]) < 1e12:
            self.freq = float(change["freq"])
        for name in ("amp", "offset"):
            if name in change and math.isfinite(float(change[name])):
                setattr(self, name, float(change[name]))

    def info(self) -> dict:
        return {"id": self.ref, "kind": self.kind, "shape": self.shape, "freq": self.freq,
                "amp": self.amp, "offset": self.offset, "label": self.ref}


@dataclass
class Level:
    """Una tensión continua, o el estado 0/1 de un interruptor."""

    ref: str
    nominal: float
    kind: str = "dc"
    edge_s: float = 0.0
    value: float = math.nan
    old: float = 0.0
    since: float = -math.inf
    label: str = ""
    momentary: bool = False          # pulsador: vuelve solo al soltarlo
    rest: float = 0.0                # cómo está dibujado: un pulsador que abre empieza en 1

    def __post_init__(self):
        if math.isnan(self.value):
            self.value = self.nominal

    def at(self, t: float) -> float:
        done = (t - self.since) / self.edge_s if self.edge_s > 0 else 1.0
        return self.value if done >= 1 else self.old + (self.value - self.old) * max(done, 0.0)

    def set(self, t: float, change: dict) -> None:
        self.old, self.since = self.at(t), t
        value = change.get("value")
        if value is None:                    # tocar el mando: encender o apagar
            value = 0.0 if self.value else self.nominal
        if not math.isfinite(float(value)):
            raise ValueError("Ese valor no es un número.")
        self.value = float(value)

    def info(self) -> dict:
        return {"id": self.ref, "kind": self.kind, "value": self.value, "nominal": self.nominal,
                "label": self.label or self.ref, "momentary": self.momentary,
                "rest": self.rest}


def take_source(part: Part) -> Wave | Level | None:
    """El mando de una fuente de tensión, o None si su forma no se sabe imitar (se deja igual)."""
    if part.kind != "v" or part.template is not None or len(part.nodes) < 2:
        return None
    m = _CALL.search(part.rest)
    if m:
        args = _numbers(m.group(2))
        if args is None:
            return None
        if m.group(1).lower() == "sin":
            args += [0.0] * (6 - len(args))
            offset, amp, freq, delay, damping, phase = args[:6]
            if freq <= 0 or damping:
                return None
            return Wave(part.ref, "sine", offset, amp, freq, phase=phase / 360,
                        since=delay, delay=delay)
        if len(args) < 7 or args[6] <= 0:
            return None
        low, high, delay, rise, fall, width, period = args[:7]
        if max(rise, fall) > 0.4 * period and width < 0.05 * period:
            return Wave(part.ref, "triangle", (low + high) / 2, (high - low) / 2, 1 / period,
                        phase=0.75, since=delay, delay=delay)
        return Wave(part.ref, "square", (low + high) / 2, (high - low) / 2, 1 / period,
                    duty=min(max((width + rise) / period, 0.001), 0.999),
                    since=delay, delay=delay)
    m = _DC.match(part.rest.strip())
    if m:
        number = _numbers(m.group(1))
        # Las alimentaciones que se pusieron para simular se llaman como su red.
        label = part.nodes[0].rsplit("/", 1)[-1] if part.ref.startswith(("Vauto", "Vsim")) else ""
        return Level(part.ref, number[0], label=label) if number else None
    return None


def _merge(pins: list[str], nets: dict[str, str]) -> list[str]:
    """Las redes distintas de los pines que son el mismo contacto."""
    return list(dict.fromkeys(spice_node(nets[p]) for p in pins if nets.get(p)))


@dataclass
class Contact:
    """Un contacto ya con sus redes: `com` va a `nc` en reposo y a `no` al accionarlo."""

    com: list[str]
    nc: list[str]
    no: list[str]


def _contacts(poles, nets: dict[str, str]) -> list[Contact]:
    return [Contact(_merge(p.com, nets), _merge(p.nc, nets), _merge(p.no, nets)) for p in poles]


def _wire(circuit: Circuit, ref: str, contacts: list[Contact], on: str, off: str,
          model: str) -> None:
    """Los interruptores de ngspice de cada contacto. `on` manda en los que cierran al accionar
    y `off` en los que abren."""
    count = 0
    for contact in contacts:
        for side, control in ((contact.no, on), (contact.nc, off)):
            if contact.com and side:
                count += 1
                circuit.parts.append(Part(f"S{ref}" + (f"_{count}" if count > 1 else ""),
                                          [contact.com[0], side[0], control, "0"], model,
                                          owner=ref))
        for tied in (contact.com, contact.nc, contact.no):
            for other in tied[1:]:          # dos patas del mismo contacto
                count += 1
                circuit.parts.append(Part(f"R{ref}_{count}", [tied[0], other], "10m", owner=ref))


@dataclass
class Switch:
    """Interruptor o pulsador. Los contactos salen del dibujo del símbolo; si no se entiende,
    con dos pines es un contacto y con tres un conmutador con el común en el 2."""

    ref: str
    nets: list[str]
    label: str = ""
    part: str = ""                   # nombre del símbolo: SW_Push, SW_SPST...
    contacts: list[Contact] = field(default_factory=list)

    @classmethod
    def from_component(cls, component, units: dict | None = None) -> "Switch":
        pins = sorted(component.pins.values(), key=lambda p: (len(p.number), p.number))
        nets = {p.number: p.net for p in pins}
        poles = [pole for _unit, d in sorted((units or {}).items()) for pole in d.poles]
        if not poles and len(pins) not in (2, 3):
            from .panel import PanelSimError
            raise PanelSimError(f"No sé qué pines une {component.ref} ({component.part}), de "
                                f"{len(pins)} pines. Cámbialo por un pulsador, un interruptor o un "
                                "conmutador de la biblioteca Switch.")
        return cls(component.ref, [p.net for p in pins], component.value,
                   part=component.part, contacts=_contacts(poles, nets))

    def add_to(self, circuit: Circuit, live: bool) -> Level:
        """Añade el contacto al circuito en reposo, como está dibujado. El mando de uno que solo
        abre (pulsador normalmente cerrado) vale 1 mientras conduce."""
        push = bool(re.search(r"push|button|tact", self.part, re.I))
        contacts = self.contacts
        if contacts:
            closed = not any(c.no for c in contacts)
        else:
            closed = bool(re.search(r"push_open|opener|_nc$", self.part, re.I))
            nets = [spice_node(n) for n in self.nets]
            contacts = [Contact([nets[1]], [nets[0]], [nets[2]]) if len(nets) == 3 else
                        Contact([nets[0]], [nets[1]] if closed else [], [] if closed else [nets[1]])]
        rest = 1.0 if closed else 0.0
        state = Level(self.ref, 1.0, "switch", value=rest, momentary=push, rest=rest)
        control = f"{self.ref}_mando".lower()
        if SWITCH_MODEL not in circuit.directives:
            circuit.directives.append(SWITCH_MODEL)
        circuit.parts.append(Part(f"V{self.ref}", [control, "0"],
                                  "dc 0 external" if live else f"dc {rest:g}", owner=self.ref))
        on = off = control
        if not closed and any(c.nc for c in contacts):
            off = control + "_n"
            circuit.parts.append(Part(f"B{self.ref}", [off, "0"], f"V=1-V({control})",
                                      owner=self.ref))
        _wire(circuit, self.ref, contacts, on, off, "kicad_ai_sw")
        return state


COIL_W = 0.36                       # bobina típica de un relé de placa
_COIL_V = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*V(?:DC)?\b", re.I)


@dataclass
class Relay:
    """Un relé: la bobina es una resistencia y sus contactos cambian con la tensión que le llega.

    Cierra al 70 % de la tensión nominal y suelta al 10 %, como piden las hojas de datos de los
    relés de placa. No se simulan ni la inductancia ni los milisegundos que tarda en moverse."""

    ref: str
    coil: tuple[str, str]
    contacts: list[Contact]
    volts: float = 5.0
    label: str = ""

    @classmethod
    def from_component(cls, component, units: dict | None = None) -> "Relay":
        from .panel import PanelSimError
        coil = [e for d in (units or {}).values() for e in d.coil]
        poles = [p for _unit, d in sorted((units or {}).items()) for p in d.poles]
        if len(coil) != 2 or not poles or "latching" in component.part.lower():
            raise PanelSimError(f"No sé simular el relé {component.ref} ({component.part}). Usa uno "
                                "de una bobina sin enclavamiento, como Relay:Relay_SPDT.")
        nets = {p.number: p.net for p in component.pins.values()}
        ends = [(_merge(e, nets) or ["0"])[0] for e in coil]
        return cls(component.ref, (ends[0], ends[1]), _contacts(poles, nets),
                   cls.rated(component, ends), component.value)

    @staticmethod
    def rated(component, ends: list[str]) -> float:
        """La tensión de la bobina: la que diga el valor o el símbolo; si no, la de su red."""
        from .stimulus import supply_volts
        for text in (component.value, component.part):
            if m := _COIL_V.search(text.replace("_", " ").replace("-", " ")):
                return float(m.group(1))
        return next((abs(v) for net in ends if (v := supply_volts(net))), 5.0)

    @property
    def control(self) -> str:
        return f"{self.ref}_mando".lower()

    def add_to(self, circuit: Circuit) -> None:
        a, b = self.coil
        middle, half = 0.4 * self.volts, 0.3 * self.volts
        model = f"kicad_ai_{self.ref}".lower()
        circuit.directives.append(f".model {model} SW(VT={middle:g} VH={half:g} RON=10m ROFF=100Meg)")
        circuit.parts.append(Part(f"R{self.ref}", [a, b], f"{self.volts ** 2 / COIL_W:.4g}",
                                  owner=self.ref))
        circuit.parts.append(Part(f"B{self.ref}", [self.control, "0"], f"V=abs(V({a},{b}))",
                                  owner=self.ref))
        off = self.control
        if any(c.nc for c in self.contacts):
            off = self.control + "_n"
            circuit.parts.append(Part(f"B{self.ref}n", [off, "0"],
                                      f"V={2 * middle:g}-V({self.control})", owner=self.ref))
        _wire(circuit, self.ref, self.contacts, self.control, off, model)

    def pulled(self, volts: float, before: bool) -> bool:
        """Si la bobina tiene la palanca atraída."""
        return volts > (0.1 if before else 0.7) * self.volts


def _with_edges(rest: str, edge_s: float) -> str:
    """Un PULSE sin flancos toma el paso de impresión, que aquí es enorme: se escriben."""
    m = _CALL.search(rest)
    args = _numbers(m.group(2)) if m and m.group(1).lower() == "pulse" else None
    if not args or len(args) < 2:
        return rest
    args += [0.0] * (5 - len(args))
    args[3], args[4] = args[3] or edge_s, args[4] or edge_s
    return rest[:m.start()] + "PULSE(" + " ".join(f"{a:.9g}" for a in args) + ")" + rest[m.end():]


def take_controls(circuit: Circuit, switches: list[Switch], edge_s: float
                  ) -> dict[str, Wave | Level]:
    """Convierte las fuentes en mandos. Devuelve {nombre de la fuente en ngspice: mando}."""
    out: dict[str, Wave | Level] = {}
    for part in circuit.parts:
        control = take_source(part)
        if control is not None:
            control.edge_s = edge_s
            part.rest = "dc 0 external"     # ngspice suma el valor dc al que da el mando
            out[part.ref.lower()] = control
        elif part.kind in "vi" and part.template is None:
            part.rest = _with_edges(part.rest, edge_s)
    for switch in switches:
        state = switch.add_to(circuit, live=True)
        state.edge_s = edge_s
        out[f"v{switch.ref}".lower()] = state
    return out
