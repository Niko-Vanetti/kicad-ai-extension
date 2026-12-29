# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo decidido, en órdenes para el editor de placas (kicad/ai_dock/pcb/ai_pcb_drawer.cpp). Todo en milímetros."""

from __future__ import annotations

import json
import math
import re
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path

from ..fab.pcbfile import _child, _children
from ..route import engine
from ..route.steps import seg_key, via_key
from ..sim.board import Board
from ..sim.stimulus import is_ground
from .copper import Copper, bevel, heavy_grounds, power_vias, stitch
from .model import BOX, Layout
from .place import Plan
from .silk import labels, our_marks, stage_frames, text_box

CORNER = 2.0
BASE_CLASS = {"bus_width": 12, "clearance": 0.2, "diff_pair_gap": 0.2, "diff_pair_width": 0.2, "diff_pair_via_gap": 0.25,
              "line_style": 0, "microvia_diameter": 0.3, "microvia_drill": 0.1, "pcb_color": "rgba(0, 0, 0, 0.000)",
              "schematic_color": "rgba(0, 0, 0, 0.000)", "track_width": 0.25, "via_diameter": 0.6, "via_drill": 0.3, "wire_width": 6}
RULES = {"min_drill": 0.2, "min_via": 0.45, "hole_clearance": 0.19, "hole_to_hole": 0.25, "min_spokes": 1}


def edge(box: BOX, radius: float = CORNER) -> list[dict]:
    """El contorno, con las esquinas redondeadas."""
    x0, y0, x1, y1 = box
    r = min(radius, (x1 - x0) / 4, (y1 - y0) / 4)
    k = r * (1 - math.sqrt(0.5))
    return [{"a": [x0 + r, y0], "b": [x1 - r, y0]}, {"a": [x1 - r, y0], "mid": [x1 - k, y0 + k], "b": [x1, y0 + r]},
            {"a": [x1, y0 + r], "b": [x1, y1 - r]}, {"a": [x1, y1 - r], "mid": [x1 - k, y1 - k], "b": [x1 - r, y1]},
            {"a": [x1 - r, y1], "b": [x0 + r, y1]}, {"a": [x0 + r, y1], "mid": [x0 + k, y1 - k], "b": [x0, y1 - r]},
            {"a": [x0, y1 - r], "b": [x0, y0 + r]}, {"a": [x0, y0 + r], "mid": [x0 + k, y0 + k], "b": [x0 + r, y0]}]


def ground_of(layout: Layout) -> str:
    count: dict[str, int] = {}
    for p in layout.parts.values():
        for q in p.pads:
            if is_ground(q.net):
                count[q.net] = count.get(q.net, 0) + 1
    return max(count, key=count.get, default="")


def zone_nets(layout: Layout) -> set[str]:
    """Las redes con algún vertido (las zonas prohibidas no cuentan)."""
    return {str(net[-1]) for z in _children(layout.tree, "zone") if not _child(z, "keepout") and (net := _child(z, "net_name") or _child(z, "net"))}


def clearance_of(board: Path) -> float:
    """La separación entre cobres que pide el proyecto."""
    try:
        project = json.loads(board.with_suffix(".kicad_pro").read_text(encoding="utf-8"))
        return max(0.15, float(project["net_settings"]["classes"][0]["clearance"]))
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return 0.2


def edge_clearance_of(board: Path) -> float:
    """La separación mínima al borde de la placa que pide el proyecto."""
    try:
        project = json.loads(board.with_suffix(".kicad_pro").read_text(encoding="utf-8"))
        return max(1.0, float(project["board"]["design_settings"]["rules"]["min_copper_edge_clearance"]))
    except (OSError, ValueError, KeyError, TypeError):
        return 1.0


def place_orders(layout: Layout, plan: Plan, copper: Copper, layers: tuple[str, ...] | None = None,
                 fresh: bool = True, clear_copper: bool = True, drop: list[str] = ()) -> list[dict]:
    """fresh: la placa se hace desde cero, con su contorno. Si no, el contorno de la persona se queda.
    drop: lo suelto que sobra: pistas que estorban, nombres de borne de antes."""
    layers = layers or layout.copper_layers()
    ground, o = ground_of(layout), plan.outline
    clear_list = (["copper", "zones"] if clear_copper else []) + (["edge"] if fresh else [])
    shape: dict = {"edge": edge(o)} if fresh else {}
    if clear_list:
        shape = {"clear": clear_list, **shape}
    if drop:
        shape = {"drop": list(drop), **shape}
    out = [{**shape, "rules": RULES, "signal": list(layers), "classes": copper.classes()}]
    for title, refs in plan.blocks.items():
        out.append({"block": title, "move": [{"id": layout.parts[r].id, "x": plan.at[r][0], "y": plan.at[r][1], "rot": plan.at[r][2]}
                                             for r in refs if r in plan.at]})
    if ground and clear_copper:
        out.append(ground_order(layout, copper, o, layers))
    return out


def ground_order(layout: Layout, copper: Copper, o: BOX, layers: tuple[str, ...]) -> dict:
    """El plano de masa. En 4 capas o más va en In1.Cu y se refuerza en las externas."""
    inner = [[o[0] + 0.4, o[1] + 0.4], [o[2] - 0.4, o[1] + 0.4], [o[2] - 0.4, o[3] - 0.4], [o[0] + 0.4, o[3] - 0.4]]
    gnd_layers = ["In1.Cu", "F.Cu", "B.Cu"] if len(layers) >= 4 and "In1.Cu" in layers else list(layers)
    return {"zones": [{"net": ground_of(layout), "layers": gnd_layers, "poly": inner}], "solid": heavy_grounds(layout, copper)}


def project_with(project: dict, copper: Copper) -> dict:
    """El .kicad_pro con las clases de red de esta placa."""
    base = {**BASE_CLASS, "name": "Default", "priority": 2147483647}
    had = ((project.get("net_settings") or {}).get("classes") or [base])[0]
    base = {**base, **had}
    classes, patterns = [base], []
    for k, c in enumerate(copper.classes()):
        classes.append({**base, "name": c["name"], "priority": k, "track_width": c["width"], "via_diameter": c["via"], "via_drill": c["drill"]})
        patterns += [{"netclass": c["name"], "pattern": n} for n in c["nets"]]
    return {**project, "net_settings": {**(project.get("net_settings") or {}), "classes": classes, "meta": {"version": 5},
                                        "netclass_assignments": None, "netclass_patterns": patterns}}


_NOT_DIFF = re.compile(r"(?i)(^|/)(V|VBAT|BAT|PWR|VCC|VDD|VIN|VOUT|STEP|ENC|DIR|EN|PWM)")


def pairs_of(nets) -> list[tuple[str, str]]:
    """Pares diferenciales por su nombre: USB_D+ / USB_D-, CAN_P / CAN_N, D_DP / D_DN, Net-(J1-D+)."""
    nets, out = set(nets), []
    for n in sorted(nets):
        if any(c.isspace() for c in n):
            continue
        wrap = n.endswith(")") and n.startswith("Net-(")
        core = n[:-1] if wrap else n
        tail = ")" if wrap else ""
        for a, b in (("+", "-"), ("_P", "_N"), ("DP", "DN"), ("_DP", "_DM"), ("CANH", "CANL")):
            if not core.endswith(a):
                continue
            mate = core[: -len(a)] + b + tail
            if mate not in nets:
                continue
            if a in ("+", "_P") and _NOT_DIFF.search(core[: -len(a)].rsplit("-", 1)[-1] if wrap else core[: -len(a)]):
                continue
            out.append((n, mate))
            break
    return out


def route(board: Path, copper: Copper, seconds: int = 40, threads: int = 4, keep: bool = False, tries: int = 3) -> tuple[Board, int]:
    """Rutea una copia de la placa. Devuelve cómo queda y cuántas conexiones no salieron (con varios hilos cada vez sale
    algo distinto, así que si falta alguna se vuelve a intentar y se queda la mejor)."""
    script, python = engine.ensure_router(), engine.find_pcb_python()
    with tempfile.TemporaryDirectory(prefix="kicad-ai-placa-") as folder:
        copy = Path(folder) / board.name
        pro = board.with_suffix(".kicad_pro")
        try:
            project = json.loads(pro.read_text(encoding="utf-8")) if pro.is_file() else {}
        except (OSError, ValueError):
            project = {}
        try:
            pair_gap = float(project["net_settings"]["classes"][0]["diff_pair_gap"])
        except (KeyError, IndexError, TypeError, ValueError):
            pair_gap = 0.2
        try:
            clearance = max(float(c["clearance"]) for c in project["net_settings"]["classes"])
        except (KeyError, TypeError, ValueError):
            clearance = BASE_CLASS["clearance"]
        layout = Layout.read(board.read_text(encoding="utf-8"))
        pairs = pairs_of(n for p in layout.parts.values() for n in p.nets())
        # Si la persona unió una red solo con su plano, así se queda: no se llena de pistas.
        planes = keep and bool(zone_nets(layout) - {t.net for t in layout.tracks() if t.a != t.b})
        listing = Path(folder) / "pares.txt"
        listing.write_text("".join(f"pair {a} {b} gap={pair_gap:g}\n" for a, b in pairs), encoding="utf-8")
        copy.with_suffix(".kicad_pro").write_text(json.dumps(project_with(project, copper)), encoding="utf-8")
        cmd = [python, str(script), str(copy), "--keep-existing" if keep else "--clear",
               *(["--zones-as-planes"] if planes else []), "--no-refill", "--threads", str(threads),
               "--max-time", str(seconds), "--", f"--router.autorouter.max_threads={threads}", *([f"--pairs={listing}"] if pairs else [])]
        best = None
        for _ in range(1 if keep else tries):       # con lo demás fijo, repetir da lo mismo
            shutil.copyfile(board, copy)
            done = engine.run(cmd, seconds + 120)
            if done.returncode not in (0, 1):
                raise RuntimeError("El enrutador falló: " + (done.stderr or done.stdout).strip()[-400:])
            found = re.findall(r"\((\d+) unrouted", done.stdout + done.stderr)
            left = int(found[-1]) if found else (1 if done.returncode else 0)
            if best is None or left < best[1]:
                best = Board.from_pcb_file(str(copy)), left
            if not left:
                break
        bevel(best[0], clearance, Board.from_pcb_file(str(board)) if keep else None, layout)
        return best


def copper_orders(routed: Board, had: Board | None = None) -> list[dict]:
    """Las pistas y vías, red a red: primero la potencia, que es lo que manda. had: lo que ya está en la placa y no se repite."""
    nets: dict[str, dict] = {}
    old = {seg_key(s) for s in had.segs} | {via_key(v) for v in had.vias} if had else set()
    for s in routed.segs:
        if seg_key(s) in old:
            continue
        seg = {"net": s.net, "layer": s.layer, "a": list(s.a), "b": list(s.b), "width": round(s.width_mm, 4)}
        if s.mid is not None:
            seg["mid"] = list(s.mid)
        nets.setdefault(s.net, {"tracks": [], "vias": []})["tracks"].append(seg)
    for v in routed.vias:
        if via_key(v) in old:
            continue
        nets.setdefault(v.net, {"tracks": [], "vias": []})["vias"].append(
            {"net": v.net, "x": v.x, "y": v.y, "size": v.size_mm, "drill": v.drill_mm})
    return [{"net": n, **nets[n]} for n in sorted(nets, key=lambda n: (-max((t["width"] for t in nets[n]["tracks"]), default=0), n))]


def finish_orders(layout: Layout, routed: Board, copper: Copper, outline: BOX | None, clearance: float = 0.2,
                  edge_clearance: float = 1.0, only: set[str] | None = None, had: Board | None = None,
                  stages: dict[str, list[str]] | None = None) -> list[dict]:
    """Vertidos de potencia, vías de masa y serigrafía. `layout` ya tiene las piezas en su sitio. stages: las piezas de cada etapa,
    para dibujarle su cuadro.
    only: las piezas nuevas de una placa que ya estaba hecha; lo de las demás no se toca, ni las vías de had."""
    if outline is None:
        raise ValueError("La placa no tiene contorno (Edge.Cuts).")
    out = []
    poly = layout.edge_polygon()
    gap = clearance + 0.05
    if only is not None:
        mine = {n for r in only for n in layout.parts[r].nets()}
        copper = replace(copper, pours={n: w for n, w in copper.pours.items() if n in mine})
    pours = [{"net": n, "layers": ["F.Cu", "B.Cu"], "width": w, "clearance": gap, "priority": 2 + k, "solid": True}
             for k, (n, w) in enumerate(sorted(copper.pours.items(), key=lambda p: p[1]))]
    extra = power_vias(layout, routed, copper, outline, gap, edge_clearance=edge_clearance, poly=poly, had=had)
    if pours:
        out.append({"vias": extra, "zones": pours})
    at = {r: (p.x, p.y, p.rot) for r, p in layout.parts.items()}
    old, boxed = our_marks(layout)
    if only is not None and not boxed:
        stages = None                       # a una placa sin cuadros no se le ponen por añadir una pieza
    if old and only is None:
        out.append({"drop": old})           # en su propia orden: lo que sigue ya no lo encuentra
    holes = [(v.x, v.y, v.size_mm) for v in routed.vias] + [(v["x"], v["y"], v["size"]) for v in extra]
    lines, titles, taken = stage_frames(layout, stages, outline, holes) if stages and only is None else ([], [], [])
    # Las letras eligen sitio antes que las vías de masa, que pueden ir en cualquier otro.
    lost: list[str] = []
    refs, names = labels(layout, at, outline, holes, only=only, taken=taken, missing=lost)
    if lost and lines:                      # antes un cuadro cortado que una pieza sin nombre
        by = {r for refs_of in stages.values() if set(lost) & set(refs_of) for r in refs_of}
        lines, titles, taken = stage_frames(layout, stages, outline, holes, by)
        refs, names = labels(layout, at, outline, holes, only=only, taken=taken)
    ink = taken + [text_box(n.get("text") or n["ref"], n["size"], n["x"], n["y"], n["rot"]) for n in refs + names]
    ground = ground_of(layout)
    vias = stitch(layout, routed, outline, ground, gap, taken=extra, edge_clearance=edge_clearance, poly=poly, only=only, ink=ink,
                  pours=copper.pours) if ground else []
    if vias:
        out.append({"vias": vias})
    missing: list[str] = []
    dots: list[dict] = []
    refs, names = labels(layout, at, outline, holes + [(v["x"], v["y"], v["size"]) for v in vias], missing=missing, only=only, taken=taken, dots=dots)
    silk_order: dict = {"refs": [{**{k: v for k, v in r.items() if k != "ref"}, "id": layout.parts[r["ref"]].id} for r in refs],
                        "texts": names + titles, "silk": lines + dots}
    if missing:
        silk_order["sin_referencia"] = missing
    out.append(silk_order)
    out.append({"fill": True})
    return out
