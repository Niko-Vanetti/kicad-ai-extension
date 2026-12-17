"""Puente de pines: el contrato entre el ESP32 emulado y el simulador del circuito.

El gestor de firmware solo PRODUCE señales de pines; el simulador del circuito
(osciloscopio, multímetro, retardos por red) las CONSUME. Este módulo es la
única pieza que comparten, así que no importa nada del simulador.

Flujo:
    netlist de KiCad --(probes_from_netlist)--> [PinProbe]  qué GPIO va a qué red
    emulador ------------------------------->  PinTrace     flancos en el tiempo
    PinBridge.publish(trace) --------------->  cada PinSink registrado

Un PinSink es cualquier objeto con `on_pin_trace(trace)`. El simulador del
circuito registra uno y decide qué hacer con cada flanco (aplicar el retardo
de la red, dibujarlo, medirlo).
"""

from __future__ import annotations

import re
import threading
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Iterable, Protocol

# Nombres de pin típicos de módulos y chips ESP32 en los símbolos de KiCad:
# "IO4", "GPIO4", "IO04", "GPIO4/ADC1_CH4", "MTMS/GPIO4", "IO4/TOUCH4".
_GPIO_RE = re.compile(r"(?:^|[/_\s])(?:GPIO|IO)0*(\d{1,2})(?=$|[/_\s])", re.IGNORECASE)


@dataclass(frozen=True)
class PinProbe:
    """Un GPIO del microcontrolador y la red del esquema a la que va."""
    gpio: int
    net: str
    ref: str | None = None     # referencia del MCU en el esquema, p. ej. "U1"
    pin: str | None = None     # número de pin del símbolo

    def to_dict(self) -> dict:
        return {"gpio": self.gpio, "net": self.net, "ref": self.ref, "pin": self.pin}


@dataclass(frozen=True)
class PinEdge:
    """Cambio de nivel lógico. level None = alta impedancia o desconocido."""
    t_ns: int
    gpio: int
    level: int | None


@dataclass(frozen=True)
class PinPwm:
    """Desde t_ns el pin sale con una PWM de esa frecuencia y ciclo útil (0..1).

    freq_hz 0 = la PWM se detuvo; el nivel que queda llega como PinEdge."""
    t_ns: int
    gpio: int
    freq_hz: float
    duty: float


@dataclass
class PinTrace:
    probes: list[PinProbe]
    edges: list[PinEdge] = field(default_factory=list)
    end_ns: int = 0
    source: str = ""           # "ksim", "qemu-gpio", ...
    pwm: list[PinPwm] = field(default_factory=list)

    def net_of(self, gpio: int) -> str | None:
        for probe in self.probes:
            if probe.gpio == gpio:
                return probe.net
        return None

    def edges_for(self, gpio: int) -> list[PinEdge]:
        return [e for e in self.edges if e.gpio == gpio]

    def level_at(self, gpio: int, t_ns: int) -> int | None:
        edges = self.edges_for(gpio)
        idx = bisect_right([e.t_ns for e in edges], t_ns) - 1
        return edges[idx].level if idx >= 0 else None

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "end_ns": self.end_ns,
            "probes": [p.to_dict() for p in self.probes],
            "edges": [[e.t_ns, e.gpio, e.level] for e in self.edges],
            "pwm": [[p.t_ns, p.gpio, p.freq_hz, p.duty] for p in self.pwm],
        }


class PinSink(Protocol):
    def on_pin_trace(self, trace: PinTrace) -> None: ...


class PinBridge:
    """Reparte cada PinTrace a los consumidores registrados."""

    def __init__(self) -> None:
        self._sinks: list[PinSink] = []
        self._lock = threading.Lock()
        self.last: PinTrace | None = None

    def register(self, sink: PinSink) -> None:
        with self._lock:
            self._sinks.append(sink)

    def unregister(self, sink: PinSink) -> None:
        with self._lock:
            self._sinks = [s for s in self._sinks if s is not sink]

    def publish(self, trace: PinTrace) -> None:
        with self._lock:
            self.last = trace
            sinks = list(self._sinks)
        for sink in sinks:
            sink.on_pin_trace(trace)


def pin_aliases(program: dict | None) -> dict[str, int]:
    """Nombres de función que los símbolos de KiCad usan en vez de "GPIOn".

    `program` es la entrada "program" de targets.json de la variante: de ahí
    salen UART0 (U0TXD, TXD0, TX...), JTAG (MTMS, MTDI...) y USB (USB_D-...)."""
    if not program:
        return {}
    out: dict[str, int] = {}
    uart = program.get("uart0") or {}
    for key in ("U0TXD", "TXD0", "TXD", "TX"):
        if uart.get("tx") is not None:
            out[key] = uart["tx"]
    for key in ("U0RXD", "RXD0", "RXD", "RX"):
        if uart.get("rx") is not None:
            out[key] = uart["rx"]
    jtag = program.get("jtag") or {}
    for sig, names in (("tms", ("MTMS", "TMS")), ("tdi", ("MTDI", "TDI", "MDTI")),
                       ("tck", ("MTCK", "TCK")), ("tdo", ("MTDO", "TDO", "MTD0"))):
        if jtag.get(sig) is not None:
            for key in names:
                out[key] = jtag[sig]
    usb = program.get("usb_serial_jtag") or program.get("usb_otg") or {}
    for sig, names in (("dm", ("USB_D-", "USB_DM", "D-")), ("dp", ("USB_D+", "USB_DP", "D+"))):
        if usb.get(sig) is not None:
            for key in names:
                out[key] = usb[sig]
    return out


def gpio_from_pin_name(name: str | None, aliases: dict[str, int] | None = None) -> int | None:
    """GPIO de un nombre de pin del símbolo ("IO4", "GPIO4/ADC1_CH4", "MTMS"...)."""
    if not name:
        return None
    m = _GPIO_RE.search(name.strip())
    if m:
        return int(m.group(1))
    if aliases:
        for part in re.split(r"[/\s]+", name.strip().upper()):
            if part in aliases:
                return aliases[part]
    return None


def probes_from_nodes(nodes: Iterable[dict], mcu_ref: str,
                      aliases: dict[str, int] | None = None) -> list[PinProbe]:
    """`nodes`: dicts con ref, pin, pinfunction y net (ver netlist.parse_netlist).

    Devuelve un PinProbe por cada pin GPIO del MCU conectado a una red con
    nombre. Si un GPIO aparece en dos pines (pad térmico, pines repetidos), se
    queda el primero."""
    probes: dict[int, PinProbe] = {}
    for node in nodes:
        if node.get("ref") != mcu_ref:
            continue
        gpio = gpio_from_pin_name(node.get("pinfunction"), aliases)
        net = node.get("net") or ""
        if gpio is None or not net or net.startswith("unconnected-"):
            continue
        probes.setdefault(gpio, PinProbe(gpio, net, mcu_ref, node.get("pin")))
    return [probes[k] for k in sorted(probes)]
