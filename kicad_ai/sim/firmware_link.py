"""Unión entre el microcontrolador emulado y el circuito simulado.

El gestor de firmware (otra parte de la extensión) compila el programa con
ESP-IDF y lo corre en un ESP32 emulado. Este módulo solo define la interfaz
que ese emulador tiene que cumplir para que sus pines muevan el circuito, y
para que el circuito le devuelva lo que ven sus entradas. No depende del
emulador concreto (QEMU de Espressif, Renode o uno propio).

Dos formas de unirlos:

- Grabado: el emulador corre primero y entrega, por pin, la lista de
  cambios (tiempo, nivel). El circuito se simula después con esos cambios
  como fuentes PWL. Funciona con la biblioteca y con el programa ngspice.
  Sirve cuando el circuito no influye en el firmware (salidas, PWM, buses
  que solo escriben).
- En vivo: ngspice pide en cada paso el voltaje de cada pin de salida
  (fuentes `external`) y avisa al emulador del voltaje de cada pin de
  entrada. Hace falta la biblioteca compartida (la de KiCad la trae). Sirve
  cuando el firmware reacciona al circuito (botones, ADC, realimentación).
  Para que vaya en sincronía, el emulador debe poder avanzar a un tiempo
  dado (modo con reloj controlado, por ejemplo icount en QEMU).

Modelo eléctrico del pin, para empezar: salida = fuente ideal con una
resistencia en serie (unos 25 Ω en un ESP32 con la fuerza de salida por
defecto, estimación: se ajusta con el datasheet); entrada = 5 pF a tierra.
Los pines bidireccionales (I²C, 1-Wire) quedan para la siguiente fase.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from .circuit import Circuit, spice_node


@runtime_checkable
class McuPins(Protocol):
    """Lo que el ESP32 emulado tiene que ofrecer al simulador."""

    vdd: float

    def output_voltage(self, pin: str, t: float) -> float:
        """Voltaje que el firmware pone en un pin de salida en el instante t (s)."""

    def on_input(self, pin: str, t: float, volts: float) -> None:
        """El simulador avisa del voltaje que llega a un pin de entrada."""


@dataclass
class RecordedPins:
    """Traza grabada del emulador: {pin: [(t_s, nivel 0/1), ...]} ordenada."""

    events: dict[str, list[tuple[float, int]]]
    vdd: float = 3.3
    edge_s: float = 1e-9     # duración de cada flanco en la fuente PWL
    inputs_seen: dict[str, list[tuple[float, float]]] = field(default_factory=dict)

    def output_voltage(self, pin: str, t: float) -> float:
        changes = self.events.get(pin, [])
        times = [c[0] for c in changes]
        i = bisect.bisect_right(times, t) - 1
        return self.vdd * changes[i][1] if i >= 0 else 0.0

    def on_input(self, pin: str, t: float, volts: float) -> None:
        self.inputs_seen.setdefault(pin, []).append((t, volts))

    def pwl(self, pin: str) -> str:
        """Fuente PWL equivalente, con flancos de `edge_s`."""
        edge_s = self.edge_s
        points = [(0.0, 0.0)]
        level = 0.0
        for t, lvl in self.events.get(pin, []):
            v = self.vdd * lvl
            if v == level:
                continue
            points.append((max(t, points[-1][0] + edge_s / 10), level))
            points.append((t + edge_s, v))
            level = v
        return "PWL(" + " ".join(f"{t:.9g} {v:g}" for t, v in points) + ")"


@dataclass
class McuAttachment:
    ref: str                              # p. ej. U1 (el ESP32 en el esquemático)
    outputs: dict[str, str]               # {pin del MCU: net}
    inputs: dict[str, str] = field(default_factory=dict)
    r_out_ohm: float = 25.0
    c_in_f: float = 5e-12

    def source_name(self, pin: str) -> str:
        return f"V_{self.ref}_{pin}".lower()


def attach(circuit: Circuit, mcu: McuAttachment, pins: McuPins, live: bool) -> None:
    """Añade al circuito las fuentes de los pines de salida y la carga de los
    de entrada. Si el MCU ya está en el netlist exportado de KiCad, sus pines
    se quitan antes (no tiene modelo de SPICE)."""
    circuit.parts = [p for p in circuit.parts if p.ref.lower() != mcu.ref.lower()]
    for pin, net in mcu.outputs.items():
        inner = f"{mcu.ref}_{pin}_int"
        if live:
            value = "dc 0 external"
        elif isinstance(pins, RecordedPins):
            value = pins.pwl(pin)
        else:
            raise ValueError("Sin traza grabada, los pines solo pueden ir en vivo")
        circuit.add(f"V_{mcu.ref}_{pin}", [inner, "0"], value, owner=mcu.ref)
        circuit.add(f"R_{mcu.ref}_{pin}", [inner, net], f"{mcu.r_out_ohm:g}", owner=mcu.ref)
    for pin, net in mcu.inputs.items():
        circuit.add(f"C_{mcu.ref}_{pin}", [net, "0"], f"{mcu.c_in_f:g}", owner=mcu.ref)


def live_callbacks(mcu: McuAttachment, pins: McuPins):
    """Devuelve (fuente externa, observador de pasos) para engine.simulate."""
    by_source = {mcu.source_name(pin): pin for pin in mcu.outputs}
    input_nodes = {pin: f"v({spice_node(net).lower()})" for pin, net in mcu.inputs.items()}

    def external(name: str, t: float) -> float:
        pin = by_source.get(name)
        return pins.output_voltage(pin, t) if pin else 0.0

    def on_step(t: float, values: dict[str, float]) -> None:
        for pin, key in input_nodes.items():
            if key in values:
                pins.on_input(pin, t, values[key])

    return external, on_step


class LiveWires:
    """Un microcontrolador con el programa corriendo a la vez que el circuito.

    Cada pin es a la vez salida y entrada: el programa decide en marcha cuáles manejan la red
    (`outputs`), y el resto solo la miran. El conductor va detrás de un interruptor de ngspice con
    la resistencia de salida del pin. Otro interruptor pone la resistencia interna hacia
    alimentación o tierra si el programa la activa (`pulls`). Sin la capacidad del pin: con la
    salida daría constantes de 0,1 ns, y el cálculo se atasca en los saltos del programa."""

    MODEL = ".model kicad_ai_pin SW(VT=0.5 VH=0.1 RON={ron:g} ROFF=100Meg)"
    # Hoja de datos del ESP32: resistencias internas de 45 kohm típicos.
    PULL = ".model kicad_ai_pull SW(VT=0.5 VH=0.1 RON=45k ROFF=1G)"

    def __init__(self, ref: str, pins: dict[str, str], r_out_ohm: float = 25.0) -> None:
        self.ref = ref
        self.pins = {pin: spice_node(net) for pin, net in pins.items()}
        self.r_out_ohm = r_out_ohm
        self._drive = {f"v{ref}_{pin}".lower(): pin for pin in pins}
        self._enable = {f"v{ref}_{pin}_oe".lower(): pin for pin in pins}
        self._pull_to = {f"v{ref}_{pin}_pv".lower(): pin for pin in pins}
        self._pull_on = {f"v{ref}_{pin}_pe".lower(): pin for pin in pins}
        self._keys = {pin: f"v({net.lower()})" for pin, net in self.pins.items() if net != "0"}
        self._shown: dict[str, str] = {}

    def leave_out(self, nets: set[str]) -> None:
        """Redes que solo unen el chip con una radio que ya simula el programa: no hay nada eléctrico que calcular. Su
        nivel se sigue viendo con una sonda."""
        self._shown = {pin: self._keys.pop(pin) for pin, net in self.pins.items() if net in nets and pin in self._keys}

    def add_to(self, circuit: Circuit) -> None:
        circuit.parts = [p for p in circuit.parts if p.ref.lower() != self.ref.lower()]
        circuit.directives += [self.MODEL.format(ron=self.r_out_ohm), self.PULL]
        for pin, net in self.pins.items():
            if pin not in self._keys:
                continue
            inner = f"{self.ref}_{pin}_mando".lower()
            name = f"{self.ref}_{pin}"
            circuit.add(f"V{name}", [inner, "0"], "dc 0 external", owner=self.ref)
            circuit.add(f"V{name}_oe", [inner + "_oe", "0"], "dc 0 external", owner=self.ref)
            circuit.add(f"S{name}", [inner, net, inner + "_oe", "0"], "kicad_ai_pin",
                        owner=self.ref)
            circuit.add(f"V{name}_pv", [inner + "_pv", "0"], "dc 0 external", owner=self.ref)
            circuit.add(f"V{name}_pe", [inner + "_pe", "0"], "dc 0 external", owner=self.ref)
            circuit.add(f"S{name}_p", [inner + "_pv", net, inner + "_pe", "0"], "kicad_ai_pull",
                        owner=self.ref)

    def route(self, name: str, mcu):
        """La función del tiempo que da el valor de una fuente. Se busca una vez; se llama miles por segundo."""
        for names, value in ((self._enable, lambda pin: lambda t: 1.0 if pin in mcu.outputs else 0.0),
                             (self._pull_on, lambda pin: lambda t: 1.0 if mcu.pulls.get(pin) else 0.0),
                             (self._pull_to, lambda pin: lambda t: mcu.vdd if mcu.pulls.get(pin) == "up" else 0.0),
                             (self._drive, lambda pin: lambda t: mcu.output_voltage(pin, t) if pin in mcu.outputs else 0.0)):
            if name in names and (names is self._enable or names is self._drive or hasattr(mcu, "pulls")):
                return value(names[name])
        return lambda t: 0.0

    def source(self, name: str, t: float, mcu) -> float:
        if name in self._enable:
            return 1.0 if self._enable[name] in mcu.outputs else 0.0
        if name in self._pull_on or name in self._pull_to:
            pull = getattr(mcu, "pulls", {}).get(self._pull_on.get(name) or self._pull_to[name])
            if name in self._pull_on:
                return 1.0 if pull else 0.0
            return mcu.vdd if pull == "up" else 0.0
        pin = self._drive.get(name)
        return mcu.output_voltage(pin, t) if pin in mcu.outputs else 0.0

    def step(self, t: float, values: dict[str, float], mcu) -> None:
        """Un punto aceptado: el programa corre hasta ahí y luego ve sus entradas."""
        mcu.advance(t)
        for pin, key in self._keys.items():
            if pin not in mcu.outputs and key in values:
                mcu.on_input(pin, t, values[key])
        for pin, key in self._shown.items():
            values[key] = mcu.output_voltage(pin, t) if pin in mcu.outputs else 0.0


# ---------------------------------------------------------------------------
# Unión con el gestor de firmware (firmware/pin_bridge.py)

class PinTraceSink:
    """Consumidor del puente de pines del gestor de firmware.

    El gestor publica un PinTrace (sondas GPIO→net y flancos en ns). Este
    objeto cumple su protocolo PinSink (`on_pin_trace`) sin importar el
    paquete del firmware, así las dos partes no dependen una de la otra.
    Cada traza nueva se vuelve la fuente grabada de la sesión de simulación.

    Un pin en alta impedancia (nivel None) conserva el último nivel: su
    carga real llega con el modelo de pin bidireccional de la siguiente fase.
    """

    def __init__(self, session, edge_s: float = 1e-9, r_out_ohm: float = 25.0,
                 rerun: bool = False) -> None:
        self.session = session
        self.edge_s = edge_s
        self.r_out_ohm = r_out_ohm
        self.rerun = rerun
        self.last_error: str | None = None

    def on_pin_trace(self, trace) -> None:
        events: dict[str, list[tuple[float, int]]] = {}
        last: dict[str, int] = {}
        for edge in sorted(trace.edges, key=lambda e: e.t_ns):
            pin = f"GPIO{edge.gpio}"
            level = last.get(pin, 0) if edge.level is None else int(bool(edge.level))
            last[pin] = level
            events.setdefault(pin, []).append((edge.t_ns / 1e9, level))
        outputs = {f"GPIO{p.gpio}": p.net for p in trace.probes if f"GPIO{p.gpio}" in events}
        inputs = {f"GPIO{p.gpio}": p.net for p in trace.probes if f"GPIO{p.gpio}" not in events}
        ref = next((p.ref for p in trace.probes if p.ref), "U1")
        pins = RecordedPins(events, vdd=self.session.vdd, edge_s=self.edge_s)
        self.session.mcu = (McuAttachment(ref, outputs, inputs, self.r_out_ohm), pins)
        self.session.live = False
        if self.rerun:
            try:
                self.session.run()
                self.last_error = None
            except Exception as exc:  # el puente no debe caerse por una simulación
                self.last_error = str(exc)
