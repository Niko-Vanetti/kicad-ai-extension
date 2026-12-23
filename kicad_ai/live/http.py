"""Rutas /api/live/* de la ventana del copiloto.

Aprobar, descartar y aprobar planes solo existen aquí: son los botones de la
persona. La IA no tiene herramienta para aprobar nada.
"""

from __future__ import annotations

from typing import Any

from .session import LiveSession, NotApproved

Result = tuple[int, Any]


def handle_get(path: str, session: LiveSession) -> Result:
    if path == "/api/live/state":
        return 200, session.state()
    if path == "/api/live/context":
        return 200, session.context_for_ai()
    return 404, {"error": "No existe"}


def handle_post(path: str, body: dict[str, Any], session: LiveSession) -> Result:
    rec_id = str(body.get("id", ""))
    try:
        if path == "/api/live/refresh":
            session.refresh()
            return 200, session.state()
        if path == "/api/live/approve":
            rec = session.approve(rec_id)
            result: dict[str, Any] = {"estado": rec.status}
            if body.get("apply"):
                result = session.apply(rec_id, bool(body.get("route_short")))
            return 200, result
        if path == "/api/live/dismiss":
            return 200, {"estado": session.dismiss(rec_id).status}
        if path == "/api/live/apply":
            return 200, session.apply(rec_id, bool(body.get("route_short")))
        if path == "/api/live/undo":
            return 200, session.undo(str(body.get("action_id", "")), bool(body.get("force")))
        if path == "/api/live/focus":
            session.focus(rec_id)
            return 200, {"ok": True}
        if path == "/api/live/plan/approve":
            return 200, {"estado": session.approve_plan(str(body.get("plan_id", ""))).status}
        if path == "/api/live/plan/end":
            plan = session.end_plan(str(body.get("plan_id", "")), str(body.get("status") or
                                                                    "descartada"))
            return 200, {"estado": plan.status}
        if path == "/api/live/route/load":
            player = session.load_route(str(body.get("proposal", "")), body.get("origin"),
                                        int(body.get("group_size") or 4))
            return 200, player.status()
        if path.startswith("/api/live/route/"):
            action = path.rsplit("/", 1)[1]
            return 200, session.route_control(action, bool(body.get("force")))
        if path == "/api/live/clear":
            session.clear_marks()
            return 200, {"ok": True}
        if path == "/api/live/recommend":
            # Para el simulador u otras herramientas locales: mismo formato que live_recommend
            rec = session.add_recommendation(body)
            return 200, {"id": rec.id, "estado": rec.status}
        if path == "/api/live/marks":
            session.set_marks(list(body.get("marks") or []))
            return 200, {"ok": True}
    except NotApproved as exc:
        return 409, {"error": str(exc)}
    except KeyError as exc:
        return 404, {"error": str(exc).strip("'\"")}
    except (TypeError, ValueError) as exc:
        return 400, {"error": str(exc)}
    return 404, {"error": "No existe"}
