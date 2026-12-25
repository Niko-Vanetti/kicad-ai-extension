"""Edición en vivo de la PCB: contexto compartido entre la persona y la IA,
marcas sobre la placa real y cambios aprobados que se deshacen sin tocar los de la persona."""

from __future__ import annotations

import threading

from .session import LiveSession, NotApproved  # noqa: F401

_session: LiveSession | None = None
_lock = threading.Lock()


def get_session(board=None, start: bool = True) -> LiveSession:
    """Una sola sesión por proceso del plugin. Sin argumento usa KiCad real."""
    global _session
    with _lock:
        if _session is None or board is not None:
            if board is None:
                from .kipy_board import KipyBoard
                board = KipyBoard()
            if _session is not None:
                _session.stop()
            _session = LiveSession(board)
        if start:
            _session.start()
        return _session
