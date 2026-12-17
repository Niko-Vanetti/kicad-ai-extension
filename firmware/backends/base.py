"""Interfaz común de los emuladores."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..pin_bridge import PinProbe, PinTrace
from ..targets import Target
from ..toolchain import LineSink, ToolStatus


class SimulationError(RuntimeError):
    pass


@dataclass
class SimRun:
    """Lo que se le "sube" a la placa simulada y cómo correrla.

    Los emuladores de instrucciones (qemu, qemu_gpio) cargan `flash_image`; el
    simulador propio (host) compila el código fuente de `project`."""
    target: Target
    workdir: Path
    flash_image: Path | None = None
    elf: Path | None = None
    project: Path | None = None
    probes: list[PinProbe] = field(default_factory=list)
    timeout_ms: int = 10_000          # tiempo simulado (host, qemu_gpio) o real (qemu)
    expect_text: str | None = None    # termina bien al ver este texto en la consola
    fail_text: str | None = None
    # Entradas que el circuito le da al chip: (t_us, "D" o "A", gpio, valor).
    stimulus: list[tuple[float, str, int, int]] = field(default_factory=list)
    # Red Wi-Fi simulada (network.NetworkPlan) y reloj: realtime=True sigue el reloj
    # de la PC, para usar la página del firmware desde el navegador.
    network: Any = None
    realtime: bool = False


@dataclass
class SimResult:
    backend: str
    exit_code: int
    serial: list[str]
    trace: PinTrace | None = None
    note: str = ""
    warnings: list[str] = field(default_factory=list)
    level: str = ""                   # qué tan fiel fue: ver targets.LEVEL_*
    upload: dict | None = None        # revisión del cableado de subida (upload.py)
    network: dict | None = None       # red Wi-Fi simulada (network.NetworkPlan.to_dict)

    def to_dict(self, max_lines: int = 200) -> dict:
        return {
            "backend": self.backend,
            "exit_code": self.exit_code,
            "serial": self.serial[-max_lines:],
            "serial_lines_total": len(self.serial),
            "pins": None if self.trace is None else {
                "probes": [p.to_dict() for p in self.trace.probes],
                "edges": len(self.trace.edges),
                "pwm": len(self.trace.pwm),
                "end_ns": self.trace.end_ns,
            },
            "warnings": self.warnings[:50],
            "level": self.level,
            "upload": self.upload,
            "network": self.network,
            "note": self.note,
        }


class SimBackend:
    name = "base"
    sees_pins = False
    needs_image = True                # False: corre desde el código fuente

    def unavailable_reason(self, target: Target, tools: ToolStatus) -> str | None:
        """None si puede correr `target` en esta computadora; si no, el motivo."""
        raise NotImplementedError

    def run(self, sim: SimRun, tools: ToolStatus,
            on_line: LineSink | None = None) -> SimResult:
        raise NotImplementedError
