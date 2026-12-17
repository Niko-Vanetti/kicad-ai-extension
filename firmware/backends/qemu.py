"""QEMU de Espressif: corre el firmware en tu computadora, sin internet.

Sirve para la lógica, la consola serie, eFuse, cifrado de flash y Ethernet
virtual. No emula la matriz de GPIO, así que no entrega señales de pines.
Binarios listos para ESP32, ESP32-S3 y ESP32-C3; ESP32-C6 hay que compilarlo
desde la rama esp-develop de espressif/qemu.

Con un proyecto ESP-IDF se usa `idf.py qemu --flash-file`, que prepara la
máquina y los eFuse como Espressif lo documenta. Sin proyecto (por ejemplo,
un sketch de Arduino) se llama a qemu-system-* directamente.
"""

from __future__ import annotations

from pathlib import Path

from ..targets import Target
from ..toolchain import IdfEnvironment, LineSink, ToolStatus, run_streaming
from .base import SimBackend, SimResult, SimRun, SimulationError


def direct_command(binary: str, machine: str, flash_image: Path) -> list[str]:
    cmd = [binary, "-nographic", "-machine", machine]
    if binary.endswith("riscv32"):
        cmd += ["-icount", "3"]
    cmd += ["-drive", f"file={Path(flash_image)},if=mtd,format=raw"]
    return cmd


def idf_command(env: IdfEnvironment, project: Path, build_dir: Path,
                flash_image: Path) -> list[str]:
    return env.command(["-C", str(project), "-B", str(build_dir), "qemu",
                        "--flash-file", str(flash_image)])


class QemuBackend(SimBackend):
    name = "qemu"
    sees_pins = False

    def __init__(self, project: Path | None = None, build_dir: Path | None = None) -> None:
        self.project = project
        self.build_dir = build_dir

    def unavailable_reason(self, target: Target, tools: ToolStatus) -> str | None:
        if not target.qemu:
            return f"El QEMU de Espressif no emula {target.name}."
        if target.qemu["binary"] in tools.qemu:
            return None
        if self.project and tools.idf is not None and target.qemu["status"] == "prebuilt":
            return None  # idf.py qemu lo encuentra dentro del entorno de ESP-IDF
        if target.qemu["status"] == "source-build":
            return (f"{target.name} necesita QEMU compilado desde la rama esp-develop "
                    "de espressif/qemu.")
        return f"Falta {target.qemu['binary']}."

    def run(self, sim: SimRun, tools: ToolStatus,
            on_line: LineSink | None = None) -> SimResult:
        reason = self.unavailable_reason(sim.target, tools)
        if reason:
            raise SimulationError(reason)
        if sim.flash_image is None:
            raise SimulationError("QEMU necesita la imagen de flash compilada.")
        binary = sim.target.qemu["binary"]
        if binary in tools.qemu:
            cmd = direct_command(tools.qemu[binary], sim.target.qemu["machine"],
                                 sim.flash_image)
        else:
            cmd = idf_command(tools.idf, self.project, self.build_dir or self.project / "build",
                              sim.flash_image)
        serial: list[str] = []
        done = {"hit": None}

        def watch(line: str) -> None:
            serial.append(line)
            if on_line:
                on_line(line)
            if sim.expect_text and sim.expect_text in line:
                done["hit"] = "ok"
            if sim.fail_text and sim.fail_text in line:
                done["hit"] = "fail"

        # QEMU no termina solo: se detiene al vencer el tiempo (código -9).
        code, _ = run_streaming(cmd, cwd=sim.workdir, on_line=watch,
                                timeout_s=sim.timeout_ms / 1000,
                                stop_when=lambda _line: done["hit"] is not None)
        if done["hit"] == "fail":
            code = 1
        elif done["hit"] == "ok":
            code = 0
        elif code == -9:
            code = 42 if sim.expect_text else 0  # 42 = tiempo vencido sin ver expect_text
        note = "QEMU de Espressif no emula los GPIO: no hay señales de pines en esta corrida."
        return SimResult(self.name, code, serial, None, note, level="qemu")
