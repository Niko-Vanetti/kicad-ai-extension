"""Lectura del esquemático tal como está, con los componentes de las
bibliotecas de KiCad, de las extensiones o del usuario.

El simulador no crea símbolos, huellas ni bibliotecas. Usa lo que el
esquemático ya tiene y los campos de simulación de KiCad 10 (Sim.Device,
Sim.Type, Sim.Library, Sim.Name, Sim.Pins, Sim.Params). Un componente sin
esos campos se marca como «sin modelo»: la IA o el usuario le añaden los
campos al mismo símbolo, no uno nuevo.

Este módulo también da el mapa de pines de cada componente (número,
función y net). La tarea del firmware lo usa para comprobar que la vía de
programación (USB, UART con pines de arranque o JTAG) está cableada de
verdad antes de aceptar una subida.
"""

from __future__ import annotations

import re

import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

SIM_FIELDS = ("Sim.Device", "Sim.Type", "Sim.Library", "Sim.Name", "Sim.Pins",
              "Sim.Params", "Sim.Enable")
# Símbolos que KiCad simula sin modelo aparte (por la letra de la referencia
# y su valor), según el simulador de KiCad 10.
_IMPLICIT = {"R", "C", "L"}


# ---------------------------------------------------------------------------
# Lector de expresiones S (el formato de los netlists de KiCad)

# Una pieza por coincidencia: paréntesis, cadena (también sin cerrar al final) o símbolo.
_SEXPR_TOKEN = re.compile(r'[()]|"((?:[^"\\]|\\.)*\\?)(?:"|\Z)|[^\s()"]+', re.S)
_SEXPR_ESCAPE = re.compile(r"\\(.)", re.S)


def parse_sexpr(text: str):
    """Árbol de listas y cadenas. Una barra invertida en una cadena deja pasar el
    carácter siguiente tal cual. Lee con una expresión regular en vez de carácter a
    carácter: 5,8 MB de placa pasan de 1,5 s a 0,9 s con el mismo árbol."""
    stack: list[list] = [[]]
    top = stack[0]
    for m in _SEXPR_TOKEN.finditer(text):
        tok = m.group(0)
        first = tok[0]
        if first == "(":
            top = []
            stack.append(top)
        elif first == ")":
            done = stack.pop()
            top = stack[-1]
            top.append(done)
        elif first == '"':
            value = m.group(1)
            top.append(_SEXPR_ESCAPE.sub(r"\1", value) if "\\" in value else value)
        else:
            top.append(tok)
    return stack[0][0] if stack[0] else []


def _children(node, name: str):
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == name]


def _value(node, name: str, default: str = "") -> str:
    for c in _children(node, name):
        if len(c) > 1 and isinstance(c[1], str):
            return c[1]
    return default


# ---------------------------------------------------------------------------

@dataclass
class Pin:
    number: str
    function: str
    type: str
    net: str


@dataclass
class Component:
    ref: str
    value: str
    footprint: str = ""
    lib: str = ""
    part: str = ""
    sheet: str = "/"
    fields: dict[str, str] = field(default_factory=dict)
    pins: dict[str, Pin] = field(default_factory=dict)

    @property
    def sim_fields(self) -> dict[str, str]:
        return {k: v for k, v in self.fields.items() if k in SIM_FIELDS}

    @property
    def simulable(self) -> bool:
        if self.fields.get("Sim.Enable", "1") in ("0", "false"):
            return False
        if self.sim_fields:
            return True
        prefix = "".join(ch for ch in self.ref if ch.isalpha()).upper()
        return prefix in _IMPLICIT

    def to_dict(self) -> dict:
        return {"ref": self.ref, "value": self.value, "footprint": self.footprint,
                "library": f"{self.lib}:{self.part}" if self.lib else self.part,
                "sheet": self.sheet, "simulable": self.simulable,
                "sim_fields": self.sim_fields,
                "pins": [vars(p) for p in sorted(self.pins.values(),
                                                  key=lambda p: _natural(p.number))]}


def _natural(text: str):
    digits = "".join(ch for ch in text if ch.isdigit())
    return (int(digits) if digits else 0, text)


@dataclass
class Schematic:
    components: dict[str, Component] = field(default_factory=dict)
    nets: dict[str, list[tuple[str, str]]] = field(default_factory=dict)

    @classmethod
    def from_netlist(cls, text: str) -> "Schematic":
        """Lee el netlist de KiCad (formato kicadsexpr)."""
        root = parse_sexpr(text)
        sch = cls()
        for comps in _children(root, "components"):
            for comp in _children(comps, "comp"):
                c = Component(ref=_value(comp, "ref"), value=_value(comp, "value"),
                              footprint=_value(comp, "footprint"))
                for lib in _children(comp, "libsource"):
                    c.lib, c.part = _value(lib, "lib"), _value(lib, "part")
                for sp in _children(comp, "sheetpath"):
                    c.sheet = _value(sp, "names", "/")
                for fields in _children(comp, "fields"):
                    for f in _children(fields, "field"):
                        name = _value(f, "name")
                        val = next((x for x in f[1:] if isinstance(x, str)), "")
                        if name:
                            c.fields[name] = val
                for prop in _children(comp, "property"):
                    name = _value(prop, "name")
                    if name:
                        c.fields.setdefault(name, _value(prop, "value"))
                sch.components[c.ref] = c
        for nets in _children(root, "nets"):
            for net in _children(nets, "net"):
                name = _value(net, "name")
                members = []
                for node in _children(net, "node"):
                    ref, pin = _value(node, "ref"), _value(node, "pin")
                    members.append((ref, pin))
                    comp = sch.components.get(ref)
                    if comp is not None:
                        comp.pins[pin] = Pin(pin, _value(node, "pinfunction"),
                                             _value(node, "pintype"), name)
                sch.nets[name] = members
        return sch

    @classmethod
    def from_file(cls, sch_path: str | Path, kicad_cli: str = "kicad-cli") -> "Schematic":
        from .panel import find_kicad_cli
        exe = find_kicad_cli(None if kicad_cli == "kicad-cli" else kicad_cli)
        if not exe:
            raise FileNotFoundError("No encontré kicad-cli. Viene con KiCad 10.")
        with tempfile.TemporaryDirectory(prefix="kicad_ai_") as tmp:
            out = Path(tmp) / "netlist.net"
            subprocess.run([exe, "sch", "export", "netlist", "--format", "kicadsexpr",
                            "--output", str(out), str(sch_path)],
                           check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            return cls.from_netlist(out.read_text(encoding="utf-8", errors="replace"))

    # ---- consultas ----
    def pin(self, ref: str, pin_or_function: str) -> Pin | None:
        """Busca un pin por número o por función (GPIO12, USB_D+, EN...)."""
        comp = self.components.get(ref)
        if comp is None:
            return None
        if pin_or_function in comp.pins:
            return comp.pins[pin_or_function]
        wanted = pin_or_function.upper()
        for p in comp.pins.values():
            names = {x.strip().upper() for x in p.function.replace("/", " ").split()}
            if p.function.upper() == wanted or wanted in names:
                return p
        return None

    def net_of(self, ref: str, pin_or_function: str) -> str | None:
        p = self.pin(ref, pin_or_function)
        return p.net if p else None

    def members(self, net: str) -> list[tuple[str, str]]:
        return list(self.nets.get(net, []))

    def connected_to(self, ref: str, pin_or_function: str) -> list[dict]:
        """Qué otros pines comparten net con ese pin (para seguir una vía de
        programación hasta su conector)."""
        p = self.pin(ref, pin_or_function)
        if p is None or not p.net or p.net.startswith("unconnected-"):
            return []
        out = []
        for r, num in self.members(p.net):
            if (r, num) == (ref, p.number):
                continue
            other = self.components.get(r)
            fn = other.pins[num].function if other and num in other.pins else ""
            out.append({"ref": r, "pin": num, "function": fn, "net": p.net})
        return out

    def unsimulated(self) -> list[dict]:
        """Componentes que todavía no tienen modelo de simulación."""
        return [{"ref": c.ref, "value": c.value,
                 "library": f"{c.lib}:{c.part}" if c.lib else c.part}
                for c in self.components.values() if not c.simulable]
