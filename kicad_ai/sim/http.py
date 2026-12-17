"""Rutas HTTP de la ventana del simulador (/api/sim/...).

El servidor del chat las delega aquí para no mezclar su código con el del
simulador. La ventana usa las mismas herramientas que el agente, así lo que
hace uno se ve en el otro.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from .engine import SimulationError
from .tools import SESSION

# Solo estas herramientas se pueden llamar desde la ventana.
_ALLOWED_PREFIXES = ("sim_", "esd_", "board_")


def clean(value):
    """JSON estricto: sin NaN ni infinitos, que el navegador no lee."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


def handle_get(path: str) -> tuple[int, Any]:
    if path == "/api/sim/state":
        return 200, clean(SESSION.summary())
    if path == "/api/sim/board":
        if SESSION.board is None:
            return 404, {"error": "No hay placa cargada"}
        try:
            return 200, clean(SESSION.board_view())
        except (ValueError, KeyError) as exc:
            return 400, {"error": str(exc)}
    return 404, {"error": "No existe"}


def handle_post(path: str, body: dict, execute: Callable[[str, dict], Any]) -> tuple[int, Any]:
    try:
        if path == "/api/sim/tool":
            name = str(body.get("name", ""))
            if not name.startswith(_ALLOWED_PREFIXES):
                return 400, {"error": "Esa herramienta no es del simulador"}
            return 200, clean({"result": execute(name, dict(body.get("args") or {}))})
        if path == "/api/sim/view":
            opts = dict(body.get("options") or {})
            return 200, clean(SESSION.view(str(body.get("mode", "voltaje")), **opts))
    except (SimulationError, ValueError, KeyError, FileNotFoundError, RuntimeError) as exc:
        return 400, {"error": str(exc).strip("'\"")}
    except Exception as exc:  # la ventana siempre recibe una respuesta
        return 500, {"error": f"{type(exc).__name__}: {exc}"}
    return 404, {"error": "No existe"}
