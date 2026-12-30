# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Herramientas pcb_*: la IA hace la placa abierta en el editor."""

from __future__ import annotations

import math
from typing import Any, Callable

from ..draw.link import EditorLink
from . import shopping
from .maker import STAGES, Maker
from .swap import swap


def register_pcb_tools(tool: Callable, link: EditorLink) -> Maker:
    maker = Maker(link)

    @tool("pcb_look",
          "Lee la placa tal como se ve en el editor, con lo no guardado: sus piezas y dónde están, los bloques que "
          "forman, lo que falta por colocar o unir y la corriente que se supone en cada red de potencia. Si el editor "
          "de placas no está abierto, lo abre.")
    def _(args) -> Any:
        return maker.look()

    @tool("pcb_shop",
          "La compra, antes de la placa: busca en la tienda, con precio y existencias de ahora, la pieza más barata que cumple para "
          "cada una del esquema, y le escribe su número, su MPN y la huella de esa pieza. Cuenta el precio de la tirada y el cargo de "
          "montaje de cada pieza extendida. Las corrientes las elige solo: valor, tolerancia, potencia y tensión con margen, dieléctrico "
          "y tamaño. De un integrado acepta su número exacto y de su marca. Lo que no se puede asegurar con los datos de la tienda "
          "vuelve en por_elegir con candidatas: eliges tú con su datasheet y repites con picks. Da siempre volts de cada red de "
          "alimentación con su valor máximo (batería llena, no nominal) y amps de las de potencia.",
          {"volts": {"type": "object", "additionalProperties": {"type": "number"}, "description": "Voltios máximos por red: {'VBAT': 12.6, '+3V3': 3.3, 'SW': 12.6}"},
           "amps": {"type": "object", "additionalProperties": {"type": "number"}, "description": "Amperios por red de potencia"},
           "boards": {"type": "integer", "description": "Placas que se van a montar (5 por defecto)"},
           "picks": {"type": "object", "additionalProperties": {"type": "string"}, "description": "Lo que ya elegiste: {'J2': 'C165948'}"},
           "searches": {"type": "object", "additionalProperties": {"type": "string"}, "description": "Buscar otra cosa para una pieza: {'L1': '10uH 1040'}"},
           "skip": {"type": "array", "items": {"type": "string"}, "description": "Piezas que no se compran en la tienda, como un módulo que se enchufa. Se quedan con su huella"},
           "smallest": {"type": "string", "enum": ["0402", "0603", "0805"], "description": "Tamaño mínimo de resistencias y condensadores (0603)"},
           "store": {"type": "string", "description": "Tienda (jlcpcb, que compra en LCSC)"},
           "again": {"type": "boolean", "description": "Volver a mirar también lo que ya tenía número"}})
    def _(args) -> Any:
        return shopping.shop(link, max(1, int(args.get("boards") or 5)), args.get("volts"), args.get("amps"), args.get("picks"), args.get("searches"),
                             args.get("skip") or (), bool(args.get("again")), str(args.get("smallest") or "0603"), str(args.get("store") or "jlcpcb"))

    @tool("pcb_make",
          "Hace la placa entera a la vista de la persona, a partir del esquema: trae las piezas, las coloca (cada bloque "
          "junto, desacoplos pegados a su patilla, conectores en el borde mirando hacia fuera, antena fuera de la placa, "
          "bloques iguales con el mismo dibujo), traza las pistas con el ancho que pide su corriente, pone vertidos, vías "
          "de masa, referencias, nombres de los conectores y un cuadro con título por etapa, rellena el cobre y pasa el DRC. Devuelve lo que quede mal "
          "y una imagen: mírala. Antes de llamarla guarda con layout_rules_save lo que el datasheet pide sobre la "
          "colocación, y pasa en amps la corriente real de cada red de potencia (del motor, del regulador, de la batería), "
          "porque de ahí sale el ancho. Lo que ya estaba dentro del contorno no se mueve, solo se coloca lo nuevo; con "
          "again se coloca todo otra vez, solo si la persona lo pide o si lo anterior lo hiciste tú.",
          {"amps": {"type": "object", "description": "Amperios por red: {'+12V': 6, 'M1_OUT1': 2}",
                    "additionalProperties": {"type": "number"}},
           "size": {"type": "array", "items": {"type": "number"},
                    "description": "[ancho, alto] en mm, la que eligió la persona o fija la caja"},
           "smallest": {"type": "boolean", "description": "La más pequeña que quepa: la persona lo eligió, o te dijo que decidas tú todo"},
           "blocks": {"type": "array", "description": "Solo si los bloques del esquema no sirven: qué piezas van juntas", "items": {
               "type": "object", "properties": {"title": {"type": "string"}, "refs": {"type": "array", "items": {"type": "string"}}},
               "required": ["title", "refs"]}},
           "layers": {"type": "integer", "enum": [1, 2], "description": "Capas de cobre. Sin esto, las de la placa: dos, el mínimo de una hecha en fábrica. "
                      "1 para una placa casera (transferencia y ácido): todo el cobre en una cara, pistas de 0,4 mm o más, las piezas de superficie "
                      "en el lado del cobre y, si algo no cabe, puentes de cable por la otra, que cuenta en puentes"},
           "keep": {"type": "array", "items": {"type": "string"}, "description": "Con again: piezas que se quedan donde están"},
           "again": {"type": "boolean"},
           "unshopped": {"type": "boolean", "description": "Hacerla sin pasar por pcb_shop, con huellas habituales: solo si la persona lo pide o no hay internet"},
           "stages": {"type": "array", "items": {"type": "string", "enum": list(STAGES)},
                      "description": "Solo algunas etapas. Sin esto, todas"}})
    def _(args) -> Any:
        size = args.get("size")
        if size is not None and (len(size) != 2 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in size) or min(size) < 5):
            raise ValueError("size son dos medidas en mm: [ancho, alto].")
        amps = args.get("amps")
        if amps is not None:
            for k, v in amps.items():
                if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0:
                    raise ValueError(f"La corriente de «{k}» tiene que ser un número positivo.")
        return maker.make(tuple(args.get("stages") or STAGES), {b["title"]: b["refs"] for b in args.get("blocks") or []},
                          amps, size, args.get("keep") or (), bool(args.get("again")), bool(args.get("unshopped")), args.get("layers"),
                          bool(args.get("smallest")))

    @tool("pcb_move",
          "Mueve o gira unas piezas de la placa abierta, a la vista, para corregir un detalle. Después hay que rutear otra "
          "vez con pcb_make y stages rutear y acabar.",
          {"moves": {"type": "array", "items": {"type": "object", "properties": {
              "ref": {"type": "string"}, "x": {"type": "number", "description": "mm"}, "y": {"type": "number", "description": "mm; crece hacia abajo"},
              "rot": {"type": "number"}}, "required": ["ref"]}}}, ["moves"])
    def _(args) -> Any:
        moves = args["moves"]
        for m in moves:
            for key in ("x", "y", "rot"):
                if key in m and (not isinstance(m[key], (int, float)) or isinstance(m[key], bool) or not math.isfinite(m[key])):
                    raise ValueError(f"{key} de {m.get('ref')} tiene que ser un número válido.")
        return maker.move(moves)

    @tool("pcb_swap",
          "Corrige piezas de una placa ya hecha: les pone la huella que la fábrica usa para su número de la tienda (o la que digas), en el "
          "esquema y en la placa a la vez. Se quedan en su sitio y con sus conexiones, y solo se trazan otra vez las pistas que llegaban a "
          "ellas. Es lo que arregla «la huella no es la de esta pieza», «las patillas están en otro sitio», un cambio de pieza por otra o un "
          "número de compra equivocado. Antes compara con el datasheet qué hace cada patilla. Devuelve encaje, el DRC y una imagen: mírala. "
          "Si la huella nueva pisa a otra pieza, pcb_move y pcb_make con stages rutear y acabar.",
          {"parts": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": {
              "ref": {"type": "string"},
              "lcsc": {"type": "string", "description": "Número de la tienda de la pieza que va a llevar. Sin esto, el que ya tiene"},
              "footprint": {"type": "string", "description": "Solo si no sirve la de la fábrica: Biblioteca:Huella"},
              "pads": {"type": "object", "additionalProperties": {"type": "string"},
                       "description": "Si la fábrica numera distinto que el símbolo: {pad de su huella: patilla del símbolo}, según el datasheet"}},
              "required": ["ref"]}},
           "amps": {"type": "object", "additionalProperties": {"type": "number"}, "description": "Amperios de las redes de potencia que tocan"}},
          ["parts"])
    def _(args) -> Any:
        amps = args.get("amps") or {}
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in amps.values()):
            raise ValueError("amps son amperios positivos por red.")
        return swap(maker, args["parts"], amps or None)

    @tool("pcb_check", "Pasa el DRC de KiCad a la placa tal como se ve ahora, sin guardarla, y devuelve una imagen de cómo queda.")
    def _(args) -> Any:
        return maker.check(picture=True)

    @tool("pcb_undo",
          "Deshace lo que hizo la IA en la placa, nunca lo de la persona. Sin nada, todo lo del último pcb_make; con stage, "
          "desde esa etapa: rutear quita las pistas y deja las piezas colocadas.",
          {"stage": {"type": "string", "enum": list(STAGES)}})
    def _(args) -> Any:
        return {"undone": maker.undo(str(args.get("stage") or ""))}
    return maker
