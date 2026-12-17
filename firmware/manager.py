"""Gestor de firmware: compila, "sube" a la placa simulada, la ejecuta y pasa
los pines al simulador del circuito.

    manager = FirmwareManager()
    manager.status("esp32c6")                       # qué hay y qué falta
    build = manager.build("mi_proyecto", "esp32c6")   # idf.py set-target + build
    image = manager.flash(build)                      # imagen de flash completa
    result = manager.run(build, image, backend="auto", probes=probes)
    # los pines van solos a manager.pins (PinBridge) si el emulador los ve
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from . import build as build_mod
from .backends import QemuBackend, SimBackend, SimResult, SimRun, SimulationError, WokwiBackend
from .netlist import export_netlist_command, find_esp32_refs, parse_netlist
from .pin_bridge import PinBridge, PinProbe, probes_from_nodes
from .project import create_idf_project
from .targets import Target, all_targets, get_target
from .toolchain import LineSink, ToolStatus, detect_tools, install_plan


class FirmwareError(RuntimeError):
    pass


class FirmwareManager:
    def __init__(self, workdir: Path | None = None,
                 detect: Callable[[], ToolStatus] = detect_tools,
                 pins: PinBridge | None = None) -> None:
        self.workdir = Path(workdir or Path(tempfile.gettempdir()) / "kicad-ai-firmware")
        self._detect = detect
        self._tools: ToolStatus | None = None
        self.pins = pins or PinBridge()

    # ---- herramientas ----------------------------------------------------

    def tools(self, refresh: bool = False) -> ToolStatus:
        if self._tools is None or refresh:
            self._tools = self._detect()
        return self._tools

    def targets(self) -> list[dict]:
        return [t.summary() for t in all_targets()]

    def status(self, target_id: str) -> dict:
        target = get_target(target_id)
        tools = self.tools(refresh=True)
        backends = {b.name: b.unavailable_reason(target, tools) or "listo"
                    for b in self._backends()}
        return {"target": target.summary(), "tools": tools.to_dict(),
                "backends": backends, "missing": install_plan(target, tools)}

    # ---- proyecto y compilación -----------------------------------------

    def new_project(self, path: Path, name: str = "firmware", blink_gpio: int = 2) -> list[str]:
        return [str(p) for p in create_idf_project(Path(path), name, blink_gpio)]

    def build(self, project: Path, target_id: str, kind: str = "auto",
              on_line: LineSink | None = None) -> build_mod.BuildResult:
        """kind: "idf", "arduino" o "auto" (Arduino si hay un .ino en la carpeta)."""
        target = get_target(target_id)
        project = Path(project)
        tools = self.tools()
        if kind == "auto":
            kind = "arduino" if any(project.glob("*.ino")) else "idf"
        if kind == "arduino":
            if not tools.arduino_cli:
                raise FirmwareError("Falta arduino-cli para compilar el sketch.")
            return build_mod.build_arduino(tools.arduino_cli, project, target, on_line)
        if tools.idf is None:
            steps = install_plan(target, tools, want_qemu=False)
            raise FirmwareError("ESP-IDF no está instalado. Pasos: "
                                + "; ".join(s["what"] for s in steps))
        return build_mod.build_idf(tools.idf, project, target, on_line)

    def flash(self, build: build_mod.BuildResult, out: Path | None = None) -> Path:
        """"Sube" el firmware: arma la imagen de flash que carga la placa simulada."""
        out = Path(out or build.build_dir / f"flash_{build.target}.bin")
        return build_mod.merge_flash_image(build, out)

    # ---- pines del esquema ------------------------------------------------

    def probes_from_netlist(self, netlist: Path, mcu_ref: str | None = None) -> list[PinProbe]:
        nodes = parse_netlist(Path(netlist).read_text(encoding="utf-8"))
        if mcu_ref is None:
            refs = find_esp32_refs(nodes)
            if not refs:
                raise FirmwareError("No encontré un ESP32 en la netlist (pines IOx o GPIOx).")
            mcu_ref = refs[0]
        return probes_from_nodes(nodes, mcu_ref)

    def probes_from_schematic(self, schematic: Path, mcu_ref: str | None = None) -> list[PinProbe]:
        tools = self.tools()
        if not tools.kicad_cli:
            raise FirmwareError("Falta kicad-cli (viene con KiCad) para leer el esquemático.")
        out = self.workdir / (Path(schematic).stem + ".net")
        out.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(export_netlist_command(tools.kicad_cli, Path(schematic), out),
                              capture_output=True, text=True, timeout=120)
        if done.returncode != 0:
            raise FirmwareError("kicad-cli no pudo exportar la netlist:\n" + done.stderr[-2000:])
        return self.probes_from_netlist(out, mcu_ref)

    # ---- ejecución --------------------------------------------------------

    def _backends(self, project: Path | None = None,
                  build_dir: Path | None = None) -> list[SimBackend]:
        return [WokwiBackend(), QemuBackend(project, build_dir)]

    def pick_backend(self, target: Target, want_pins: bool, backend: str = "auto",
                     project: Path | None = None, build_dir: Path | None = None) -> SimBackend:
        tools = self.tools()
        options = self._backends(project, build_dir)
        if backend != "auto":
            chosen = next((b for b in options if b.name == backend), None)
            if chosen is None:
                raise FirmwareError(f"Emulador desconocido: {backend}")
            reason = chosen.unavailable_reason(target, tools)
            if reason:
                raise FirmwareError(reason)
            return chosen
        order = options if want_pins else list(reversed(options))  # local primero si no hay pines
        reasons = []
        for b in order:
            reason = b.unavailable_reason(target, tools)
            if reason is None:
                return b
            reasons.append(f"{b.name}: {reason}")
        raise FirmwareError(f"No hay emulador listo para {target.name}. " + " ".join(reasons))

    def run(self, build: build_mod.BuildResult, image: Path, backend: str = "auto",
            probes: list[PinProbe] | None = None, timeout_ms: int = 10_000,
            expect_text: str | None = None, fail_text: str | None = None,
            project: Path | None = None, on_line: LineSink | None = None) -> SimResult:
        target = get_target(build.target)
        probes = probes or []
        chosen = self.pick_backend(target, bool(probes), backend, project, build.build_dir)
        sim = SimRun(target, Path(image), self.workdir / f"{chosen.name}_{target.id}",
                     build.elf, probes, timeout_ms, expect_text, fail_text)
        sim.workdir.mkdir(parents=True, exist_ok=True)
        try:
            result = chosen.run(sim, self.tools(), on_line)
        except SimulationError as exc:
            raise FirmwareError(str(exc)) from exc
        if result.trace is not None:
            self.pins.publish(result.trace)
        elif probes and not chosen.sees_pins:
            result.note = (result.note + " Para ver los pines en el esquema usa Wokwi.").strip()
        return result
