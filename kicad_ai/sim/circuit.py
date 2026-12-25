"""Circuito a simular y su netlist de SPICE.

Hay dos formas de tener el circuito:

1. Desde el esquemático real: `kicad-cli sch export netlist --format spice`
   exporta el netlist con los nombres de net jerárquicos de KiCad
   (por ejemplo /Motores/PWM_IZQ). `Circuit.from_spice()` lo lee.
2. Armado por el agente de IA o por una demo, con `Part`.

Sobre ese circuito se aplican, sin tocar el esquemático:
- las propiedades de cada net (longitud, retraso, impedancia): ver netprops.py;
- los pines del microcontrolador emulado: ver firmware_link.py;
- el generador de descargas electrostáticas: ver esd.py.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

GROUND_NAMES = {"0", "gnd", "/gnd", "gnd!"}

# Cuántos nodos tiene cada tipo de elemento de SPICE (letra inicial).
_FIXED_NODES = {"r": 2, "c": 2, "l": 2, "d": 2, "v": 2, "i": 2, "b": 2,
                "e": 4, "g": 4, "f": 2, "h": 2, "q": 3, "j": 3, "m": 4,
                "t": 4, "o": 4, "s": 4, "w": 2, "z": 3}


def spice_node(net: str) -> str:
    """Nombre de nodo válido en ngspice para un net de KiCad. La tierra es 0.
    ngspice no admite espacios ni algunos signos; la barra de la jerarquía sí."""
    if net.strip().lower() in GROUND_NAMES:
        return "0"
    return re.sub(r"[\s=(),]", "_", net.strip())


_INCLUDE_RE = re.compile(r'^(\s*\.(?:include|inc|lib)\s+")([^"]+)(")', re.I | re.M)


def models_from(netlist: str, copy: str | Path, source: str | Path) -> str:
    """El netlist de una copia temporal, con sus modelos apuntando a la carpeta del
    original: la copia se borra antes de que termine de usarse la simulación."""
    here, there = Path(copy).resolve().parent, Path(source).resolve().parent

    def real(m: re.Match) -> str:
        try:
            model = there / Path(m.group(2)).resolve().relative_to(here)
        except ValueError:
            return m.group(0)
        return f"{m.group(1)}{model.as_posix()}{m.group(3)}" if model.is_file() else m.group(0)
    return _INCLUDE_RE.sub(real, netlist)


@dataclass
class Part:
    """Un elemento del circuito. `line` es la línea de SPICE sin los nodos:
    se arma como "<ref> <nodos...> <resto>"."""

    ref: str
    nodes: list[str]
    rest: str = ""
    # componente de KiCad al que pertenece (un integrado puede ser varias
    # líneas de SPICE: su carga, su puente digital...). Por defecto, ref.
    owner: str | None = None
    # elementos XSPICE: los nodos van entre corchetes; "{0}" marca cada nodo
    template: str | None = None

    @property
    def kind(self) -> str:
        return self.ref[:1].lower()

    @property
    def component(self) -> str:
        return self.owner or self.ref

    def to_line(self, rename: dict[str, str] | None = None) -> str:
        rename = rename or {}
        nodes = [rename.get(n, n) for n in self.nodes]
        if self.template is not None:
            return f"{self.ref} " + self.template.format(*nodes)
        return " ".join([self.ref, *nodes, self.rest]).strip()


@dataclass
class Circuit:
    title: str = "circuito"
    parts: list[Part] = field(default_factory=list)
    # líneas que se copian tal cual: .model, .subckt ... .ends, .include, .param
    directives: list[str] = field(default_factory=list)
    # tierra de referencia de las líneas de transmisión y de los instrumentos
    ground: str = "0"

    # ---- construcción ----
    def add(self, ref: str, nodes: list[str], rest: str = "",
            owner: str | None = None) -> Part:
        part = Part(ref, [spice_node(n) for n in nodes], rest, owner=owner)
        self.parts.append(part)
        return part

    def add_xspice(self, ref: str, layout: str, owner: str | None = None) -> Part:
        """Elemento XSPICE con los nodos escritos entre llaves, por ejemplo
        add_xspice("AU2", "[{CLK} {DATA}] [clkd dd] adc1"). Solo los nets
        entre llaves cuentan como nodos del circuito."""
        nodes: list[str] = []

        def take(match):
            nodes.append(spice_node(match.group(1)))
            return "{" + str(len(nodes) - 1) + "}"

        template = re.sub(r"\{([^{}]+)\}", take, layout)
        part = Part(ref, nodes, owner=owner, template=template)
        self.parts.append(part)
        return part

    def part(self, ref: str) -> Part:
        for part in self.parts:
            if part.ref.lower() == ref.lower():
                return part
        raise KeyError(f"No hay ningún componente {ref}")

    def nets(self) -> list[str]:
        seen: dict[str, None] = {}
        for part in self.parts:
            for node in part.nodes:
                if node != "0":
                    seen.setdefault(node, None)
        return list(seen)

    def pins_on(self, net: str) -> list[tuple[Part, int]]:
        """(componente, índice del nodo) de cada pin conectado al net."""
        net = spice_node(net)
        return [(p, i) for p in self.parts for i, n in enumerate(p.nodes) if n == net]

    # ---- lectura de un netlist de SPICE ----
    @classmethod
    def from_spice(cls, text: str) -> "Circuit":
        lines = _join_continuations(text)
        circuit = cls(title=lines[0].strip("* ").strip() if lines else "circuito")
        in_subckt = in_control = False
        for line in lines[1:]:
            stripped = line.strip()
            low = stripped.lower()
            if not stripped or stripped.startswith("*"):
                continue
            # .control es un guion para la consola de ngspice, no parte del circuito
            if low.startswith((".control", ".endc")):
                in_control = low.startswith(".control")
                continue
            if in_control:
                continue
            if low.startswith(".subckt"):
                in_subckt = True
            if in_subckt or stripped.startswith("."):
                if low.startswith((".end", ".tran", ".op", ".ac", ".dc",
                                   ".save", ".probe")) and not low.startswith(".ends"):
                    continue  # el análisis lo pone el simulador
                circuit.directives.append(stripped)
                if low.startswith(".ends"):
                    in_subckt = False
                continue
            circuit.parts.append(_parse_element(stripped))
        return circuit

    @classmethod
    def from_schematic(cls, sch_path: str | Path, kicad_cli: str = "kicad-cli",
                       source: str | Path | None = None) -> "Circuit":
        """Exporta el esquemático (con sus hojas jerárquicas) a SPICE con
        kicad-cli de KiCad 10 y lo lee. No modifica el esquemático. `source` es el
        original cuando se lee una copia: los modelos se toman de su carpeta."""
        from .panel import find_kicad_cli
        exe = find_kicad_cli(None if kicad_cli == "kicad-cli" else kicad_cli)
        if not exe:
            raise FileNotFoundError("No encontré kicad-cli. Viene con KiCad 10.")
        with tempfile.TemporaryDirectory(prefix="kicad_ai_") as tmp:
            out = Path(tmp) / "circuito.cir"
            subprocess.run([exe, "sch", "export", "netlist", "--format", "spice",
                            "--output", str(out), str(sch_path)],
                           check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            netlist = out.read_text(encoding="utf-8", errors="replace")
            return cls.from_spice(models_from(netlist, sch_path, source) if source else netlist)

    # ---- salida ----
    def to_spice(self, analysis: str, extra: list[str] | None = None,
                 rename: dict[str, dict[str, str]] | None = None,
                 save_currents: bool = True, meters=None) -> str:
        """Netlist completo. `rename` cambia nodos de componentes concretos:
        {ref: {nodo_viejo: nodo_nuevo}}; así se intercalan las líneas de
        transmisión sin tocar el resto del circuito. `meters` mide la corriente de cada
        pieza (currents.Meters)."""
        rename = rename or {}
        out = [f"* {self.title}"]
        out += self.directives
        for part in self.parts:
            moved = rename.get(part.ref) or rename.get(part.component) or {}
            nodes = [moved.get(n, n) for n in part.nodes]
            out.append((meters.tap(part, nodes) if meters else replace(part, nodes=nodes)).to_line())
        out += meters.lines if meters else []
        out += extra or []
        if save_currents:
            out += [".save all", *current_saves(out)]
        out.append(analysis)
        out.append(".end")
        return "\n".join(out) + "\n"


_CURRENTS = {"r": ("i",), "c": ("i",), "l": ("i",), "d": ("id",), "s": ("i",), "b": ("i",), "g": ("i",),
             "m": ("id", "ig", "is"), "j": ("id", "ig"), "q": ("ic", "ib", "ie")}
_PIN_SWITCH = re.compile(r"s\w+_gpio\d+(_p)?\s")      # los mandos de los pines del ESP32: su corriente no la mira nadie


def current_saves(lines: list[str], prefix: str = "") -> list[str]:
    """Las órdenes para guardar la corriente de cada pieza. `.options savecurrents` haría lo mismo, pero se mete también
    en los modelos de los fabricantes, y con uno dentro de otro ngspice corrompe su memoria y se cierra."""
    wanted, depth = [], 0
    for line in lines:
        low = line.strip().lower()
        depth += low.startswith(".subckt") - low.startswith(".ends")
        if depth or not low or low[0] not in _CURRENTS or _PIN_SWITCH.match(low):
            continue
        ref = low.split(None, 1)[0]
        wanted += [f"@{ref[0]}.{prefix}{ref}[{which}]" if prefix else f"@{ref}[{which}]" for which in _CURRENTS[ref[0]]]
    return [".save " + " ".join(wanted[i:i + 8]) for i in range(0, len(wanted), 8)]


def _join_continuations(text: str) -> list[str]:
    lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("+") and lines:
            lines[-1] += " " + line[1:].strip()
        else:
            lines.append(line)
    return lines


def _parse_element(line: str) -> Part:
    tokens = line.split()
    ref = tokens[0]
    kind = ref[0].lower()
    if kind == "x":
        # X1 n1 n2 ... modelo param=valor: el modelo es el último antes de los "="
        end = len(tokens)
        for i, tok in enumerate(tokens[1:], start=1):
            if "=" in tok:
                end = i
                break
        nodes = tokens[1:end - 1]
        rest = " ".join(tokens[end - 1:])
        return Part(ref, nodes, rest)
    if kind == "a":
        # XSPICE: todos los tokens menos el último (el modelo) son nodos,
        # sueltos o entre corchetes
        nodes: list[str] = []
        layout: list[str] = []
        for tok in tokens[1:-1]:
            core = tok.strip("[]")
            if core and core.lower() not in ("null", "~"):
                nodes.append(core)
                tok = tok.replace(core, "{" + str(len(nodes) - 1) + "}")
            layout.append(tok.replace("{", "{{").replace("}", "}}")
                          if not core or core.lower() in ("null", "~") else tok)
        layout.append(tokens[-1])
        return Part(ref, nodes, template=" ".join(layout))
    count = _FIXED_NODES.get(kind, 2)
    return Part(ref, tokens[1:1 + count], " ".join(tokens[1 + count:]))
