"""Lo que muestra la pestaña Módulos del panel de abajo de KiCad AI.

El panel en C++ solo dibuja; todo pasa por aquí con órdenes del puente
(kicad_ai/panel_bridge.py, orden "modules"). Un módulo es una placa ya hecha
(ESC, BEC, GPS...) que se acopla a la nuestra con conectores o tornillos. La IA
lo describe a partir de su datasheet y lo añade al esquema como hoja propia
(herramientas del agente en tools.py); de eso queda un registro por módulo en
<proyecto>/kicad-ai/modulos/.

Aquí se lee ese registro y la placa guardada para decir en qué paso está cada
módulo (falta pasarlo a la PCB, falta colocarlo, colocado y encajando, o se
movió algo), cómo encaja con las tolerancias de la fábrica, qué señales tiene y
qué datos del datasheet faltan para simularlo. Colocarlo en la placa necesita
hablar con el KiCad abierto por su API; la última colocación se guarda junto al
registro para poder comprobar después, sobre el archivo, que nada se movió.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

from . import sexpr
from .geometry import Placement, placement_for_center, rotate
from .schematic import FIELD_MODULE, FIELD_PART, load_records, records_dir
from .sim import models_for_record
from .spec import parse_spec

SIDES = [("top", "Encima de la placa"), ("bottom", "Debajo de la placa")]
ROTATIONS = [0, 90, 180, 270]
KIND_TEXT = {"connector": "Conector", "hole": "Agujero"}
ROLE_TEXT = {"gnd": "tierra", "power_in": "entrada de alimentación",
             "power_out": "salida de alimentación", "digital_in": "entrada digital",
             "digital_out": "salida digital", "analog_in": "entrada analógica",
             "analog_out": "salida analógica", "bidir": "bidireccional", "nc": "sin conectar"}
TOLERANCE_MM = 0.01


# ---- dónde está el proyecto -------------------------------------------------

def project_dir(board_path: str = "", schematic_path: str = "", project: str = "") -> Path:
    for p in (project, board_path, schematic_path):
        if p:
            path = Path(p)
            return path if path.is_dir() else path.parent
    raise ValueError("No hay proyecto abierto: guarda el proyecto para ver sus módulos.")


def _board_file(proj: Path, board_path: str) -> Path | None:
    if board_path and Path(board_path).is_file():
        return Path(board_path)
    pros = sorted(proj.glob("*.kicad_pro"))
    if pros:
        pcb = pros[0].with_suffix(".kicad_pcb")
        if pcb.is_file():
            return pcb
    return None


def _place_path(proj: Path, instance: str) -> Path:
    # en su propia carpeta: load_records lee todos los .json de records_dir
    return records_dir(proj) / "colocacion" / f"{instance.replace('@', '_')}.json"


def _load_place(proj: Path, instance: str) -> dict | None:
    path = _place_path(proj, instance)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not all(k in data for k in ("x", "y", "rotation", "side")):
        return None
    data.setdefault("at", 0.0)
    return data


def save_place(proj: Path, instance: str, x: float, y: float, rotation: float,
               side: str) -> None:
    """Guarda la última colocación: con ella se comprueba sobre el archivo que
    nada se movió después. La usan la pestaña y la herramienta del agente."""
    import time
    data = {"x": float(x), "y": float(y), "rotation": float(rotation), "side": side,
            "at": time.time()}
    path = _place_path(Path(proj), instance)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---- lo que hay en la placa guardada ---------------------------------------

def _num(node, i=1, default=0.0) -> float:
    try:
        return float(node[i])
    except (TypeError, IndexError, ValueError):
        return default


def read_board(path: Path | None) -> dict[str, Any]:
    """Footprints de módulos (por campo KAI.Module), grupos y borde de la placa."""
    out: dict[str, Any] = {"modules": {}, "groups": [], "outline": None, "path": None,
                           "mtime": None}
    if path is None:
        return out
    out["path"] = str(path)
    out["mtime"] = path.stat().st_mtime
    tree = sexpr.parse(sexpr.without_fill(path.read_text(encoding="utf-8")))
    for f in sexpr.children(tree, "footprint"):
        module = sexpr.prop(f, FIELD_MODULE)
        part = sexpr.prop(f, FIELD_PART)
        if not module or not part:
            continue
        at = sexpr.child(f, "at") or []
        fx, fy, fa = _num(at, 1), _num(at, 2), _num(at, 3)
        pads: dict[str, tuple[float, float]] = {}
        for pd in sexpr.children(f, "pad"):
            pat = sexpr.child(pd, "at") or []
            dx, dy = rotate((_num(pat, 1), _num(pat, 2)), fa)
            num = str(pd[1]) if len(pd) > 1 else ""
            pads.setdefault(num, (round(fx + dx, 4), round(fy + dy, 4)))
        out["modules"].setdefault(module, {})[part] = {
            "ref": sexpr.prop(f, "Reference") or "?", "x": fx, "y": fy, "angle": fa,
            "layer": sexpr.value(f, "layer", "F.Cu"), "pads": pads}
    for g in sexpr.children(tree, "group"):
        if len(g) > 1 and isinstance(g[1], str):
            out["groups"].append(g[1])
    xs, ys = [], []
    for kind in ("gr_line", "gr_rect", "gr_arc", "gr_poly", "gr_circle"):
        for g in sexpr.children(tree, kind):
            if sexpr.value(g, "layer") != "Edge.Cuts":
                continue
            for k in ("start", "end", "mid", "center"):
                q = sexpr.child(g, k)
                if q:
                    xs.append(_num(q, 1))
                    ys.append(_num(q, 2))
            pts = sexpr.child(g, "pts")
            for xy in sexpr.children(pts, "xy") if pts else []:
                xs.append(_num(xy, 1))
                ys.append(_num(xy, 2))
    if xs:
        out["outline"] = [min(xs), min(ys), max(xs), max(ys)]
    return out


def _targets(spec, placement: Placement) -> dict[str, dict[str, tuple[float, float]]]:
    t = {}
    for c in spec.connectors:
        t[c.id] = {p.number: placement.to_board((p.x, p.y)) for p in c.pins}
    for h in spec.holes:
        t[h.id] = {"": placement.to_board((h.x, h.y))}
    return t


def verify_on_file(record: dict, spec, on_board: dict, place: dict) -> dict[str, dict]:
    """Mide, en la placa guardada, cada pad contra el pin del módulo con la
    última colocación. Lo mismo que hace la colocación en vivo, pero sobre el
    archivo: sirve para ver si alguien movió un zócalo o un agujero después."""
    placement = placement_for_center(spec, place["x"], place["y"], place["rotation"],
                                     place["side"])
    targets = _targets(spec, placement)
    out: dict[str, dict] = {}
    for part in record["plan"]["parts"]:
        key = part["key"]
        fp = on_board.get(key)
        if fp is None:
            out[key] = {"ok": False, "why": "no está en la placa"}
            continue
        if part["kind"] == "connector" and not part["aligned"]:
            out[key] = {"ok": True, "why": "va por cable"}
            continue
        worst = 0.0
        if part["kind"] == "hole":
            hx, hy = targets[key][""]
            worst = math.hypot(fp["x"] - hx, fp["y"] - hy)
        else:
            for pad, pin in part["pad_pin"].items():
                if pad not in fp["pads"]:
                    worst = math.inf
                    break
                tx, ty = targets[key][pin]
                px, py = fp["pads"][pad]
                worst = max(worst, math.hypot(px - tx, py - ty))
        out[key] = {"ok": worst <= TOLERANCE_MM,
                    "worst_mm": None if math.isinf(worst) else round(worst, 3)}
    return out


# ---- textos -----------------------------------------------------------------

def _mm(v: float, digits: int = 2) -> str:
    text = f"{v:.{digits}f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") + " mm"


def _state(record: dict, on_board: dict, place: dict | None, verify: dict | None,
           grouped: bool, board_mtime: float | None) -> tuple[str, str]:
    keys = [p["key"] for p in record["plan"]["parts"]]
    if any(k not in on_board for k in keys):
        return "missing", "Falta pasarlo a la PCB"
    if place is not None and board_mtime is not None and board_mtime < place.get("at", 0):
        return "unsaved", "Colocado; falta guardar la placa"
    if not grouped:
        return "unplaced", "Falta colocarlo"
    if place is None or verify is None:
        return "placed", "Colocado"
    if all(v["ok"] for v in verify.values()):
        return "placed", "Encaja"
    return "moved", "Se movió algo"


def _part_check(part: dict) -> tuple[str, str]:
    """Texto de cómo encaja la pieza y su tono: ok, warn o bad."""
    checks = part.get("checks") or {}
    if not part.get("footprint_found", True):
        return "No encuentro su footprint en tus bibliotecas", "bad"
    if part["kind"] == "connector" and not part["aligned"]:
        return "Va por cable: se deja junto al borde del módulo", "ok"
    if part["kind"] == "hole":
        screw = checks.get("screw") or {}
        name = checks.get("screw_name", "")
        if checks.get("board_drill"):
            fit = checks.get("screw_with_board_drill") or {}
            return (f"Tornillo {name}: agrando el agujero a {_mm(checks['board_drill'])} y "
                    f"queda con {_mm(fit.get('margin_mm', 0), 3)} de juego en el peor caso", "ok")
        if screw.get("ok") is False:
            return f"Tornillo {name}: no entra en el peor caso", "bad"
        if screw:
            return (f"Tornillo {name}: {_mm(screw.get('margin_mm', 0), 3)} de juego "
                    "en el peor caso", "ok")
        return "Agujero de montaje", "ok"
    lines, tone = [], "ok"
    drill = checks.get("drill")
    if drill and drill.get("ok") is False:
        lines.append(f"La fábrica no taladra {_mm(drill['drill_mm'])}")
        tone = "bad"
    al = checks.get("alignment")
    if al:
        if al.get("ok") is True:
            lines.append(f"Alineación: {_mm(al['margin_mm'], 3)} de margen en el peor caso")
        elif al.get("ok") is False:
            lines.append(f"Alineación: se pasa {_mm(abs(al['margin_mm']), 3)} en el peor caso")
            tone = "bad"
        else:
            lines.append(f"Puede desalinearse {_mm(al['worst_shift_mm'], 3)}; falta "
                         + " y ".join(al.get("missing") or ["el juego de acople"]))
            tone = "warn" if tone == "ok" else tone
    return ("; ".join(lines) or "Va debajo del pin del módulo"), tone


def _missing_data(record: dict, models: list[dict]) -> list[str]:
    seen: dict[str, None] = {}
    for part in record["plan"]["parts"]:
        checks = part.get("checks") or {}
        for c in (checks.get("alignment"), checks.get("screw")):
            for m in (c or {}).get("missing") or []:
                seen.setdefault(f"{part['key']}: {m}", None)
    for m in models:
        for miss in m.get("missing") or []:
            seen.setdefault(f"Simulación de {m['ref'] or m['part']}: {miss}", None)
    return list(seen)


def _signals(spec, record: dict) -> list[dict]:
    connected = record["sheet"].get("connected") or {}
    pins = record["sheet"].get("pins") or []
    rows = []
    for name in spec.used_signals():
        info = spec.signals.get(name, {})
        role = info.get("role", "")
        if role == "gnd":
            where, tone = "Tierra común", "ok"
        elif name in connected:
            where, tone = f"Unida a {connected[name]}", "ok"
        elif name in pins:
            where, tone = "Sin unir en la hoja padre", "warn"
        else:
            where, tone = "Sin unir", "warn"
        rows.append({"name": name, "role": ROLE_TEXT.get(role, role), "where": where,
                     "tone": tone})
    return rows


def _can_place(editor: str) -> dict:
    if editor != "pcbnew":
        return {"ok": False, "why": "Para colocarlo abre el editor de PCB."}
    if not os.environ.get("KICAD_API_SOCKET"):
        return {"ok": False, "why": "Para colocarlo necesito el servidor de API de KiCad: "
                                    "actívalo en Preferencias > Plugins > Habilitar "
                                    "servidor de API."}
    try:
        import kipy  # noqa: F401
    except ImportError:
        return {"ok": False, "why": "Para colocarlo falta el paquete kicad-python en el "
                                    "motor de KiCad AI (está en requirements.txt)."}
    return {"ok": True, "why": ""}


def _default_place(spec, board: dict) -> dict:
    x1, y1, x2, y2 = board["outline"] or (0.0, 0.0, 0.0, 0.0)
    return {"x": round((x1 + x2) / 2, 2), "y": round((y1 + y2) / 2, 2), "rotation": 0,
            "side": "top"}


def _module_row(rec: dict, board: dict, proj: Path) -> tuple[dict, Any, dict, dict | None,
                                                             dict | None]:
    spec, errors, _ = parse_spec(rec["spec"])
    instance = rec["sheet"]["instance"]
    on_board = board["modules"].get(instance, {})
    place = _load_place(proj, instance)
    verify = None
    stale = place is not None and board["mtime"] is not None and board["mtime"] < place["at"]
    if spec is not None and place is not None and on_board and not stale:
        verify = verify_on_file(rec, spec, on_board, place)
    grouped = spec is not None and f"Módulo {spec.name} (KiCad AI)" in board["groups"]
    state, text = _state(rec, on_board, place, verify, grouped, board["mtime"])
    refs = [rec["sheet"]["refs"].get(p["key"], p["key"]) for p in rec["plan"]["parts"]]
    name = spec.name if spec else rec.get("id", instance)
    row = {"instance": instance, "name": name, "refs": ", ".join(refs), "state": state,
           "state_text": text, "errors": errors}
    return row, spec, on_board, place, verify


def overview(board_path: str = "", schematic_path: str = "", editor: str = "pcbnew",
             instance: str | None = None, project: str = "") -> dict:
    proj = project_dir(board_path, schematic_path, project)
    records = load_records(proj)
    board_file = _board_file(proj, board_path)
    board = read_board(board_file)
    rows, detail = [], None
    chosen = instance if any(r["sheet"]["instance"] == instance for r in records) else None
    if chosen is None and records:
        chosen = records[0]["sheet"]["instance"]
    for rec in records:
        row, spec, on_board, place, verify = _module_row(rec, board, proj)
        rows.append(row)
        if row["instance"] == chosen:
            detail = _detail(rec, spec, row, on_board, place, verify, board)
    center = None
    if board["outline"]:
        x1, y1, x2, y2 = board["outline"]
        center = {"x": round((x1 + x2) / 2, 2), "y": round((y1 + y2) / 2, 2)}
    return {"project": proj.name, "project_dir": str(proj), "editor": editor,
            "board_file": board["path"], "board_center": center, "modules": rows,
            "selected": chosen,
            "detail": detail, "can_place": _can_place(editor),
            "sides": [{"id": k, "label": v} for k, v in SIDES], "rotations": ROTATIONS}


def _detail(rec: dict, spec, row: dict, on_board: dict, place: dict | None,
            verify: dict | None, board: dict) -> dict:
    out: dict[str, Any] = {"instance": row["instance"], "name": row["name"],
                           "state": row["state"], "state_text": row["state_text"]}
    if spec is None:
        out["problems"] = ["La descripción guardada del módulo tiene errores: "
                           + "; ".join(row["errors"])]
        return out
    x1, y1, x2, y2 = spec.bbox()
    sub = [f"{spec.manufacturer} {spec.mpn}".strip(), f"{_mm(x2 - x1, 1)} × {_mm(y2 - y1, 1)}"]
    if spec.height_top:
        sub.append(f"{_mm(spec.height_top, 1)} de alto")
    out["subtitle"] = " · ".join(s for s in sub if s)
    rev = (spec.datasheet or {}).get("revision")
    out["datasheet"] = f"Datos del datasheet, revisión {rev}" if rev else "Datos del datasheet"
    parts = []
    for part in rec["plan"]["parts"]:
        text, tone = _part_check(part)
        fp = on_board.get(part["key"])
        v = (verify or {}).get(part["key"])
        if fp is None:
            aside, atone = "No está en la PCB", "warn"
        elif v is None:
            aside, atone = "En la PCB", "muted"
        elif v.get("why") == "va por cable":
            aside, atone = "Por cable", "muted"
        elif v["ok"]:
            aside, atone = "Encaja", "ok"
        elif v.get("worst_mm") is None:
            aside, atone = "Le faltan pads", "bad"
        else:
            aside, atone = f"Movido {_mm(v['worst_mm'], 2)}", "bad"
        ref = rec["sheet"]["refs"].get(part["key"], part["key"])
        lib = part["footprint"].split(":", 1)[-1]
        parts.append({"key": part["key"], "ref": ref,
                      "title": f"{ref} · {KIND_TEXT.get(part['kind'], part['kind'])} "
                               f"{part['key']}",
                      "footprint": lib, "check": text, "tone": tone, "aside": aside,
                      "aside_tone": atone})
    out["parts"] = parts
    out["problems"] = list(rec["plan"].get("problems") or [])
    out["notes"] = list(rec["plan"].get("notes") or [])
    try:
        models = models_for_record(rec)
    except ValueError:
        models = []
    out["models"] = [{"ref": m["ref"] or m["part"], "name": m["name"],
                      "missing": m["missing"]} for m in models]
    out["missing"] = _missing_data(rec, models)
    out["signals"] = _signals(spec, rec)
    out["place"] = place or _default_place(spec, board)
    out["placed_before"] = place is not None
    return out


def place(board_path: str, schematic_path: str, editor: str, instance: str, x: float,
          y: float, rotation: float = 0.0, side: str = "top", project: str = "",
          board=None) -> dict:
    """Coloca el módulo en la PCB abierta en KiCad (un solo paso de deshacer)."""
    from . import fab as fabmod
    from .pcb import PcbError, place_module
    proj = project_dir(board_path, schematic_path, project)
    if board is None:
        can = _can_place(editor)
        if not can["ok"]:
            raise RuntimeError(can["why"])
    rec = next((r for r in load_records(proj) if r["sheet"]["instance"] == instance), None)
    if rec is None:
        raise ValueError(f"No encuentro el módulo {instance} en este proyecto.")
    if side not in ("top", "bottom"):
        raise ValueError("La cara debe ser encima o debajo de la placa.")
    if board is None:
        from ..kicad_bridge import KiCadBridge
        board = KiCadBridge()._board()
    try:
        res = place_module(board, rec, float(x), float(y), float(rotation), side, proj,
                           fab=fabmod.get_profile(rec["plan"].get("fab")))
    except PcbError as exc:
        raise RuntimeError(str(exc)) from exc
    save_place(proj, instance, x, y, rotation, side)
    bad = [k for k, v in res.verify.items() if not v.get("ok")]
    if bad:
        text = "Lo coloqué, pero no encajan: " + ", ".join(bad) + ". Usa Deshacer si no te sirve."
    else:
        text = ("Lo coloqué y cada pad quedó debajo de su pin. Se deshace con Ctrl+Z dos veces "
                "(grupo y colocación). "
                "Guarda la placa para que la revisión lo vea.")
    out = overview(board_path, schematic_path, editor, instance, project)
    detail = out.get("detail") or {}
    for row in detail.get("parts") or []:
        v = res.verify.get(row["key"]) or {}
        if v.get("why") == "va por cable":
            row["aside"], row["aside_tone"] = "Por cable", "muted"
        elif v.get("ok"):
            row["aside"], row["aside_tone"] = "Encaja", "ok"
        elif "worst_mm" in v:
            row["aside"], row["aside_tone"] = f"Desviado {_mm(v['worst_mm'], 3)}", "bad"
    return {"ok": not bad, "text": text, "warnings": res.warnings, "verify": res.verify,
            "model3d": res.model3d, **out}
