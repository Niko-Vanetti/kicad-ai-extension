"""Localiza las herramientas (ESP-IDF vía eim, arduino-cli, QEMU de Espressif,
la biblioteca libqemu con GPIO del fork de lcgamboa, el compilador de C de la
PC para el simulador propio, kicad-cli) y arma los comandos para usarlas.
Todas son libres y corren en la computadora de la persona.

Nada de este módulo instala programas por su cuenta: `install_plan` devuelve
los comandos y la persona decide si los ejecuta.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .targets import Target, recommended_idf_version

_VERSION_RE = re.compile(r"\bv(\d+)\.(\d+)(?:\.(\d+))?\b")


def _join(cmd: list[str]) -> str:
    """Une un comando para pasarlo como una sola cadena a `eim run`."""
    if sys.platform == "win32":
        return subprocess.list2cmdline(cmd)
    return shlex.join(cmd)


def parse_eim_list(text: str) -> list[str]:
    """Versiones instaladas que aparecen en la salida de `eim list`, de la más
    nueva a la más vieja. Se buscan etiquetas vX.Y[.Z] sin depender del formato."""
    found = {m.group(0) for m in _VERSION_RE.finditer(text)}

    def key(tag: str) -> tuple[int, int, int]:
        m = _VERSION_RE.match(tag)
        return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)

    return sorted(found, key=key, reverse=True)


@dataclass
class IdfEnvironment:
    """Cómo ejecutar idf.py en esta computadora.

    mode "path": el entorno de ESP-IDF ya está activado (idf.py en el PATH).
    mode "eim":  se usa `eim run "<comando>" <versión>`, que activa el entorno.
    """

    mode: str
    version: str | None = None
    idf_py: str = "idf.py"
    eim: str = "eim"

    def command(self, args: Iterable[str]) -> list[str]:
        idf_cmd = [self.idf_py, *args]
        if self.mode == "path":
            return idf_cmd
        cmd = [self.eim, "run", _join(idf_cmd)]
        if self.version:
            cmd.append(self.version)
        return cmd


@dataclass
class ToolStatus:
    idf: IdfEnvironment | None = None
    eim: str | None = None
    arduino_cli: str | None = None
    kicad_cli: str | None = None
    qemu: dict[str, str] = field(default_factory=dict)      # binario -> ruta
    libqemu: dict[str, str] = field(default_factory=dict)   # "libqemu-xtensa" -> ruta
    cc: str | None = None                                   # compilador de C de la PC
    cxx: str | None = None

    def to_dict(self) -> dict:
        return {
            "esp_idf": None if self.idf is None else
            {"mode": self.idf.mode, "version": self.idf.version},
            "eim": self.eim,
            "arduino_cli": self.arduino_cli,
            "kicad_cli": self.kicad_cli,
            "qemu": self.qemu,
            "libqemu": self.libqemu,
            "cc": self.cc,
            "cxx": self.cxx,
        }


Runner = Callable[[list[str]], str]


def _default_runner(cmd: list[str]) -> str:
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return out.stdout + out.stderr


LIBQEMU_ENV = "KICAD_AI_LIBQEMU_DIR"
LIBQEMU_DEFAULT_DIR = Path.home() / ".local" / "share" / "kicad-ai" / "qemu-picsimlab"
_LIB_SUFFIX = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")


def find_libqemu(env: dict[str, str]) -> dict[str, str]:
    """Bibliotecas libqemu-xtensa / libqemu-riscv32 compiladas del fork de lcgamboa."""
    found: dict[str, str] = {}
    dirs = [Path(env[LIBQEMU_ENV])] if env.get(LIBQEMU_ENV) else []
    dirs.append(LIBQEMU_DEFAULT_DIR)
    for folder in dirs:
        for name in ("libqemu-xtensa", "libqemu-riscv32"):
            lib = folder / (name + _LIB_SUFFIX)
            if name not in found and lib.is_file():
                found[name] = str(lib)
    return found


def _own_kicad_cli() -> str | None:
    """El kicad-cli del KiCad AI que trae este motor, si va dentro de uno."""
    try:
        from kicad_ai.install import own_cli
    except ImportError:
        return None
    return own_cli()


def find_installed_kicad_cli(env: dict[str, str]) -> str | None:
    """kicad-cli de una instalación de Windows que no está en el PATH: para todos
    los usuarios (ProgramFiles) o solo para este (LOCALAPPDATA\\Programs)."""
    roots = [Path(env["ProgramFiles"]) / "KiCad"] if env.get("ProgramFiles") else []
    if env.get("LOCALAPPDATA"):
        roots.append(Path(env["LOCALAPPDATA"]) / "Programs" / "KiCad")
    found = [p for root in roots for p in root.glob("*/bin/kicad-cli.exe")]
    if not found:
        return None
    return str(max(found, key=lambda p: tuple(int(n) for n in p.parts[-3].split(".")
                                              if n.isdigit())))


def detect_tools(which: Callable[[str], str | None] = shutil.which,
                 env: dict[str, str] | None = None,
                 runner: Runner = _default_runner) -> ToolStatus:
    env = os.environ if env is None else env
    status = ToolStatus()
    status.eim = which("eim")
    status.arduino_cli = which("arduino-cli")
    status.kicad_cli = _own_kicad_cli() or which("kicad-cli") or find_installed_kicad_cli(env)
    status.cc = env.get("CC") or which("gcc") or which("clang") or which("cc")
    status.cxx = env.get("CXX") or which("g++") or which("clang++") or which("c++")
    status.libqemu = find_libqemu(env)
    for binary in ("qemu-system-xtensa", "qemu-system-riscv32"):
        path = which(binary)
        if path:
            status.qemu[binary] = path

    idf_py = which("idf.py")
    if idf_py:
        status.idf = IdfEnvironment("path", env.get("ESP_IDF_VERSION"), idf_py=idf_py)
    elif status.eim:
        try:
            versions = parse_eim_list(runner([status.eim, "list"]))
        except (OSError, subprocess.SubprocessError):
            versions = []
        if versions:
            status.idf = IdfEnvironment("eim", versions[0], eim=status.eim)
    return status


def install_plan(target: Target, status: ToolStatus, want_qemu: bool = True) -> list[dict]:
    """Pasos que faltan para compilar y emular `target`. Solo describe; no ejecuta."""
    steps: list[dict] = []
    version = recommended_idf_version()
    if status.idf is None:
        if status.eim is None:
            steps.append({
                "what": "Instalar el ESP-IDF Installation Manager (eim) de Espressif",
                "where": "https://docs.espressif.com/projects/idf-im-ui/en/latest/",
            })
        steps.append({"what": f"Instalar ESP-IDF {version}",
                      "command": ["eim", "install", "-i", version]})
    if want_qemu and target.qemu:
        binary = target.qemu["binary"]
        if binary not in status.qemu:
            if target.qemu["status"] == "prebuilt":
                tools_cmd = ["python", "$IDF_PATH/tools/idf_tools.py", "install",
                             "qemu-xtensa", "qemu-riscv32"]
                if status.idf is not None and status.idf.mode == "path":
                    command = tools_cmd
                else:
                    ver = status.idf.version if status.idf else version
                    command = ["eim", "run", _join(tools_cmd), ver or version]
                steps.append({"what": f"Instalar {binary} (QEMU de Espressif)",
                              "command": command})
            else:
                steps.append({
                    "what": f"{target.name} no trae QEMU listo: hay que compilar QEMU "
                            "desde la rama esp-develop de espressif/qemu",
                    "where": "https://github.com/espressif/qemu",
                })
    if want_qemu and target.qemu_gpio and target.qemu_gpio["lib"] not in status.libqemu:
        steps.append({
            "what": f"Compilar {target.qemu_gpio['lib']} (QEMU con GPIO, GPL-2.0) desde la rama "
                    "picsimlab-esp32 del fork de lcgamboa con build_libqemu-esp32.sh (antes, "
                    "para la red Wi-Fi simulada, git apply de "
                    "firmware/qemu-patches/0001-esp32-wifi-router-wpa2.patch), y poner "
                    f"la biblioteca y las ROM esp32*-rom.bin en {LIBQEMU_DEFAULT_DIR} "
                    f"o en la carpeta de {LIBQEMU_ENV}",
            "where": "https://github.com/lcgamboa/qemu/tree/picsimlab-esp32",
        })
    if status.cc is None or status.cxx is None:
        steps.append({"what": "Instalar un compilador de C y C++ para la PC (gcc o clang): "
                              "lo usa el simulador propio, que cubre todas las variantes"})
    return steps


LineSink = Callable[[str], None]


def run_streaming(cmd: list[str], cwd: str | Path | None = None,
                  on_line: LineSink | None = None, timeout_s: float | None = None,
                  env: dict[str, str] | None = None,
                  stop_when: Callable[[str], bool] | None = None) -> tuple[int, list[str]]:
    """Ejecuta un comando y pasa cada línea de salida a `on_line`.

    Devuelve (código de salida, líneas). Si se pasa el tiempo, el proceso se
    detiene y el código es -9. Si `stop_when(línea)` da True, el proceso se
    detiene y el código es 0."""
    lines: list[str] = []
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            text=True, encoding="utf-8", errors="replace", bufsize=1)
    timed_out = threading.Event()

    def stop_process():
        if proc.poll() is not None:
            return
        if os.name == "nt":
            # idf.py y los archivos .bat pueden lanzar otros procesos.
            # Detener solo el padre deja el simulador y sus archivos abiertos.
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if proc.poll() is None:
            proc.kill()

    def kill():
        timed_out.set()
        stop_process()

    timer = threading.Timer(timeout_s, kill) if timeout_s else None
    if timer:
        timer.start()
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            lines.append(line)
            if on_line:
                on_line(line)
            if stop_when and stop_when(line):
                stop_process()
                proc.wait()
                return 0, lines
        code = proc.wait()
    finally:
        if timer:
            timer.cancel()
        if proc.stdout:
            proc.stdout.close()
    return (-9 if timed_out.is_set() else code), lines
