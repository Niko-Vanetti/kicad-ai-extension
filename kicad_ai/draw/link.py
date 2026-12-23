# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Canal con el editor abierto: cada orden sale como un evento «canvas» del puente y el
panel contesta con «canvas_result». La API de KiCad 10 no edita esquemáticos."""

from __future__ import annotations

import itertools
import threading
import time
from typing import Callable

BUSY_S = 45.0       # lo que se espera a que la persona suelte el editor


class EditorError(RuntimeError):
    """El editor no pudo hacer la orden."""


class EditorBusy(EditorError):
    """La persona está a media acción en el editor."""


class EditorLink:
    def __init__(self) -> None:
        self._send: Callable[[int, dict], None] | None = None
        self._ids = itertools.count(1)
        self._waiting: dict[int, tuple[threading.Event, list]] = {}
        self._lock = threading.Lock()
        self.on_progress: Callable[[str], None] | None = None

    def attach(self, send: Callable[[int, dict], None] | None) -> None:
        """`send(llamada, orden)` lleva la orden al panel. None: no hay editor."""
        self._send = send

    @property
    def ready(self) -> bool:
        return self._send is not None

    def answer(self, call: int, result: dict) -> None:
        with self._lock:
            waiting = self._waiting.pop(call, None)
        if waiting:
            waiting[1].append(result)
            waiting[0].set()

    def progress(self, text: str) -> None:
        if self.on_progress:
            self.on_progress(text)

    def _once(self, order: dict, timeout: float) -> dict:
        send = self._send
        if send is None:
            raise EditorError("Abre el esquemático en KiCad AI para que pueda dibujar en él.")
        call = next(self._ids)
        event, box = threading.Event(), []
        with self._lock:
            self._waiting[call] = (event, box)
        send(call, order)
        if not event.wait(timeout):
            with self._lock:
                self._waiting.pop(call, None)
            raise EditorError("El editor no contestó a tiempo.")
        return box[0]

    def do(self, op: str, timeout: float = 20.0, **args) -> dict:
        """Hace una orden. Si la persona está usando el editor, espera a que termine."""
        order = {"op": op, **args}
        end = time.monotonic() + BUSY_S
        told = False
        while True:
            out = self._once(order, timeout)
            if out.get("ok"):
                return out
            if not out.get("busy"):
                raise EditorError(str(out.get("error") or "El editor no pudo hacerlo."))
            if time.monotonic() > end:
                raise EditorBusy(f"{out.get('error')} Espera a que termine y vuelve a pedirlo.")
            if not told:
                self.progress("Esperando a que sueltes el editor")
                told = True
            time.sleep(0.4)
