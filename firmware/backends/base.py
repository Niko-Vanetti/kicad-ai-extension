"""Interfaz común de los emuladores."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..pin_bridge import PinProbe, PinTrace
from ..targets import Target
from ..toolchain import LineSink, ToolStatus


class SimulationError(RuntimeError):
    pass


@dataclass
class SimRun:
    """Lo que se le "sube" a la placa simulada y cómo correrla."""
    target: Target
    flash_image: Path
    workdir: Path
    elf: Path | None = None
    probes: list[PinProbe] = field(default_factory=list)
    timeout_ms: int = 10_000          # tiempo simulado (Wokwi) o real (QEMU)
    expect_text: str | None = None    # termina bien al ver este texto en la consola
    fail_text: str | None = None


@dataclass
class SimResult:
    backend: str
    exit_code: int
    serial: list[str]
    trace: PinTrace | None = None
    note: str = ""

    def to_dict(self, max_lines: int = 200) -> dict:
        return {
            "backend": self.backend,
            "exit_code": self.exit_code,
            "serial": self.serial[-max_lines:],
            "serial_lines_total": len(self.serial),
            "pins": None if self.trace is None else {
                "probes": [p.to_dict() for p in self.trace.probes],
                "edges": len(self.trace.edges),
                "end_ns": self.trace.end_ns,
            },
            "note": self.note,
        }


class SimBackend:
    name = "base"
    sees_pins = False

    def unavailable_reason(self, target: Target, tools: ToolStatus) -> str | None:
        """None si puede correr `target` en esta computadora; si no, el motivo."""
        raise NotImplementedError

    def run(self, sim: SimRun, tools: ToolStatus,
            on_line: LineSink | None = None) -> SimResult:
        raise NotImplementedError
