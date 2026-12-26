"""Herramientas del agente para acoplar módulos."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import fab as fabmod
from .kicad_libs import LibIndex
from .mating import plan as make_plan
from .schematic import add_module_sheet, load_records
from .sim import logic_check, models_for_record, supply_check, write_project_models
from .spec import parse_spec, schema

_SPEC = {"type": "object", "description": "Descripción del módulo sacada de su datasheet "
         "(pide antes module_schema para ver el formato)"}
_PROJECT = {"type": "string", "description": "Carpeta del proyecto de KiCad (la del .kicad_pro)"}


def _record(project_dir: str, instance: str | None) -> dict:
    recs = load_records(project_dir)
    if not recs:
        raise ValueError("Este proyecto no tiene módulos añadidos todavía")
    if instance:
        for r in recs:
            if r["sheet"]["instance"] == instance:
                return r
        raise ValueError(f"No hay ningún módulo {instance}. Hay: " +
                         ", ".join(r["sheet"]["instance"] for r in recs))
    if len(recs) > 1:
        raise ValueError("Hay varios módulos; di cuál: " +
                         ", ".join(r["sheet"]["instance"] for r in recs))
    return recs[0]


def register_module_tools(tool, bridge) -> None:
    @tool("module_schema",
          "Formato para describir un módulo ya hecho (ESC, BEC, GPS...) a partir de su "
          "datasheet: contorno, agujeros, conectores, señales y de qué página sale cada dato.")
    def _(args):
        return schema()

    @tool("module_check",
          "Revisa la descripción de un módulo: coherencia de cotas, piezas de KiCad que lo "
          "reciben (zócalos, conectores, agujeros) y si el tornillo y los pines encajan en el "
          "peor caso con las tolerancias de la fábrica. No cambia nada.",
          {"spec": _SPEC, "project_dir": _PROJECT,
           "fab": {"type": "string", "description": "Fábrica: jlcpcb (por defecto)"}},
          ["spec"])
    def _(args):
        spec, errors, warnings = parse_spec(args["spec"])
        out: dict[str, Any] = {"errors": errors, "warnings": warnings}
        if spec:
            fab = fabmod.get_profile(args.get("fab"))
            p = make_plan(spec, LibIndex(args.get("project_dir")), fab)
            out.update({"id": spec.id, "plan": p.to_dict(),
                        "fab": {"name": fab.name, "source": fab.source, "read_on": fab.read_on}})
        return out

    @tool("module_add_to_schematic",
          "Añade el módulo al esquema como hoja jerárquica propia, con los conectores y "
          "agujeros que lo reciben tomados de las bibliotecas de KiCad, y su bloque en la hoja "
          "padre. El editor de esquemas debe estar cerrado. Guarda una copia de respaldo. "
          "connections une cada señal del módulo con un net de la hoja padre; las que no "
          "se den quedan como pines sin conectar en el bloque.",
          {"spec": _SPEC, "project_dir": _PROJECT,
           "parent": {"type": "string", "description": "Hoja padre (por defecto la raíz)"},
           "x": {"type": "number", "description": "Posición del bloque en la hoja padre, mm"},
           "y": {"type": "number", "description": "Posición del bloque en la hoja padre, mm"},
           "connections": {"type": "object", "description": "señal del módulo -> net de la hoja padre",
                           "additionalProperties": {"type": "string"}},
           "fab": {"type": "string"}},
          ["spec", "project_dir"])
    def _(args):
        spec, errors, warnings = parse_spec(args["spec"])
        if errors:
            return {"ok": False, "errors": errors}
        index = LibIndex(args["project_dir"])
        p = make_plan(spec, index, fabmod.get_profile(args.get("fab")))
        if p.problems:
            return {"ok": False, "problems": p.problems, "notes": p.notes}
        res = add_module_sheet(args["project_dir"], spec, p, index, args.get("parent"),
                               (args.get("x", 25.4), args.get("y", 25.4)),
                               args.get("connections"))
        lib = write_project_models(args["project_dir"], load_records(args["project_dir"]))
        return {"ok": True, "sheet": res.to_dict(), "warnings": warnings, "notes": p.notes,
                "models_file": Path(lib).name,
                "next": "Revisa la hoja nueva y trae las piezas a la placa con pcb_make (stages=[\"piezas\"]) "
                        "o, sin esa herramienta, con F8 en el editor de placas. Luego usa "
                        "module_place_on_pcb."}

    @tool("module_place_on_pcb",
          "Coloca el módulo en la PCB abierta: mueve sus zócalos y agujeros para que cada pad "
          "quede bajo el pin del módulo, agranda los agujeros si la tolerancia de la fábrica lo "
          "pide, dibuja el contorno, añade su cuerpo 3D y lo agrupa. Un solo paso de deshacer. "
          "Luego mide los pads reales y avisa de piezas debajo del módulo o agujeros cerca del borde.",
          {"project_dir": _PROJECT,
           "instance": {"type": "string", "description": "Módulo (si hay varios)"},
           "x": {"type": "number", "description": "Centro del módulo en la placa, mm"},
           "y": {"type": "number", "description": "Centro del módulo en la placa, mm"},
           "rotation": {"type": "number", "description": "Giro en grados (antihorario)"},
           "side": {"type": "string", "enum": ["top", "bottom"],
                    "description": "top: el módulo va encima de la placa; bottom: debajo"},
           "fab": {"type": "string"}},
          ["project_dir", "x", "y"])
    def _(args):
        from .pcb import place_module
        rec = _record(args["project_dir"], args.get("instance"))
        res = place_module(bridge._board(), rec, args["x"], args["y"], args.get("rotation", 0.0),
                           args.get("side", "top"), args["project_dir"],
                           fab=fabmod.get_profile(args.get("fab")))
        from .panel import save_place
        save_place(args["project_dir"], rec["sheet"]["instance"], args["x"], args["y"],
                   args.get("rotation", 0.0), args.get("side", "top"))
        return res.to_dict()

    @tool("module_sim_model",
          "Modelo de comportamiento del módulo para el simulador (ngspice), qué datos del "
          "datasheet faltaron y, si se dan, comprobación de niveles lógicos y de alimentación.",
          {"project_dir": _PROJECT,
           "instance": {"type": "string"},
           "logic": {"type": "object", "description": "señal -> tensión alta que le manda la placa",
                     "additionalProperties": {"type": "number"}},
           "supply": {"type": "object", "description": "señal de alimentación -> tensión",
                      "additionalProperties": {"type": "number"}}},
          ["project_dir"])
    def _(args):
        rec = _record(args["project_dir"], args.get("instance"))
        spec, _, _ = parse_spec(rec["spec"])
        out: dict[str, Any] = {"models": models_for_record(rec)}
        if args.get("logic"):
            out["logic"] = [logic_check(spec, s, v) for s, v in args["logic"].items()]
        if args.get("supply"):
            out["supply"] = [supply_check(spec, s, v) for s, v in args["supply"].items()]
        return out
