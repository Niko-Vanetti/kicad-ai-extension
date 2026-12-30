"""Una placa física enchufada por USB: verla, saber qué chip lleva, grabarle el código y hablar con ella.

Mirar qué hay enchufado no abre ningún puerto: abrirlo puede reiniciar la placa de la persona. Solo se le habla
cuando ella pulsa «Grabar en la placa».
"""

from __future__ import annotations

import itertools
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import esp_tools
from .build import BuildError, BuildResult
from .targets import Target
from .toolchain import run_streaming

_BRIDGES = {"1A86": "CH340", "10C4": "CP210x", "0403": "FTDI", "303A": "USB del ESP32", "2341": "Arduino", "2A03": "Arduino", "067B": "PL2303",
            "2E8A": "Raspberry Pi", "0483": "STM32"}
ESPRESSIF = "303A"
KEEP = 2000             # líneas de consola que se guardan
WAKE_S = 12.0           # lo que tarda en volver a aparecer una placa que se reinicia por su propio USB
_CHIP = re.compile(r"(?:Chip type:|Chip is|Detecting chip type\.*)\s*(ESP32[-\w]*)", re.I)
_ids = itertools.count(1)
_using: dict[str, "DeviceSession"] = {}


@dataclass(frozen=True)
class Port:
    name: str           # COM5, /dev/ttyUSB0
    vid: str = ""
    text: str = ""

    def to_dict(self) -> dict:
        kind = _BRIDGES.get(self.vid, "")
        return {"port": self.name, "vid": self.vid, "kind": kind, "text": self.text or kind, "other": self.vid in ("2341", "2A03", "2E8A", "0483")}


@dataclass(frozen=True)
class Chip:
    id: str             # como en targets.json; «» si no es de los conocidos
    name: str
    flash_mb: int = 0
    psram: str = ""     # «», «quad» u «octal»


def ports() -> list[Port]:
    """Lo enchufado ahora por USB, sin abrirlo."""
    found = _windows() if os.name == "nt" else _unix()
    return sorted(found, key=lambda p: (p.vid not in _BRIDGES, p.vid != ESPRESSIF, len(p.name), p.name))


def _windows() -> list[Port]:
    import winreg

    def names(key) -> list[str]:
        out = []
        with key:
            for i in itertools.count():
                try:
                    out.append(winreg.EnumKey(key, i))
                except OSError:
                    return out

    def value(path: str, name: str) -> str:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                return str(winreg.QueryValueEx(key, name)[0])
        except OSError:
            return ""

    live = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as key:
            for i in range(winreg.QueryInfoKey(key)[1]):
                live.add(str(winreg.EnumValue(key, i)[1]))
    except OSError:
        return []
    out = {}
    for bus in ("USB", "FTDIBUS"):
        root = rf"SYSTEM\CurrentControlSet\Enum\{bus}"
        try:
            kinds = names(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root))
        except OSError:
            continue
        for kind in kinds:
            if not (vid := re.match(r"VID_([0-9A-F]{4})", kind, re.I)):
                continue
            try:
                units = names(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{root}\{kind}"))
            except OSError:
                continue
            for unit in units:
                port = value(rf"{root}\{kind}\{unit}\Device Parameters", "PortName")
                if port in live:
                    text = re.sub(r"\s*\(COM\d+\)$", "", value(rf"{root}\{kind}\{unit}", "FriendlyName"))
                    out[port] = Port(port, vid[1].upper(), text)
    return list(out.values())


def _unix(dev: Path = Path("/dev"), sys_tty: Path = Path("/sys/class/tty")) -> list[Port]:
    out = []
    for tty in sorted(sys_tty.glob("tty*")) if sys_tty.is_dir() else []:
        if not tty.name.startswith(("ttyUSB", "ttyACM")):
            continue
        for up in [(tty / "device").resolve(), *(tty / "device").resolve().parents][:5]:
            if (up / "idVendor").is_file():
                read = lambda n: (up / n).read_text(errors="replace").strip() if (up / n).is_file() else ""
                out.append(Port(f"/dev/{tty.name}", read("idVendor").upper(), read("product")))
                break
    out += [Port(str(p)) for p in dev.glob("cu.usb*")]
    return out


# ---- hablar con ella --------------------------------------------------------

def _why(lines: list[str], port: str) -> str:
    """El fallo de esptool, dicho para quien lo lee."""
    text = "\n".join(lines)
    if re.search(r"PermissionError|Access is denied|Acceso denegado|busy|in use|ocupado", text, re.I):
        return f"Otro programa está usando {port}: cierra su monitor serie y vuelve a intentarlo."
    if re.search(r"FileNotFoundError|could not open port|No such file", text, re.I):
        return f"{port} ya no está: la placa se desenchufó."
    if re.search(r"Wrong boot mode|No serial data received|Failed to connect|Timed out waiting|Invalid head", text, re.I):
        return ("La placa no entró en modo de grabación. Mantén pulsado BOOT, pulsa y suelta RESET (o vuelve a enchufarla), "
                "y suelta BOOT cuando empiece a grabar.")
    if re.search(r"verif|MD5|hash", text, re.I):
        return "Lo grabado no coincide con el programa. Prueba con otro cable USB o directamente en la PC, sin hub."
    last = next((line for line in reversed(lines) if line.strip()), "sin respuesta")
    return f"No pude grabar la placa: {last.strip()[:300]}"


def identify(port: str, run=run_streaming) -> Chip:
    """Le pregunta a la placa qué es. La reinicia."""
    code, lines = run([esp_tools.esptool(), "--port", port, "flash-id"], timeout_s=60)
    text = "\n".join(lines)
    if code:
        raise BuildError(_why(lines, port))
    if not (name := _CHIP.search(text)):
        raise BuildError(f"Lo que hay en {port} no contesta como un ESP32.")
    flash = re.search(r"flash size:\s*(\d+)\s*MB", text, re.I)
    # «Embedded PSRAM 8MB»: en el S3, la de 8 MB o más va por ocho líneas y la de 2 por cuatro.
    ram = re.search(r"PSRAM\s*(\d+)?\s*MB", text)
    psram = "" if not ram else "octal" if int(ram[1] or 0) >= 8 else "quad"
    model = re.sub(r"[^a-z0-9]", "", name[1].lower())
    known = sorted(esp_tools.chips(), key=len, reverse=True)
    return Chip(next((c for c in known if model.startswith(c) and not re.match(r"\d", model[len(c):]) and (c != "esp32" or not re.match(r"esp32[schp]\d", model))), ""),
                name[1], int(flash[1]) if flash else 0, psram)


def write(port: str, target: Target, build: BuildResult, tick: Callable[[float], None], run=run_streaming) -> None:
    """Cada pieza en su sitio. Lo que el programa guardó antes en la placa (NVS) no se borra."""
    files = sorted(build.flash_files.items())
    total = sum(p.stat().st_size for _, p in files) or 1
    before = {off: sum(p.stat().st_size for o, p in files if o < off) for off, _ in files}
    sizes = {off: p.stat().st_size for off, p in files}

    def line(text: str) -> None:
        if m := re.search(r"Writing at 0x([0-9a-fA-F]+)", text):
            at = int(m[1], 16)
            piece = max((o for o in before if o <= at), default=min(before))
            tick(min(1.0, (before[piece] + min(at - piece, sizes[piece])) / total))

    args = [esp_tools.esptool(), "--chip", target.id, "--port", port, "--baud", "460800", "--before", "default-reset", "--after", "hard-reset",
            "write-flash", "--flash-size", "detect"]
    for off, path in files:
        args += [hex(off), str(path)]
    code, lines = run(args, on_line=line, timeout_s=300)
    if code:
        raise BuildError(_why(lines, port))


def speed_of(project: Path) -> int:
    """A qué velocidad escribe el programa por la consola."""
    for file in sorted(project.rglob("*")):
        if file.suffix in (".ino", ".cpp", ".c", ".h") and file.is_file() and "build" not in file.parts:
            if m := re.search(r"\bSerial\.begin\s*\(\s*(\d{4,7})", file.read_text(encoding="utf-8", errors="replace")):
                return int(m[1])
    return 115200


class DeviceSession:
    """Compila, graba y deja abierta la consola de la placa. Se mira igual que una simulada (ver live_host.HostSession)."""

    def __init__(self, project: Path, target: Target, port: str, build: Callable | None = None) -> None:
        self.id, self.target, self.port = f"usb-{next(_ids)}", target.id, port
        self.project, self._target, self._build = Path(project), target, build
        self.started = time.time()
        self.plan, self.note = None, ""
        self.error = ""
        self.stage, self.progress, self.flashed = "Preparando", None, False
        self.chip: Chip | None = None
        self._lines: list[str] = []
        self._rest, self._total = "", 0
        self._lock, self._halt = threading.Lock(), threading.Event()
        self._monitor: subprocess.Popen | None = None
        if (before := _using.get(port)) is not None:
            before.stop()                   # el puerto es de uno solo
        _using[port] = self
        self._thread = threading.Thread(target=self._run, daemon=True, name=self.id)
        self._thread.start()

    def _say(self, text: str, part: float | None = None) -> None:
        self.stage, self.progress = text, part

    def _check(self) -> None:
        if self._halt.is_set():
            raise esp_tools.Cancelled("Cancelado.")

    def _run(self) -> None:
        try:
            esp_tools.install(self.target, self._say, self._halt)
            self._check()
            self._say("Mirando qué placa es")
            self.chip = identify(self.port)
            if self.chip.id != self.target:
                raise BuildError(f"La placa enchufada es un {self.chip.name} y el proyecto lleva un {self._target.name}. No grabé nada.")
            self._check()
            own = next((p for p in ports() if p.name == self.port), Port(self.port)).vid == ESPRESSIF
            fqbn = esp_tools.options(self._target, own, self.chip.flash_mb, self.chip.psram)
            made = (self._build or esp_tools.compile)(self.project, self._target, fqbn, self._say, self._halt)
            self._check()
            self._say("Grabando", 0.0)
            write(self.port, self._target, made, lambda part: self._say("Grabando", part))
            self.flashed = True
            self._say("Funcionando")
            self._listen()
        except esp_tools.Cancelled:
            pass
        except (BuildError, OSError, KeyError, ValueError, subprocess.SubprocessError) as exc:
            self.error = str(exc)
        except Exception as exc:  # noqa: BLE001  (el fallo se enseña; un hilo muerto en silencio parecería que sigue grabando)
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self._halt.set()

    def _listen(self) -> None:
        """La consola. Una placa con USB propio desaparece un momento al reiniciarse: se la espera."""
        until = time.monotonic() + WAKE_S
        speed = speed_of(self.project)
        while not self._halt.is_set():
            self._monitor = subprocess.Popen(
                esp_tools.command("monitor", "-p", self.port, "--raw", "--quiet", "--config", f"baudrate={speed}"),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0)
            opened = time.monotonic()
            while block := self._monitor.stdout.read(4096):
                self._hear(block.decode("utf-8", errors="replace"))
            self._monitor.wait()
            if self._halt.is_set():
                return
            if time.monotonic() - opened > 3:           # estuvo abierta: la desenchufaron o se reinició
                until = time.monotonic() + WAKE_S
            if time.monotonic() > until:
                self.note = f"Se perdió la consola: {self.port} ya no contesta. El programa sigue grabado en la placa."
                return
            time.sleep(0.5)

    def _hear(self, text: str) -> None:
        with self._lock:
            *full, self._rest = (self._rest + text.replace("\r\n", "\n").replace("\r", "\n")).split("\n")
            self._lines = (self._lines + full)[-KEEP:]
            self._total += len(full)

    def running(self) -> bool:
        return not self._halt.is_set()

    def write(self, text: str) -> None:
        if not self.flashed or not self.running() or self._monitor is None or self._monitor.poll() is not None:
            raise RuntimeError("La consola de la placa no está abierta.")
        self._monitor.stdin.write(text.encode("utf-8"))
        self._monitor.stdin.flush()

    def status(self, max_lines: int = 40) -> dict:
        with self._lock:
            lines, total, rest = self._lines[-max_lines:], self._total, self._rest
        out = {"id": self.id, "target": self.target, "running": self.running(), "seconds": round(time.time() - self.started, 1),
               "serial": lines, "serial_total": total, "serial_open": rest, "pins": {}, "pins_by_net": {}, "pin_rows": [], "note": self.note,
               "device": {"port": self.port, "stage": self.stage, "progress": self.progress, "flashed": self.flashed,
                          "chip": self.chip.name if self.chip else "", "flash_mb": self.chip.flash_mb if self.chip else 0}}
        if self.error:
            out["error"] = self.error
        return out

    def stop(self) -> None:
        """Cierra la consola o cancela. La placa se queda con lo que tenga; mientras se graba, se espera a que acabe."""
        self._halt.set()
        if self._monitor is not None and self._monitor.poll() is None:
            if os.name == "nt":             # el monitor serie es un proceso hijo suyo: sin él, el puerto seguiría ocupado
                subprocess.run(["taskkill", "/PID", str(self._monitor.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                self._monitor.terminate()
        self._thread.join(timeout=60 if self.stage == "Grabando" else 5)
