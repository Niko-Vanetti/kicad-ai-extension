# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Herramientas project_*: el chat de la ventana principal crea y abre proyectos y pasa el
encargo al chat del editor, que es quien dibuja."""

from __future__ import annotations

from typing import Any, Callable

from .draw.link import EditorLink

# Al cambiar de proyecto KiCad puede preguntar si se guarda lo abierto: se espera a la persona.
WAIT_S = 600.0

MANAGER_PROMPT = """Estás en la ventana principal de KiCad, la de los proyectos. Aquí creas y abres
proyectos (herramientas project_*); el esquema y la placa se trabajan en su editor, que tiene
este mismo chat con manos para dibujar.
- Si la persona cuenta qué quiere construir, eso ya es permiso (aquí no propones y esperas): eliges un nombre corto, creas el
  proyecto con project_create y abres el esquema con project_editor. No le pides que pulse
  «Nuevo proyecto», ni que elija carpeta o nombre si no los dijo.
- En «task» de project_editor va el encargo entero, con todo lo que pidió la persona y lo que
  decidisteis aquí: ese chat no ha leído esta conversación. Escríbelo como lo pediría ella, sin
  añadir requisitos que no puso.
- Después de pasar el encargo terminas con una frase corta: dónde quedó el proyecto y que sigues
  en el esquema. No dices que el circuito está hecho: lo está haciendo el otro chat.
- Si ya hay un proyecto abierto y lo que pide es de ese proyecto, no creas otro.
- Si pide abrir uno, usas project_open; con dudas, project_list. Nunca pisas un proyecto que ya
  existe: si el nombre está ocupado, pruebas con otro o preguntas si era abrir ese.
- Para dudas, cálculos, datasheets o revisar los archivos del proyecto abierto contestas aquí."""


def register_project_tools(tool: Callable, link: EditorLink,
                           opened: Callable[[str, str], None] = lambda board, schematic: None) -> None:
    """`opened(placa, esquema)` se llama cuando cambia el proyecto abierto."""

    def do(op: str, **args) -> dict:
        out = {k: v for k, v in link.do(op, timeout=WAIT_S, **args).items() if k != "ok"}
        if op != "project_editor" and out.get("schematic"):
            opened(str(out.get("board") or ""), str(out["schematic"]))
        return out

    @tool("project_list",
          "El proyecto abierto en KiCad, los últimos que abrió la persona y la carpeta donde se "
          "crean los nuevos.")
    def _(args) -> Any:
        return do("project_list")

    @tool("project_create",
          "Crea un proyecto de KiCad (con su esquema y su placa vacíos, en su propia carpeta) y lo "
          "abre. Nunca escribe sobre uno que ya existe.",
          {"name": {"type": "string", "description": "Nombre corto, p. ej. Sensor_temperatura"},
           "folder": {"type": "string", "description": "Carpeta donde crearlo, con la ruta entera. "
                      "Solo si la persona la dijo; si no, va en la de proyectos de KiCad"}},
          ["name"])
    def _(args) -> Any:
        return do("project_create", name=args["name"], folder=args.get("folder") or "")

    @tool("project_open",
          "Abre un proyecto que ya existe, por su nombre o por la ruta de su .kicad_pro.",
          {"project": {"type": "string"}}, ["project"])
    def _(args) -> Any:
        return do("project_open", project=args["project"])

    @tool("project_editor",
          "Abre el editor de esquemas o el de placas del proyecto abierto y, con «task», le pasa el "
          "encargo a su chat, que se pone a hacerlo a la vista de la persona.",
          {"editor": {"type": "string", "enum": ["schematic", "board"]},
           "task": {"type": "string", "description": "El encargo completo, como lo pediría la "
                    "persona. Vacío para solo abrir el editor"}},
          ["editor"])
    def _(args) -> Any:
        return do("project_editor", editor=args["editor"], task=args.get("task") or "")
