# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Simulación real: las placas de un proyecto funcionando juntas, con sus motores, sus cables y su radio.

Cada placa se prepara igual que en la simulación viva y entra en ngspice como un subcircuito: así dos placas pueden
tener su R1 y su +5V sin mezclarse. Los cables unen pines de conectores de verdad y los motores cuelgan de ellos. Cada
ESP32 corre su propio programa, y lo que uno emite por radio les llega a los demás.

Todas las placas miden desde la misma tierra. Si un cable une dos placas sin unir también su GND, en la mesa no
funcionaría: el cálculo no lo nota, así que se avisa.

Lo que hay en la mesa se guarda en `<principal>.real.json`, junto a la placa principal."""

from __future__ import annotations

import json
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .circuit import GROUND_NAMES, Circuit, current_saves, spice_node
from .controls import Level
from .esc import Esc, EscError
from .engine import SimResult, SimulationError
from .live import SEND_S, LiveSim
from .motor import NAMES, Motor, MotorError
from .panel import PanelSimError, Ready, _label, no_model_message, parts_without_model
from .radios import addresses
from .session import SimSession

FILE = ".real.json"
WINDOW_S = 4.0              # con una pantalla de 4 s, un segundo de reloj es un segundo de circuito
STEP_S = 1e-3               # lo más largo; `_limit_step` lo acorta donde pasa algo
WAKE_S = 100e-6             # el programa se atiende como mucho cada tanto
EDGE_S = 1e-6               # un punto justo antes y otro justo después de cada flanco
# Precisión de mesa, no de laboratorio: con la de fábrica, un MOSFET con PWM va doce veces más lento.
PRECISION = ".options method=gear reltol=0.01 abstol=1e-7 vntol=1e-4 chgtol=1e-12 trtol=20"
PWM_HZ = 125.0              # un PWM más rápido se ve a esta frecuencia, con el mismo ciclo
SERVO_HZ = 500.0            # salvo el que puede ser la orden de un ESC: ahí cuenta lo que dura el pulso
CABLE_OHM = 0.02            # un cable corto con sus dos contactos
AIR_LOG = 40
KEEP = 4000                 # puntos que se guardan para enseñar una sonda recién puesta
SENT = 60                   # puntos por envío, como mucho: la pantalla no distingue más


_TOKEN = re.compile(r"[^\s=(),]+")


class RealError(PanelSimError):
    """La mesa no se puede montar así, con el motivo."""


# ---- lo que hay en la mesa ----

@dataclass
class End:
    """Un extremo de un cable: el pin de un conector de una placa, el cable k de un motor o un borne de un ESC."""

    board: str = ""
    ref: str = ""
    pin: str = ""

    @classmethod
    def of(cls, data) -> "End":
        if isinstance(data, str):       # «Carro:J3.1», o «M1.2» para el cable de un motor
            m = re.fullmatch(r"(?:(.+):)?([^:.]+)\.([^.]+)", data.strip())
            if not m:
                raise RealError(f"«{data}» no es un extremo: escribe Placa:J3.1, M1.1 para un motor o E1.A1 para un ESC.")
            return cls(m[1] or "", m[2], m[3])
        return cls(str(data.get("board") or ""), str(data.get("ref") or ""), str(data.get("pin") or ""))

    def __str__(self) -> str:
        return (f"{self.board}:" if self.board else "") + f"{self.ref}.{self.pin}"


def scene_file(project: str | Path) -> Path:
    from .. import proyectos
    first = proyectos.head(Path(project))
    return first.with_name(first.stem + FILE)


def load_scene(project: str | Path) -> dict:
    """{boards: [{name, label, path, at, turn}], motors: [...], escs: [...], wires: [{from, to}]}. Una placa nueva del proyecto sale sola."""
    from .. import proyectos
    try:
        data = json.loads(scene_file(project).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    saved = {b.get("name"): b for b in data.get("boards") or [] if isinstance(b, dict)}
    boards = [{**saved.get(p.stem, {}), "name": p.stem, "label": proyectos.label(p), "path": str(p)} for p in proyectos.boards(project)]
    rest = {k: v for k, v in data.items() if k not in ("boards", "motors", "escs", "wires", "things")}
    home = scene_file(project).parent
    things = [{**t, "file": str(home / t["file"])} for t in data.get("things") or [] if isinstance(t, dict) and t.get("file")]
    return {**rest, "things": things, "boards": boards, "motors": list(data.get("motors") or []),
            "escs": list(data.get("escs") or []), "wires": list(data.get("wires") or [])}


def save_scene(project: str | Path, scene: dict) -> Path:
    boards = [{k: v for k, v in b.items() if k not in ("path", "label")} for b in scene.get("boards") or []]
    file = scene_file(project)
    # Una carcasa que está con el proyecto se guarda por su sitio en él, para poder mover la carpeta.
    things = [{**t, "file": _within(t.get("file") or "", file.parent)} for t in scene.get("things") or []]
    file.write_text(json.dumps({**scene, "boards": boards, "things": things}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                    newline="\n")
    return file


def _within(file: str, home: Path) -> str:
    try:
        return Path(file).resolve().relative_to(home.resolve()).as_posix()
    except ValueError:
        return file


def motors_of(scene: dict) -> list[Motor]:
    fields = ("kind", "volts", "rpm", "amps", "stall", "poles", "inductance", "inertia_s", "load", "name")
    out, seen = [], set()
    for data in scene.get("motors") or []:
        ref = str(data.get("ref") or f"M{len(out) + 1}")
        if not re.fullmatch(r"[A-Za-z]\w*", ref) or ref.lower() in seen:
            raise RealError(f"Hay dos motores que se llaman {ref}." if ref.lower() in seen
                            else f"«{ref}» no sirve de nombre para un motor: usa algo como M1.")
        seen.add(ref.lower())
        out.append(Motor(ref, **{k: data[k] for k in fields if data.get(k) not in (None, "")}))
    return out


def escs_of(scene: dict) -> list[Esc]:
    out, seen = [], {m.ref.lower() for m in motors_of(scene)}
    for data in scene.get("escs") or []:
        ref = str(data.get("ref") or f"E{len(out) + 1}")
        if not re.fullmatch(r"[A-Za-z]\w*", ref) or ref.lower() in seen:
            raise RealError(f"«{ref}» no sirve de nombre para un ESC: usa algo como E1, sin repetir.")
        seen.add(ref.lower())
        out.append(Esc(ref, **{k: data[k] for k in ("outputs", "amps", "name") if data.get(k) not in (None, "")}))
    return out


# ---- el cálculo ----

@dataclass
class Board:
    """Una placa preparada. `tag` es su subcircuito en ngspice."""

    name: str
    tag: str
    sim: LiveSim
    program: str = ""
    ports: list[str] = field(default_factory=list)
    leds: list[tuple[str, str]] = field(default_factory=list)    # (referencia, clave de su corriente)

    def node(self, net: str) -> str:
        """El nombre del nodo visto desde fuera, que es también el que le da ngspice a los de dentro."""
        net = spice_node(net)
        if net == "0":
            return net
        if net not in self.ports:
            self.ports.append(net)
        return f"x{self.tag}.{net}".lower()

    def lines(self) -> tuple[list[str], list[str]]:
        """(el subcircuito y su sitio, las opciones que valen para todo)."""
        deck, _compat, _folder = self.sim._deck()
        inside, outside, depth = [], [], 0
        for line in deck.splitlines()[1:]:
            low = line.strip().lower()
            depth += low.startswith(".subckt") - low.startswith(".ends")
            if not depth and low and low[0] not in ".*":
                # ngspice solo sabe que GND es la tierra en el circuito de arriba: aquí dentro sería un nodo suelto.
                line = _TOKEN.sub(lambda m: "0" if m[0].lower() in GROUND_NAMES else m[0], line)
            if low.startswith((".tran", ".end")) and not low.startswith(".ends"):
                continue
            if low.startswith(".option"):
                if low != ".options method=gear":
                    outside.append(line)
            elif not low.startswith(".save"):
                inside.append(line)
        head = " ".join([f".subckt placa_{self.tag}", *self.ports])
        place = " ".join([f"X{self.tag}", *(f"x{self.tag}.{p}".lower() for p in self.ports), f"placa_{self.tag}"])
        # ngspice no admite un subcircuito sin pines.
        if not self.ports:
            head, place = f".subckt placa_{self.tag} nada_{self.tag}", f"X{self.tag} nada_{self.tag} placa_{self.tag}"
        return [head, *inside, ".ends", place], outside + current_saves(inside, f"x{self.tag}.")


_KEY = re.compile(r"(?:(v|i)\()?(.*?)\)?$")


def split_key(key: str) -> tuple[str, str]:
    """«v(xb1.net)» → («b1», «v(net)»); «i(r.xb1.r1)» → («b1», «i(r1)»). Lo de fuera, con tag vacío."""
    kind, _, inside = key.partition("(")
    inside = inside[:-1]
    m = re.match(r"(?:([a-z])\.)?x(b\d+)\.(.+)", inside)
    if not m:
        return "", key
    letter, tag, rest = m.groups()
    if letter and "." in rest:
        rest = f"{letter}.{rest}"
    return tag, f"{kind}({rest})"


def split_source(name: str) -> tuple[str, str]:
    tag, key = split_key(f"i({name})")
    return tag, key[2:-1]


class RealSim(LiveSim):
    """La mesa en marcha. Manda lo mismo que la simulación viva y, además, `real_state` con motores, LED y radio."""

    def __init__(self, boards: list[Board], motors: list[Motor], wires: list[tuple[End, End]],
                 emit: Callable[[dict], None], title: str = "", escs: list[Esc] | None = None) -> None:
        self.boards = {b.tag: b for b in boards}
        self.motors = motors
        self.escs = escs or []
        self.wires = wires
        self.outer = Circuit(title or "mesa")
        self.warnings: list[str] = []
        self._routes: dict[str, tuple[str, str]] = {}
        self._sources: dict[str, Callable[[float], float]] = {}
        self.air: deque[dict] = deque(maxlen=AIR_LOG)
        self._flying: list[tuple[float, str, object]] = []
        self._levels: dict[str, float] = {}
        self._turned = {m.ref: 0.0 for m in motors}
        self._readings: dict[str, dict] = {}
        self._hot: dict[str, float] = {}
        self._last = 0.0
        session = SimSession(folder=boards[0].sim.ready.session.folder)
        super().__init__(Ready(session, "", None, None, [], [], "", []), emit, WINDOW_S, title, auto=False)
        self._seen = deque(maxlen=KEEP)
        self.step = min([STEP_S] + [b.sim.step for b in boards if not b.sim.mcu])
        self.controls = {}
        self._place_escs()
        self._place_motors()
        self._place_wires()

    # ---- montaje ----
    def _board(self, name: str) -> Board:
        for b in self.boards.values():
            if b.name.lower() == name.lower():
                return b
        raise RealError(f"No hay ninguna placa «{name}» en la mesa. Están: {', '.join(b.name for b in self.boards.values())}.")

    def _net(self, end: End) -> str:
        board = self._board(end.board)
        part = next((c for r, c in board.sim.ready.components.items() if r.lower() == end.ref.lower()), None)
        if part is None:
            raise RealError(f"{board.name} no tiene {end.ref} en su esquema.")
        pin = part.pins.get(end.pin)
        if pin is None:
            raise RealError(f"{board.name}:{end.ref} no tiene el pin {end.pin}. Tiene: {', '.join(part.pins)}.")
        if not pin.net or pin.net.startswith("unconnected-"):
            raise RealError(f"El pin {end.pin} de {board.name}:{end.ref} no está conectado a nada en el esquema.")
        return board.node(pin.net)

    def _motor(self, end: End) -> Motor | None:
        return None if end.board else next((m for m in self.motors if m.ref.lower() == end.ref.lower()), None)

    def _esc(self, end: End) -> Esc | None:
        return None if end.board else next((e for e in self.escs if e.ref.lower() == end.ref.lower()), None)

    def _place_escs(self) -> None:
        joined: dict[str, dict[str, list[tuple[Motor, int]]]] = {e.ref: {} for e in self.escs}
        for pair in self.wires:
            for one, other in (pair, pair[::-1]):
                esc, motor = self._esc(one), self._motor(other)
                if esc and motor and other.pin.isdigit():
                    joined[esc.ref].setdefault(one.pin.upper(), []).append((motor, int(other.pin)))
        for esc in self.escs:
            self.warnings += esc.attach(joined[esc.ref])
            self.controls.update(esc.add_to(self.outer))
        for board in self.boards.values() if self.escs else ():
            if board.sim.mcu and hasattr(board.sim.mcu[1], "pwm_exact"):
                board.sim.mcu[1].pwm_exact = SERVO_HZ

    def _place_motors(self) -> None:
        for motor in self.motors:
            if motor.driven:                    # ya está puesto, con su ESC
                for k in range(3):
                    self.outer.add(f"R{motor.ref}_cable{k + 1}", [f"{motor.ref}_cable{k + 1}".lower(), "0"], "100Meg")
                continue
            motor.slow_pwm = bool(self._chips())
            nets = [f"{motor.ref}_cable{k + 1}".lower() for k in range(motor.terminals)]
            for net in nets:                    # un cable suelto no deja el cálculo colgado
                self.outer.add(f"R{net}", [net, "0"], "100Meg")
            self.controls.update(motor.add_to(self.outer, nets))

    def _end(self, end: End) -> str:
        motor, esc = self._motor(end), self._esc(end)
        if esc:
            if end.pin.upper() not in esc.pins:
                raise RealError(f"{esc.ref} no tiene {end.pin}. Tiene: {', '.join(esc.pins)}.")
            return esc.node(end.pin)
        if motor is None:
            if not end.board:
                raise RealError(f"No hay ningún motor ni ESC {end.ref} en la mesa.")
            return self._net(end)
        if end.pin not in [str(k + 1) for k in range(motor.terminals)]:
            raise RealError(f"{motor.ref} es {NAMES[motor.kind]}: tiene {motor.terminals} cables, del 1 al {motor.terminals}.")
        return f"{motor.ref}_cable{end.pin}".lower()

    def _place_wires(self) -> None:
        joined: dict[frozenset, bool] = {}
        used = set()
        for k, (a, b) in enumerate(self.wires):
            left, right = self._end(a), self._end(b)
            for end in (a, b):
                if self._motor(end):
                    used.add((end.ref.lower(), end.pin))
            if left != right:
                self.outer.add(f"Rcable{k + 1}", [left, right], f"{CABLE_OHM:g}")
            if a.board and b.board and a.board.lower() != b.board.lower():
                pair = frozenset((self._board(a.board).name, self._board(b.board).name))
                joined[pair] = joined.get(pair, False) or left == right == "0"
        for pair, ground in joined.items():
            if not ground:
                self.warnings.append(f"{' y '.join(sorted(pair))} están unidas por cable pero no por GND: en la mesa no "
                                     "funcionaría. Une también un pin de GND de cada una.")
        for motor in self.motors:
            loose = [str(k + 1) for k in range(motor.terminals) if (motor.ref.lower(), str(k + 1)) not in used]
            if loose:
                self.warnings.append(f"A {motor.ref} le falta conectar {'el cable' if len(loose) == 1 else 'los cables'} "
                                     f"{' y '.join(loose)}.")
            elif motor.kind == "bldc" and not motor.driven and self._straight(motor):
                self.warnings.append(f"{motor.ref} es brushless y va directo a la alimentación: así no gira. Ponle un ESC: "
                                     "sus tres cables a A, B y C del ESC, y el ESC a la batería y a la señal del micro.")
        for esc in self.escs:
            here = {end.pin.upper() for wire in self.wires for end in wire if self._esc(end) is esc}
            loose = [pin for pin in ("BAT", "GND") if pin not in here]
            loose += [f"S{c.number}" for c in esc.channels if c.motor and f"S{c.number}" not in here]
            if loose:
                self.warnings.append(f"A {esc.ref} le falta conectar {' y '.join(loose)}.")

    def _straight(self, motor: Motor) -> bool:
        """¿Dos de sus cables van a la alimentación o a tierra de una placa?"""
        fixed = 0
        for a, b in self.wires:
            end = a if self._motor(b) is motor else b if self._motor(a) is motor else None
            if end is None or not end.board:
                continue
            node = self._net(end)
            tag, _, net = node.partition(".")
            parts = self.boards[tag[1:]].sim.ready.session.circuit.parts if net else []
            fixed += node == "0" or any(p.ref[0].upper() == "V" and net in [n.lower() for n in p.nodes]
                                        and "external" not in p.rest.lower() for p in parts)
        return fixed >= 2

    def _deck(self) -> tuple[str, str, str | None]:
        out, options = [f"* {self.outer.title}"], [".save all", PRECISION]
        for board in self.boards.values():
            inside, outside = board.lines()
            out += inside
            options += outside
        out += self.outer.directives + [p.to_line() for p in self.outer.parts]
        out += list(dict.fromkeys(options)) + [f".tran 1 1e5 0 {self.step:.6g}", ".end"]
        modes = {b.sim.ready.session.compat for b in self.boards.values()} - {""}
        return "\n".join(out) + "\n", next(iter(modes), ""), self.ready.session.folder

    def _explain(self, err: SimulationError) -> Exception:
        without = [f"{b.name}: {r}" for b in self.boards.values() for r in parts_without_model(b.sim.ready.netlist)]
        if without:
            return PanelSimError(no_model_message(without))
        lines = [line for line in str(err).splitlines() if line.strip()]
        return PanelSimError("ngspice no pudo con la mesa. " + (lines[-1] if lines else ""))

    # ---- cada punto ----
    def _chips(self) -> list:
        return [b.sim.mcu[1] for b in self.boards.values() if b.sim.mcu and hasattr(b.sim.mcu[1], "next_edge")]

    def route(self, name: str) -> Callable[[float], float]:
        for esc in self.escs:
            for channel in esc.channels:
                if name == esc.gas_source(channel):
                    return lambda t: channel.gas
        if name.endswith("_seguida"):
            chips = self._chips()
            return lambda t: 0.0 if any(c.pwm_slowed for c in chips) else 1.0
        return super().route(name)

    def _limit_step(self, t: float) -> float:
        """Pasos largos mientras no pasa nada y cortos en cada flanco, para ir a la velocidad del reloj."""
        most = min([self.step] + [max(at - t, WAKE_S) for at, _tag, _packet in self._flying])
        for chip in self._chips():
            wake = chip.next_wake() - t
            if wake > 0:
                most = min(most, max(wake, WAKE_S))
            edge = chip.next_edge(t - EDGE_S / 2) - t
            most = min(most, edge - EDGE_S if edge > 1.5 * EDGE_S else edge + EDGE_S if edge > EDGE_S / 2 else 2 * EDGE_S)
        return most

    def _external(self, name: str, t: float) -> float:
        route = self._sources.get(name)
        if route is None:
            tag, local = split_source(name)
            route = self._sources[name] = (self.boards[tag].sim if tag else self).route(local)
        return route(t)

    def _share(self, values: dict[str, float]) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {tag: {} for tag in ["", *self.boards]}
        routes = self._routes
        for key, value in values.items():
            route = routes.get(key)
            if route is None:
                route = routes[key] = split_key(key)
            out[route[0]][route[1]] = value
        return out

    def _on_step(self, t: float, values: dict[str, float]) -> None:
        if self._halt.is_set():
            return
        shared = self._share(values)
        for tag, board in self.boards.items():
            sim = board.sim
            if sim.mcu and not sim._mcu_burned():
                sim.mcu[0].step(t, shared[tag], sim.mcu[1])
        for esc in self.escs:
            esc.step(t, shared[""])
        self._radio(t)
        self._pace(t, shared)

    def _radio(self, t: float) -> None:
        """Lo que emite cada ESP32 les llega a los demás cuando acaba de pasar por el aire."""
        chips = {tag: b.sim.mcu[1] for tag, b in self.boards.items() if b.sim.mcu}
        for tag, mcu in chips.items():
            for packet in getattr(mcu, "sent", lambda: [])():
                self._flying.append((packet.t + packet.air_s, tag, packet))
        landed = [f for f in self._flying if f[0] <= t]
        if not landed:
            return
        self._flying = [f for f in self._flying if f[0] > t]
        for at, tag, packet in sorted(landed, key=lambda f: f[0]):
            got = [other for other, mcu in chips.items() if other != tag and mcu.hear(t, packet)]
            if getattr(packet, "wants_ack", False):
                chips[tag].heard(t, packet, bool(got))
            self.air.append({"t": at, "from": self.boards[tag].name, "to": [self.boards[o].name for o in got],
                             "how": packet.how, "size": len(packet.data)})

    def _digest(self, t: float, shared: dict[str, dict[str, float]]) -> bool:
        burned = [b.sim._digest(t, shared[tag]) for tag, b in self.boards.items()]
        dt, self._last = max(0.0, t - self._last), t
        smooth = 1 - math.exp(-dt / 0.03)
        for motor in self.motors:
            now = motor.read(shared[""])
            self._turned[motor.ref] = (self._turned[motor.ref] + now["rpm"] * 6 * dt) % 360
            mean = self._readings.setdefault(motor.ref, {k: 0.0 for k in now})
            for k, v in now.items():
                mean[k] += smooth * (v - mean[k])
            # Con el triple de su corriente de trabajo durante unos segundos se cocina.
            heat = self._hot.get(motor.ref, 0.0)
            self._hot[motor.ref] = heat + dt * ((now["amps"] / motor.amps) ** 2 / 9 - heat) / 5
        for board in self.boards.values():
            values = shared[board.tag]
            for ref, key in board.leds:
                name = f"{board.tag}|{ref}"
                before = self._levels.get(name, 0.0)
                self._levels[name] = before + smooth * (abs(board.sim.meters.read(values, key)) - before)
        return any(burned)

    # ---- lo que ve la persona ----
    @property
    def _meters(self):
        return {tag: b.sim.meters for tag, b in self.boards.items()}

    def _names(self) -> dict[tuple[str, str], tuple[str, str]]:
        """{(placa, clave): (nombre, unidad)} de todo lo que se puede medir."""
        out = {}
        shared = self._seen[-1][1] if self._seen else {}
        for tag, board in self.boards.items():
            sample = SimResult("tran", board.sim.meters.named({k: [v] for k, v in shared.get(tag, {}).items()}))
            for key in sample.vectors:
                if key in board.sim.meters.currents or key.startswith("v(") and key[2:-1] in board.sim.nets:
                    name, unit = _label(key, board.sim.names)
                    out[(tag, key)] = (f"{board.name}:{name}", unit)
        return out

    def _choose(self) -> None:
        names = {name.lower(): key for key, (name, _unit) in self._names().items()}
        found = [names.get(p.lower()) for p in self.probes]
        self.missing = [p for p, k in zip(self.probes, found) if k is None]
        self.keys = list(dict.fromkeys(k for k in found if k))

    def _announce(self) -> None:
        names = self._names()
        self.emit({"type": "sim_start", "title": self.title, "window": self.window, "missing": self.missing,
                   "traces": [dict(zip(("name", "unit"), names[k])) for k in self.keys],
                   "nets": [n for n, _u in names.values()], "warnings": self.warnings,
                   "boards": [{"name": b.name, "program": b.program, "assumed": b.sim.ready.assumed,
                               "note": getattr(b.sim.mcu[1], "note", "") if b.sim.mcu else ""} for b in self.boards.values()],
                   "motors": [m.to_dict() for m in self.motors], "escs": [e.to_dict() for e in self.escs], "damage": self._damage()})
        self._state()

    def _damage(self) -> list[dict]:
        out = [{"board": b.name, **f} for b in self.boards.values() for f in b.sim.damage.events()]
        return out

    def _tell_damage(self) -> None:
        self.emit({"type": "sim_damage", "damage": self._damage()})

    def _state(self) -> None:
        controls = [{"board": b.name, **c.info()} for b in self.boards.values() for c in b.sim.controls.values()]
        self.emit({"type": "sim_state", "paused": self.paused, "speed": self.speed, "rate": self.rate, "t": self.now,
                   "controls": controls})

    def _condition(self, motor: Motor) -> str:
        now = self._readings.get(motor.ref) or {}
        if self._hot.get(motor.ref, 0.0) > 1:
            return "hot"
        if abs(now.get("amps", 0)) > 0.6 * motor.stall and abs(now.get("rpm", 0)) < 0.1 * motor.rpm:
            return "stalled"
        return "running" if abs(now.get("rpm", 0)) > 0.01 * motor.rpm else "still"

    def picture(self) -> dict:
        """Cómo está la mesa ahora: para dibujarla en 3D."""
        return {"type": "real_state", "t": self.now,
                "motors": [{"ref": m.ref, "angle": round(self._turned[m.ref], 1), "state": self._condition(m),
                            **{k: float(f"{v:.4g}") for k, v in (self._readings.get(m.ref) or {}).items()}} for m in self.motors],
                "escs": [e.info() for e in self.escs],
                "leds": [{"board": self.boards[tag].name, "ref": ref, "amps": float(f"{amps:.3g}")}
                         for name, amps in self._levels.items() for tag, ref in [name.split("|")]],
                "relays": [{"board": b.name, "ref": r, "on": on} for b in self.boards.values() for r, on in b.sim.pulled.items()],
                "air": list(self.air)[-8:]}

    def _flush(self, force: bool = False) -> None:
        for board in self.boards.values():
            if board.sim.mcu is None:
                continue
            mcu = board.sim.mcu[1]
            lines = [line for line in mcu.serial() if line.strip() and not line.startswith("ksim:")]
            error = getattr(mcu, "error", None)
            fresh = error if error and error != board.sim._mcu_error else None
            if lines or fresh:
                board.sim._mcu_error = fresh or board.sim._mcu_error
                self.emit({"type": "sim_serial", "board": board.name, "lines": lines, **({"error": fresh} if fresh else {})})
        clock = time.monotonic()
        if not self._pending or (not force and clock - self._sent < SEND_S):
            return
        self._sent = clock
        points, self._pending = self._pending, []
        self._send(points)
        self.emit(self.picture())

    def _send(self, points) -> None:
        if not self.keys:
            return
        points = points[::max(1, len(points) // SENT)] if len(points) <= KEEP // 2 else points[::len(points) // 1000 or 1]
        self.emit({"type": "sim_data", "t": [float(f"{t:.10g}") for t, _ in points],
                   "v": [[float(f"{self.boards[tag].sim.meters.read(v[tag], key):.5g}") for _, v in points]
                         for tag, key in self.keys]})

    def _fit(self) -> None:
        self._fit_at = math.inf

    # ---- órdenes ----
    def command(self, action: str, request: dict) -> None:
        if action != "set":
            return super().command(action, request)
        wanted, board = str(request.get("control") or "").lower(), str(request.get("board") or "")
        change = dict(request.get("change") or {})
        head, colon, tail = wanted.partition(":")
        if colon and not board:
            board, wanted = next((b.name for b in self.boards.values() if b.name.lower() == head), head), tail
        with self._wake:
            if board:
                pool = self._board(board).sim.controls.values()
            else:
                label = "lock" if "lock" in change else "load"
                change = {"value": change[label]} if label in change else change
                pool = [c for c in self.controls.values() if c.label == label]
            control = next((c for c in pool if c.ref.lower() == wanted), None)
            if control is None:
                raise ValueError("Ese mando no está en la mesa.")
            control.set(self.now, change)
            if self._started:
                self._state()
            self._wake.notify_all()

    def _stop_programs(self) -> None:
        for board in self.boards.values():
            board.sim._stop_programs()


# ---- montar la mesa de un proyecto ----

_LED = re.compile(r"LED", re.I)


def make_board(name: str, tag: str, ready: Ready, mcu=None, program: str = "") -> Board:
    sim = LiveSim(ready, lambda event: None, WINDOW_S, name, mcu, program, auto=False)
    if mcu and hasattr(mcu[1], "pwm_limit"):
        mcu[1].pwm_limit = PWM_HZ
    board = Board(name, tag, sim, program)
    board.leds = [(ref, f"i({ref.lower()})") for ref, c in ready.components.items() if _LED.search(c.part) and len(c.pins) == 2]
    return board


def _feed_once(readies: dict[str, Ready], wires: list[tuple[End, End]]) -> list[str]:
    """Si una placa recibe su alimentación por un cable, no se le pone además una fuente propia."""
    done = []
    for a, b in wires:
        if not (a.board and b.board):
            continue
        sides = []
        for end in (a, b):
            ready = next((r for n, r in readies.items() if n.lower() == end.board.lower()), None)
            part = ready and next((c for r, c in ready.components.items() if r.lower() == end.ref.lower()), None)
            pin = part and part.pins.get(end.pin)
            net = spice_node(pin.net) if pin and pin.net else "0"
            parts = ready.session.circuit.parts if ready else []
            sides.append((ready, end, net, [p for p in parts if p.ref.startswith("Vauto") and p.nodes[0] == net]))
        (_, _, one, own), (ready, end, two, extra) = sides
        if own and extra and "0" not in (one, two):
            ready.session.circuit.parts = [p for p in ready.session.circuit.parts if p not in extra]
            done.append(f"{end.board} toma {two.rsplit('/', 1)[-1]} de {a.board} por {end.ref}.")
    return done


def _uses_dshot(folder: Path | None) -> bool:
    files = [f for f in folder.rglob("*") if f.suffix in (".ino", ".c", ".cpp", ".h", ".hpp")][:200] if folder else []
    return any("dshot" in f.read_text(encoding="utf-8", errors="replace").lower() for f in files)


def build(project: str, emit: Callable[[dict], None], scene: dict | None = None, kicad_cli: str | None = None,
          say: Callable[[str], None] = lambda text: None) -> tuple[RealSim, list[Path]]:
    """La mesa del proyecto lista para `run()`, y las carpetas de trabajo que hay que borrar al terminar."""
    from .. import proyectos
    from .live_firmware import code_folder, start_program
    from .panel import NothingToSimulate, prepare
    scene = scene or load_scene(project)
    wires = [(End.of(w["from"]), End.of(w["to"])) for w in scene["wires"]]
    try:
        motors, escs = motors_of(scene), escs_of(scene)
    except (MotorError, EscError) as err:
        raise RealError(str(err)) from err
    readies: dict[str, Ready] = {}
    empty: list[str] = []
    for data in scene["boards"]:
        if data.get("off"):
            continue
        say(f"Leyendo {data['name']}…")
        schematic = Path(data["path"]).with_suffix(".kicad_sch")
        try:
            readies[data["name"]] = prepare(str(schematic), [], kicad_cli)
        except NothingToSimulate:
            empty.append(data["name"])
        except PanelSimError as err:
            raise RealError(f"{data['name']}: {err}") from err
    if not readies:
        raise RealError(f"{' y '.join(empty)}: el esquema todavía no tiene piezas." if empty else "No hay ninguna placa en la mesa.")
    powered = _feed_once(readies, wires)
    paths = {b["name"]: Path(b["path"]).with_suffix(".kicad_sch") for b in scene["boards"] if b["name"] in readies}
    macs = addresses({name: code_folder(path) for name, path in paths.items()},
                     {b["name"]: b.get("mac") or "" for b in scene["boards"]})
    boards, folders, programs = [], [], []
    try:
        for i, (name, ready) in enumerate(readies.items()):
            program, about = start_program(str(paths[name]), None, ready.session.circuit, kicad_cli, say, macs[name])
            if program:
                folders.append(program.folder)
                programs.append(program.mcu)
            boards.append(make_board(name, f"b{i + 1}", ready, program and program[:2], about))
        sim = RealSim(boards, motors, wires, emit, proyectos.title(project), escs)
    except BaseException:
        import shutil
        for mcu in programs:
            mcu.stop()
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    sim.warnings += powered
    if escs:
        sim.warnings += [f"El programa de {name} usa DShot, que aquí no se simula: con PWM de 1000 a 2000 µs sí mueve el ESC."
                         for name in readies if _uses_dshot(code_folder(paths[name]))]
    return sim, folders
