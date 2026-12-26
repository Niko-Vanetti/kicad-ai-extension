# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Motores que se conectan a una bornera: con escobillas (dos cables) y brushless (tres fases).

Se describen con lo que dice su etiqueta: revoluciones y tensión, corriente de trabajo y corriente de bloqueo.
De ahí sale el modelo:

- Parado no hay fuerza contraelectromotriz, así que la corriente de bloqueo da la resistencia: R = V / Ib.
- A su velocidad, con su corriente de trabajo, el resto de la tensión es la contraelectromotriz: E = V - I·R.
- El par es proporcional a la corriente. A la velocidad de trabajo, el de la corriente de trabajo iguala a la carga.

La parte mecánica va dentro del mismo cálculo de ngspice, por unidad: la tensión del nodo «w» es la velocidad
(1 = la de trabajo) y un condensador hace de inercia. Así el motor frena, genera al soltarlo y pide su corriente de
arranque sin nada escrito aparte.

La inductancia y la inercia no vienen en la etiqueta: si no se dan, se usan constantes de tiempo corrientes en
motores pequeños (0,5 ms eléctrica y 80 ms mecánica) y se dice que están estimadas."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .circuit import Circuit
from .controls import Level

ELECTRIC_S = 0.5e-3
MECHANIC_S = 80e-3
SMOOTH_S = 10e-3            # constante eléctrica con la que un PWM ralentizado deja la corriente seguida, como el rápido
DRY = 0.3                   # parte de la carga que no depende de la velocidad (roce seco)
STILL = 0.02                # por debajo de esto, por unidad, el roce seco va aflojando
KINDS = ("dc", "bldc")
NAMES = {"dc": "con escobillas", "bldc": "brushless"}


class MotorError(ValueError):
    """Un motor con datos que no pueden ser, con el motivo."""


@dataclass
class Motor:
    """Un motor por su etiqueta. `load` es la carga: 1, la de su corriente de trabajo; 0, en vacío."""

    ref: str
    kind: str = "dc"
    volts: float = 6.0
    rpm: float = 200.0
    amps: float = 0.2
    stall: float = 1.5
    poles: int = 14                 # imanes del rotor, solo en brushless
    inductance: float | None = None
    inertia_s: float | None = None  # constante de tiempo mecánica
    load: float = 1.0
    name: str = ""
    nets: list[str] = field(default_factory=list)
    driven: int = 0                 # por un ESC: 1, o -1 si gira al revés por tener dos fases cambiadas
    slow_pwm: bool = False          # la mesa enseña el PWM más lento de lo que es: ver `_brushed`

    def __post_init__(self) -> None:
        self.kind = str(self.kind).lower()
        if self.kind not in KINDS:
            raise MotorError(f"{self.ref}: el motor es «dc» (con escobillas) o «bldc» (brushless).")
        for label, value in (("la tensión", self.volts), ("las revoluciones", self.rpm),
                             ("la corriente de trabajo", self.amps), ("la corriente de bloqueo", self.stall)):
            if not (isinstance(value, (int, float)) and math.isfinite(value) and value > 0):
                raise MotorError(f"{self.ref}: falta {label} o no es mayor que cero.")
        if self.stall <= self.amps:
            raise MotorError(f"{self.ref}: la corriente de bloqueo ({self.stall:g} A) tiene que ser mayor que la de "
                             f"trabajo ({self.amps:g} A). Bloqueado es cuando más pide.")
        if self.kind == "bldc" and (self.poles < 2 or self.poles % 2):
            raise MotorError(f"{self.ref}: los polos de un brushless van de dos en dos.")
        self.load = max(0.0, float(self.load))

    # ---- lo que sale de la etiqueta ----
    @property
    def ohms(self) -> float:
        """Entre dos de sus cables."""
        return self.volts / self.stall

    @property
    def emf(self) -> float:
        """La contraelectromotriz entre dos cables a la velocidad de trabajo."""
        return self.volts - self.amps * self.ohms

    @property
    def henries(self) -> float:
        return self.inductance or self.ohms * ELECTRIC_S

    @property
    def torque(self) -> float:
        """Par con su corriente de trabajo, en N·m."""
        return self.emf * self.amps / (self.rpm * 2 * math.pi / 60)

    @property
    def farads(self) -> float:
        """La inercia por unidad: con ella el arranque dura su constante de tiempo."""
        return (self.inertia_s or MECHANIC_S) * self.emf / (self.amps * self.ohms)

    @property
    def terminals(self) -> int:
        return 2 if self.kind == "dc" else 3

    def node(self, what: str) -> str:
        return f"{self.ref}_{what}".lower()

    # ---- en el circuito ----
    def add_to(self, circuit: Circuit, nets: list[str] | None = None) -> dict[str, Level]:
        """Lo pone entre `nets`. Devuelve sus mandos: {fuente de ngspice: mando}."""
        nets = list(nets or self.nets)
        if len(nets) != self.terminals:
            raise MotorError(f"{self.ref}: un motor {NAMES[self.kind]} lleva {self.terminals} cables y hay "
                             f"{len(nets)} conectados.")
        self.nets = nets
        return self._shaft(circuit, self._brushed(circuit, nets) if self.kind == "dc" else self._brushless(circuit, nets))

    def driven_from(self, circuit: Circuit, plus: str, minus: str) -> dict[str, Level]:
        """Un brushless con su ESC: visto desde la batería es un motor de escobillas (ver esc.py). El diodo es el de los
        MOSFET: al soltar el acelerador gira por inercia, sin devolver corriente."""
        a = self.node("libre")
        circuit.directives.append(f".model {self.node('d')} D(IS=1e-9 N=0.05 RS=1m)")
        circuit.add(f"D{self.ref}_l", [plus, a], self.node("d"), owner=self.ref)
        circuit.add(f"R{self.ref}_l", [a, minus], "1Meg", owner=self.ref)
        self.slow_pwm = False
        return self._shaft(circuit, self._brushed(circuit, [a, minus]))

    def _shaft(self, circuit: Circuit, push: str) -> dict[str, Level]:
        ref, w = self.ref, self.node("w")
        load, lock = self.node("carga"), self.node("freno")
        circuit.directives.append(f".ic v({w})=0")      # empieza parado
        circuit.add(f"C{ref}_w", [w, "0"], f"{self.farads:.6g} ic=0", owner=ref)
        circuit.add(f"R{ref}_w", [w, "0"], "1e6", owner=ref)
        # El par del motor empuja; el roce seco, el que crece con la velocidad y el freno se oponen.
        circuit.add(f"B{ref}_t", ["0", w],
                    f"I={push}-V({load})*({DRY:g}*tanh(V({w})/{STILL:g})+{1 - DRY:g}*V({w}))-5000*V({lock})*V({w})",
                    owner=ref)
        out = {}
        for control, start in ((load, self.load), (lock, 0.0)):
            circuit.add(f"V{control}", [control, "0"], "dc 0 external", owner=ref)
            out[f"v{control}"] = Level(self.ref, max(start, 1.0), "motor", value=start, edge_s=1e-3,
                                       label="load" if control == load else "lock")
        return out

    def _brushed(self, circuit: Circuit, nets: list[str]) -> str:
        ref, w = self.ref, self.node("w")
        a, b, c = (self.node(x) for x in "abc")
        circuit.add(f"R{ref}_a", [nets[0], a], f"{self.ohms:.6g}", owner=ref)
        if self.slow_pwm:
            # A 20 kHz la inductancia mantiene la corriente entre pulso y pulso. Con el mismo PWM enseñado a 125 Hz se
            # cortaría y el motor giraría de más, así que esa parte de la bobina crece mientras haga falta.
            more, on = self.node("d"), self.node("seguida")
            circuit.add(f"L{ref}_a", [a, more], f"{self.henries:.6g}", owner=ref)
            circuit.add(f"L{ref}_m", [more, b], f"{self.ohms * SMOOTH_S:.6g}", owner=ref)
            circuit.add(f"V{on}", [on, "0"], "dc 0 external", owner=ref)
            circuit.directives.append(f".model {self.node('sw')} SW(VT=0.5 VH=0.1 RON=1m ROFF={300 * self.ohms:.6g})")
            circuit.add(f"S{ref}_m", [more, b, on, "0"], self.node("sw"), owner=ref)
        else:
            circuit.add(f"L{ref}_a", [a, b], f"{self.henries:.6g}", owner=ref)
        circuit.add(f"V{ref}_i", [b, c], "dc 0", owner=ref)
        circuit.add(f"E{ref}_e", [c, nets[1], w, "0"], f"{self.emf:.6g}", owner=ref)
        return f"I(V{ref}_i)/{self.amps:.6g}"

    def _brushless(self, circuit: Circuit, nets: list[str]) -> str:
        """Tres fases en estrella con contraelectromotriz senoidal. El giro sale de las corrientes."""
        ref, w, star = self.ref, self.node("w"), self.node("n")
        angle = self.node("ang")
        # Una vuelta eléctrica por cada pareja de polos.
        speed = self.rpm * 2 * math.pi / 60 * self.poles / 2
        circuit.add(f"C{ref}_g", [angle, "0"], "1 ic=0", owner=ref)
        circuit.add(f"R{ref}_g", [angle, "0"], "1e9", owner=ref)
        circuit.add(f"B{ref}_g", ["0", angle], f"I={speed:.8g}*V({w})", owner=ref)
        circuit.add(f"R{ref}_n", [star, "0"], "10Meg", owner=ref)
        peak, push = self.emf / math.sqrt(3), []
        for k, net in enumerate(nets):
            a, b, c = (self.node(f"{x}{k + 1}") for x in "abc")
            wave = f"sin(V({angle})-{2 * math.pi * k / 3:.9g})"
            circuit.add(f"R{ref}_{k + 1}", [net, a], f"{self.ohms / 2:.6g}", owner=ref)
            circuit.add(f"L{ref}_{k + 1}", [a, b], f"{self.henries / 2:.6g}", owner=ref)
            circuit.add(f"V{ref}_i{k + 1}", [b, c], "dc 0", owner=ref)
            circuit.add(f"B{ref}_e{k + 1}", [c, star], f"V={peak:.6g}*V({w})*{wave}", owner=ref)
            push.append(f"I(V{ref}_i{k + 1})*{wave}")
        # Potencia: e·i de las tres fases = par · velocidad.
        return f"({'+'.join(push)})*{peak / (self.emf * self.amps):.6g}"

    # ---- lo que se lee ----
    def read(self, values: dict[str, float]) -> dict:
        """rpm, amperios y voltios de un punto calculado."""
        speed = values.get(f"v({self.node('w')})", 0.0)
        if self.driven:
            return {"rpm": speed * self.rpm * self.driven, "amps": values.get(f"i(v{self.ref}_i)".lower(), 0.0),
                    "volts": values.get(f"v({self.node('libre')})", 0.0)}
        coil = [values.get(f"i(v{self.ref}_i{k})".lower(), 0.0) for k in (("",) if self.kind == "dc" else (1, 2, 3))]
        volts = [values.get(f"v({n.lower()})", 0.0) for n in self.nets]
        return {"rpm": speed * self.rpm,
                "amps": coil[0] if self.kind == "dc" else max(map(abs, coil)),
                "volts": volts[0] - volts[1] if self.kind == "dc" else max(volts) - min(volts)}

    def to_dict(self) -> dict:
        out = {"ref": self.ref, "name": self.name, "kind": self.kind, "volts": self.volts, "rpm": self.rpm,
               "amps": self.amps, "stall": self.stall, "load": self.load}
        if self.kind == "bldc":
            out["poles"] = self.poles
        for key in ("inductance", "inertia_s"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        return out

    @property
    def guessed(self) -> list[str]:
        return [text for value, text in ((self.inductance, "la inductancia"), (self.inertia_s, "la inercia")) if not value]
