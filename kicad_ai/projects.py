# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Herramientas project_*: el chat de la ventana principal crea y abre proyectos y pasa el
encargo al chat del editor, que es quien dibuja."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .draw.link import EditorLink

# Al cambiar de proyecto KiCad puede preguntar si se guarda lo abierto: se espera a la persona.
WAIT_S = 600.0

MANAGER_PROMPT = """Estás en la ventana principal de KiCad, la de los proyectos. Aquí creas y abres
proyectos (herramientas project_*); el esquema y la placa se trabajan en su editor, que tiene
este mismo chat con manos para dibujar.
- Si la persona cuenta qué quiere construir, eso ya es permiso (aquí no propones y esperas): eliges un nombre corto, creas el
  proyecto con project_create, investigas aquí y abres el esquema con project_editor. No le pides que pulse
  «Nuevo proyecto», ni que elija carpeta o nombre si no los dijo.
- Investigas aquí, antes de abrir ningún editor: eliges las piezas, bajas el datasheet oficial de cada una y lees las
  páginas que mandan (límites, pines, circuito de aplicación, cálculo de componentes, recomendaciones de layout). La
  persona ve en esta ventana cada página y los datos que sacas; el editor se abre cuando ya sabes qué dibujar. Con un
  cambio pequeño en un proyecto que ya existe no hace falta investigar.
- En el encargo va lo que decidiste: cada pieza con su número de parte y lo que cita el datasheet para ella (valor, página
  y la ruta del PDF ya bajado), para que el editor dibuje sin volver a buscarlo.
- En «task» de project_editor va el encargo entero, con todo lo que pidió la persona y lo que
  decidisteis aquí: ese chat no ha leído esta conversación. Escríbelo como lo pediría ella, y deja claro qué pidió
  ella y qué elegiste tú: no le atribuyes requisitos que no puso.
- Si el encargo llega hasta la placa y la persona no dijo la medida, se la preguntas aquí con ask_person antes de abrir el editor («Menor
  tamaño posible» primero), y la respuesta va en «task». Si dijo que lo decidas todo, en «task» pones: menor tamaño posible.
- Después de pasar el encargo terminas con una frase corta: dónde quedó el proyecto y que sigues
  en el esquema. Tu lista de tareas (work_plan) acaba con «Pasarlo al esquema». No dices que el circuito está hecho: lo está haciendo el otro chat.
- Cada diseño nuevo va en un proyecto nuevo, creado de cero, aunque haya otro abierto o uno con un nombre
  parecido. Solo sigues en el abierto si la persona habla de ese proyecto («añádele», «corrige», «en este»).
- Si un proyecto suyo ya tiene hecho un bloque que hace falta (project_blocks), dilo en el encargo con su
  proyecto y su título, para que el editor lo reutilice en vez de diseñarlo otra vez.
- Si lo que pide son varias placas que trabajan juntas (un carro y su control, una principal y una de sensores), es UN
  proyecto con varias placas: project_create para la primera y project_add_board para cada una de las demás. Cada
  placa tiene su PCB y sus esquemas aparte. Cuadra en los encargos lo que comparten: la radio y sus direcciones, los
  conectores y su orden de pines, las tensiones. Creas todas las placas primero y al final abres (project_open) y
  encargas UNA, la principal: solo hay un editor. Las demás quedan para cuando esa esté; lo dices con esas palabras,
  sin dar por encargado lo que no lo está.
- Si no sabe explicar qué es una placa, qué lleva o cómo es un proyecto, le ofreces que pegue aquí la ruta de una carpeta o el enlace
  de su repositorio de GitHub, y lo consultas (context_add, context_search, context_read) antes de volver a preguntar.
- Si pide abrir uno, usas project_open; con dudas, project_list. Nunca pisas un proyecto que ya
  existe: si el nombre está ocupado, pruebas con otro o preguntas si era abrir ese.
- Para dudas, cálculos, datasheets o revisar los archivos del proyecto abierto contestas aquí."""


def register_block_tools(tool: Callable, link: EditorLink | None = None, project: Callable[[], str] | None = None) -> None:
    """Los bloques ya hechos en otros proyectos. Con link y project, además se colocan en el esquema abierto."""
    from . import proyectos

    @tool("project_blocks",
          "Busca en todos los proyectos de la persona los bloques que ya tiene hechos (un buck, un USB-C, un driver), por su "
          "título o por sus piezas. Mira aquí antes de diseñar un bloque desde cero.",
          {"query": {"type": "string", "description": "Función o pieza: buck 5V, LMR33630, USB-C. Vacío: todos"}})
    def _(args) -> Any:
        found = proyectos.search(str(args.get("query") or ""), limit=15)
        for b in found[:5]:
            b["pieces"] = proyectos.values(b["path"], b["block"])[:40]
        return {"blocks": found}

    if link is None or project is None:
        return

    @tool("sch_reuse",
          "Copia en la hoja abierta un bloque de otro proyecto de la persona, tal como lo dibujó, con referencias nuevas y "
          "sus bibliotecas. path y block salen de project_blocks. Después únelo con lo de aquí por sus nombres de red. "
          "Se deshace con sch_undo.",
          {"path": {"type": "string"}, "block": {"type": "string"}}, ["path", "block"])
    def _(args) -> Any:
        from .draw.reuse import place_block
        return place_block(link, args["path"], args["block"], project())


def register_project_tools(tool: Callable, link: EditorLink,
                           opened: Callable[[str, str], None] = lambda board, schematic: None) -> None:
    """`opened(placa, esquema)` se llama cuando cambia el proyecto abierto."""

    def do(op: str, **args) -> dict:
        if link.handed and op in ("project_create", "project_open"):
            raise ValueError(f"El editor de «{link.handed}» acaba de recibir su encargo, y cambiar de proyecto lo cortaría. "
                             "Una placa cada vez: termina aquí y di a la persona cuál se está haciendo y cuál queda para "
                             "después; cuando te diga que sigas, abres la otra y le pasas su encargo.")
        out = {k: v for k, v in link.do(op, timeout=WAIT_S, **args).items() if k != "ok"}
        if op != "project_editor" and out.get("schematic"):
            opened(str(out.get("board") or ""), str(out["schematic"]))
        return out

    register_block_tools(tool)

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

    @tool("project_add_board",
          "Añade otra placa al proyecto abierto y la abre: una carpeta con su PCB y sus propios esquemas, aparte de los de "
          "las demás. Por ejemplo, el control de un carro.",
          {"name": {"type": "string", "description": "Nombre corto de la carpeta, p. ej. Control"}}, ["name"])
    def _(args) -> Any:
        from . import proyectos
        now = (do("project_list").get("open") or {}).get("schematic")
        if not now:
            raise ValueError("No hay ningún proyecto abierto: crea uno con project_create.")
        first = proyectos.head(Path(now).with_suffix(".kicad_pro"))
        out = do("project_create", name=args["name"], folder=str(first.parent))
        proyectos.join(str(first), [str(Path(out["schematic"]).with_suffix(".kicad_pro"))])
        return out | {"project": proyectos.title(first), "boards": [proyectos.label(p) for p in proyectos.boards(first)]}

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
        task = args.get("task") or ""
        if task and link.handed:
            raise ValueError(f"El editor de «{link.handed}» ya tiene su encargo en esta respuesta, y otro lo taparía. "
                             "Di a la persona qué se está haciendo y qué queda para después.")
        now = str((do("project_list").get("open") or {}).get("schematic") or "") if task else ""
        if task:
            from . import contexto
            contexto.handed(task)
        out = do("project_editor", editor=args["editor"], task=task)
        if task:
            link.handed = Path(now.replace("\\", "/")).stem or "este proyecto"
        return out
