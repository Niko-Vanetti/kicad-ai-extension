"""Operaciones de fabricación que comparten el chat y la ventana."""

from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import assembly, drc_rules, gerbers, review
from .impedance import line_parameters, width_for_impedance
from .pcbfile import read_board
from .profile import FabOptions, available_fabs, load_fab
from .project import FabProject
from .stock import JlcSearchSource, LocalCatalogSource, StockSource, check_stock
from .substitutes import compare, find_substitutes

_source: StockSource | None = None


def stock_source() -> StockSource:
    global _source
    if _source is None:
        catalog = os.environ.get("KICAD_AI_PARTS_CATALOG")
        _source = LocalCatalogSource(catalog) if catalog else JlcSearchSource()
    return _source


def set_stock_source(source: StockSource | None) -> None:
    global _source
    _source = source


def board_path_from(bridge, given: str | None) -> str:
    """Ruta del .kicad_pcb: la que se pasa, o la de la placa abierta en KiCad."""
    if given:
        p = Path(given).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"No existe {p}")
        return str(p)
    finder = getattr(bridge, "board_file_path", None)
    if callable(finder):
        path = finder()
        if path:
            return path
    try:  # kipy: documento de la placa abierta
        board = bridge._board()
        doc = board.document
        proj = getattr(doc.project, "path", "") or ""
        name = getattr(doc, "board_filename", "") or board.name
        path = Path(proj) / name if proj else Path(name)
        if path.is_file():
            return str(path)
    except Exception:
        pass
    raise FileNotFoundError("No sé dónde está la placa. Guarda la PCB y dime la ruta del .kicad_pcb.")


@contextmanager
def as_seen(shot: dict | None, board_path: str):
    """La placa tal como está en el editor, con lo no guardado; sin editor, el archivo. shot: lo que contestó su «snapshot».
    Los archivos salen en la carpeta de siempre."""
    if not shot or Path(shot["source"]).resolve() != Path(board_path).resolve():
        yield board_path
        return
    from ..pcb.maker import complete
    copy = complete(shot)
    twin = FabProject(copy)
    twin.data = {**FabProject(board_path).data, "folder": str(out_dir_for(board_path))}
    twin.save()
    yield str(copy)


def out_dir_for(board_path: str) -> Path:
    return FabProject(board_path).out_dir


def setup(board_path: str, fab_id: str, opts: FabOptions, write_rules: bool = True) -> dict:
    fab = load_fab(fab_id)
    problems = fab.check_options(opts)
    if problems:
        return {"ok": False, "problems": problems}
    project = FabProject(board_path)
    project.set_fab(fab.id, opts)
    out = {"ok": True, "fab": fab.summary(opts), "project_file": str(project.path)}
    if write_rules:
        bp = Path(board_path)
        out["drc_rules"] = drc_rules.write_rules(bp.parent, bp.stem, fab, opts)
    return out


def refresh_rules(board_path: str) -> bool:
    """Pone al día el bloque de reglas de la fábrica, si el proyecto ya lo tenía: pudo escribirlo una versión anterior."""
    bp = Path(board_path)
    path = bp.with_suffix(".kicad_dru")
    try:
        old = path.read_text(encoding="utf-8")
        if drc_rules.BEGIN not in old:
            return False
        _, fab, opts = current(board_path)
        new = drc_rules.merge_into(old, drc_rules.render_rules(fab, opts))
        if new == old:
            return False
        path.write_text(new, encoding="utf-8")
    except (OSError, ValueError, KeyError):
        return False
    return True


def current(board_path: str):
    project = FabProject(board_path)
    return project, load_fab(project.fab_id), project.options


def bom_and_cpl(board_path: str, use_aux_origin: bool = False, write: bool = True, check: bool = False) -> dict:
    """check: comparar cada pieza con la biblioteca de la fábrica (necesita internet) y usar su giro y su centro."""
    project, fab, opts = current(board_path)
    board = read_board(board_path)
    rows, report = assembly.build_bom(board, fab, project.overrides())
    seen = review.check_parts(board, fab, project.overrides()) if check else {}
    fits = seen.pop("fits", None)
    cpl, warnings = assembly.build_cpl(board, fab, use_aux_origin, fits=fits)
    result = {"fab": fab.id, "bom_report": report, "cpl_parts": len(cpl), "warnings": warnings,
              "bom": [{"comment": r.comment, "designators": r.designators,
                       "footprint": r.footprint, "part": r.part} for r in rows],
              "cpl": [r.__dict__ for r in cpl]}
    if check:
        result["placement"] = seen
    if board.copper_layers and board.copper_layers != opts.layers:
        result["warnings"].append(f"La placa tiene {board.copper_layers} capas de cobre y el pedido "
                                  f"dice {opts.layers}. Revisa las opciones de fabricación.")
    if write:
        out = out_dir_for(board_path)
        out.mkdir(parents=True, exist_ok=True)
        stem = Path(board_path).stem
        bom_path, cpl_path = out / f"{stem}-BOM-{fab.id}.csv", out / f"{stem}-CPL-{fab.id}.csv"
        bom_path.write_text(assembly.bom_csv(rows, fab), encoding="utf-8")
        cpl_path.write_text(assembly.cpl_csv(cpl, fab), encoding="utf-8")
        result["files"] = {"bom": str(bom_path), "cpl": str(cpl_path)}
    return result


def stock(board_path: str, boards: int = 5) -> dict:
    project, fab, _ = current(board_path)
    board = read_board(board_path)
    rows, report = assembly.build_bom(board, fab, project.overrides())
    res = check_stock(rows, stock_source(), boards)
    res["bom_report"] = report
    return res


def substitutes(board_path: str, part: str, needed: int = 0, limit: int = 5) -> dict:
    src = stock_source()
    original = src.get(part)
    if original is None:
        return {"part": part, "found": False, "candidates": [],
                "message": "No encontré la pieza original en el catálogo."}
    cands = find_substitutes(original, src, needed, limit)
    return {"part": part, "found": True, "original": original.to_dict(), "candidates": cands,
            "source": getattr(src, "name", "?"),
            "note": ("Los candidatos de semiconductores y circuitos integrados hay que revisarlos "
                     "contra el datasheet antes de proponerlos.")}


def propose(board_path: str, part: str, candidate: str, review_notes: str = "",
            reason: str = "") -> dict:
    project, fab, _ = current(board_path)
    src = stock_source()
    original, cand = src.get(part), src.get(candidate)
    if original is None or cand is None:
        raise ValueError("No encontré una de las dos piezas en el catálogo.")
    cmp = compare(original, cand)
    if not cmp.equivalent:
        bad = [c["check"] for c in cmp.checks if c["ok"] is False]
        raise ValueError("El candidato no es equivalente: " + ", ".join(bad))
    if cmp.needs_datasheet_review and len(review_notes.strip()) < 20:
        raise ValueError("Esta pieza necesita la comparación de datasheets en review_notes "
                         "(pines, tensiones, corrientes, tiempos) antes de proponerla.")
    board = read_board(board_path)
    rows, _ = assembly.build_bom(board, fab, project.overrides())
    refs = [d for r in rows if r.part.upper() == part.upper() for d in r.designators]
    if not refs:
        raise ValueError(f"Ninguna pieza de la placa usa {part}.")
    pid = project.propose(refs, part, cand.to_dict(), cmp.checks, cmp.needs_datasheet_review,
                          review_notes, reason)
    return {"proposal": pid, "refs": refs, "status": "pending",
            "message": "Propuesta guardada. La persona la aprueba o la rechaza en la pestaña "
                       "Fabricación; hasta entonces la BOM sigue con la pieza original."}


def export_all(board_path: str, boards: int = 5, use_aux_origin: bool = False,
               run_drc: bool = True, runner=None, cli: str | None = None) -> dict:
    """DRC, gerbers, BOM, CPL y stock, y la revisión de todo ello. No sube nada ni hace pedidos."""
    project, fab, opts = current(board_path)
    out = out_dir_for(board_path)
    result: dict = {"fab": fab.id, "out_dir": str(out)}
    if run_drc:
        with tempfile.TemporaryDirectory(prefix="kicad-ai-drc-") as tmp:
            result["drc"] = gerbers.run_drc(board_path, tmp, runner=runner, cli=cli)
        result["drc"].pop("report", None)
    board = read_board(board_path)
    result["gerbers"] = gerbers.export_gerbers(board_path, str(out), board.copper_layers or opts.layers,
                                               fab, use_aux_origin, runner=runner, cli=cli)
    result["assembly"] = asm = bom_and_cpl(board_path, use_aux_origin, check=True)
    try:
        result["stock"] = stock(board_path, boards)
    except Exception as exc:
        result["stock"] = {"error": str(exc)}
    rows, _ = assembly.build_bom(board, fab, project.overrides())
    asm["placement"]["problems"] += review.check_sizes(rows, result["stock"])
    result["file_problems"] = review.check_files(Path(result["gerbers"]["zip"]), Path(asm["files"]["bom"]),
                                                 Path(asm["files"]["cpl"]), board.copper_layers or opts.layers)
    pend = project.pending()
    if pend:
        result["pending_proposals"] = list(pend)
    result["not_done"] = ("No subí archivos ni hice pedidos: eso lo haces tú en la web de la fábrica.")
    return result


def impedance(board_path: str | None, layer: str, width_mm: float, gap_mm: float | None,
              fab_id: str | None = None, opts: FabOptions | None = None) -> dict:
    if board_path:
        _, fab, opts2 = current(board_path)
        opts = opts or opts2
    else:
        fab = load_fab(fab_id or "jlcpcb")
        opts = opts or FabOptions()
    return line_parameters(fab, opts, layer, width_mm, gap_mm)


def width_for(board_path: str | None, layer: str, target: float, gap_mm: float | None,
              fab_id: str | None = None, opts: FabOptions | None = None) -> dict:
    if board_path:
        _, fab, opts2 = current(board_path)
        opts = opts or opts2
    else:
        fab = load_fab(fab_id or "jlcpcb")
        opts = opts or FabOptions()
    return width_for_impedance(fab, opts, layer, target, gap_mm)


__all__ = ["available_fabs"]


def sim_rules_for(board_path: str | None, fab_id: str | None = None,
                  opts: FabOptions | None = None) -> dict:
    """Reglas de la fábrica en el formato de board_fab_rules del simulador."""
    from .simlink import sim_rules
    if board_path and opts is None:
        _, fab, opts = current(board_path)
    else:
        fab = load_fab(fab_id or "jlcpcb")
    return sim_rules(fab, opts or FabOptions())
