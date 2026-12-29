"""La placa encendida con el simulador propio, al ritmo del reloj.

Un hilo hace avanzar el programa (`LiveMcu`) a la par del tiempo real. Su consola va en los dos
sentidos: lo que escribe el programa se lee en `status` y lo que teclea la persona entra con `write`.
Ofrece lo mismo que `LiveSession` (QEMU), así que el gestor trata las dos igual."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from .live_mcu import LiveMcu
from .pin_bridge import PinProbe

TICK_S = 0.01          # cada cuánto se pone al día el programa
KEEP = 2000            # líneas de consola que se guardan
MAX_LAG_S = 0.25       # si la PC se atrasa más, el reloj de la placa espera: no corre a saltos


class HostSession:
    def __init__(self, id: str, target: str, workdir: Path, mcu: LiveMcu,
                 probes: list[PinProbe], note: str = "") -> None:
        self.id, self.target, self.workdir, self.mcu = id, target, workdir, mcu
        self.probes, self.note = probes, note
        self.plan = None
        self.started = time.time()
        self._lines: list[str] = []
        self._total = 0
        self._lock = threading.Lock()
        self._halt = threading.Event()
        self._t = 0.0
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"placa-{id}")
        self._thread.start()

    def _run(self) -> None:
        last = flushed = time.monotonic()
        while not self._halt.wait(TICK_S):
            now = time.monotonic()
            self._t += min(now - last, MAX_LAG_S)
            last = now
            self.mcu.advance(self._t)
            if now - flushed > 0.1:       # para ver «Escribe algo: » antes de que acabe la línea
                flushed = now
                self.mcu.flush_serial(0.05)
            self._collect()
            if not self.mcu.alive:
                break
        self._collect()

    def _collect(self) -> None:
        new = [line for line in self.mcu.serial() if not line.startswith("ksim:")]
        if new:
            with self._lock:
                self._lines = (self._lines + new)[-KEEP:]
                self._total += len(new)

    def running(self) -> bool:
        return not self._halt.is_set() and self.mcu.alive

    def serial(self) -> list[str]:
        with self._lock:
            return list(self._lines)

    def write(self, text: str) -> None:
        if not self.running():
            raise RuntimeError("La placa está apagada: enciéndela para escribirle.")
        self.mcu.write_serial(text)

    def pin_rows(self) -> list[dict]:
        rows = [{"gpio": p.gpio, "net": p.net, "pin": p.pin, "changes": 0,
                 **self.mcu.pin_state(p.gpio)} for p in self.probes]
        rows.sort(key=lambda r: (r["level"] is None and not r["pwm"], r["gpio"]))
        return rows

    def status(self, max_lines: int = 40) -> dict:
        rows = self.pin_rows()
        with self._lock:
            lines, total = self._lines[-max_lines:], self._total
        out = {"id": self.id, "target": self.target, "running": self.running(),
               "seconds": round(self._t, 1), "serial": lines, "serial_total": total,
               "serial_open": self.mcu.unfinished,
               "pins": {str(r["gpio"]): r["level"] for r in rows if r["level"] is not None},
               "pins_by_net": {r["net"]: r["level"] for r in rows if r["level"] is not None},
               "pin_rows": rows, "note": self.note}
        if self.mcu.error:
            out["error"] = self.mcu.error
        if not out["running"]:
            out["exit_code"] = self.mcu.exit_code
        return out

    def stop(self) -> None:
        self._halt.set()
        self._thread.join(timeout=self.mcu.timeout_s + 1)
        self.mcu.stop()
