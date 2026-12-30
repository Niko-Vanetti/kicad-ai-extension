# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Canal con el editor abierto: cada orden sale como un evento «canvas» del puente y el
panel contesta con «canvas_result». La API de KiCad 10 no edita esquemáticos."""

from __future__ import annotations

import itertools
import json
import os
import threading
import time
import weakref
from pathlib import Path
from typing import Callable

BUSY_S = 45.0       # lo que se espera a que la persona suelte el editor
KEPT = 8000         # piezas y etiquetas suyas que la IA recuerda de un día para otro


class EditorError(RuntimeError):
    """El editor no pudo hacer la orden."""


class EditorTimeout(EditorError):
    """El editor no contestó."""


class EditorBusy(EditorError):
    """La persona está a media acción en el editor."""


class EditorStopped(EditorError):
    """La persona paró la respuesta: no se dibuja nada más."""

    def __init__(self) -> None:
        super().__init__("La persona paró la respuesta.")


def _home() -> Path:
    return Path(os.environ.get("KICAD_AI_HOME") or Path.home() / ".kicad-ai")


def _kept() -> dict[str, tuple[float, float]]:
    try:
        return {str(k): (float(x), float(y)) for k, (x, y) in json.loads((_home() / "de-la-ia.json").read_text("utf-8")).items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


class EditorLink:
    def __init__(self) -> None:
        self._stopped: weakref.WeakSet[threading.Thread] = weakref.WeakSet()
        self._send: Callable[[int, dict], None] | None = None
        self._ids = itertools.count(1)
        self._waiting: dict[int, tuple[threading.Event, list, threading.Thread]] = {}
        self._lock = threading.Lock()
        self.on_progress: Callable[[str], None] | None = None
        # Piezas que puso la IA y dónde las dejó: si ya no están ahí, las movió la persona.
        self.ours: dict[str, tuple[float, float]] = {}
        self._saved: dict[str, tuple[float, float]] | None = None    # las que ya están apuntadas en el disco
        self._hand: dict[str, set[str]] | None = None       # archivo de la hoja -> lo que colocó la persona
        self.invented: set[str] = set()     # nombres puestos en lugar de un cable que rodeaba un chip
        self.named: dict[str, tuple] = {}           # piezas con sus nombres ya colocados, y cómo estaban
        self.sheet = "/"                            # la hoja abierta la última vez que se miró
        self.tidied: set[str] = set()               # cuadros ya ordenados al montarlos
        self.dirty: set[str] = set()                # hojas donde puso o quitó algo y aún no se repasaron
        self.handed = ""                            # en esta respuesta, el proyecto cuyo editor ya tiene un encargo
        self._blocks: dict[str, dict[str, list[str]]] = {}
        self._old_mess: dict[str, set[str]] = {}
        self._settled: dict[str, set[str]] = {}
        self.layout: Callable[[], str] = lambda: "hojas"    # el modo que eligió la persona
        self.name = "La persona"                    # cómo se la nombra en el chat; a la IA, siempre «la persona»
        self.fast = False                           # la persona pulsó «Seguir trabajando»: se dibuja sin pausas
        self._turn_at: float | None = None          # respuesta recién empezada, sin ninguna orden aún
        self.figures: list[set[str]] = []           # piezas (en minúscula) de cada figura de libro: no se reordenan
        self.refused = 0                            # veces seguidas que se le pidió ordenar antes de seguir

    def recall(self) -> None:
        """Lo que dibujó otro día. Sin esto, al reabrir KiCad trataría sus propias piezas como ajenas."""
        if self._saved is None:
            self._saved = _kept()
            for key, at in self._saved.items():
                self.ours.setdefault(key, at)

    def remember(self) -> None:
        if self._saved is None or self.ours == self._saved:
            return
        # Otra ventana pudo apuntar lo suyo mientras tanto. Lo último que se tocó, al final.
        every = {k: v for k, v in _kept().items() if k not in self.ours} | self.ours
        self._saved = dict(self.ours)
        path = _home() / "de-la-ia.json"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fresh = path.with_suffix(f".{os.getpid()}")
            fresh.write_text(json.dumps(dict(list(every.items())[-KEPT:])), "utf-8")
            fresh.replace(path)
        except OSError:
            pass

    def keep_hand(self, file: str, now: list[str]) -> set[str]:
        """Lo que la persona colocó en esa hoja: lo del historial de KiCad y lo de otros días, que se guarda aparte."""
        self.recall()
        path = _home() / "a-mano.json"
        if self._hand is None:
            try:
                self._hand = {k: set(v) for k, v in json.loads(path.read_text("utf-8")).items()}
            except (OSError, ValueError, AttributeError, TypeError):
                self._hand = {}
        had = self._hand.setdefault(file, set())
        if not set(now) <= had:
            had |= set(now)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({k: sorted(v) for k, v in self._hand.items() if v}), "utf-8")
            except OSError:
                pass        # sin poder guardarlo, vale para esta sesión
        return set(had)

    def blocks_of(self, sheet: str) -> dict[str, list[str]]:
        return self._blocks.setdefault(sheet, {})

    @property
    def blocks(self) -> dict[str, list[str]]:
        """En la hoja abierta: título de cada marco y sus piezas."""
        return self.blocks_of(self.sheet)

    @property
    def old_mess(self) -> set[str] | None:
        """Lo feo que ya estaba en la hoja abierta antes de que dibujara la IA."""
        return self._old_mess.get(self.sheet)

    @property
    def settled(self) -> set[str]:
        """Lo que en la hoja abierta ya no cabe más cerca, comprobado al ordenarla: no se vuelve a pedir."""
        return self._settled.setdefault(self.sheet, set())

    @old_mess.setter
    def old_mess(self, value: set[str]) -> None:
        self._old_mess[self.sheet] = value

    def attach(self, send: Callable[[int, dict], None] | None) -> None:
        """`send(llamada, orden)` lleva la orden al panel. None: no hay editor."""
        self._send = send

    def new_turn(self) -> None:
        """Empieza una respuesta: su primera orden trabaja en la hoja que se esté viendo."""
        self._turn_at = time.monotonic()
        self.handed = ""

    @property
    def ready(self) -> bool:
        return self._send is not None

    def answer(self, call: int, result: dict) -> None:
        with self._lock:
            waiting = self._waiting.pop(call, None)
        if waiting:
            waiting[1].append(result)
            waiting[0].set()

    def stop(self, thread: threading.Thread) -> None:
        """Lo que pida ese hilo desde ahora falla, y deja de esperar lo que tuviera pedido."""
        self._stopped.add(thread)
        with self._lock:
            waiting = [w for w in self._waiting.values() if w[2] is thread]
        for w in waiting:
            w[0].set()

    def _check(self) -> None:
        if threading.current_thread() in self._stopped:
            raise EditorStopped()

    def progress(self, text: str) -> None:
        if self.on_progress and threading.current_thread() not in self._stopped:
            self.on_progress(text)

    def _once(self, order: dict, timeout: float) -> dict:
        send = self._send
        if send is None:
            raise EditorError("Abre el esquemático en KiCad AI para que pueda dibujar en él.")
        call = next(self._ids)
        event, box = threading.Event(), []
        with self._lock:
            self._waiting[call] = (event, box, threading.current_thread())
        self._check()
        send(call, order)
        if not event.wait(timeout):
            with self._lock:
                self._waiting.pop(call, None)
            raise EditorTimeout("El editor no contestó a tiempo.")
        self._check()
        return box[0]

    def do(self, op: str, timeout: float = 20.0, editor: str = "eeschema", **args) -> dict:
        """Hace una orden en el editor de esquemas o en el de placas («pcbnew»), sea cual sea el del chat.
        Si la persona está usando el editor, espera a que termine."""
        order = {"op": op, "editor": editor, **args}
        if self._turn_at is not None and editor == "eeschema":
            order["fresh"] = round(time.monotonic() - self._turn_at, 1)
            self._turn_at = None
        end = time.monotonic() + BUSY_S
        told = False
        while True:
            self._check()
            try:
                out = self._once(order, timeout)
            except EditorTimeout:
                if op not in ("state", "snapshot"):     # repetir un dibujo lo haría dos veces
                    raise
                out = self._once(order, timeout)
            if out.get("ok"):
                if op == "finish":
                    self.remember()
                return out
            if not out.get("busy"):
                raise EditorError(str(out.get("error") or "El editor no pudo hacerlo."))
            if time.monotonic() > end:
                raise EditorBusy(f"{out.get('error')} Espera a que termine y vuelve a pedirlo.")
            if not told:
                self.progress("Esperando a que acabes ahí" if "trabajando" in str(out.get("error"))
                              else "Esperando a que sueltes el editor")
                told = True
            time.sleep(0.4)
