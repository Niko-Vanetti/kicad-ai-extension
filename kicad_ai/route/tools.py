"""Herramientas de ruteo guiado para el chat."""

from __future__ import annotations

from ..fab.service import board_path_from
from .service import propose


def register_route_tools(tool, bridge) -> None:
    @tool("route_suggest",
          "Rutea con un enrutador local guiado por los avisos de la placa y por tus "
          "intenciones, y guarda la mejor opción en una COPIA. Prueba varias separaciones y "
          "descarta lo que empeore DRC, conexiones o avisos. No toca la placa de la persona. "
          "Usa la placa guardada y tarda uno o dos minutos. mode «avisos» vuelve a rutear solo "
          "las señales con diafonía; «completar» rutea lo que falta sin mover lo que ya hay. "
          "Potencia, tierra, pares y nodos delicados quedan protegidos. Respeta las reglas de "
          "datasheet guardadas con layout_rules_save y no completa una placa mal colocada.",
          {"pcb_path": {"type": "string",
                        "description": "Ruta del .kicad_pcb. Vacío = la placa abierta en KiCad."},
           "mode": {"type": "string", "enum": ["avisos", "completar"]},
           "ignore_placement": {"type": "boolean",
                                "description": "Rutear aunque layout_check falle. Solo si la "
                                               "persona dice que esa colocación es a propósito"},
           "seconds": {"type": "integer", "description": "Tiempo de ruteo (45 por defecto)"},
           "intents": {
               "type": "array",
               "description": "Tus decisiones por red. Calcula los anchos con calc_trace_width y "
                              "las separaciones con calc_spacing; no los inventes.",
               "items": {"type": "object", "additionalProperties": False, "required": ["nets"],
                         "properties": {
                             "nets": {"type": "array", "items": {"type": "string"},
                                      "description": "Nombres de red; admite * y ?"},
                             "width_mm": {"type": "number"},
                             "clearance_mm": {"type": "number"},
                             "keep": {"type": "boolean", "description": "No tocar estas redes"},
                             "reroute": {"type": "boolean",
                                         "description": "Rutearlas de nuevo aunque no tengan "
                                                        "avisos o estén protegidas"},
                             "reason": {"type": "string"}}}}})
    def _(args):
        return propose(board_path_from(bridge, args.get("pcb_path")), args.get("intents"),
                       args.get("mode") or "avisos", args.get("seconds") or 45, bool(args.get("ignore_placement")))
