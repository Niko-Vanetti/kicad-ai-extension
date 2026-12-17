"""QEMU con GPIO: el fork libre de lcgamboa (rama picsimlab-esp32, GPL-2.0).

Es el mismo QEMU de Espressif con una capa que saca cada escritura de GPIO,
dirección, ADC, I2C, SPI y UART por funciones de retorno. Lo usan PICSimLab
y Velxio. Corre el código máquina real del chip (instrucción a instrucción),
así que es el nivel más fiel; hoy existe para ESP32 (esp32-picsimlab) y
ESP32-C3 (esp32c3-picsimlab).

No hay binarios publicados: se compila libqemu-xtensa / libqemu-riscv32 con
`build_libqemu-esp32.sh` del fork (ver toolchain.install_plan). Aquí solo se
carga esa biblioteca en un proceso aparte (qemu_gpio_worker.py) y se leen sus
eventos, que tienen el mismo formato que el simulador propio.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .. import ksim
from ..targets import LEVEL_QEMU_GPIO, Target
from ..toolchain import LineSink, ToolStatus, run_streaming
from .base import SimBackend, SimResult, SimRun, SimulationError

WORKER = Path(__file__).resolve().parent.parent / "qemu_gpio_worker.py"


def gpios_for(target: Target) -> list[int]:
    return [g for g in range(target.gpio_count) if (target.valid_mask >> g) & 1]


class QemuGpioBackend(SimBackend):
    name = "qemu_gpio"
    sees_pins = True

    def __init__(self, python: str | None = None, wall_timeout_s: float = 300.0) -> None:
        self.python = python or sys.executable
        self.wall_timeout_s = wall_timeout_s

    def unavailable_reason(self, target: Target, tools: ToolStatus) -> str | None:
        if not target.qemu_gpio:
            return f"El QEMU con GPIO todavía no tiene máquina para {target.name}."
        if target.qemu_gpio["lib"] not in tools.libqemu:
            return (f"Falta {target.qemu_gpio['lib']}: hay que compilarla del fork libre "
                    "de lcgamboa (rama picsimlab-esp32).")
        return None

    def write_config(self, sim: SimRun, tools: ToolStatus) -> Path:
        """Escribe qemu_gpio.json para el proceso que carga libqemu."""
        reason = self.unavailable_reason(sim.target, tools)
        if reason:
            raise SimulationError(reason)
        if sim.flash_image is None:
            raise SimulationError("El QEMU con GPIO necesita la imagen de flash compilada.")
        if sim.network is not None and not sim.target.qemu_gpio.get("wifi"):
            raise SimulationError(f"El QEMU con GPIO no emula el Wi-Fi de {sim.target.name}.")
        lib = Path(tools.libqemu[sim.target.qemu_gpio["lib"]])
        config = sim.workdir / "qemu_gpio.json"
        config.write_text(json.dumps({
            "lib": str(lib),
            "machine": sim.target.qemu_gpio["machine"],
            "rom_dir": str(lib.parent),
            "flash_image": str(Path(sim.flash_image).resolve()),
            "events": str(sim.workdir / "events.txt"),
            "end_us": sim.timeout_ms * 1000,
            "gpios": gpios_for(sim.target),
            "stimulus": [list(s) for s in sim.stimulus],
            "extra_args": sim.network.qemu_args if sim.network else [],
            "env": sim.network.env if sim.network else {},
            "relays": sim.network.relays if sim.network else [],
            "realtime": sim.realtime,
        }), encoding="utf-8")
        return config

    def command(self, config: Path) -> list[str]:
        return [self.python, "-I", str(WORKER), str(config)]

    def run(self, sim: SimRun, tools: ToolStatus,
            on_line: LineSink | None = None) -> SimResult:
        config = self.write_config(sim, tools)
        events = sim.workdir / "events.txt"
        serial: list[str] = []
        hit = {"v": None}

        def watch(line: str) -> None:
            serial.append(line)
            if on_line:
                on_line(line)
            if sim.expect_text and sim.expect_text in line:
                hit["v"] = "ok"
            if sim.fail_text and sim.fail_text in line:
                hit["v"] = "fail"

        code, _ = run_streaming(self.command(config),
                                cwd=sim.workdir, on_line=watch, timeout_s=self.wall_timeout_s,
                                stop_when=lambda _l: hit["v"] is not None)
        report = ksim.parse_events(events.read_text(encoding="utf-8", errors="replace")
                                   if events.exists() else "", sim.probes)
        report.trace.source = "qemu-gpio"
        if hit["v"] == "fail":
            code = 1
        elif hit["v"] == "ok":
            code = 0
        elif code == -9:
            code = 2
        elif sim.expect_text:
            code = 42
        note = (f"QEMU con GPIO ({sim.target.qemu_gpio['machine']}): corre el código máquina "
                "del chip; los tiempos salen del reloj virtual de QEMU con -icount.")
        return SimResult(self.name, code, serial, report.trace, note, report.warnings,
                         LEVEL_QEMU_GPIO)
