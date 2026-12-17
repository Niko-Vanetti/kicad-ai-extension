"""Rutas HTTP de la ventana de Fabricación (/api/fab/...).

La ventana usa las mismas herramientas que el agente. Aprobar o rechazar un
sustituto solo existe aquí, porque es un clic de la persona: el agente no
tiene herramienta para aprobar.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from . import service
from .project import FabProject


def _clean(value):
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


def handle_get(path: str, query: dict, bridge) -> tuple[int, Any]:
    try:
        if path == "/api/fab/state":
            pcb = (query.get("pcb") or [""])[0] or None
            board = service.board_path_from(bridge, pcb)
            project, fab, opts = service.current(board)
            return 200, _clean({"pcb": board, "fab": fab.summary(opts),
                                "fabs": service.available_fabs(),
                                "approved": project.data["approved"],
                                "proposals": project.data["proposals"]})
    except (FileNotFoundError, ValueError) as exc:
        return 400, {"error": str(exc)}
    return 404, {"error": "No existe"}


def handle_post(path: str, body: dict, execute: Callable[[str, dict], Any], bridge) -> tuple[int, Any]:
    try:
        if path == "/api/fab/tool":
            name = str(body.get("name", ""))
            if not name.startswith("fab_"):
                return 400, {"error": "Esa herramienta no es de fabricación"}
            return 200, _clean({"result": execute(name, dict(body.get("args") or {}))})
        if path == "/api/fab/to_sim":
            # Botón "Usar en el simulador": lleva el stackup y las tolerancias de la
            # fábrica a la placa cargada en el simulador (herramienta board_fab_rules).
            board = service.board_path_from(bridge, body.get("pcb") or None)
            rules = service.sim_rules_for(board)
            return 200, _clean({"rules": rules,
                                "result": execute("board_fab_rules", {"rules": rules})})
        if path in ("/api/fab/approve", "/api/fab/reject", "/api/fab/revert"):
            board = service.board_path_from(bridge, body.get("pcb") or None)
            project = FabProject(board)
            if path.endswith("approve"):
                return 200, _clean(project.approve(str(body.get("proposal", ""))))
            if path.endswith("reject"):
                return 200, _clean(project.reject(str(body.get("proposal", ""))))
            project.revert(str(body.get("ref", "")))
            return 200, {"ok": True}
    except KeyError as exc:
        return 400, {"error": f"Falta el dato {exc}."}
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        return 400, {"error": str(exc)}
    except Exception as exc:
        return 500, {"error": f"{type(exc).__name__}: {exc}"}
    return 404, {"error": "No existe"}
