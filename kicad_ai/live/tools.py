"""Herramientas de la sesión en vivo para el chat.

La IA no tiene ninguna herramienta para aprobar: solo la persona aprueba,
con el botón de la ventana. live_apply comprueba esa aprobación (o un plan
aprobado que cubra el cambio) y, si no la hay, contesta que espera.
"""

from __future__ import annotations

from typing import Any, Callable

from .model import KINDS, SEVERITIES
from .session import LiveSession, NotApproved

_ANCHOR = {"type": "object", "properties": {
    "x_mm": {"type": "number"}, "y_mm": {"type": "number"},
    "layer": {"type": "string", "description": "Capa, por ejemplo F.Cu"},
    "net": {"type": "string"}, "to_net": {"type": "string",
                                          "description": "Otro extremo, por ejemplo GND"},
    "near_ref": {"type": "string", "description": "Componente junto al que va, por ejemplo U3"},
    "near_pad": {"type": "string"}}, "required": ["x_mm", "y_mm"]}

_EVIDENCE = {"type": "array", "items": {"type": "object", "properties": {
    "quantity": {"type": "string"}, "value": {"type": "number"}, "unit": {"type": "string"},
    "limit": {"type": "number"}, "source": {"type": "string",
                                            "enum": ["simulator", "rules", "ai", "user"]},
    "detail": {"type": "string"}}, "required": ["quantity"]}}

_PART = {"type": "object", "properties": {
    "value": {"type": "string"}, "symbol_lib_id": {"type": "string"},
    "footprint_lib_id": {"type": "string"},
    "criteria": {"type": "string", "description": "Qué buscar en las bibliotecas existentes"}}}


def register_live_tools(tool: Callable, session_factory: Callable[[], LiveSession]) -> None:
    def s() -> LiveSession:
        return session_factory()

    @tool("live_context",
          "Lo que pasa ahora en la PCB abierta: qué tiene seleccionado la persona, qué cambió "
          "hace poco (y si lo hizo ella o la IA), recomendaciones abiertas, planes y cambios de "
          "la IA. Léelo antes de opinar sobre el diseño o de proponer un cambio.")
    def _(args) -> Any:
        session = s()
        session.refresh()
        return session.context_for_ai()

    @tool("live_recommend",
          "Marca en la placa real una recomendación (dónde poner un capacitor, una bobina, un "
          "TVS, una vía, un ancho de pista...) con su motivo y su valor. Se dibuja en KiCad y en "
          "la ventana. No cambia el diseño: la persona decide si se aplica.",
          {"kind": {"type": "string", "enum": list(KINDS)},
           "severity": {"type": "string", "enum": list(SEVERITIES)},
           "title": {"type": "string"}, "reason": {"type": "string"},
           "anchor": _ANCHOR, "evidence": _EVIDENCE, "part": _PART,
           "target_ref": {"type": "string",
                          "description": "Componente que ya está en la placa y se movería"}},
          ["kind", "title", "reason", "anchor"])
    def _(args) -> Any:
        rec = s().add_recommendation(args)
        return {"id": rec.id, "estado": rec.status,
                "nota": "Marcada en la placa. Espera a que la persona la apruebe en la ventana."}

    @tool("live_recommend_from_esd",
          "Convierte el resultado de la prueba de ESD del simulador en una recomendación de TVS "
          "marcada en la placa.",
          {"result": {"type": "object", "description": "Resultado tal cual lo dio el simulador"}},
          ["result"])
    def _(args) -> Any:
        from .model import from_esd_result
        rec = from_esd_result(args["result"])
        if rec is None:
            return {"error": "El resultado no trae una posición recomendada."}
        rec = s().add_recommendation(rec)
        return {"id": rec.id, "titulo": rec.title}

    @tool("live_show_measurements",
          "Pinta en la placa valores medidos por el simulador (tensión, corriente, frecuencia, "
          "diferencia entre capas) en el punto donde se midieron. Reemplaza las anteriores.",
          {"marks": {"type": "array", "items": {"type": "object", "properties": {
              "x_mm": {"type": "number"}, "y_mm": {"type": "number"},
              "text": {"type": "string"}, "severity": {"type": "string",
                                                      "enum": list(SEVERITIES)}},
              "required": ["x_mm", "y_mm", "text"]}}},
          ["marks"])
    def _(args) -> Any:
        s().set_marks(args["marks"])
        return {"ok": True, "marcas": len(args["marks"])}

    @tool("live_apply",
          "Aplica en KiCad una recomendación que la persona ya aprobó en la ventana (o que cubre "
          "un plan aprobado). Todo el cambio es un paso que se deshace con live_undo. Si falta la "
          "aprobación, no hace nada y lo dice.",
          {"id": {"type": "string"},
           "route_short": {"type": "boolean",
                           "description": "Añadir una pista recta corta hasta el pad, si cabe"}},
          ["id"])
    def _(args) -> Any:
        try:
            return s().apply(args["id"], bool(args.get("route_short")))
        except NotApproved as exc:
            return {"ok": False, "estado": "espera_aprobacion", "motivo": str(exc)}

    @tool("live_propose_plan",
          "Propone un plan para un encargo grande (por ejemplo, colocar todas las piezas del "
          "dron). La persona lo aprueba en la ventana; mientras esté aprobado, cubre solo las "
          "operaciones y referencias que nombra.",
          {"goal": {"type": "string"}, "steps": {"type": "array", "items": {"type": "string"}},
           "allowed_ops": {"type": "array", "items": {"type": "string", "enum": [
               "move_footprint", "add_track", "add_via", "set_track_width"]}},
           "allowed_refs": {"type": "array", "items": {"type": "string"}}},
          ["goal", "steps", "allowed_ops"])
    def _(args) -> Any:
        plan = s().propose_plan(args["goal"], args["steps"], args["allowed_ops"],
                                args.get("allowed_refs"))
        return {"id": plan.id, "estado": plan.status,
                "nota": "Espera a que la persona apruebe el plan en la ventana."}

    @tool("live_route_load",
          "Prepara el ruteo a la vista: toma la copia que dejó route_suggest (propuesta.archivo) "
          "y la convierte en pasos pequeños que se ponen en la placa abierta, red a red, de lo "
          "crítico a lo fácil. Propone un plan que la persona aprueba en la ventana; no pone "
          "nada todavía.",
          {"proposal": {"type": "string", "description": "propuesta.archivo de route_suggest"},
           "group_size": {"type": "integer",
                          "description": "Pistas o vías por paso de deshacer (4 por defecto)"}},
          ["proposal"])
    def _(args) -> Any:
        try:
            player = s().load_route(args["proposal"], None, int(args.get("group_size") or 4))
        except ValueError as exc:
            return {"ok": False, "motivo": str(exc)}
        return {**player.status(),
                "nota": "Espera a que la persona apruebe el plan en la ventana; luego "
                        "live_route_control con start."}

    @tool("live_route_control",
          "Mandos del ruteo a la vista: start (empieza o sigue, solo con el plan aprobado), "
          "pause, resume, stop (lo puesto se queda) y back (deshace el último paso y deja en "
          "pausa).",
          {"action": {"type": "string", "enum": ["start", "pause", "resume", "stop", "back"]}},
          ["action"])
    def _(args) -> Any:
        try:
            return s().route_control(args["action"])
        except ValueError as exc:
            return {"ok": False, "motivo": str(exc)}

    @tool("live_undo",
          "Deshace un cambio que hizo la IA (no los de la persona). Si la persona tocó después "
          "lo mismo, no lo deshace y avisa.",
          {"action_id": {"type": "string"}}, ["action_id"])
    def _(args) -> Any:
        return s().undo(args["action_id"])

    @tool("live_focus",
          "Selecciona en KiCad los componentes de una recomendación para que la persona los "
          "vea. Úsalo solo si la persona pide que le muestres dónde.",
          {"id": {"type": "string"}}, ["id"])
    def _(args) -> Any:
        s().focus(args["id"])
        return {"ok": True}

    @tool("live_clear_marks", "Quita de la placa todas las marcas de la IA.")
    def _(args) -> Any:
        s().clear_marks()
        return {"ok": True}
