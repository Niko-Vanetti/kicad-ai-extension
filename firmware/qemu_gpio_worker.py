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
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import sys
import threading
import time
from typing import Callable

WRITE_PIN = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int)
DIR_PIN = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_int)
I2C_EVENT = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16)
SPI_EVENT = ctypes.CFUNCTYPE(ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16)
UART_TX = ctypes.CFUNCTYPE(None, ctypes.c_uint8, ctypes.c_uint8)
RMT_EVENT = ctypes.CFUNCTYPE(None, ctypes.c_uint8, ctypes.c_uint32, ctypes.c_uint32)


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
    lib = ctypes.CDLL(cfg["lib"], mode=getattr(ctypes, "RTLD_GLOBAL", 0))
    events = open(cfg["events"], "w", encoding="utf-8", buffering=1)
    lock = threading.Lock()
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

    for relay in cfg.get("relays") or []:
        start_relay(*relay)
    lib.qemu_init(len(argv), c_argv)
    threading.Thread(target=watchdog, daemon=True).start()
    lib.qemu_main_loop()
    finish(0)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
