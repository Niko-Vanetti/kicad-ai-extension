# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""ESC: lo que va entre la batería y un motor brushless. De uno o de cuatro motores (4 en 1).

Un brushless tiene tres cables y no gira con una batería: hay que ir cambiando la corriente de fase según gira. Eso lo
hace el ESC, y desde fuera el conjunto se porta como un motor de escobillas al que le llega «acelerador × batería»: la
batería entrega acelerador × corriente del motor. Así se calcula, sin las conmutaciones, que son miles por segundo.

La orden es la de siempre: un pulso de 1000 µs (parado) a 2000 µs (a tope), o el mismo ocho veces más corto (OneShot125).
Se mide en el propio cable, así que cuenta lo que sale de la placa de verdad. Como en uno real, no arranca hasta ver un
rato el acelerador abajo, y si la señal se va, para. DShot es digital y va por otro periférico: no se simula."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .circuit import Circuit
from .motor import Motor

LOW_US, HIGH_US = 1000.0, 2000.0
IDLE_US = 1050.0            # por debajo, parado
ARM_S = 0.5                 # acelerador abajo antes de aceptar órdenes
LOST_S = 0.25               # sin pulsos este rato, para
RAMP_S = 0.02
MIN_VOLTS = 3.0             # por debajo no enciende
HIGH_V, LOW_V = 1.6, 0.9    # umbrales de su entrada, de lógica de 3,3 V
INPUT_OHM = 100e3
PHASES = "ABC"


class EscError(ValueError):
    """Un ESC con datos que no pueden ser, con el motivo."""


@dataclass
class Channel:
    """La salida de un motor: su señal, si está armado y cuánto acelera."""

    number: int
    motor: Motor | None = None
    gas: float = 0.0
    wanted: float = 0.0
    armed: bool = False
    pulse: float = 0.0          # µs del último pulso bueno
    strange: bool = False       # llegan pulsos que no son de un ESC
    _high: bool = False
    _rose: float | None = None
    _heard: float = -math.inf
    _odd: float = -math.inf
    _low_since: float | None = None

    def listen(self, t: float, volts: float) -> None:
        if not self._high and volts > HIGH_V:
            self._high, self._rose = True, t
        elif self._high and volts < LOW_V:
            self._high = False
            if self._rose is not None:
                self._take(t, (t - self._rose) * 1e6)
        if t - self._heard > LOST_S:
            self.armed, self.wanted, self.pulse, self._low_since = False, 0.0, 0.0, None
        self.strange = t - self._odd < LOST_S and not self.pulse

    def _take(self, t: float, width: float) -> None:
        if 100 <= width <= 270:         # OneShot125
            width *= 8
        if not 800 <= width <= 2200:
            self._odd = t
            return
        self.pulse, self._heard = width, t
        if width < IDLE_US:
            self.wanted = 0.0
            self._low_since = t if self._low_since is None else self._low_since
            self.armed = self.armed or t - self._low_since >= ARM_S
        else:
            self._low_since = None
            self.wanted = min(1.0, (width - LOW_US) / (HIGH_US - LOW_US)) if self.armed else 0.0

    def off(self) -> None:
        self.armed, self.wanted, self.gas, self._low_since = False, 0.0, 0.0, None

    @property
    def state(self) -> str:
        if not self.pulse:
            return "strange" if self.strange else "quiet"
        return "waiting" if not self.armed else "running" if self.wanted > 0 else "ready"


@dataclass
class Esc:
    """`amps` es lo que aguanta cada salida."""

    ref: str
    outputs: int = 1
    amps: float = 30.0
    name: str = ""
    channels: list[Channel] = field(default_factory=list)
    on: bool = False
    volts: float = 0.0
    current: float = 0.0
    heat: float = 0.0
    _last: float = 0.0

    def __post_init__(self) -> None:
        try:
            self.outputs, self.amps = int(self.outputs), float(self.amps)
        except (TypeError, ValueError):
            raise EscError(f"{self.ref}: el número de motores y la corriente máxima son números.") from None
        if self.outputs not in (1, 2, 4):
            raise EscError(f"{self.ref}: un ESC mueve 1, 2 o 4 motores.")
        if not (math.isfinite(self.amps) and self.amps > 0):
            raise EscError(f"{self.ref}: falta la corriente máxima o no es mayor que cero.")
        self.channels = [Channel(k + 1) for k in range(self.outputs)]

    @property
    def pins(self) -> list[str]:
        numbers = range(1, self.outputs + 1)
        return ["BAT", "GND", *(f"S{n}" for n in numbers), *(f"{p}{n}" for n in numbers for p in PHASES)]

    def node(self, pin: str) -> str:
        return f"{self.ref}_{pin}".lower()

    def gas_source(self, channel: Channel) -> str:
        return f"v{self.ref}_gas{channel.number}".lower()

    # ---- montaje ----
    def attach(self, joined: dict[str, list[tuple[Motor, int]]]) -> list[str]:
        """Reparte los motores según sus cables, {fase: [(motor, cable)]}. Devuelve lo que está mal conectado."""
        wrong = []
        for channel in self.channels:
            ends = [joined.get(f"{p}{channel.number}", []) for p in PHASES]
            here = [m for end in ends for m, _ in end]
            if not here:
                continue
            title = self.title(channel)
            if len({m.ref for m in here}) > 1:
                wrong.append(f"{title} tiene cables de {' y '.join(sorted({m.ref for m in here}))}: cada salida es de un solo motor.")
            elif here[0].kind != "bldc":
                wrong.append(f"{here[0].ref} es de escobillas y está en {self.ref}, que es para brushless.")
            elif [len(e) for e in ends] != [1, 1, 1] or len({k for e in ends for _, k in e}) != 3:
                wrong.append(f"{here[0].ref} necesita sus tres cables en {title}: uno en A{channel.number}, otro en "
                             f"B{channel.number} y otro en C{channel.number}. Así no gira.")
            else:
                a, b, _c = (e[0][1] for e in ends)
                channel.motor = here[0]
                here[0].driven = 1 if (b - a) % 3 == 1 else -1      # con dos fases cambiadas gira al revés
        return wrong

    def title(self, channel: Channel) -> str:
        return self.ref if self.outputs == 1 else f"{self.ref} (salida {channel.number})"

    def add_to(self, circuit: Circuit) -> dict:
        """Lo pone en el circuito con los motores que lleva. Devuelve los mandos de esos motores."""
        controls = {}
        bat, gnd = self.node("bat"), self.node("gnd")
        for pin in self.pins:                       # nada queda colgado aunque falten cables
            circuit.add(f"R{self.ref}_{pin}", [self.node(pin), "0"], "100Meg", owner=self.ref)
        circuit.add(f"R{self.ref}_idle", [bat, gnd], "10k", owner=self.ref)
        drawn = []
        for channel in self.channels:
            circuit.add(f"R{self.ref}_in{channel.number}", [self.node(f"S{channel.number}"), gnd], f"{INPUT_OHM:g}", owner=self.ref)
            motor = channel.motor
            if motor is None:
                continue
            gas, out = f"{self.ref}_gas{channel.number}".lower(), f"{self.ref}_out{channel.number}".lower()
            circuit.add(f"V{gas}", [gas, "0"], "dc 0 external", owner=self.ref)
            circuit.add(f"B{self.ref}_o{channel.number}", [out, gnd], f"V=V({gas})*V({bat},{gnd})", owner=self.ref)
            controls.update(motor.driven_from(circuit, out, gnd))
            drawn.append(f"V({gas})*I(V{motor.ref}_i)")
        if drawn:
            circuit.add(f"B{self.ref}_bat", [bat, gnd], f"I={'+'.join(drawn)}", owner=self.ref)
        return controls

    # ---- en marcha ----
    def step(self, t: float, values: dict[str, float]) -> None:
        dt, self._last = max(0.0, t - self._last), t
        gnd = values.get(f"v({self.node('gnd')})", 0.0)
        self.volts = values.get(f"v({self.node('bat')})", 0.0) - gnd
        self.on = self.volts > MIN_VOLTS
        self.current, hottest = 0.0, 0.0
        for channel in self.channels:
            if not self.on:
                channel.off()
                continue
            channel.listen(t, values.get(f"v({self.node(f'S{channel.number}')})", 0.0) - gnd)
            channel.gas += (channel.wanted - channel.gas) * (1 - math.exp(-dt / RAMP_S))
            if channel.motor:
                amps = values.get(f"i(v{channel.motor.ref}_i)".lower(), 0.0)
                self.current += channel.gas * amps
                hottest = max(hottest, abs(amps) / self.amps)
        # Aguanta un pico, pero no más de su corriente un par de segundos.
        self.heat += dt * (hottest ** 2 / 1.2 - self.heat) / 2

    @property
    def hot(self) -> bool:
        return self.heat > 1

    def info(self) -> dict:
        return {"ref": self.ref, "on": self.on, "hot": self.hot, "volts": float(f"{self.volts:.4g}"),
                "amps": float(f"{self.current:.4g}"),
                "channels": [{"n": c.number, "motor": c.motor.ref if c.motor else "", "state": c.state if self.on else "off",
                              "gas": round(c.wanted, 3), "pulse": round(c.pulse)} for c in self.channels]}

    def to_dict(self) -> dict:
        return {"ref": self.ref, "name": self.name, "outputs": self.outputs, "amps": self.amps}
