"""Banco de simulación: un archivo JSON pequeño que guarda la simulación de un
proyecto y se convierte a un netlist de ngspice.

El circuito no se copia al banco. Sale siempre del esquemático (o de un
netlist suelto), así nunca hay dos versiones del mismo circuito. El banco solo
guarda lo que KiCad no guarda: el análisis, las longitudes por net, los
generadores de prueba, las puntas de los instrumentos, el microcontrolador
emulado, las pruebas de ESD y las reglas del fabricante.

Ejemplo mínimo (proyecto.sim.json):

    {
      "format": "kicad-ai-sim",
      "version": 1,
      "schematic": "proyecto.kicad_sch",
      "analysis": {"type": "tran", "step": "1n", "stop": "1u"}
    }

Para pasarlo a ngspice:

    python -m kicad_ai.sim.bench proyecto.sim.json -o proyecto.cir
    ngspice proyecto.cir

El netlist que sale es SPICE normal: se puede abrir en ngspice, en el motor de
otra persona o en cualquier herramienta que lea SPICE.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .circuit import Circuit, Part, spice_node
from .engine import SimResult
from .netprops import NetLine
from .session import SimSession

FORMAT = "kicad-ai-sim"
VERSION = 1
SUFFIX = ".sim.json"

# Claves que esta versión entiende. Las demás se guardan tal cual al volver a
# escribir el archivo, para no perder lo que haya puesto una versión más nueva.
_KNOWN = {"format", "version", "title", "schematic", "board", "netlist", "parts",
          "directives", "analysis", "engine", "nets", "sources", "probes", "mcu",
          "esd", "fab", "on_board", "spice"}

_ANALYSES = {
    "op": [],
    "tran": ["step", "stop", "start", "max_step"],
    "ac": ["sweep", "points", "start", "stop"],
    "dc": ["source", "start", "stop", "step"],
}


class BenchError(ValueError):
    """El archivo del banco no se puede leer o usar."""


@dataclass
class Bench:
    title: str = ""
    # De dónde sale el circuito: uno de los tres. Rutas relativas al banco.
    schematic: str | None = None
    netlist: str | None = None
    parts: list[dict] = field(default_factory=list)
    directives: list[str] = field(default_factory=list)
    # Placa real (opcional): para simular sobre el cobre.
    board: str | None = None
    on_board: bool = False
    analysis: dict | str = field(default_factory=lambda: {"type": "tran", "step": "1n",
                                                          "stop": "1u"})
    engine: dict = field(default_factory=lambda: {"prefer": "auto"})
    nets: dict[str, dict] = field(default_factory=dict)
    sources: list[dict] = field(default_factory=list)
    probes: list[dict] = field(default_factory=list)
    mcu: dict | None = None
    esd: list[dict] = field(default_factory=list)
    fab: dict | None = None
    spice: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    # ---- archivo -------------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict) -> "Bench":
        if not isinstance(data, dict):
            raise BenchError("El banco tiene que ser un objeto JSON.")
        if data.get("format", FORMAT) != FORMAT:
            raise BenchError(f"No es un banco de simulación ({data.get('format')!r}).")
        version = data.get("version", VERSION)
        if not isinstance(version, int) or version > VERSION:
            raise BenchError(f"El banco es de la versión {version}; esta extensión lee "
                             f"hasta la {VERSION}. Actualiza la extensión.")
        sources = [k for k in ("schematic", "netlist", "parts") if data.get(k)]
        if len(sources) > 1:
            raise BenchError("Usa solo una fuente del circuito: schematic, netlist o parts.")
        bench = cls(
            title=str(data.get("title", "")),
            schematic=data.get("schematic"),
            netlist=data.get("netlist"),
            parts=list(data.get("parts") or []),
            directives=list(data.get("directives") or []),
            board=data.get("board"),
            on_board=bool(data.get("on_board", False)),
            analysis=data.get("analysis") or {"type": "op"},
            engine=dict(data.get("engine") or {"prefer": "auto"}),
            nets=dict(data.get("nets") or {}),
            sources=list(data.get("sources") or []),
            probes=list(data.get("probes") or []),
            mcu=data.get("mcu"),
            esd=list(data.get("esd") or []),
            fab=data.get("fab"),
            spice=list(data.get("spice") or []),
            extra={k: v for k, v in data.items() if k not in _KNOWN},
        )
        analysis_line(bench.analysis)   # avisa ya si el análisis está mal
        for part in bench.parts:
            _check_part(part)
        return bench

    def to_dict(self) -> dict:
        out: dict[str, Any] = {"format": FORMAT, "version": VERSION}
        if self.title:
            out["title"] = self.title
        for key in ("schematic", "netlist"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        if self.parts:
            out["parts"] = self.parts
        if self.directives:
            out["directives"] = self.directives
        if self.board:
            out["board"] = self.board
            out["on_board"] = self.on_board
        out["analysis"] = self.analysis
        if self.engine and self.engine != {"prefer": "auto"}:
            out["engine"] = self.engine
        for key in ("nets", "sources", "probes", "mcu", "esd", "fab", "spice"):
            value = getattr(self, key)
            if value:
                out[key] = value
        out.update(self.extra)
        return out

    @classmethod
    def load(cls, path: str | Path) -> "Bench":
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as err:
            raise BenchError(f"{path.name}: JSON mal formado en la línea {err.lineno}, "
                             f"columna {err.colno}.") from err
        return cls.from_dict(data)

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        text = json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n"
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)          # nunca deja el archivo a medio escribir
        return path

    # ---- circuito ------------------------------------------------------
    def circuit(self, base: str | Path = ".", kicad_cli: str = "kicad-cli") -> Circuit:
        base = Path(base)
        if self.schematic:
            circuit = Circuit.from_schematic(base / self.schematic, kicad_cli=kicad_cli)
        elif self.netlist:
            circuit = Circuit.from_spice((base / self.netlist).read_text(encoding="utf-8", errors="replace"))
        elif self.parts:
            circuit = Circuit(title=self.title or "circuito")
            for part in self.parts:
                circuit.add(part["ref"], list(part["nodes"]), str(part.get("value", "")),
                            owner=part.get("owner"))
        else:
            raise BenchError("El banco no dice de dónde sale el circuito: pon schematic, "
                             "netlist o parts.")
        if self.title:
            circuit.title = self.title
        circuit.directives += self.directives
        for src in self.sources:
            circuit.parts.append(_source_part(src))
        return circuit

    def session(self, base: str | Path = ".", kicad_cli: str = "kicad-cli",
                circuit: Circuit | None = None, mcu_pins=None) -> SimSession:
        """Arma la sesión del simulador. `circuit` evita volver a exportar el
        esquemático si ya está leído; `mcu_pins` es el microcontrolador
        emulado (lo da el gestor de firmware) para el bloque mcu."""
        base = Path(base)
        session = SimSession(circuit=circuit or self.circuit(base, kicad_cli))
        session.analysis = analysis_line(self.analysis)
        session.prefer = str(self.engine.get("prefer", "auto"))
        if "vdd" in self.engine:
            session.vdd = float(self.engine["vdd"])
        for net, props in self.nets.items():
            session.lines[net] = _net_line(net, props)
        if self.board:
            from .board import Board, apply_fab_rules
            from .pcb import BoardDeck
            board = Board.from_pcb_file(str(base / self.board))
            if self.fab:
                board = apply_fab_rules(board, self.fab)
            session.board = board
            session.pcb = BoardDeck(board)
            session.on_board = self.on_board
        if self.mcu and mcu_pins is not None:
            from .firmware_link import McuAttachment
            keys = ("ref", "outputs", "inputs", "r_out_ohm", "c_in_f")
            session.mcu = (McuAttachment(**{k: self.mcu[k] for k in keys if k in self.mcu}),
                           mcu_pins)
            session.live = bool(self.mcu.get("live", False))
        return session

    def to_spice(self, base: str | Path = ".", kicad_cli: str = "kicad-cli",
                 circuit: Circuit | None = None) -> str:
        """El netlist completo de ngspice, con las líneas de transmisión, los
        generadores y, si on_board, el cobre de la placa."""
        deck = self.session(base, kicad_cli, circuit).deck()
        if not self.spice:
            return deck
        lines = deck.rstrip("\n").split("\n")
        # las líneas extra van antes del análisis y del .end
        return "\n".join(lines[:-2] + self.spice + lines[-2:]) + "\n"

    @classmethod
    def from_session(cls, session: SimSession, **sources) -> "Bench":
        """Guarda el estado de una sesión. `sources` da de dónde sale el
        circuito (schematic=..., netlist=... o board=...)."""
        bench = cls(**sources)
        bench.analysis = parse_analysis(session.analysis)
        if session.prefer != "auto":
            bench.engine["prefer"] = session.prefer
        if session.vdd != 3.3:
            bench.engine["vdd"] = session.vdd
        for net, line in session.lines.items():
            if line.source == "manual":
                data = line.to_dict()
                data.pop("net")
                data.pop("source")
                data["delay_ps_per_mm"] = line.delay_ps_per_mm   # sin redondear
                bench.nets[net] = {k: v for k, v in data.items() if v not in (None, {})}
        bench.on_board = bool(session.on_board)
        if session.mcu:
            att = session.mcu[0]
            bench.mcu = {"ref": att.ref, "outputs": att.outputs, "inputs": att.inputs,
                         "r_out_ohm": att.r_out_ohm, "c_in_f": att.c_in_f,
                         "live": session.live}
        return bench


# ---------------------------------------------------------------------------
# Piezas del formato

def analysis_line(analysis: dict | str) -> str:
    """{"type": "tran", "step": "1n", "stop": "1u"} -> ".tran 1n 1u"."""
    if isinstance(analysis, str):
        line = analysis.strip()
        if not line.startswith("."):
            raise BenchError(f"Análisis no válido: {analysis!r}")
        return line
    kind = str(analysis.get("type", "")).lower()
    if kind not in _ANALYSES:
        raise BenchError(f"Análisis desconocido {kind!r}; usa op, tran, ac o dc.")
    if kind == "op":
        return ".op"
    if kind == "tran":
        _need(analysis, "step", "stop")
        args = [analysis["step"], analysis["stop"]]
        if "start" in analysis or "max_step" in analysis:
            args.append(analysis.get("start", 0))
        if "max_step" in analysis:
            args.append(analysis["max_step"])
        return ".tran " + " ".join(str(a) for a in args)
    if kind == "ac":
        _need(analysis, "points", "start", "stop")
        sweep = str(analysis.get("sweep", "dec")).lower()
        if sweep not in ("dec", "oct", "lin"):
            raise BenchError("sweep del análisis ac: dec, oct o lin.")
        return f".ac {sweep} {analysis['points']} {analysis['start']} {analysis['stop']}"
    _need(analysis, "source", "start", "stop", "step")
    return (f".dc {analysis['source']} {analysis['start']} {analysis['stop']} "
            f"{analysis['step']}")


def parse_analysis(line: str) -> dict | str:
    """Lo contrario de analysis_line. Si no lo reconoce, guarda la línea tal cual."""
    tokens = line.split()
    if not tokens:
        return {"type": "op"}
    kind = tokens[0].lower().lstrip(".")
    if kind == "op" and len(tokens) == 1:
        return {"type": "op"}
    if kind == "tran" and 3 <= len(tokens) <= 5:
        out = {"type": "tran", "step": tokens[1], "stop": tokens[2]}
        if len(tokens) >= 4:
            out["start"] = tokens[3]
        if len(tokens) == 5:
            out["max_step"] = tokens[4]
        return out
    if kind == "ac" and len(tokens) == 5:
        return {"type": "ac", "sweep": tokens[1], "points": tokens[2], "start": tokens[3],
                "stop": tokens[4]}
    if kind == "dc" and len(tokens) == 5:
        return {"type": "dc", "source": tokens[1], "start": tokens[2], "stop": tokens[3],
                "step": tokens[4]}
    return line


def _need(analysis: dict, *keys: str) -> None:
    missing = [k for k in keys if k not in analysis]
    if missing:
        raise BenchError(f"Al análisis {analysis.get('type')} le falta: {', '.join(missing)}.")


def _check_part(part: dict) -> None:
    if not isinstance(part, dict) or "ref" not in part or "nodes" not in part:
        raise BenchError(f"Cada pieza necesita ref y nodes: {part!r}")
    if not re.match(r"^[A-Za-z][\w.]*$", str(part["ref"])):
        raise BenchError(f"Referencia no válida: {part['ref']!r}")


def _net_line(net: str, props: dict) -> NetLine:
    if "driver" not in props:
        raise BenchError(f"El net {net} necesita driver (quién maneja la señal).")
    line = NetLine(net=net, driver=props["driver"], length_mm=props.get("length_mm"),
                   branches=dict(props.get("branches") or {}),
                   z0_ohm=float(props.get("z0_ohm", 50.0)))
    if "delay_ps_per_mm" in props:
        line.delay_ps_per_mm = float(props["delay_ps_per_mm"])
    elif "er" in props:
        from .netprops import delay_ps_per_mm
        line.delay_ps_per_mm = delay_ps_per_mm(float(props["er"]))
    return line


def _source_part(src: dict) -> Part:
    """Generador del banco de pruebas conectado entre dos nets, sin tocar el
    esquemático: {"name": "GEN1", "net": "/CLK", "wave": "PULSE(0 3.3 0 1n 1n 5n 10n)"}.
    La letra de name dice si es de tensión (V) o de corriente (I)."""
    name = str(src.get("name", ""))
    if not re.match(r"^[VvIi]\w+$", name):
        raise BenchError(f"El generador {name!r} tiene que llamarse V... o I...")
    if "net" not in src or "wave" not in src:
        raise BenchError(f"Al generador {name} le falta net o wave.")
    ref = spice_node(src.get("ref_net", "0"))
    return Part(name, [spice_node(src["net"]), ref], str(src["wave"]), owner="banco")


# ---------------------------------------------------------------------------
# Motor

_BOUND_RE = re.compile(r"cota de error certificada maxima = ([-+\d.eE]+) V \(nodo (\S+)\)")


def certified_error_bound(result: SimResult) -> dict | None:
    """Si el motor es UltraSPICE (el ngspice acelerado de MultiEDA), cada
    simulación dice cuánto se puede fiar del resultado. Con el ngspice normal
    devuelve None."""
    worst = None
    for line in result.log:
        match = _BOUND_RE.search(line)
        if match:
            value = float(match.group(1))
            if worst is None or value > worst["volts"]:
                worst = {"volts": value, "node": match.group(2)}
    return worst


# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convierte un banco de simulación (.sim.json) en un netlist de ngspice.")
    parser.add_argument("bench", help="archivo .sim.json")
    parser.add_argument("-o", "--output", help="netlist de salida (.cir); por defecto, "
                        "en pantalla")
    parser.add_argument("--kicad-cli", default="kicad-cli")
    args = parser.parse_args(argv)
    path = Path(args.bench)
    try:
        deck = Bench.load(path).to_spice(path.parent, args.kicad_cli)
    except (BenchError, FileNotFoundError) as err:
        print(f"Error: {err}", file=sys.stderr)
        return 1
    if args.output:
        Path(args.output).write_text(deck, encoding="utf-8")
    else:
        sys.stdout.write(deck)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
