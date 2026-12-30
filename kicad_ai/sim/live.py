# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Simulación viva: el circuito corre sin parar y la pantalla lo sigue.

ngspice calcula un transitorio sin fin y este módulo le pone el ritmo: una pantalla completa de
señal tarda unos segundos en pasar, o el tiempo real si el circuito ya es lento. Mientras corre se
pausa, se avanza a pasos, se cambia la velocidad y se mueven las fuentes y los interruptores.
"""

from __future__ import annotations

import math
import re
import statistics
import threading
import time
from collections import deque
from typing import Callable

from . import engine
from .circuit import Circuit
from .controls import take_controls, take_source
from .currents import Meters
from .damage import Damage
from .engine import SimResult, SimulationError
from .panel import (_INNER_RE, PanelSimError, Ready, _is_ground, _label, _probe_key, default_probes,
                    explain, node_names, spice_number)

SCREEN_S = 4.0          # lo que tarda en pasar una pantalla a velocidad 1
SEND_S = 0.04           # cada cuánto se mandan puntos al panel
SCREEN_POINTS = 400     # puntos de cálculo por pantalla, como mínimo
MAX_SCREEN_POINTS = 5000
PROGRAM_STEP = 20e-6    # con un programa, la señal puede ser rápida aunque el circuito sea lento
EDGE_S = 1e-6           # lo que se afina alrededor de cada flanco del programa
FIT_S = 2.0             # con un programa, cada cuánto se mira de nuevo cuánta señal cabe en la pantalla
FIT_CYCLES = 6          # ondas a la vista cuando el ritmo lo pone un programa
CYCLE_POINTS = 40       # puntos por periodo de la fuente más rápida
SPEEDS = (0.125, 32.0)
WINDOWS = (1e-8, 60.0)


def _time_constant(circuit: Circuit) -> float | None:
    """La mayor constante RC o L/R que salga de los valores típicos del circuito."""
    values: dict[str, list[float]] = {"r": [], "c": [], "l": []}
    for part in circuit.parts:
        if part.kind in values and part.rest:
            number = spice_number(part.rest.split()[0])
            if number and number > 0:
                values[part.kind].append(number)
    if not values["r"]:
        return None
    ohms = statistics.median(values["r"])
    found = [ohms * c for c in values["c"]] + [h / ohms for h in values["l"]]
    return max(found) if found else None


def cycle_time(points: list[tuple[float, float]]) -> float | None:
    """Periodo de una señal que se repite, por sus subidas; None si no se repite."""
    low, high = min(v for _t, v in points), max(v for _t, v in points)
    if high - low < 0.05:
        return None
    ups, down = [], points[0][1] < low + (high - low) * 0.3
    for t, v in points:
        if v < low + (high - low) * 0.3:
            down = True
        elif down and v > low + (high - low) * 0.7:
            ups.append(t)
            down = False
    gaps = [b - a for a, b in zip(ups, ups[1:])]
    return statistics.median(gaps) if len(gaps) >= 3 else None


def screen_time(circuit: Circuit, waves: list, analysis: str | None) -> float:
    """Cuánta señal cabe en la pantalla: cinco periodos de la fuente más lenta."""
    slow = [1 / w.freq for w in waves]
    if slow:
        seconds = 5 * max(slow)
    else:
        words = (analysis or "").split()
        stop = spice_number(words[2]) if len(words) > 2 and words[0].lower() == ".tran" else None
        tau = _time_constant(circuit)
        seconds = stop or (10 * tau if tau else 5e-3)
    return min(max(seconds, WINDOWS[0]), WINDOWS[1])


class LiveSim:
    """Una simulación en marcha. `emit` recibe los eventos del panel desde el hilo de cálculo."""

    def __init__(self, ready: Ready, emit: Callable[[dict], None], window: float | None = None,
                 title: str = "", mcu=None, program: str = "", auto: bool = True) -> None:
        self.ready = ready
        self.emit = emit
        self.title = title
        self.mcu = mcu                      # (unión con el circuito, LiveMcu) o None
        self.program = program              # qué programa corre, para la pantalla
        self._mcu_error = ""
        if mcu and hasattr(mcu[1], "next_edge"):
            self._limit_step = self._to_edges
        circuit = ready.session.circuit
        self.names = node_names(circuit)
        self.nets = {n.lower() for n in circuit.nets() if not _is_ground(n)
                     and not _INNER_RE.search(n)}
        self.pulled = {relay.ref: False for relay in ready.relays}
        self._told: dict[str, bool] = {}
        waves = [w for p in circuit.parts if (w := take_source(p)) and w.kind == "wave"]
        self.window = min(max(window or screen_time(circuit, waves, ready.analysis),
                              WINDOWS[0]), WINDOWS[1])
        fast = [w.freq for w in waves]
        points = max([SCREEN_POINTS] + [self.window * f * CYCLE_POINTS for f in fast])
        if mcu:
            points = max(points, self.window / PROGRAM_STEP)
        self.step = self.window / min(points, MAX_SCREEN_POINTS)
        self._fit_clock = math.inf          # empieza a contar con el primer ajuste
        self._fit_at = self.window / 5 if mcu and not window else math.inf
        self.controls = take_controls(circuit, ready.switches, 2 * self.step)
        if mcu:
            mcu[0].add_to(circuit)
            # Los flancos de un programa son saltos: con trapecios la salida oscila en falso.
            circuit.directives.append(".options method=gear")
        self.damage = Damage(circuit, ready.components, 2 * self.step, self.window)
        start = " uic" if re.search(r"\buic\b", ready.analysis or "", re.I) else ""
        # ngspice reserva memoria según el primer número (paso de impresión); el que manda en
        # el cálculo es el último. Con 1 s la reserva es mínima.
        ready.session.analysis = f".tran 1 1e5 0 {self.step:.6g}{start}"

        self.speed = 1.0
        self.paused = False
        self.now = 0.0
        self.keys: list[str] = []
        self.probes = list(ready.probes)
        self.auto = auto                    # sin sondas pedidas, enseñar las redes con nombre
        self.missing: list[str] = []
        self._started = False
        self._halt = threading.Event()
        self._wake = threading.Condition(threading.RLock())
        self._seen: deque[tuple[float, dict[str, float]]] = deque(maxlen=2 * MAX_SCREEN_POINTS)
        self._pending: list[tuple[float, dict[str, float]]] = []
        self._sent = 0.0
        self._anchor = (0.0, 0.0)
        self._until = math.inf              # con «un paso», hasta dónde seguir
        self._sources: dict[str, Callable[[float], float]] = {}

    # ---- ritmo ------------------------------------------------------------
    @property
    def rate(self) -> float:
        """Segundos de circuito por segundo de reloj."""
        return min(self.window / SCREEN_S, 1.0) * self.speed

    def _allowed(self) -> float:
        t0, clock0 = self._anchor
        return t0 + (time.monotonic() - clock0) * self.rate

    def _hold_clock(self) -> None:
        self._anchor = (self.now, time.monotonic())

    _limit_step: Callable[[float], float] | None = None

    def _to_edges(self, t: float) -> float:
        """El paso llega justo a cada flanco del programa: con la pantalla de un circuito lento, un PWM
        de 1 kHz caería entre dos puntos y se vería como un ruido."""
        edge = self.mcu[1].next_edge(t - EDGE_S / 2) - t
        near = edge - EDGE_S if edge > 1.5 * EDGE_S else edge + EDGE_S if edge > EDGE_S / 2 else 2 * EDGE_S
        return min(self.step, near)

    def _external(self, name: str, t: float) -> float:
        route = self._sources.get(name)
        if route is None:
            route = self._sources[name] = self.route(name)
        return route(t)

    def route(self, name: str) -> Callable[[float], float]:
        """La función del tiempo de una fuente externa: un mando, un fusible o un pin del programa."""
        control = self.controls.get(name) or self.damage.fuses.get(name)
        if control is not None:
            return control.at
        if not self.mcu:
            return lambda t: 0.0
        pin = self.mcu[0].route(name, self.mcu[1])
        return lambda t: 0.0 if self._mcu_burned() else pin(t)

    def _mcu_burned(self) -> bool:
        return bool(self.mcu) and self.damage.burned(self.mcu[0].ref)

    def _on_step(self, t: float, values: dict[str, float]) -> None:
        if self._halt.is_set():
            return
        if self.mcu and not self._mcu_burned():
            self.mcu[0].step(t, values, self.mcu[1])
        self._pace(t, values)

    def _digest(self, t: float, values: dict[str, float]) -> bool:
        """Lo que el punto cambia en las piezas. True si se acaba de quemar algo."""
        for relay in self.ready.relays:
            self.pulled[relay.ref] = relay.pulled(
                values.get(f"v({relay.control})", 0.0), self.pulled[relay.ref])
        return self.damage.step(t, values)

    def _pace(self, t: float, values: dict[str, float]) -> None:
        """Guarda el punto, lo manda y espera a que le toque según el reloj."""
        with self._wake:
            first = not self._started
            self.now = t
            burned = self._digest(t, values)
            self._seen.append((t, values))
            if first:
                self._started = True
                self._choose()
                self._announce()
                self._hold_clock()
            if burned:
                self._tell_damage()
            self._pending.append((t, values))
            # Con un PWM el cálculo va mucho más lento que la pantalla de un circuito lento: no se espera a llenarla.
            if t >= self._fit_at or math.isfinite(self._fit_at) and time.monotonic() - self._fit_clock > FIT_S:
                self._fit()
            while not self._halt.is_set():
                self._flush()
                if self.paused:
                    if t < self._until and math.isfinite(self._until):
                        return
                    self._until = math.inf
                    self._flush(force=True)
                    self._wake.wait()
                    continue
                ahead = t - self._allowed()
                if ahead <= 0:
                    # Si el cálculo no da abasto, el reloj espera: nada de recuperar a saltos.
                    if -ahead > 0.25 * self.rate:
                        self._hold_clock()
                    return
                self._wake.wait(min(ahead / self.rate, SEND_S))

    def _tell_damage(self) -> None:
        self.emit({"type": "sim_damage", "damage": self.damage.events()})

    def _fit(self) -> None:
        """Ajusta la pantalla al ritmo de la señal del programa: ni 50 ondas ni media."""
        recent = [p for p in self._seen if p[0] >= self.now - 4 * self.window]
        found = [c for k in self.keys if (c := cycle_time([(t, self.meters.read(v, k)) for t, v in recent]))]
        if found:
            cycle = max(found)
            wanted = max(FIT_CYCLES * cycle, FIT_CYCLES * CYCLE_POINTS / 2 * self.step)
            digit = 10 ** math.floor(math.log10(wanted))
            wanted = min((n * digit for n in (1, 2, 3, 5, 10)), key=lambda w: abs(w - wanted))
            if not self.window / 2.5 < wanted < self.window * 2.5:
                self.window = min(max(wanted, WINDOWS[0]), WINDOWS[1])
                self._hold_clock()
                self._pending = []
                self._announce()
                self._send([p for p in self._seen if p[0] >= self.now - self.window])
        self._fit_at, self._fit_clock = self.now + self.window / 2, time.monotonic()

    # ---- lo que ve el panel -----------------------------------------------
    @property
    def meters(self) -> Meters:
        return self.ready.session.meters

    def _sample(self) -> SimResult:
        return SimResult("tran", self.meters.named({k: [v] for k, v in self._seen[-1][1].items()}))

    def _choose(self) -> None:
        sample = self._sample()
        keys = [_probe_key(sample, p) for p in self.probes]
        self.missing = [p for p, k in zip(self.probes, keys) if not k]
        self.keys = list(dict.fromkeys(k for k in keys if k))
        if not self.keys and self.auto:
            self.keys = default_probes(sample)

    def _announce(self) -> None:
        shown = [k for k in sorted(self._sample().vectors) if k in self.meters.currents
                 or k.startswith("v(") and k[2:-1] in self.nets]
        self.emit({"type": "sim_start", "title": self.title, "window": self.window,
                   "traces": [dict(zip(("name", "unit"), _label(k, self.names)))
                              for k in self.keys],
                   "nets": [_label(k, self.names)[0] for k in shown],
                   "currents": [_label(k, self.names)[0] for k in shown if k.startswith("i(")],
                   "missing": self.missing, "assumed": self.ready.assumed, "bench": self.ready.bench,
                   "motion": self.ready.motion, "relays": self.pulled,
                   "damage": self.damage.events(),
                   "program": self.program, "note": self.mcu[1].note if self.mcu else ""})
        self._state()

    def _state(self) -> None:
        self.emit({"type": "sim_state", "paused": self.paused, "speed": self.speed,
                   "rate": self.rate, "t": self.now,
                   "controls": [c.info() for c in self.controls.values()]})

    def _flush(self, force: bool = False) -> None:
        clock = time.monotonic()
        if self.mcu and (lines := [line for line in self.mcu[1].serial()
                                   if line.strip() and not line.startswith("ksim:")]):
            self.emit({"type": "sim_serial", "lines": lines})
        if self.mcu and (error := getattr(self.mcu[1], "error", None)) and error != self._mcu_error:
            self._mcu_error = error
            self.emit({"type": "sim_serial", "lines": [], "error": error})
        if not self._pending or (not force and clock - self._sent < SEND_S):
            return
        self._sent = clock
        if self.pulled != self._told:       # la palanca se mueve cuando la señal llega ahí
            self._told = dict(self.pulled)
            self.emit({"type": "sim_relays", "relays": self._told})
        points, self._pending = self._pending, []
        self._send(points)

    def _send(self, points) -> None:
        self.emit({"type": "sim_data", "t": [float(f"{t:.10g}") for t, _ in points],
                   "v": [[float(f"{self.meters.read(v, k):.5g}") for _, v in points] for k in self.keys]})

    # ---- órdenes ----------------------------------------------------------
    def command(self, action: str, request: dict) -> None:
        with self._wake:
            if action == "pause":
                self.paused = True
            elif action == "resume":
                self.paused = False
                self._hold_clock()
            elif action == "step":
                self.paused = True
                self._until = self.now + self.window / 20
            elif action == "speed":
                self._hold_clock()
                self.speed = min(max(float(request.get("value") or 1), SPEEDS[0]), SPEEDS[1])
            elif action == "set":
                wanted = str(request.get("control") or "").lower()
                control = next((c for c in self.controls.values() if c.ref.lower() == wanted), None)
                if control is None:
                    raise ValueError("Ese mando no está en el circuito.")
                control.set(self.now, dict(request.get("change") or {}))
            elif action == "serial":            # lo que la persona teclea en la consola
                if not self.mcu or not hasattr(self.mcu[1], "write_serial"):
                    raise ValueError("No hay ningún programa que lea la consola.")
                self.mcu[1].write_serial(str(request.get("text") or ""))
            elif action == "probes":
                self.probes = [str(p) for p in request.get("probes") or []]
                if self._seen:
                    self._pending = []
                    self._choose()
                    self._announce()
                    # Lo que ya se vio de las sondas nuevas, para no empezar en blanco.
                    self._send([p for p in self._seen if p[0] >= self.now - self.window])
            else:
                raise ValueError(f"Orden desconocida: {action}")
            if self._started:
                self._state()
            self._wake.notify_all()

    def stop(self) -> None:
        self._halt.set()
        with self._wake:
            self._wake.notify_all()

    def _deck(self) -> tuple[str, str, str | None]:
        """El circuito escrito, cómo se leen sus modelos y la carpeta de lo que citan."""
        session = self.ready.session
        return session.deck(), session.compat, session.folder

    def _explain(self, err: SimulationError) -> Exception:
        return explain(err)

    def _stop_programs(self) -> None:
        if self.mcu:
            self.mcu[1].stop()

    def run(self) -> None:
        """Corre hasta `stop`. Llamar desde un hilo propio."""
        library = engine.find_library()
        if not library:
            raise PanelSimError("La simulación viva usa la biblioteca de ngspice que viene con "
                                "KiCad AI, y no la encontré.")
        watcher = threading.Thread(target=self._wake_on_halt, daemon=True)
        watcher.start()
        try:
            deck, compat, folder = self._deck()
            engine.NgspiceShared.get(library).run_live(
                deck, self._external, self._on_step, self._halt, compat, folder, self._limit_step)
        except SimulationError as err:
            if not self._started:
                raise self._explain(err) from err
            lines = [line for line in str(err).splitlines() if line.strip()]
            raise PanelSimError("ngspice no pudo seguir: "
                                + (" · ".join(lines[-6:]) if lines else "se detuvo sin dar motivo.")) from err
        finally:
            self.stop()
            self._stop_programs()

    def _wake_on_halt(self) -> None:
        # Otra simulación puede pedir la biblioteca con esta en pausa.
        self._halt.wait()
        with self._wake:
            self._wake.notify_all()
