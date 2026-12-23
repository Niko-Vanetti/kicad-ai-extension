"""Lo que la sesión en vivo necesita de KiCad, sin atarse a kipy.

KipyBoard (kipy_board.py) lo cumple con KiCad 10 abierto. FakeBoard
(fake.py) lo cumple en memoria para las pruebas y para la demostración sin
KiCad. Cuando llegue KiCad 11 se añade aquí lo del esquemático.
"""

from __future__ import annotations

from typing import Any, Protocol

from .model import Operation
from .overlay import Primitive
from .snapshot import BoardSnapshot


class BoardBusy(RuntimeError):
    """KiCad respondió AS_BUSY: la persona está usando una herramienta
    (arrastrando, ruteando) o tiene un diálogo abierto. Se reintenta luego."""


class BoardGone(RuntimeError):
    """KiCad se cerró o el editor de PCB ya no tiene placa abierta."""


class ApplyError(RuntimeError):
    """KiCad rechazó un paso; el commit se descartó entero."""


class BoardAdapter(Protocol):
    def snapshot(self) -> BoardSnapshot: ...

    def apply(self, operations: list[Operation], message: str
              ) -> tuple[list[str], dict[str, dict[str, Any]], list[str]]:
        """Aplica todo en un solo commit. Devuelve (ids creados, estado previo
        de lo modificado, ids modificados). Si algo falla, descarta el commit
        y lanza ApplyError."""

    def restore(self, before: dict[str, dict[str, Any]], delete_ids: list[str],
                message: str) -> None: ...

    def draw(self, primitives: list[Primitive], group_name: str) -> list[str]:
        """Dibuja las marcas en un grupo, en un solo commit. Devuelve sus ids."""

    def erase(self, ids: list[str], group_name: str) -> None: ...

    def inject_marker(self, x_mm: float, y_mm: float, severity: str, message: str,
                      item_ids: list[str]) -> str | None: ...

    def select(self, item_ids: list[str]) -> None: ...

    def capabilities(self) -> dict[str, Any]: ...

    def copper(self) -> dict[str, dict[str, Any]]:
        """Solo pistas, arcos y vías, en el mismo formato que la foto. Es lo que lee el
        ruteo a la vista entre grupos: mucho menos que la foto entera."""

    def items_by_id(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        """Pistas, arcos y vías con esos ids, en el formato de la foto."""
