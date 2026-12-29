"""El ESP32 vivo: el firmware corre a la par del circuito simulado.

Compila el código de la persona con el simulador propio (`firmware/simhost`,
tiempo virtual) y lo deja corriendo en modo en vivo (KSIM_LIVE=1): el
programa avanza solo cuando el simulador del circuito se lo pide y recibe las
entradas en marcha. Así, si la persona cambia una entrada, la salida cambia al
momento, como en Circuit Wizard.

Cumple la interfaz que usa `kicad_ai/sim/live.py` (ver `FakeMcu` en
`tests/test_sim_live.py`): `advance(t)`, después `on_input` para los pines que
no están en `outputs`, y `output_voltage(pin, t)` en cualquier momento.

Protocolo por tramos (detalle en `firmware/simhost/src/ksim_core.c`): tras
cada orden, el programa dice hasta cuándo no tiene nada que hacer. Mientras el
circuito no pase de ese instante ni cambie una entrada digital, `advance` no
habla con el programa. Las tensiones analógicas viajan con la orden siguiente,
porque el programa solo las lee cuando le toca correr.

Con `LiveMcu.start_qemu` corre en cambio el código máquina del chip en el QEMU
con GPIO (fork de lcgamboa), con la misma interfaz: el proceso de
`firmware/qemu_gpio_worker.py` habla el mismo protocolo y QEMU se para con un
temporizador de su reloj virtual (-icount) en cada instante que pide el circuito.

Límites que hay que saber (simulador propio):
- Es el código fuente compilado para la PC con modelos de la API, no el código
  máquina del chip.
- El programa no puede volver atrás en el tiempo: si ngspice rechaza un paso y
  repite un tiempo menor, `output_voltage` contesta con lo ya calculado y
  `advance` no hace nada.
- Una entrada analógica llega con el último valor que vio el circuito antes de
  que el programa corra, no con el del instante exacto de la lectura.
"""

from __future__ import annotations

import bisect
import json
import math
import os
import queue
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from .backends.base import SimRun, SimulationError
from .backends.host import HostBackend
from .backends.qemu_gpio import QemuGpioBackend
from .targets import Target, get_target
from .toolchain import ToolStatus, detect_tools

# Umbrales de entrada: hoja de datos de la serie ESP32, características en
# continua (VIH mín. 0,75 × VDD, VIL máx. 0,25 × VDD). Entre los dos se
# conserva el nivel anterior, como la histéresis del pin.
VIH_RATIO = 0.75
VIL_RATIO = 0.25
_FOREVER = 1 << 63
# El modelo de QEMU guarda el ADC2 del ESP32 a partir de la casilla 8
# (hw/misc/esp32_sens.c: ADC_values[channel2 + 8]); el del ESP32-C3 lo mezcla con el
# ADC1 (hw/misc/esp32c3_saradc.c: ADC_values[channel2]), así que ahí no se usa.
_QEMU_ADC2_OFFSET = {"esp32-picsimlab": 8}
# Código de salida de qemu_gpio_worker.py cuando la biblioteca no se puede pausar.
_EXIT_NO_TIMER = 5


class LiveMcuError(SimulationError):
    """El programa no compiló o no arrancó en modo en vivo."""


@dataclass
class _Pin:
    gpio: int
    mode: str = "off"                 # in, out, od, io, off, dac
    level: int | None = None          # último nivel digital que sacó el programa
    pull: str = "none"
    # Cambios de lo que sale por el pin, ordenados por tiempo (s):
    # (t, "v", volts) o (t, "pwm", (freq_hz, duty, origen_s, hpoint 0..1)).
    changes: list[tuple[float, str, object]] = field(default_factory=list)
    times: list[float] = field(default_factory=list)
    # Lo último que se le dijo al programa de esta entrada.
    sent_level: int | None = None
    sent_mv: int | None = None
    pending_mv: int | None = None

    def add(self, t: float, kind: str, value: object) -> None:
        i = bisect.bisect_right(self.times, t)
        self.times.insert(i, t)
        self.changes.insert(i, (t, kind, value))

    def last_pwm(self) -> tuple[float, float, float] | None:
        for _t, kind, value in reversed(self.changes):
            if kind == "pwm":
                return value  # type: ignore[return-value]
            return None
        return None

    def trim(self, before: float) -> None:
        """Olvida lo anterior a `before`, salvo el cambio que sigue vigente."""
        i = bisect.bisect_right(self.times, before) - 1
        if i > 0:
            del self.times[:i]
            del self.changes[:i]


@dataclass
class Packet:
    """Lo que una placa pone en el aire. `head` (canal, direcciones) solo lo entienden los modelos de esa radio."""

    t: float
    how: str                          # "ESP-NOW" o "nRF24"
    air_s: float                      # cuánto tarda en estar entero en el aire desde `t`
    wants_ack: bool
    head: str
    data: bytes
    id: int = 0
    reply: bytes = b""                # datos que el que lo oyó mandó con su confirmación


def _gpio(pin: str) -> int:
    digits = "".join(ch for ch in str(pin) if ch.isdigit())
    if not digits:
        raise ValueError(f"Pin sin número de GPIO: {pin!r}")
    return int(digits)


def _t_ns(token: str) -> int:
    whole, _, frac = token.partition(".")
    return int(whole) * 1000 + int((frac + "000")[:3])


class LiveMcu:
    """Un ESP32 simulado que corre su programa a la par del circuito."""

    #: Tiempo real máximo que puede tardar el programa en devolver el control.
    timeout_s: float = 5.0
    #: Cuánto historial de salidas se guarda hacia atrás (ngspice puede repetir pasos).
    keep_s: float = 0.05

    def __init__(self, process: subprocess.Popen, target: Target, workdir: Path,
                 vdd: float = 3.3, timeout_s: float | None = None) -> None:
        self.vdd = vdd
        self.target = target
        self.workdir = Path(workdir)
        self.outputs: set[str] = set()
        self.pulls: dict[str, str] = {}
        self.note = ("Simulador propio en vivo: tu código fuente corre en la PC con modelos de la "
                     f"API de {target.name}, en tiempo virtual y a la par del circuito. No es el "
                     "código máquina del chip. La radio cubre ESP-NOW y el nRF24L01+; no hay redes "
                     "Wi-Fi, BLE ni I2C.")
        self.error: str | None = None
        if timeout_s is not None:
            self.timeout_s = timeout_s
        self._proc = process
        self._events: queue.Queue[list[str] | None] = queue.Queue()
        self._serial_lock = threading.Lock()
        self._serial: list[str] = []
        self.unfinished = ""              # la última línea de la consola, si aún no acaba
        self._warnings: list[str] = []
        self._pins: dict[int, _Pin] = {}
        self._done_ns = 0                 # el programa ya corrió hasta aquí
        self._next_ns = 0                 # próximo instante en que el programa hace algo
        self._latest_t = 0.0
        self._stopped = False
        self.trips = 0                    # viajes de ida y vuelta al programa (medición)
        self.pwm_slowed = False           # True si hizo falta
        self.pwm_limit = 0.0              # Hz; un PWM más rápido se ve a esta frecuencia con el mismo ciclo
        self.pwm_exact = 0.0              # Hz; hasta aquí no se toca: es la orden de un servo o de un ESC
        self._sent: list[Packet] = []
        self._heard: tuple[bool, bytes] | None = None
        self._qemu = False
        self._lock = threading.RLock()
        self._flushed = threading.Event()
        threading.Thread(target=self._read_serial, daemon=True).start()
        threading.Thread(target=self._read_events, daemon=True).start()

    # ---- arranque ------------------------------------------------------

    @classmethod
    def start(cls, project: Path, target: str | Target, workdir: Path,
              tools: ToolStatus | None = None, timeout_s: float | None = None,
              compile_timeout_s: float = 120.0, extra_env: dict[str, str] | None = None) -> "LiveMcu":
        """Compila el proyecto (ESP-IDF o Arduino) y lo deja corriendo hasta t = 0.

        En `extra_env` van la MAC de la placa (KSIM_MAC) y los chips SPI del esquema (KSIM_SPI)."""
        tgt = get_target(target) if isinstance(target, str) else target
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        tools = tools or detect_tools()
        backend = HostBackend(wall_timeout_s=compile_timeout_s)
        reason = backend.unavailable_reason(tgt, tools)
        if reason:
            raise LiveMcuError(reason)
        try:
            exe = backend.compile(SimRun(target=tgt, workdir=workdir, project=Path(project)), tools)
        except SimulationError as exc:
            if isinstance(exc, LiveMcuError):
                raise
            raise LiveMcuError(str(exc)) from exc
        env = {"PATH": os.environ.get("PATH", ""), "KSIM_LIVE": "1", **(extra_env or {})}
        for key in ("SYSTEMROOT", "SystemRoot", "TEMP", "TMP"):   # Windows los necesita
            if key in os.environ:
                env[key] = os.environ[key]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen([str(exe)], cwd=workdir, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                bufsize=1,
                                creationflags=flags)
        mcu = cls(proc, tgt, workdir, timeout_s=timeout_s)
        # El arranque (app_main en t = 0) corre antes de la primera orden.
        if not mcu._wait_idle(max(mcu.timeout_s, 10.0)):
            message = mcu.error or "El programa no arrancó."
            mcu.stop()
            raise LiveMcuError(message)
        return mcu

    @classmethod
    def start_qemu(cls, flash_image: Path, target: str | Target, workdir: Path,
                   tools: ToolStatus | None = None, timeout_s: float | None = None,
                   uart_baud: int = 115200, python: str | None = None) -> "LiveMcu":
        """Arranca la imagen de flash (compilada con ESP-IDF) en el QEMU con GPIO, en vivo.

        La parada de t = 0 llega antes de que arranque la ROM: el arranque del chip corre
        a la par del circuito, como en la placa de verdad."""
        tgt = get_target(target) if isinstance(target, str) else target
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        tools = tools or detect_tools()
        backend = QemuGpioBackend(python=python)
        try:
            config = backend.write_config(SimRun(target=tgt, workdir=workdir,
                                                 flash_image=Path(flash_image), timeout_ms=0),
                                          tools)
        except SimulationError as exc:
            raise LiveMcuError(str(exc)) from exc
        data = json.loads(config.read_text(encoding="utf-8"))
        adc = tgt.adc or {}
        data.update({
            "live": True,
            "end_us": 0,
            "stimulus": [],
            "uart_baud": int(uart_baud),
            "adc": {"adc1": adc.get("adc1") or [], "adc2": adc.get("adc2") or [],
                    "adc2_offset": _QEMU_ADC2_OFFSET.get(tgt.qemu_gpio["machine"])},
        })
        config.write_text(json.dumps(data), encoding="utf-8")
        env = dict(os.environ)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(backend.command(config), cwd=workdir, env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", bufsize=1, creationflags=flags)
        mcu = cls(proc, tgt, workdir, timeout_s=timeout_s)
        mcu.note = (f"QEMU con GPIO en vivo ({tgt.qemu_gpio['machine']}): corre el código máquina "
                    "del chip y se para en cada instante que pide el circuito (reloj virtual con "
                    "-icount). Saca niveles y direcciones de los pines; no informa de pull-ups, "
                    "PWM ni DAC, y el ADC supone atenuación de 12 dB.")
        mcu._qemu = True
        if not mcu._wait_idle(max(mcu.timeout_s, 30.0)):
            message = mcu.error or "QEMU no arrancó."
            mcu.stop()
            raise LiveMcuError(message)
        return mcu

    # ---- interfaz del simulador -----------------------------------------

    def advance(self, t: float) -> None:
        """Corre el programa hasta t segundos. Nunca lanza: si el programa se cuelga o se
        cae, queda `error` y las salidas se quedan como estaban."""
        with self._lock:
            if self._stopped or self.error:
                return
            self._latest_t = max(self._latest_t, t)
            t_ns = int(round(t * 1e9))
            if t_ns <= self._done_ns:
                return
            if t_ns < self._next_ns:
                self._done_ns = t_ns       # el programa no tiene nada que hacer hasta ahí
                return
            self._command([], t_ns)

    def on_input(self, pin: str, t: float, volts: float) -> None:
        with self._lock:
            if self._stopped or self.error:
                return
            gpio = _gpio(pin)
            st = self._pin(gpio)
            mv = int(round(max(0.0, min(volts, self.vdd)) * 1000))
            if st.sent_mv is None or mv != st.sent_mv:
                st.pending_mv = mv
            level = st.sent_level
            if volts >= VIH_RATIO * self.vdd:
                level = 1
            elif volts <= VIL_RATIO * self.vdd:
                level = 0
            elif level is None:
                level = int(volts > self.vdd / 2)
            if level != st.sent_level:
                st.sent_level = level
                t_ns = max(int(round(t * 1e9)), self._done_ns)
                self._command([f"D {t_ns} {gpio} {level}"], t_ns)

    def output_voltage(self, pin: str, t: float) -> float:
        with self._lock:
            st = self._pins.get(_gpio(pin))
            if st is None or not st.times:
                return 0.0
            i = bisect.bisect_right(st.times, t) - 1
            if i < 0:
                i = 0
            _t0, kind, value = st.changes[i]
            if kind == "v":
                return float(value)  # type: ignore[arg-type]
            freq, duty, origin, hpoint = value  # type: ignore[misc]
            if freq <= 0 or duty <= 0:
                return 0.0
            if duty >= 1:
                return self.vdd
            phase = ((t - origin) * freq - hpoint) % 1.0
            return self.vdd if phase < duty else 0.0

    def write_serial(self, text: str | bytes, port: int = 0) -> None:
        """Lo que la persona teclea en la consola: llega a Serial.read y a uart_read_bytes."""
        data = text.encode("utf-8") if isinstance(text, str) else bytes(text)
        with self._lock:
            if self._stopped or self.error or not data:
                return
            try:
                assert self._proc.stdin is not None
                for i in range(0, len(data), 4000):
                    self._proc.stdin.write(
                        f"S {self._done_ns} {int(port)} {data[i:i + 4000].hex()}\n")
                self._proc.stdin.flush()
            except (OSError, ValueError):
                self._fail_exited()
                return
            # Puede haber una tarea esperando la entrada: el próximo advance va al programa.
            self._next_ns = min(self._next_ns, self._done_ns)

    def next_wake(self) -> float:
        """Cuándo (s) vuelve a tener algo que hacer el programa; infinito si espera algo de fuera."""
        return math.inf if self._stopped or self.error or self._next_ns >= _FOREVER else self._next_ns / 1e9

    def next_edge(self, t: float) -> float:
        """El próximo cambio ya decidido en las salidas: lo programado y los flancos del PWM."""
        soon = math.inf
        with self._lock:
            for st in self._pins.values():
                if not st.times or f"GPIO{st.gpio}" not in self.outputs:
                    continue
                i = bisect.bisect_right(st.times, t)
                if i < len(st.times):
                    soon = min(soon, st.times[i])
                _t0, kind, value = st.changes[max(i - 1, 0)]
                if kind == "pwm":
                    freq, duty, origin, hpoint = value      # type: ignore[misc]
                    if freq > 0 and 0 < duty < 1:
                        phase = ((t - origin) * freq - hpoint) % 1.0
                        soon = min(soon, t + ((duty if phase < duty else 1.0) - phase) / freq)
        return soon

    # ---- radio -----------------------------------------------------------

    def sent(self) -> list[Packet]:
        """Los paquetes que el programa puso en el aire desde la última vez."""
        with self._lock:
            out, self._sent = self._sent, []
            return out

    def hear(self, t: float, packet: Packet) -> bool:
        """Le llega un paquete de otra placa. True si su radio lo recibió y lo confirmó."""
        with self._lock:
            self._heard = None
            if not self._air(f"X {self._air_ns(t)} {packet.how} {packet.head} {packet.data.hex() or '-'}\n"):
                return False
            while self._heard is None:
                try:
                    lines = self._events.get(timeout=self.timeout_s)
                except queue.Empty:
                    self._fail("El programa no contestó al llegarle un paquete de radio.")
                    self._kill()
                    return False
                if lines is None:
                    self._fail_exited()
                    return False
                for line in lines:
                    self._handle(line)
            ok, reply = self._heard
            if reply:
                packet.reply = reply
            return ok

    def heard(self, t: float, packet: Packet, ok: bool) -> None:
        """La respuesta a un paquete propio: si alguien lo confirmó y qué devolvió."""
        with self._lock:
            self._air(f"K {self._air_ns(t)} {packet.id} {int(ok)} {packet.reply.hex() or '-'}\n")

    def _air_ns(self, t: float) -> int:
        return max(int(round(t * 1e9)), self._done_ns)

    def _air(self, line: str) -> bool:
        if self._stopped or self.error or self._qemu:
            return False
        try:
            assert self._proc.stdin is not None
            self._proc.stdin.write(line)
            self._proc.stdin.flush()
        except (OSError, ValueError):
            self._fail_exited()
            return False
        self._next_ns = min(self._next_ns, self._done_ns)     # puede haber despertado a una tarea
        return True

    def flush_serial(self, timeout_s: float = 2.0) -> bool:
        """Espera a tener todo lo que el programa escribió en la consola hasta ahora.
        `serial()` no espera: la consola llega por su propio tubo y puede ir un poco
        detrás de los pines."""
        with self._lock:
            if self._stopped or self.error or self._proc.poll() is not None:
                return False
            self._flushed.clear()
            try:
                assert self._proc.stdin is not None
                self._proc.stdin.write("F\n")
                self._proc.stdin.flush()
            except (OSError, ValueError):
                return False
        return self._flushed.wait(timeout_s)

    def serial(self) -> list[str]:
        with self._serial_lock:
            lines, self._serial = self._serial, []
        return lines

    def warnings(self) -> list[str]:
        with self._lock:
            return list(self._warnings)

    @property
    def alive(self) -> bool:
        return not self._stopped and self.error is None and self._proc.poll() is None

    @property
    def exit_code(self) -> int | None:
        return self._proc.poll()

    def pin_state(self, gpio: int) -> dict:
        """Lo que saca el programa por ese pin ahora: su nivel y, si lleva PWM, frecuencia y ciclo."""
        with self._lock:
            st = self._pins.get(gpio)
            pwm = st.last_pwm() if st else None
            level = st.level if st and st.mode in ("out", "io", "od") else None
        on = pwm is not None and pwm[0] > 0
        return {"level": level, "pwm": {"freq_hz": pwm[0], "duty": pwm[1]} if on else None}

    def stop(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
        try:
            if self._proc.poll() is None and self._proc.stdin:
                self._proc.stdin.write("Q\n")
                self._proc.stdin.flush()
                self._proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self._proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=5)

    def __del__(self):  # pragma: no cover - limpieza de último recurso
        try:
            if not self._stopped and self._proc.poll() is None:
                self._proc.kill()
        except Exception:
            pass

    # ---- protocolo -------------------------------------------------------

    def _pin(self, gpio: int) -> _Pin:
        st = self._pins.get(gpio)
        if st is None:
            st = self._pins[gpio] = _Pin(gpio)
        return st

    def _command(self, lines: list[str], run_to_ns: int) -> None:
        analog = []
        for st in self._pins.values():
            if st.pending_mv is not None:
                analog.append(f"A {st.gpio} {st.pending_mv}")
                st.sent_mv, st.pending_mv = st.pending_mv, None
        text = "".join(f"{line}\n" for line in [*lines, *analog, f"R {run_to_ns}"])
        try:
            assert self._proc.stdin is not None
            self._proc.stdin.write(text)
            self._proc.stdin.flush()
        except (OSError, ValueError):
            self._fail_exited()
            return
        self.trips += 1
        if self._wait_idle(self.timeout_s):
            self._done_ns = max(self._done_ns, run_to_ns)
            self._forget_old()

    def _wait_idle(self, timeout_s: float) -> bool:
        """Lee eventos hasta el siguiente "idle". False si el programa se colgó o se cayó."""
        while True:
            try:
                lines = self._events.get(timeout=timeout_s)
            except queue.Empty:
                if self._qemu:
                    self._fail(f"QEMU no devolvió el control en {timeout_s:g} s reales. Se detuvo "
                               "la simulación del programa.")
                    self._kill()
                    return False
                self._fail(f"El programa no devolvió el control en {timeout_s:g} s reales: puede "
                           "haber un lazo sin vTaskDelay, delay ni otra espera, que en el chip "
                           "también dejaría todo bloqueado. Se detuvo la simulación del programa.")
                self._kill()
                return False
            if lines is None:
                self._fail_exited()
                return False
            if any([self._handle(line) for line in lines]):
                return True

    def _handle(self, line: str) -> bool:
        parts = line.split(" ", 3)
        if len(parts) < 3 or parts[0] != "@KSIM":
            return False
        kind, t_s = parts[1], _t_ns(parts[2]) / 1e9
        args = parts[3].split() if len(parts) > 3 else []
        if kind == "idle":
            nxt = int(args[0]) if args else -1
            self._next_ns = _FOREVER if nxt < 0 else nxt
            return True
        if kind == "warn":
            text = parts[3] if len(parts) > 3 else ""
            if text not in self._warnings:
                self._warnings.append(text)
            return False
        if kind == "end":
            return False
        if kind == "air" and len(args) == 6:
            data = b"" if args[5] == "-" else bytes.fromhex(args[5])
            self._sent.append(Packet(t_s, args[1], int(args[2]) / 1e9, args[3] == "1", args[4], data, int(args[0])))
            return False
        if kind == "heard" and len(args) == 2:
            self._heard = (args[0] == "1", b"" if args[1] == "-" else bytes.fromhex(args[1]))
            return False
        if len(args) < 2:
            return False
        gpio = int(args[0])
        st = self._pin(gpio)
        if kind == "pin":
            st.level = int(args[1])
            if st.mode in ("out", "io", "od"):
                st.add(t_s, "v", self.vdd * st.level)
        elif kind == "dir":
            st.mode = args[1]
            if st.mode == "dac" and not st.times:
                st.add(t_s, "v", 0.0)
            elif st.mode in ("out", "io") and st.level is not None:
                st.add(t_s, "v", self.vdd * st.level)
        elif kind == "dac" and len(args) >= 3:
            st.add(t_s, "v", self.vdd * int(args[1]) / float(args[2]))
        elif kind == "pwm" and len(args) >= 3:
            freq, duty = float(args[1]), float(args[2])
            hpoint = float(args[3]) if len(args) > 3 else 0.0
            phase = float(args[4]) if len(args) > 4 else 0.0
            if self.pwm_limit and freq > max(self.pwm_limit, self.pwm_exact):
                freq = self.pwm_limit
                self.pwm_slowed = True
            if freq <= 0:
                st.add(t_s, "v", 0.0)
            else:
                origin = t_s - phase / freq          # el contador del temporizador valía 0 aquí
                prev = st.last_pwm()
                k = (origin - prev[2]) * freq if prev and prev[0] == freq else 0.5
                if prev and abs(k - round(k)) < 1e-6:
                    # Mismo temporizador: el ciclo nuevo entra al empezar el periodo siguiente.
                    origin = prev[2]
                    n = math.ceil((t_s - origin) * freq - 1e-9)
                    st.add(origin + n / freq, "pwm", (freq, duty, origin, hpoint))
                else:
                    st.add(t_s, "pwm", (freq, duty, origin, hpoint))
        elif kind == "pull":
            st.pull = args[1]
        self._refresh_sets(gpio)
        return False

    def _refresh_sets(self, gpio: int) -> None:
        st = self._pins[gpio]
        name = f"GPIO{gpio}"
        drives = st.mode in ("out", "io", "dac") or (st.mode == "od" and st.level == 0)
        if drives:
            self.outputs.add(name)
        else:
            self.outputs.discard(name)
        if st.pull in ("up", "both"):
            self.pulls[name] = "up"
        elif st.pull == "down":
            self.pulls[name] = "down"
        else:
            self.pulls.pop(name, None)

    def _forget_old(self) -> None:
        cut = self._latest_t - self.keep_s
        if cut > 0:
            for st in self._pins.values():
                st.trim(cut)

    # ---- procesos y lectores ---------------------------------------------

    def _read_serial(self) -> None:
        assert self._proc.stdout is not None
        pending = ""                 # línea a medias (Serial.print sin salto)
        for raw in self._proc.stdout:
            if "\x1e" in raw:
                before, _, _rest = raw.partition("\x1e")
                pending += before
                self.unfinished = pending
                self._flushed.set()
                continue
            line = (pending + raw).rstrip("\r\n")
            pending = self.unfinished = ""
            with self._serial_lock:
                self._serial.append(line)
        self._flushed.set()

    def _read_events(self) -> None:
        """Los eventos se entregan juntos, al llegar la línea que cierra la orden: despertar al simulador por cada
        pin que se mueve costaba más que simularlo."""
        assert self._proc.stderr is not None
        batch: list[str] = []
        for raw in self._proc.stderr:
            line = raw.rstrip("\r\n")
            if line.startswith("@KSIM "):
                batch.append(line)
                if line.startswith(("@KSIM idle", "@KSIM heard", "@KSIM end")):
                    self._events.put(batch)
                    batch = []
            else:                                   # stderr propio del programa
                with self._serial_lock:
                    self._serial.append(line)
        self._events.put(batch)
        self._events.put(None)

    def _fail(self, message: str) -> None:
        if self.error is None:
            self.error = message
            self._warnings.append(message)

    def _fail_exited(self) -> None:
        try:
            code = self._proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            code = None
        with self._serial_lock:
            tail = [line for line in self._serial if line.strip()][-3:]
        if self._qemu and code == _EXIT_NO_TIMER:
            why = ("no pudo arrancar en vivo: a esta biblioteca de QEMU le faltan las funciones "
                   "para pausar el reloj virtual")
        elif self._qemu:
            why = "se detuvo" if code == 0 else f"se cayó (código {code})"
            message = f"QEMU {why}; la simulación del programa se detuvo."
            if tail:
                message += " Últimas líneas: " + " | ".join(tail)
            self._fail(message)
            return
        elif code == 4:
            why = "cambia de tarea sin dejar pasar el tiempo (taskYIELD o vTaskDelay(0) en un lazo)"
        elif code == 3:
            why = "falló un ESP_ERROR_CHECK o se llamó a abort()"
        elif code == 0:
            why = "terminó (esp_restart o fin del programa)"
        else:
            why = f"se cayó (código {code})"
        message = f"El programa {why}; la simulación del programa se detuvo."
        if tail:
            message += " Últimas líneas de la consola: " + " | ".join(tail)
        self._fail(message)

    def _kill(self) -> None:
        if self._proc.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(self._proc.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if self._proc.poll() is None:
                self._proc.kill()
