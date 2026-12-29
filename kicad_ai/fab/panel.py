"""Lo que muestra un archivo de fabricación (.kicad_fab) abierto en KiCad AI.

El panel en C++ solo dibuja; todo pasa por aquí con órdenes del puente
(kicad_ai/panel_bridge.py, orden "fab"). Nada de esto sube archivos ni hace
pedidos: deja los archivos listos en <proyecto>/fabricacion/<fábrica>, o en la
carpeta que elija la persona, y el pedido lo hace la persona en la web de la fábrica.

Las decisiones de la persona (opciones del pedido, usar un sustituto, aprobar
o rechazar lo que propuso la IA, volver a la pieza original) solo llegan desde
el panel, nunca del modelo de IA.
"""

from __future__ import annotations

from pathlib import Path

from . import assembly, service
from .pcbfile import read_board
from .profile import FabOptions, available_fabs, load_fab
from .project import FabProject
from .substitutes import compare

# Lo que se puede elegir en el pedido. El valor es el de FabOptions; la etiqueta,
# lo que se lee en el panel.
OPTION_CHOICES: dict[str, tuple[str, list[tuple[object, str]]]] = {
    "layers": ("Capas", [(1, "1"), (2, "2"), (4, "4"), (6, "6")]),
    "board_thickness": ("Grosor", [(0.8, "0,8 mm"), (1.0, "1,0 mm"), (1.2, "1,2 mm"),
                                   (1.6, "1,6 mm"), (2.0, "2,0 mm")]),
    "copper_oz": ("Cobre exterior", [(1, "1 oz (35 µm)"), (2, "2 oz (70 µm)")]),
    "surface": ("Acabado", [("HASL", "HASL con plomo"), ("LeadFree HASL", "HASL sin plomo"),
                            ("ENIG", "ENIG (oro)"), ("OSP", "OSP")]),
    "mask_color": ("Máscara", [("green", "verde"), ("black", "negra"), ("white", "blanca"),
                               ("blue", "azul"), ("red", "roja"), ("yellow", "amarilla"),
                               ("purple", "morada")]),
    "impedance_control": ("Control de impedancia",
                          [(False, "No"), (True, "Sí, ±10 %")]),
}

BOARD_CHOICES = [5, 10, 15, 20, 30, 50, 100]


def _board_file(board_path: str) -> Path:
    path = Path(board_path or "")
    if not board_path or not path.is_file():
        raise FileNotFoundError("Guarda la placa (.kicad_pcb) para preparar la fabricación.")
    return path


def _effective_options(project: FabProject, board) -> FabOptions:
    """Las opciones guardadas; sin pedido guardado, las capas salen de la placa."""
    opts = project.options
    if not project.configured and board.copper_layers in (1, 2, 4, 6):
        opts.layers = board.copper_layers
    return opts


def _label(key: str, value) -> str:
    for v, text in OPTION_CHOICES[key][1]:
        if v == value or (isinstance(v, float) and isinstance(value, (int, float))
                          and abs(v - float(value)) < 1e-6):
            return text
    return str(value)


def _options(opts: FabOptions) -> list[dict]:
    out = []
    for key, (label, choices) in OPTION_CHOICES.items():
        value = getattr(opts, key)
        out.append({"key": key, "label": label, "value": value, "text": _label(key, value),
                    "choices": [{"value": v, "label": t} for v, t in choices]})
    return out


def _bom_lines(rows: list[assembly.BomRow], overrides: dict[str, str]) -> list[dict]:
    out = []
    for r in rows:
        out.append({"key": ",".join(r.designators), "comment": r.comment,
                    "designators": r.designators, "footprint": r.footprint, "part": r.part,
                    "quantity": r.quantity, "through_hole": r.through_hole,
                    "changed": any(d in overrides for d in r.designators)})
    return out


def open_file(board_path: str) -> dict:
    """Abrir el archivo de fabricación de una placa; si aún no lo tiene, nace aquí."""
    project = FabProject(_board_file(board_path))
    if not project.path.is_file():
        project.save()
    return overview(board_path)


def overview(board_path: str) -> dict:
    """Todo lo que se dibuja sin ir a internet: placa, pedido y BOM."""
    path = _board_file(board_path)
    project = FabProject(path)
    board = read_board(str(path))
    fab, opts = load_fab(project.fab_id), _effective_options(project, board)
    overrides = project.overrides()
    rows, report = assembly.build_bom(board, fab, overrides)
    out_dir = project.out_dir
    files = sorted(p.name for p in out_dir.iterdir() if p.is_file()) if out_dir.is_dir() else []
    pending = [{"id": pid, "refs": p["refs"], "original": p["original"],
                "candidate": p["candidate"], "reason": p.get("reason", ""),
                "review_notes": p.get("review_notes", ""),
                "needs_datasheet_review": p.get("needs_datasheet_review", False),
                "checks": p.get("checks", [])}
               for pid, p in project.pending().items()]
    approved = [{"ref": ref, "lcsc": v["lcsc"], "original": v.get("original", "")}
                for ref, v in sorted(project.data["approved"].items())]
    warnings = list(fab.check_options(opts))
    if board.copper_layers and board.copper_layers != opts.layers:
        warnings.append(f"La placa tiene {board.copper_layers} capas de cobre y el pedido dice "
                        f"{opts.layers}.")
    rules = path.with_suffix(".kicad_dru")
    return {
        "board": {"path": str(path), "name": path.name, "copper_layers": board.copper_layers,
                  "footprints": len(board.footprints)},
        "fab": {"id": fab.id, "name": fab.name, "checked_on": fab.data.get("checked_on", "")},
        "fabs": [{"id": f["id"], "name": f["name"]} for f in available_fabs()],
        "configured": project.configured, "rules_file": str(rules) if rules.is_file() else "",
        "options": _options(opts), "board_choices": BOARD_CHOICES, "warnings": warnings,
        "bom": _bom_lines(rows, overrides), "report": report,
        "proposals": pending, "approved": approved,
        "out_dir": str(out_dir), "files": files,
    }


def set_option(board_path: str, key: str, value) -> dict:
    """La persona cambió una opción del pedido: se guarda y se reescriben las
    reglas de DRC de la fábrica para esta placa."""
    path = _board_file(board_path)
    if key not in OPTION_CHOICES and key != "fab":
        raise ValueError(f"Opción desconocida: {key}")
    project = FabProject(path)
    fab_id, opts = project.fab_id, _effective_options(project, read_board(str(path)))
    if key == "fab":
        if value not in [f["id"] for f in available_fabs()]:
            raise ValueError(f"No conozco la fábrica {value}")
        fab_id = str(value)
    else:
        allowed = [v for v, _ in OPTION_CHOICES[key][1]]
        if value not in allowed:
            raise ValueError(f"Valor no válido para {OPTION_CHOICES[key][0]}")
        setattr(opts, key, value)
    res = service.setup(str(path), fab_id, opts)
    out = overview(str(path))
    if not res.get("ok"):
        out["warnings"] = res.get("problems", []) + out["warnings"]
    out["saved_rules"] = (res.get("drc_rules") or {}).get("path", "") if res.get("ok") else ""
    return out


def set_folder(board_path: str, folder: str) -> dict:
    """Dónde deja «Preparar archivos» los tres archivos del pedido."""
    FabProject(_board_file(board_path)).set_out_dir(folder)
    return overview(board_path)


def stock(board_path: str, boards: int) -> dict:
    """Stock y precio de cada línea. Solo se envían los números de pieza."""
    path = _board_file(board_path)
    boards = max(1, int(boards))
    res = service.stock(str(path), boards)
    total, priced, missing = 0.0, 0, 0
    for line in res["lines"]:
        info = line.get("info") or {}
        prices = [tuple(p) for p in info.get("prices") or []]
        unit = None
        for start, price in sorted(prices):
            if line["needed"] >= start:
                unit = price
        if unit is None and prices:
            unit = sorted(prices)[0][1]
        line["unit_price"] = unit
        line["line_price"] = round(unit * line["needed"], 4) if unit is not None else None
        if unit is None:
            missing += 1
        else:
            total += unit * line["needed"]
            priced += 1
    res["parts_total"] = round(total, 2)
    res["priced_lines"], res["unpriced_lines"] = priced, missing
    return res


def substitutes(board_path: str, part: str, needed: int = 0) -> dict:
    _board_file(board_path)
    return service.substitutes(board_path, part, needed)


def use_substitute(board_path: str, part: str, candidate: str) -> dict:
    """La persona eligió un sustituto en el panel. Si es equivalente sin mirar
    datasheets (pasivos), se aplica; si hace falta compararlos, eso lo hace la IA
    primero y la propuesta vuelve aquí para aprobarla."""
    path = _board_file(board_path)
    src = service.stock_source()
    original, cand = src.get(part), src.get(candidate)
    if original is None or cand is None:
        raise ValueError("No encontré una de las dos piezas en el catálogo.")
    cmp = compare(original, cand)
    if not cmp.equivalent:
        raise ValueError("Ese candidato no es equivalente a la pieza original.")
    if cmp.needs_datasheet_review:
        raise ValueError("Para cambiar esta pieza hay que comparar los datasheets. Pídeselo a "
                         "la IA y aquí aparecerá su propuesta para aprobarla.")
    prop = service.propose(str(path), part, candidate, reason="elegido en el panel")
    FabProject(path).approve(prop["proposal"])
    out = overview(str(path))
    out["changed"] = {"refs": prop["refs"], "from": part, "to": cand.lcsc}
    return out


def decide(board_path: str, proposal: str, approve: bool) -> dict:
    path = _board_file(board_path)
    project = FabProject(path)
    try:
        project.approve(proposal) if approve else project.reject(proposal)
    except KeyError as exc:
        raise ValueError(str(exc.args[0])) from None
    return overview(str(path))


def revert(board_path: str, refs: list[str]) -> dict:
    path = _board_file(board_path)
    project = FabProject(path)
    for ref in refs:
        project.revert(ref)
    return overview(str(path))


def prepare(board_path: str, boards: int, kicad_cli: str | None = None, runner=None, shot: dict | None = None) -> dict:
    """DRC, gerbers y taladros, BOM, CPL y stock en la carpeta de la fábrica. shot: copia de la placa si está abierta."""
    path = _board_file(board_path)
    project = FabProject(path)
    if not project.configured:  # primera vez: guarda el pedido y sus reglas
        service.setup(str(path), project.fab_id,
                      _effective_options(project, read_board(str(path))))
    with service.as_seen(shot, str(path)) as board:
        res = service.export_all(board, max(1, int(boards)), runner=runner, cli=kicad_cli)
    asm = res.get("assembly", {})
    summary = {
        "out_dir": res["out_dir"],
        "drc": {k: res.get("drc", {}).get(k) for k in ("violations", "errors", "unconnected", "by_type", "first")},
        "gerbers_zip": res.get("gerbers", {}).get("zip", ""),
        "gerber_files": len(res.get("gerbers", {}).get("files", [])),
        "bom": (asm.get("files") or {}).get("bom", ""),
        "cpl": (asm.get("files") or {}).get("cpl", ""),
        "warnings": asm.get("warnings", []),
        "placement": asm.get("placement", {}), "file_problems": res.get("file_problems", []),
        "missing": asm.get("bom_report", {}).get("missing_part_number", []),
        "stock_counts": (res.get("stock") or {}).get("counts", {}),
        "stock_error": (res.get("stock") or {}).get("error", ""),
        "pending_proposals": res.get("pending_proposals", []),
        "not_done": res["not_done"], "unsaved": bool(shot),
    }
    return {"prepared": {**summary, **verdict(summary)}, **overview(str(path))}


def verdict(prep: dict) -> dict:
    """Lo que se lee al terminar: fix (hay que arreglarlo antes de pedir), look (conviene mirarlo), good (lo que
    se comprobó) y ask (lo que se le escribe a la IA para que lo arregle)."""
    seen, drc, stock = prep["placement"], prep["drc"], prep["stock_counts"]
    who = lambda row: f"{assembly.short_refs(row['refs'])} ({row['part']}): {row['text']}"
    fix, look, good = list(prep["file_problems"]), [], []
    if errors := (drc.get("errors") or 0) + (drc.get("unconnected") or 0):
        fix.append(f"El DRC de la fábrica encontró {errors} {'error' if errors == 1 else 'errores'}.")
    elif drc.get("violations") is None:
        look.append("No pude correr el DRC con kicad-cli.")
    else:
        good.append("DRC de la fábrica sin errores")
    fix += [who(row) for row in seen.get("problems", [])]
    same: dict[str, list[str]] = {}
    for row in seen.get("unsure", []):
        same.setdefault(row["text"], []).extend(row["refs"])
    look += [f"{assembly.short_refs(refs)}: {text}" for text, refs in same.items()]
    if alone := seen.get("unchecked", []):
        refs = [ref for row in alone for ref in row["refs"]]
        why = next(iter({row["text"] for row in alone})) if len({row["text"] for row in alone}) == 1 else ""
        look.append(f"Sin comprobar el giro de {assembly.short_refs(refs)}{f': {why}' if why else ''}. "
                    "Míralas en la vista previa de la fábrica.")
    if prep["missing"]:
        look.append(f"Sin número de pieza, así que no se montan: {assembly.short_refs(prep['missing'])}.")
    if gone := stock.get("agotado", 0):
        look.append("Hay una pieza agotada." if gone == 1 else f"Hay {gone} piezas agotadas.")
    if count := seen.get("checked", 0):
        good.append(f"huella, giro y polaridad de {count} {'pieza' if count == 1 else 'piezas'}, "
                    "contra la biblioteca de la fábrica")
    if prep.get("unsaved"):
        look.append("La placa tiene cambios sin guardar. Los archivos los llevan: guárdala para que coincidan.")
    if not prep["file_problems"]:
        good.append("los tres archivos, leídos de nuevo: coinciden entre sí")
    ask = "Arregla esto antes de pedir la placa y vuelve a preparar los archivos:\n" + "\n".join(
        f"- {text}" for text in fix) if fix else ""
    return {"fix": fix, "look": look, "good": good, "ask": ask}
