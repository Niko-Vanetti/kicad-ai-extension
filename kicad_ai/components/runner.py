"""Ejecuta netlists en ngspice y devuelve los valores medidos.

Cada netlist de comprobación imprime líneas "KAI <nombre> <valor>" desde su
bloque .control. El simulador de circuito de la extensión usa libngspice;
cualquier objeto con el método run(netlist) -> dict sirve aquí, así que ese
simulador puede reemplazar a NgspiceCLI sin cambiar nada más.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol

_KAI = re.compile(r"^KAI\s+(\S+)\s+(\S+)", re.MULTILINE)


class SpiceRunner(Protocol):
    name: str

    def run(self, netlist: str) -> dict[str, float]: ...


class SpiceError(RuntimeError):
    pass


class NgspiceCLI:
    """ngspice en modo batch (paquete del sistema o el que indique
    KICAD_AI_NGSPICE)."""

    name = "ngspice-cli"

    def __init__(self, executable: str, timeout_s: float = 30.0):
        self.executable = executable
        self.timeout_s = timeout_s
        self._version: str | None = None

    def version(self) -> str:
        if self._version is None:
            out = subprocess.run([self.executable, "--version"], capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=self.timeout_s).stdout
            m = re.search(r"ngspice-(\S+)", out)
            self._version = m.group(1) if m else "desconocida"
        return self._version

    def run(self, netlist: str) -> dict[str, float]:
        with tempfile.TemporaryDirectory(prefix="kai-spice-") as tmp:
            path = Path(tmp) / "check.cir"
            path.write_text(netlist, encoding="utf-8")
            proc = subprocess.run([self.executable, "-b", str(path)], capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=self.timeout_s, cwd=tmp)
        values = {}
        for key, raw in _KAI.findall(proc.stdout):
            try:
                values[key] = float(raw)
            except ValueError:
                continue
        if not values:
            tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-8:])
            raise SpiceError(f"ngspice no devolvió resultados:\n{tail}")
        return values


class NgspiceDLL:
    """La biblioteca de ngspice que trae KiCad: en Windows no viene el programa suelto."""

    name = "ngspice"

    def version(self) -> str:
        return "de KiCad 10"

    def run(self, netlist: str) -> dict[str, float]:
        from ..sim.engine import NgspiceShared, SimulationError, find_library
        try:
            log = NgspiceShared.get(find_library()).script(netlist)
        except SimulationError as exc:
            raise SpiceError(f"ngspice no pudo simular:\n{exc}") from exc
        values = {}
        for key, raw in _KAI.findall("\n".join(log)):
            try:
                values[key] = float(raw)
            except ValueError:
                continue
        if not values:
            raise SpiceError("ngspice no devolvió resultados:\n" + "\n".join(log[-8:]))
        return values


_LIBRARY_SUFFIXES = (".so", ".dll", ".dylib")


def _is_library(path: str) -> bool:
    name = Path(path).name.lower()
    return name.endswith(_LIBRARY_SUFFIXES) or ".so." in name


def find_runner() -> NgspiceCLI | None:
    """El programa ngspice. KICAD_AI_NGSPICE_BIN lo fija; KICAD_AI_NGSPICE es
    la biblioteca compartida que usa el simulador (sim/engine.py), así que
    solo cuenta aquí si apunta a un programa y no a una biblioteca."""
    exe = os.environ.get("KICAD_AI_NGSPICE_BIN")
    lib_or_exe = os.environ.get("KICAD_AI_NGSPICE")
    if not exe and lib_or_exe and not _is_library(lib_or_exe):
        exe = lib_or_exe
    exe = exe or shutil.which("ngspice")
    if exe:
        return NgspiceCLI(exe)
    from ..sim.engine import find_library
    return NgspiceDLL() if find_library() else None
