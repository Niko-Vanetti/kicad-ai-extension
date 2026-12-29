"""Placa simulada encendida: el firmware queda corriendo en tiempo real.

Sirve para lo que no cabe en una corrida corta, como abrir desde el navegador
de la PC la página que sirve el ESP32 y pulsar sus botones. Mientras corre, la
consola serie va a `serial.log` y cada cambio de pin a `events.txt` (mismo
formato "@KSIM" que las corridas normales), así que el simulador del circuito
y el agente ven lo que hace cada botón.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .network import NetworkPlan, ip_from_serial
from .pin_bridge import PinProbe

_PIN_RE = re.compile(r"^@KSIM pin (\S+) (\d+) ([01])", re.MULTILINE)
_WRONG_PASS = "wrong password"
_NO_HANDSHAKE = "did not complete the 4-way handshake"


@dataclass
class LiveSession:
    id: str
    target: str
    workdir: Path
    process: subprocess.Popen
    plan: NetworkPlan | None = None
    probes: list[PinProbe] = field(default_factory=list)
    started: float = field(default_factory=time.time)
    note: str = ""

    @property
    def serial_log(self) -> Path:
        return self.workdir / "serial.log"

    @property
    def events(self) -> Path:
        return self.workdir / "events.txt"

    def running(self) -> bool:
        return self.process.poll() is None

    def serial(self) -> list[str]:
        if not self.serial_log.exists():
            return []
        return self.serial_log.read_text(encoding="utf-8", errors="replace").splitlines()

    def write(self, text: str) -> None:
        raise RuntimeError("Con la red Wi-Fi simulada la consola todavía es solo de lectura.")

    def pin_levels(self) -> dict[int, int]:
        """Último nivel de cada GPIO que cambió."""
        if not self.events.exists():
            return {}
        levels: dict[int, int] = {}
        for _t, gpio, level in _PIN_RE.findall(self.events.read_text(encoding="utf-8", errors="replace")):
            levels[int(gpio)] = int(level)
        return levels

    def wifi_state(self, lines: list[str]) -> str:
        text = "\n".join(lines)
        if self.plan is None:
            return "sin Wi-Fi"
        if _NO_HANDSHAKE in text or _WRONG_PASS in text:
            return ("contraseña rechazada: el router simulado no aceptó la clave del código, "
                    "como pasaría en tu red")
        if any(ip_from_serial(line) for line in lines):
            return "conectado"
        if "handshake done" in text or "associated" in text.lower():
            return "asociado, esperando IP"
        return "conectando"

    def ip_seen(self, lines: list[str]) -> str | None:
        for line in reversed(lines):
            ip = ip_from_serial(line)
            if ip:
                return ip
        return None

    def http_ready(self, timeout_s: float = 2.0) -> bool:
        if self.plan is None or not self.plan.forwards:
            return False
        fw = self.plan.forwards[0]
        host = "127.0.0.1" if fw.host == "0.0.0.0" else fw.host
        try:
            with urllib.request.urlopen(f"http://{host}:{fw.host_port}/",
                                        timeout=timeout_s) as resp:
                return resp.status < 600
        except urllib.error.HTTPError:
            return True          # contestó, aunque sea con un error HTTP
        except (OSError, ValueError):
            return False

    def wait_ready(self, timeout_s: float = 60.0) -> bool:
        """Espera a que el firmware conecte y su servidor conteste por el puerto de la PC."""
        end = time.monotonic() + timeout_s
        while time.monotonic() < end and self.running():
            lines = self.serial()
            if self.plan is not None and self.wifi_state(lines).startswith("contraseña"):
                return False
            if self.ip_seen(lines) and self.http_ready():
                return True
            time.sleep(0.5)
        return False

    def status(self, max_lines: int = 40) -> dict:
        lines = self.serial()
        levels = self.pin_levels()
        named = {}
        for probe in self.probes:
            if probe.gpio in levels:
                named[probe.net] = levels[probe.gpio]
        out = {
            "id": self.id,
            "target": self.target,
            "running": self.running(),
            "seconds": round(time.time() - self.started, 1),
            "serial": lines[-max_lines:],
            "serial_total": len(lines),
            "pins": {str(g): v for g, v in sorted(levels.items())},
            "pins_by_net": named,
            "note": self.note,
        }
        if self.plan is not None:
            seen = self.ip_seen(lines)
            out.update(self.plan.to_dict())
            out["wifi"] = self.wifi_state(lines)
            out["ip_seen"] = seen
            if seen and seen != self.plan.net.device_ip:
                out["warning"] = (f"El firmware tomó {seen}, no {self.plan.net.device_ip}: "
                                  "los puertos siguen apuntando a la IP que leí del código.")
        if not self.running():
            out["exit_code"] = self.process.returncode
        return out

    def stop(self) -> None:
        if self.running():
            try:
                self.process.send_signal(signal.SIGTERM)
                self.process.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                self.process.kill()
                self.process.wait(timeout=5)


def start_process(cmd: list[str], workdir: Path) -> subprocess.Popen:
    kwargs = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    with open(Path(workdir) / "serial.log", "wb") as log:   # el hijo se queda su copia
        return subprocess.Popen(cmd, cwd=workdir, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, **kwargs)
