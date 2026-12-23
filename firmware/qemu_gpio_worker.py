"""Proceso que carga libqemu con GPIO (fork libre de lcgamboa, rama
picsimlab-esp32) y escribe cada cambio de pin con el formato "@KSIM".

Se ejecuta aparte (`python -I qemu_gpio_worker.py config.json`) porque QEMU
exige que qemu_init y qemu_main_loop corran en el hilo principal y no se puede
reiniciar dentro del mismo proceso. No importa nada del paquete, a propósito.

config.json:
  lib, machine, rom_dir, flash_image, events, end_us, gpios (lista de GPIO),
  stimulus: [[t_us, "D"|"A", gpio_o_canal, valor], ...]
  extra_args: argumentos de QEMU que se añaden (red Wi-Fi, eFuse)
  env: variables que lee el router Wi-Fi simulado (SSID, contraseña, canal)
  realtime: true = reloj de la PC (para usar la página desde el navegador);
            false = tiempo virtual con -icount (pruebas repetibles)
  end_us: 0 = corre hasta que lo detengan
  relays: [[host, puerto, "127.0.0.1", puerto_de_qemu], ...] puertos de la PC que se
          pasan al reenvío de QEMU (para la IP del ESP32 como alias, o para la LAN)
  live: true = modo en vivo, con el mismo protocolo que el simulador propio
        (firmware/simhost/src/ksim_core.c): órdenes R, D, A, S, F y Q por la entrada
        estándar, eventos "@KSIM" por la salida de errores y la consola por la salida
        estándar. QEMU avanza solo hasta donde le pide el simulador del circuito.
  adc: {"adc1": [gpio...], "adc2": [gpio...], "adc2_offset": 8 o null}
  uart_baud: velocidad a la que llegan los bytes que se escriben en la consola (115200)
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import sys
import threading
import time
from collections import deque
from typing import Callable

WRITE_PIN = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int)
DIR_PIN = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int)
I2C_EVENT = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16)
SPI_EVENT = ctypes.CFUNCTYPE(ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16)
UART_TX = ctypes.CFUNCTYPE(None, ctypes.c_uint8, ctypes.c_uint8)
RMT_EVENT = ctypes.CFUNCTYPE(None, ctypes.c_uint8, ctypes.c_uint32, ctypes.c_uint32)
# void QEMUTimerCB(void *opaque), include/qemu/timer.h
TIMER_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
QEMU_CLOCK_VIRTUAL = 1
SCALE_NS = 1
# struct QEMUTimer ocupa 48 bytes en 64 bits (include/qemu/timer.h, QEMU 9.2); se
# reserva de sobra porque QEMU solo escribe dentro de su tamaño.
TIMER_BYTES = 256
# El QEMU no tiene las funciones para pausar el reloj virtual: LiveMcu lo explica.
EXIT_NO_TIMER = 5


class Callbacks(ctypes.Structure):
    # Mismo orden que callbacks_t en hw/xtensa/esp32_picsimlab.c y hw/riscv/esp32c3_picsimlab.c
    _fields_ = [
        ("write_pin", WRITE_PIN),
        ("dir_pin", DIR_PIN),
        ("i2c_event", I2C_EVENT),
        ("spi_event", SPI_EVENT),
        ("uart_tx_event", UART_TX),
        ("pinmap", ctypes.POINTER(ctypes.c_short)),
        ("rmt_event", RMT_EVENT),
    ]


def _pump(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def start_relay(host: str, port: int, target_host: str, target_port: int) -> Callable[[], None]:
    """Pasa cada conexión de host:port a target_host:target_port (el reenvío de QEMU)."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((host, int(port)))
    server.listen(16)
    server.settimeout(0.2)
    stopped = threading.Event()

    def serve() -> None:
        while not stopped.is_set():
            try:
                client, _addr = server.accept()
            except socket.timeout:
                continue
            try:
                upstream = socket.create_connection((target_host, int(target_port)), timeout=10)
                upstream.settimeout(None)
            except OSError:
                client.close()
                continue
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=_pump, args=(a, b), daemon=True).start()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()

    def stop() -> None:
        stopped.set()
        thread.join()
        server.close()

    return stop


def main(config_path: str) -> int:
    with open(config_path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    # El router Wi-Fi simulado lee su nombre y contraseña de aquí al arrancar.
    os.environ.update({str(k): str(v) for k, v in (cfg.get("env") or {}).items()})
    live = bool(cfg.get("live"))
    if live:
        # Las órdenes llegan por la entrada estándar original; QEMU y el firmware ven
        # un archivo vacío, para que nada más lea de ahí (igual que el simulador propio).
        proto = os.fdopen(os.dup(0), "r", encoding="utf-8", errors="replace")
        null_fd = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null_fd, 0)
        os.close(null_fd)
    lib = ctypes.CDLL(cfg["lib"], mode=getattr(ctypes, "RTLD_GLOBAL", 0))
    lock = threading.Lock()
    if live:
        class _Stderr:
            # Una escritura por línea: no se mezcla con lo que QEMU imprima por su cuenta.
            @staticmethod
            def write(text: str) -> None:
                os.write(2, text.encode("utf-8"))

            @staticmethod
            def flush() -> None:
                pass

        events = _Stderr()
    else:
        events = open(cfg["events"], "w", encoding="utf-8", buffering=1)
    gpios = list(cfg["gpios"])
    pinmap = (ctypes.c_short * (len(gpios) + 1))(len(gpios), *gpios)
    start = time.monotonic_ns()

    clock = getattr(lib, "qemu_clock_get_ns", None)
    if clock is not None:
        clock.restype = ctypes.c_int64
        clock.argtypes = [ctypes.c_int]

    def now_ns() -> int:
        # QEMU_CLOCK_VIRTUAL = 1; con -icount avanza con las instrucciones ejecutadas.
        return int(clock(1)) if clock is not None else time.monotonic_ns() - start

    def emit(kind: str, rest: str) -> None:
        t = now_ns()
        with lock:
            events.write(f"@KSIM {kind} {t // 1000}.{t % 1000:03d} {rest}\n")

    def on_write(slot: int, value: int) -> None:
        if 1 <= slot <= len(gpios):
            emit("pin", f"{gpios[slot - 1]} {1 if value else 0}")

    def on_dir(slot: int, value: int) -> None:
        if 1 <= slot <= len(gpios):  # slot -1 = señal de sincronía, no es un pin
            emit("dir", f"{gpios[slot - 1]} {'out' if value else 'in'}")

    out = sys.stdout.buffer

    def on_uart(uart: int, byte: int) -> None:
        # Bytes tal cual: el firmware escribe UTF-8 (tildes, ñ) y así llega entero.
        out.write(bytes((byte & 0xFF,)))
        if byte == 10:
            out.flush()

    keep = Callbacks(WRITE_PIN(on_write), DIR_PIN(on_dir),
                     I2C_EVENT(lambda *_a: 0), SPI_EVENT(lambda *_a: 0),
                     UART_TX(on_uart), pinmap, RMT_EVENT(lambda *_a: None))
    lib.qemu_picsimlab_register_callbacks(ctypes.byref(keep))
    set_pin = lib.qemu_picsimlab_set_pin
    set_pin.argtypes = [ctypes.c_int, ctypes.c_int]
    set_apin = lib.qemu_picsimlab_set_apin
    set_apin.argtypes = [ctypes.c_int, ctypes.c_int]

    # La consola serie llega por la función de retorno de la UART; sin -serial null
    # QEMU la imprimiría otra vez por su cuenta.
    argv = [b"qemu", b"-M", cfg["machine"].encode(), b"-nographic",
            b"-serial", b"null", b"-monitor", b"none",
            b"-L", cfg["rom_dir"].encode(),
            b"-drive", f"file={cfg['flash_image']},if=mtd,format=raw".encode()]
    argv += [str(a).encode() for a in cfg.get("extra_args") or []]
    if not cfg.get("realtime"):
        argv += [b"-icount", b"shift=3,align=off,sleep=off", b"-rtc", b"clock=vm"]
    c_argv = (ctypes.c_char_p * (len(argv) + 1))(*argv, None)
    lib.qemu_init.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)]
    events.write(f"@KSIM start 0.000 {cfg['machine']}\n")

    end_ns = int(cfg["end_us"]) * 1000 or (1 << 62)
    stimulus = sorted(cfg.get("stimulus") or [], key=lambda s: s[0])
    slot_of = {g: i + 1 for i, g in enumerate(gpios)}

    def finish(code: int) -> None:
        out.flush()
        t = min(now_ns(), end_ns)
        with lock:
            events.write(f"@KSIM end {t // 1000}.{t % 1000:03d}\n")
            events.flush()
        os._exit(code)

    def watchdog() -> None:
        pending = list(stimulus)
        while True:
            t = now_ns()
            while pending and pending[0][0] * 1000 <= t:
                _t, kind, gpio, value = pending.pop(0)
                if kind in ("A", "a"):
                    set_apin(int(gpio), int(value))
                elif gpio in slot_of:
                    set_pin(slot_of[gpio], 1 if value else 0)
            if t >= end_ns:
                finish(0)
            time.sleep(0.001)

    if live:
        try:
            timer_init = lib.timer_init_full
            timer_mod = lib.timer_mod_ns
        except AttributeError:
            sys.stderr.write("La biblioteca de QEMU no exporta timer_init_full ni timer_mod_ns, "
                             "que hacen falta para pausar el reloj virtual en el modo en vivo.\n")
            sys.stderr.flush()
            os._exit(EXIT_NO_TIMER)
        if clock is None:
            sys.stderr.write("La biblioteca de QEMU no exporta qemu_clock_get_ns.\n")
            sys.stderr.flush()
            os._exit(EXIT_NO_TIMER)
        timer_init.restype = None
        timer_init.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, TIMER_CB, ctypes.c_void_p]
        timer_mod.restype = None
        timer_mod.argtypes = [ctypes.c_void_p, ctypes.c_int64]
        uart_rx = getattr(lib, "qemu_picsimlab_uart_receive", None)
        if uart_rx is not None:
            uart_rx.restype = None
            uart_rx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        live_loop = LiveLoop(proto, events, lock, now_ns, finish, set_pin, set_apin, uart_rx,
                             slot_of, cfg)
        for relay in cfg.get("relays") or []:
            start_relay(*relay)
        lib.qemu_init(len(argv), c_argv)
        timer = ctypes.create_string_buffer(TIMER_BYTES)
        keep_cb = TIMER_CB(lambda _opaque: live_loop.on_timer(lambda t: timer_mod(timer, t)))
        timer_init(timer, None, QEMU_CLOCK_VIRTUAL, SCALE_NS, 0, keep_cb, None)
        timer_mod(timer, now_ns())           # la primera parada es el arranque, en t = 0
        lib.qemu_main_loop()
        finish(0)
        return 0

    for relay in cfg.get("relays") or []:
        start_relay(*relay)
    lib.qemu_init(len(argv), c_argv)
    threading.Thread(target=watchdog, daemon=True).start()
    lib.qemu_main_loop()
    finish(0)
    return 0


def adc_raw(mv: int) -> int:
    """Código de 12 bits que leería el ESP32 con atenuación de 12 dB (ADC_ATTEN_DB_12).

    Guía del ADC de ESP-IDF v6.1.1: Vdata = (Vref / k) * data / (2^bw - 1), con
    Vref = 1100 mV y k = 0,25 para 12 dB. El modelo de QEMU no mira la atenuación que
    configura el firmware: devuelve el código tal cual (hw/misc/esp32_sens.c,
    hw/misc/esp32c3_saradc.c), así que se supone la de 12 dB, la que usa Arduino por
    omisión y la única que cubre de 0 a 3,1 V.
    """
    return max(0, min(4095, round(mv * 4095 / (1100 / 0.25))))


class LiveLoop:
    """Lo que hace QEMU en cada parada del modo en vivo.

    Se para con un temporizador del reloj virtual: cuando salta, QEMU tiene tomado su
    candado global (BQL) y la CPU no avanza hasta que la función vuelve. Aquí se aplican
    las entradas que tocan, se contesta "idle" y se esperan órdenes hasta la siguiente R.
    """

    def __init__(self, proto, events, lock, now_ns, finish, set_pin, set_apin, uart_rx,
                 slot_of: dict[int, int], cfg: dict) -> None:
        self.proto = proto
        self.events = events
        self.lock = lock
        self.now_ns = now_ns
        self.finish = finish
        self.set_pin = set_pin
        self.set_apin = set_apin
        self.uart_rx = uart_rx
        self.slot_of = slot_of
        adc = cfg.get("adc") or {}
        self.adc_index: dict[int, int] = {g: i for i, g in enumerate(adc.get("adc1") or [])}
        offset = adc.get("adc2_offset")
        self.adc2 = set(adc.get("adc2") or [])
        if offset is not None:
            for i, g in enumerate(adc.get("adc2") or []):
                self.adc_index[g] = int(offset) + i
        baud = int(cfg.get("uart_baud") or 115200)
        self.byte_ns = 10 * 1_000_000_000 // baud      # 8N1: 10 bits por byte
        self.target_ns = 0
        self.inputs: list[tuple[int, int, int]] = []    # (t_ns, slot, nivel), ordenadas
        self.rx: dict[int, deque[int]] = {}
        self.rx_next: dict[int, int] = {}
        self.warned: set[str] = set()
        self.out = sys.stdout.buffer

    def warn(self, text: str) -> None:
        if text in self.warned:
            return
        self.warned.add(text)
        t = self.now_ns()
        with self.lock:
            self.events.write(f"@KSIM warn {t // 1000}.{t % 1000:03d} {text}\n")

    def apply_due(self, now: int) -> None:
        while self.inputs and self.inputs[0][0] <= now:
            _t, slot, level = self.inputs.pop(0)
            self.set_pin(slot, level)
        for port, data in self.rx.items():
            while data and self.rx_next[port] <= now:
                byte = bytes((data.popleft(),))
                self.uart_rx(port, byte, 1)
                self.rx_next[port] += self.byte_ns
            if data and self.rx_next[port] < now:
                self.rx_next[port] = now

    def next_deadline(self) -> int:
        deadline = self.target_ns
        if self.inputs:
            deadline = min(deadline, self.inputs[0][0])
        for port, data in self.rx.items():
            if data:
                deadline = min(deadline, self.rx_next[port])
        return deadline

    def command(self, line: str, now: int) -> bool:
        """Atiende una orden. True cuando es la R que deja seguir a QEMU."""
        parts = line.split()
        if not parts:
            return False
        op = parts[0]
        if op == "R" and len(parts) >= 2:
            self.target_ns = max(int(parts[1]), now)
            return True
        if op == "D" and len(parts) >= 4:
            slot = self.slot_of.get(int(parts[2]))
            if slot is not None:
                item = (max(int(parts[1]), now), slot, 1 if int(parts[3]) else 0)
                i = len(self.inputs)
                while i and self.inputs[i - 1][0] > item[0]:
                    i -= 1
                self.inputs.insert(i, item)
            return False
        if op == "A" and len(parts) >= 3:
            gpio, mv = int(parts[1]), int(parts[2])
            index = self.adc_index.get(gpio)
            if index is None:
                if gpio in self.adc2:
                    self.warn(f"El QEMU de este chip no separa el ADC2: GPIO{gpio} no se lee.")
                return False
            self.warn("El ADC de QEMU no mira la atenuación: las lecturas suponen 12 dB "
                      "(0 a 3,1 V).")
            self.set_apin(index, adc_raw(mv))
            return False
        if op == "S" and len(parts) >= 4:
            if self.uart_rx is None:
                self.warn("Esta biblioteca de QEMU no recibe datos por la consola serie.")
                return False
            port, data = int(parts[2]), bytes.fromhex(parts[3])
            queue = self.rx.setdefault(port, deque())
            if not queue:
                self.rx_next[port] = max(int(parts[1]), now)
            queue.extend(data)
            return False
        if op == "F":
            self.out.flush()
            self.out.write(b"\x1e\n")
            self.out.flush()
            return False
        if op == "Q":
            self.finish(0)
        return False

    def on_timer(self, rearm: Callable[[int], None]) -> None:
        now = self.now_ns()
        self.apply_due(now)
        while now >= self.target_ns:
            self.out.flush()
            with self.lock:
                self.events.write(f"@KSIM idle {now // 1000}.{now % 1000:03d} {now}\n")
            while True:
                line = self.proto.readline()
                if not line:                 # el simulador del circuito se fue
                    self.finish(0)
                if self.command(line, now):
                    break
            self.apply_due(now)
        rearm(self.next_deadline())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
