"""Herramientas de fabricación para el agente del chat."""

from __future__ import annotations

import tempfile

from . import service
from .profile import FabOptions, available_fabs, load_fab


def _opts(args: dict) -> FabOptions:
    keys = ("layers", "copper_oz", "board_thickness", "stackup", "surface",
            "impedance_control", "mask_color")
    return FabOptions.from_dict({k: args[k] for k in keys if k in args and args[k] is not None})


_PCB = {"pcb_path": {"type": "string",
                     "description": "Ruta del .kicad_pcb. Vacío = la placa abierta en KiCad."}}
_OPTS = {
    "fab": {"type": "string", "description": "Fábrica (jlcpcb por defecto)"},
    "layers": {"type": "integer", "description": "Capas de cobre: 1, 2, 4 o 6"},
    "copper_oz": {"type": "integer", "description": "Cobre exterior en oz (1 o 2)"},
    "board_thickness": {"type": "number", "description": "Espesor de la placa en mm (1.6)"},
    "stackup": {"type": "string", "description": "Stackup de la fábrica (JLC7628, JLC2313, JLC6L2313)"},
    "surface": {"type": "string", "description": "Acabado: HASL, LeadFree HASL, ENIG, OSP"},
    "impedance_control": {"type": "boolean", "description": "Pedir control de impedancia"},
    "mask_color": {"type": "string", "description": "Color de máscara (green, black, white...)"},
}


def register_fab_tools(tool, bridge, editor=None) -> None:
    """editor: el canal con el editor de placas, para exportar lo que se ve y no lo último guardado."""
    @tool("fab_list", "Fábricas con perfil de reglas y tolerancias cargado.")
    def _(args):
        return available_fabs()

    @tool("fab_rules",
          "Reglas mínimas, tolerancias y stackup reales de una fábrica para unas opciones "
          "de pedido (capas, cobre, espesor). No cambia nada.", dict(_OPTS))
    def _(args):
        return load_fab(args.get("fab") or "jlcpcb").summary(_opts(args))

    @tool("fab_setup",
          "Elige la fábrica y las opciones del pedido para esta placa, guarda la elección en "
          "<placa>.kicad_fab y escribe sus reglas en el .kicad_dru del proyecto para el DRC.",
          {**_PCB, **_OPTS})
    def _(args):
        path = service.board_path_from(bridge, args.get("pcb_path"))
        return service.setup(path, args.get("fab") or "jlcpcb", _opts(args))

    @tool("fab_sim_rules",
          "Stackup y tolerancias de la fábrica elegida en el formato que espera "
          "board_fab_rules del simulador. Pásale el resultado (campo rules) a "
          "board_fab_rules para simular la placa con los márgenes reales de la fábrica.",
          {**_PCB, **_OPTS})
    def _(args):
        path = _maybe_path(bridge, args)
        has_opts = any(k in args for k in _OPTS if k != "fab")
        rules = service.sim_rules_for(None if has_opts else path, args.get("fab"),
                                      _opts(args) if has_opts or not path else None)
        return {"rules": rules, "next": "Llama a board_fab_rules con estas rules."}

    @tool("fab_line_impedance",
          "Impedancia y retardo de una pista con el stackup de la fábrica elegida, con el "
          "peor caso según sus tolerancias. Con gap_mm calcula el par diferencial.",
          {**_PCB, "layer": {"type": "string", "description": "Capa, por ejemplo F.Cu o In1.Cu"},
           "width_mm": {"type": "number", "description": "Ancho de la pista en mm"},
           "gap_mm": {"type": "number", "description": "Separación del par diferencial en mm"}},
          ["layer", "width_mm"])
    def _(args):
        path = _maybe_path(bridge, args)
        return service.impedance(path, args["layer"], args["width_mm"], args.get("gap_mm"))

    @tool("fab_width_for_impedance",
          "Ancho de pista para una impedancia (por ejemplo 50 ohm, o 90 ohm diferencial para "
          "USB con gap_mm) con el stackup de la fábrica elegida.",
          {**_PCB, "layer": {"type": "string", "description": "Capa"},
           "target_ohm": {"type": "number", "description": "Impedancia buscada en ohm"},
           "gap_mm": {"type": "number", "description": "Separación del par diferencial en mm"}},
          ["layer", "target_ohm"])
    def _(args):
        path = _maybe_path(bridge, args)
        return service.width_for(path, args["layer"], args["target_ohm"], args.get("gap_mm"))

    @tool("fab_bom_cpl",
          "Genera la BOM y el CPL (pick and place) con el formato de la fábrica a partir de la "
          "PCB guardada. Usa los sustitutos que la persona aprobó.",
          {**_PCB, "use_aux_origin": {"type": "boolean",
                                      "description": "Usar el origen de taladros (por defecto no)"}})
    def _(args):
        path = service.board_path_from(bridge, args.get("pcb_path"))
        return service.bom_and_cpl(path, bool(args.get("use_aux_origin")))

    @tool("fab_check_stock",
          "Revisa el stock y el tipo (básica o extendida) de cada pieza de la BOM en una "
          "fuente gratuita. Dice cuáles faltan o tienen poco stock.",
          {**_PCB, "boards": {"type": "integer", "description": "Placas a montar (5 por defecto)"}})
    def _(args):
        path = service.board_path_from(bridge, args.get("pcb_path"))
        return service.stock(path, int(args.get("boards") or 5))

    @tool("fab_find_substitutes",
          "Busca sustitutos con stock para una pieza (número C de LCSC). En pasivos compara "
          "valor, encapsulado, tolerancia, tensión y potencia. En semiconductores solo da "
          "candidatos del mismo encapsulado para revisar contra el datasheet.",
          {"part": {"type": "string", "description": "Número de LCSC, por ejemplo C25804"},
           "needed": {"type": "integer", "description": "Cantidad necesaria"}},
          ["part"])
    def _(args):
        return service.substitutes("", args["part"], int(args.get("needed") or 0))

    @tool("fab_propose_substitute",
          "Guarda la propuesta de cambiar una pieza por otra para que la persona la apruebe en "
          "la ventana de Fabricación. No cambia la BOM hasta que ella apruebe. En "
          "semiconductores, review_notes debe resumir la comparación de los dos datasheets.",
          {**_PCB, "part": {"type": "string", "description": "Número LCSC actual"},
           "candidate": {"type": "string", "description": "Número LCSC propuesto"},
           "review_notes": {"type": "string", "description": "Comparación de datasheets"},
           "reason": {"type": "string", "description": "Por qué se cambia (sin stock, etc.)"}},
          ["part", "candidate"])
    def _(args):
        path = service.board_path_from(bridge, args.get("pcb_path"))
        return service.propose(path, args["part"], args["candidate"],
                               args.get("review_notes") or "", args.get("reason") or "")

    @tool("fab_export",
          "Prepara todo para fabricar: DRC con las reglas de la fábrica, gerbers y taladros "
          "(zip), BOM, CPL y revisión de stock. Compara la huella, el giro y la polaridad de cada "
          "pieza con la biblioteca de la fábrica: placement.problems y file_problems hay que "
          "arreglarlos (la huella, las patillas o el número, con pcb_swap) y volver a exportar; unsure y unchecked se le dicen a la persona. "
          "No sube archivos ni hace pedidos.",
          {**_PCB, "boards": {"type": "integer", "description": "Placas a montar"},
           "use_aux_origin": {"type": "boolean", "description": "Usar el origen de taladros"},
           "run_drc": {"type": "boolean", "description": "Correr el DRC antes (sí por defecto)"}})
    def _(args):
        with tempfile.TemporaryDirectory(prefix="kicad-ai-fab-") as tmp:
            shot = _shot(editor, tmp)
            path = args.get("pcb_path") or (shot or {}).get("source") or ""
            path = path if shot and path == shot["source"] else service.board_path_from(bridge, args.get("pcb_path"))
            with service.as_seen(shot, path) as board:
                out = service.export_all(board, int(args.get("boards") or 5), bool(args.get("use_aux_origin")),
                                         args.get("run_drc", True) is not False)
            if board != path:
                out["placa"] = "La que se ve en el editor, con lo no guardado: dile a la persona que la guarde para que coincida."
            return out


def _shot(editor, folder: str) -> dict | None:
    """Copia de la placa abierta. Sin editor de placas abierto, nada."""
    from ..draw.link import EditorError, EditorStopped
    if editor is None or not editor.ready:
        return None
    try:
        return editor.do("snapshot", 60.0, editor="pcbnew", dir=folder)
    except EditorStopped:
        raise
    except EditorError:
        return None


def _maybe_path(bridge, args) -> str | None:
    if args.get("pcb_path"):
        return service.board_path_from(bridge, args["pcb_path"])
    try:
        return service.board_path_from(bridge, None)
    except Exception:
        return None
