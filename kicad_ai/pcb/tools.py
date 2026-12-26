# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Herramientas pcb_*: la IA hace la placa abierta en el editor."""

from __future__ import annotations

from typing import Any, Callable

from ..draw.link import EditorLink
from .maker import STAGES, Maker


def register_pcb_tools(tool: Callable, link: EditorLink) -> None:
    maker = Maker(link)

    @tool("pcb_look",
          "Lee la placa tal como se ve en el editor, con lo no guardado: sus piezas y dónde están, los bloques que "
          "forman, lo que falta por colocar o unir y la corriente que se supone en cada red de potencia. Si el editor "
          "de placas no está abierto, lo abre.")
    def _(args) -> Any:
        return maker.look()

    @tool("pcb_make",
          "Hace la placa entera a la vista de la persona, a partir del esquema: trae las piezas, las coloca (cada bloque "
          "junto, desacoplos pegados a su patilla, conectores en el borde mirando hacia fuera, antena fuera de la placa, "
          "bloques iguales con el mismo dibujo), traza las pistas con el ancho que pide su corriente, pone vertidos, vías "
          "de masa, referencias y nombres de los conectores, rellena el cobre y pasa el DRC. Devuelve lo que quede mal "
          "y una imagen: mírala. Antes de llamarla guarda con layout_rules_save lo que el datasheet pide sobre la "
          "colocación, y pasa en amps la corriente real de cada red de potencia (del motor, del regulador, de la batería), "
          "porque de ahí sale el ancho. Lo que ya estaba dentro del contorno no se mueve, solo se coloca lo nuevo; con "
          "again se coloca todo otra vez, solo si la persona lo pide o si lo anterior lo hiciste tú.",
          {"amps": {"type": "object", "description": "Amperios por red: {'+12V': 6, 'M1_OUT1': 2}",
                    "additionalProperties": {"type": "number"}},
           "size": {"type": "array", "items": {"type": "number"},
                    "description": "[ancho, alto] en mm, solo si la persona o la caja lo fijan. Sin esto, lo más pequeña que quepa"},
           "blocks": {"type": "array", "description": "Solo si los bloques del esquema no sirven: qué piezas van juntas", "items": {
               "type": "object", "properties": {"title": {"type": "string"}, "refs": {"type": "array", "items": {"type": "string"}}},
               "required": ["title", "refs"]}},
           "keep": {"type": "array", "items": {"type": "string"}, "description": "Con again: piezas que se quedan donde están"},
           "again": {"type": "boolean"},
           "stages": {"type": "array", "items": {"type": "string", "enum": list(STAGES)},
                      "description": "Solo algunas etapas. Sin esto, todas"}})
    def _(args) -> Any:
        size = args.get("size")
        if size is not None and (len(size) != 2 or min(size) < 5):
            raise ValueError("size son dos medidas en mm: [ancho, alto].")
        return maker.make(tuple(args.get("stages") or STAGES), {b["title"]: b["refs"] for b in args.get("blocks") or []},
                          args.get("amps"), size, args.get("keep") or (), bool(args.get("again")))

    @tool("pcb_move",
          "Mueve o gira unas piezas de la placa abierta, a la vista, para corregir un detalle. Después hay que rutear otra "
          "vez con pcb_make y stages rutear y acabar.",
          {"moves": {"type": "array", "items": {"type": "object", "properties": {
              "ref": {"type": "string"}, "x": {"type": "number", "description": "mm"}, "y": {"type": "number", "description": "mm; crece hacia abajo"},
              "rot": {"type": "number"}}, "required": ["ref"]}}}, ["moves"])
    def _(args) -> Any:
        return maker.move(args["moves"])

    @tool("pcb_check", "Pasa el DRC de KiCad a la placa tal como se ve ahora, sin guardarla, y devuelve una imagen de cómo queda.")
    def _(args) -> Any:
        return maker.check(picture=True)

    @tool("pcb_undo",
          "Deshace lo que hizo la IA en la placa, nunca lo de la persona. Sin nada, todo lo del último pcb_make; con stage, "
          "desde esa etapa: rutear quita las pistas y deja las piezas colocadas.",
          {"stage": {"type": "string", "enum": list(STAGES)}})
    def _(args) -> Any:
        return {"undone": maker.undo(str(args.get("stage") or ""))}
