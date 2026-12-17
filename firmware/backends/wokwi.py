"""Wokwi: simula GPIO y periféricos de casi toda la familia ESP32.

La simulación corre en la nube de Wokwi (el firmware se sube allí) con el
token de WOKWI_CLI_TOKEN. Para leer los pines, el diagrama lleva analizadores
lógicos (8 canales cada uno) conectados a cada GPIO de interés, y wokwi-cli
los exporta en VCD al terminar.

Sin comprobar todavía contra una simulación real (ver targets.json,
"pins_verified"): el nombre de los pines de cada placa ("esp:4") y el nombre
de los canales del analizador dentro del VCD ("D0"..."D7").
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ..pin_bridge import PinEdge, PinProbe, PinTrace
from ..targets import Target, wokwi_settings
from ..toolchain import LineSink, ToolStatus, run_streaming
from ..vcd import VcdFile, parse_vcd
from .base import SimBackend, SimResult, SimRun, SimulationError

CHANNELS_PER_ANALYZER = 8


def pin_name(gpio: int) -> str:
    return wokwi_settings()["pin_format"].format(gpio=gpio)


def build_diagram(target: Target, probes: list[PinProbe]) -> dict:
    if not target.wokwi:
        raise SimulationError(f"Wokwi no simula {target.name}.")
    parts = [{"type": target.wokwi["board"], "id": "esp", "top": 0, "left": 0, "attrs": {}}]
    connections = [
        ["esp:TX", "$serialMonitor:RX", "", []],
        ["esp:RX", "$serialMonitor:TX", "", []],
    ]
    for idx, probe in enumerate(probes):
        analyzer, channel = divmod(idx, CHANNELS_PER_ANALYZER)
        part_id = f"logic{analyzer + 1}"
        if channel == 0:
            parts.append({"type": "wokwi-logic-analyzer", "id": part_id,
                          "top": 200 + 120 * analyzer, "left": 300, "attrs": {}})
            connections.append([f"{part_id}:GND", "esp:GND.1", "black", []])
        connections.append([f"esp:{pin_name(probe.gpio)}", f"{part_id}:D{channel}",
                            "green", []])
    return {"version": 1, "author": "KiCad AI", "editor": "wokwi",
            "parts": parts, "connections": connections, "dependencies": {}}


def write_project(sim: SimRun) -> tuple[Path, Path]:
    sim.workdir.mkdir(parents=True, exist_ok=True)
    diagram = sim.workdir / "diagram.json"
    diagram.write_text(json.dumps(build_diagram(sim.target, sim.probes), indent=2),
                       encoding="utf-8")
    toml = sim.workdir / "wokwi.toml"
    lines = ["[wokwi]", "version = 1",
             f"firmware = {json.dumps(Path(sim.flash_image).resolve().as_posix())}"]
    if sim.elf:
        lines.append(f"elf = {json.dumps(Path(sim.elf).resolve().as_posix())}")
    toml.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return diagram, toml


def command(wokwi_cli: str, sim: SimRun, serial_log: Path, vcd: Path) -> list[str]:
    cmd = [wokwi_cli, "--timeout", str(int(sim.timeout_ms)),
           "--serial-log-file", str(serial_log)]
    if sim.probes:
        cmd += ["--vcd-file", str(vcd)]
    if sim.expect_text:
        cmd += ["--expect-text", sim.expect_text]
    if sim.fail_text:
        cmd += ["--fail-text", sim.fail_text]
    cmd.append(str(sim.workdir))
    return cmd


def trace_from_vcd(vcd: VcdFile, probes: list[PinProbe]) -> PinTrace:
    """Asigna los canales del VCD a los GPIO: canal Dk del analizador n -> probe n*8+k.

    Si los nombres no aparecen como D0..D7, se usa el orden de declaración."""
    trace = PinTrace(list(probes), end_ns=vcd.end_ns, source="wokwi")
    one_bit = [s for s in vcd.signals if s.width == 1]
    by_scope: dict[str, list] = {}
    for sig in one_bit:
        by_scope.setdefault(sig.scope, []).append(sig)
    scopes = sorted(by_scope)
    for idx, probe in enumerate(probes):
        analyzer, channel = divmod(idx, CHANNELS_PER_ANALYZER)
        sig = None
        if analyzer < len(scopes):
            group = by_scope[scopes[analyzer]]
            sig = next((s for s in group if s.name == f"D{channel}"), None)
        if sig is None and idx < len(one_bit):
            sig = one_bit[idx]
        if sig is None:
            continue
        for t_ns, level in sig.changes:
            trace.edges.append(PinEdge(t_ns, probe.gpio, level))
    trace.edges.sort(key=lambda e: (e.t_ns, e.gpio))
    return trace


class WokwiBackend(SimBackend):
    name = "wokwi"
    sees_pins = True

    def unavailable_reason(self, target: Target, tools: ToolStatus) -> str | None:
        if not target.wokwi:
            return f"Wokwi no simula {target.name}."
        if not tools.wokwi_cli:
            return "Falta wokwi-cli."
        if not tools.wokwi_token:
            return "Falta el token de Wokwi (WOKWI_CLI_TOKEN)."
        return None

    def run(self, sim: SimRun, tools: ToolStatus,
            on_line: LineSink | None = None) -> SimResult:
        reason = self.unavailable_reason(sim.target, tools)
        if reason:
            raise SimulationError(reason)
        write_project(sim)
        serial_log = sim.workdir / "serial.log"
        vcd_path = sim.workdir / "pins.vcd"
        for stale in (serial_log, vcd_path):
            stale.unlink(missing_ok=True)
        cmd = command(tools.wokwi_cli, sim, serial_log, vcd_path)
        # Margen de tiempo real: Wokwi limita la CPU a unos 8 MHz.
        code, cli_lines = run_streaming(cmd, cwd=sim.workdir, on_line=on_line,
                                        timeout_s=max(60, sim.timeout_ms / 1000 * 20),
                                        env=dict(os.environ))
        serial = (serial_log.read_text(encoding="utf-8", errors="replace").splitlines()
                  if serial_log.exists() else cli_lines)
        trace = None
        if sim.probes and vcd_path.exists():
            trace = trace_from_vcd(parse_vcd(vcd_path.read_text(encoding="utf-8")),
                                   sim.probes)
        note = {0: "", 42: "Se acabó el tiempo de simulación."}.get(code, "")
        return SimResult(self.name, code, serial, trace, note)
