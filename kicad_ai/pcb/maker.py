# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hace la placa abierta en el editor, a la vista: trae las piezas, las coloca, la rutea y la acaba.

Lo que ya estaba puesto dentro del contorno se respeta; lo nuevo se coloca alrededor."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from ..draw.link import EditorError, EditorLink, EditorStopped
from . import huellas, orders
from .copper import copper_for
from .model import BOX, Layout, leaf
from .place import Plan, groups_of, plan_board, slot_in

EDITOR = "pcbnew"
PAUSE_BLOCK, PAUSE_NET = 0.35, 0.06     # s, para que se vea cómo se hace
STAGES = ("piezas", "colocar", "rutear", "acabar")
SLOW = 180.0


class Maker:
    def __init__(self, link: EditorLink, pause: float = 1.0) -> None:
        self.link, self.pause = link, pause
        self.steps: list[tuple[str, int]] = []      # lo hecho, por etapas, para poder deshacerlo

    def do(self, op: str, timeout: float = 60.0, **args) -> dict:
        return self.link.do(op, timeout, editor=EDITOR, **args)

    def _apply(self, stage: str, order: dict) -> None:
        done = self.do("apply", SLOW, what=str(order.pop("what", stage)), **order).get("steps", 0)
        if self.steps and self.steps[-1][0] == stage:
            self.steps[-1] = stage, self.steps[-1][1] + done
        else:
            self.steps.append((stage, done))

    # ---- leer
    def copy(self, folder: str) -> Path:
        out = self.do("snapshot", dir=folder)
        source, copy = Path(out["source"]), Path(out["path"])
        for ext in (".kicad_pro", ".kicad_dru"):
            if source.with_suffix(ext).is_file():
                copy.with_suffix(ext).write_bytes(source.with_suffix(ext).read_bytes())
        if out.get("design"):
            _keep_design(copy.with_suffix(".kicad_pro"), out["design"])
        self.source = source
        return copy

    def read(self) -> Layout:
        with tempfile.TemporaryDirectory(prefix="kicad-ai-placa-") as folder:
            return Layout.read(self.copy(folder).read_text(encoding="utf-8"))

    def frames(self, layout: Layout) -> dict[str, list[str]]:
        """Los marcos del esquema, si todo está en una hoja: cada uno es un bloque de la placa."""
        if len({p.sheet.strip("/") for p in layout.parts.values()} - {""}) > 1:
            return {}
        try:
            from ..draw.tree import titles_of
            return titles_of(self.link.do("state"))
        except EditorStopped:
            raise
        except EditorError:
            return {}

    def rules(self) -> list[dict]:
        """Lo que el datasheet de cada pieza pide cerca."""
        try:
            from ..layout.rules import load_rules
            return load_rules(self.source)
        except (OSError, ValueError):
            return []

    # ---- etapas
    def bring(self) -> dict:
        """Las piezas y conexiones del esquema. A una pieza corriente sin huella se le pone la habitual y se dice."""
        self.link.progress("Trayendo las piezas del esquema")
        lost = self.do("sync", dry=True)["missing"]
        given = {m["ref"]: f for m in lost if (f := huellas.pick(m["lib"], m["value"], m["pins"]))}
        left = [m for m in lost if m["ref"] not in given]
        if left:
            return {"faltan_huellas": left}
        out = self.do("sync", SLOW, footprints=given)
        self.steps.append(("piezas", out.get("steps", 0)))
        return {"nuevas": out.get("added", []), "huellas_supuestas": given, "avisos": out.get("notes", [])}

    def place(self, layout: Layout, copper, keep: list[str], size: list[float] | None, again: bool,
              blocks: dict[str, list[str]] | None) -> Plan:
        outline = layout.outline
        parts = layout.parts
        inside = {r for r, p in parts.items() if outline and outline[0] - 3 <= p.x <= outline[2] + 3 and outline[1] - 3 <= p.y <= outline[3] + 3}
        lying = _piled(layout)          # recién traídas: unas encima de otras, aunque caigan dentro
        stay = {r for r in keep if r in parts} | {r for r, p in parts.items() if p.locked}
        if not again:
            stay |= inside - lying
        new = [r for r in parts if r not in stay]
        if not new:
            return Plan({}, outline, {})
        named = blocks or self.frames(layout)
        rules = self.rules()
        known = outline if outline and (stay or not size) else None
        if size and not stay:
            known = (148.5 - size[0] / 2, 105 - size[1] / 2, 148.5 + size[0] / 2, 105 + size[1] / 2)
        if stay and not known:
            xs = [parts[r] for r in stay]
            known = (min(p.x for p in xs) - 30, min(p.y for p in xs) - 30, max(p.x for p in xs) + 30, max(p.y for p in xs) + 30)
        fresh = not stay
        if stay and len(new) <= 15:
            self.link.progress("Buscando sitio a las piezas nuevas")
            plan = slot_in(layout, stay, known, rules)
        else:
            plan = plan_board(layout, named, rules, say=self.link.progress, keep=stay, size=known)
        self.do("view", **_box(plan.outline))
        for order in orders.place_orders(layout, plan, copper, fresh=fresh or not outline):
            title = order.get("block")
            if title:
                self.link.progress(f"Colocando {title}")
                order["what"] = f"colocar {title}"
            order.pop("block", None)
            self._apply("colocar", order)
            time.sleep(PAUSE_BLOCK * self.pause)
        return plan

    def route(self, copper) -> int:
        self.link.progress("Buscando el camino de las pistas")
        with tempfile.TemporaryDirectory(prefix="kicad-ai-placa-") as folder:
            board = self.copy(folder)
            layout = Layout.read(board.read_text(encoding="utf-8"))
            routed, left = orders.route(board, copper)
        self._apply("rutear", {"clear": ["copper"], "what": "quitar pistas"})
        for order in orders.copper_orders(routed):
            name = leaf(order.pop("net")) or "red"
            self.link.progress(f"Trazando {name}")
            self._apply("rutear", {**order, "what": f"trazar {name}"})
            time.sleep(PAUSE_NET * self.pause)
        self.routed, self.layout = routed, layout
        return left

    def finish(self, copper) -> None:
        self.link.progress("Rellenando el cobre y poniendo los nombres")
        outline = self.layout.outline
        for order in orders.finish_orders(self.layout, self.routed, copper, outline, orders.clearance_of(self.source)):
            order["what"] = "acabar la placa"
            self._apply("acabar", order)
            time.sleep(PAUSE_BLOCK * self.pause)

    def make(self, stages=STAGES, blocks=None, amps=None, size=None, keep=(), again=False) -> dict:
        self.steps = []
        out: dict = {}
        try:
            if "piezas" in stages:
                out.update(self.bring())
                if out.get("faltan_huellas"):
                    out["next"] = ("Ponles footprint en el esquema con sch_draw (set) y repite. Si es un integrado, la "
                                   "huella sale de su datasheet; si no existe, la haces con part_make.")
                    return out
            layout = self.read()
            if not layout.parts:
                raise EditorError("La placa no tiene piezas: dibuja antes el esquema.")
            copper = copper_for(layout, amps)
            if "colocar" in stages:
                plan = self.place(layout, copper, list(keep), size, again, blocks)
                out["bloques"] = plan.blocks
                if not plan.clear:
                    out["no_cabe"] = "No todo cabe sin tocarse en ese contorno: agranda la placa (size) o quita piezas."
            if "rutear" in stages:
                out["sin_unir"] = self.route(copper)
                if "acabar" in stages:
                    self.finish(copper)
            out["corrientes_supuestas_A"] = {leaf(n): round(copper.amps[n], 2) for n in sorted(copper.guessed)}
            out["anchos_mm"] = {leaf(n): copper.pours.get(n, w) for n, w in copper.widths.items()}
        finally:
            self.do("finish")
        out.update(self.check(picture=True))
        return out

    def move(self, moves: list[dict]) -> dict:
        parts = self.read().parts
        out = []
        for m in moves:
            p = parts.get(str(m.get("ref")))
            if p is None:
                raise EditorError(f"En la placa no está {m.get('ref')}.")
            if p.locked:
                raise EditorError(f"{p.ref} está bloqueada por la persona: no se mueve.")
            out.append({"id": p.id, "x": m.get("x", p.x), "y": m.get("y", p.y), "rot": m.get("rot", p.rot)})
        try:
            self._apply("mover", {"move": out, "what": "mover " + ", ".join(str(m["ref"]) for m in moves[:4])})
        finally:
            self.do("finish")
        return {"movidas": [m["ref"] for m in moves], "next": "Las pistas no siguen a la pieza: rutea otra vez."}

    def undo(self, stage: str = "") -> int:
        """Deshace lo último que se hizo, entero, o desde una etapa: «rutear» quita pistas, relleno y letras."""
        if not self.steps:
            return self._undo(1)
        if stage and not any(name == stage for name, _ in self.steps):
            return 0
        count = 0
        while self.steps:
            name, n = self.steps.pop()
            count += n
            if stage and name == stage:
                break
        return self._undo(count)

    def _undo(self, steps: int) -> int:
        try:
            return self.do("undo", SLOW, steps=steps).get("undone", 0)
        finally:
            self.do("finish")

    def check(self, picture: bool = False) -> dict:
        self.link.progress("Pasando el DRC")
        with tempfile.TemporaryDirectory(prefix="kicad-ai-placa-") as folder:
            board = self.copy(folder)
            from ..fab.gerbers import run_drc
            drc = run_drc(str(board), folder)
            out = {"errores": drc["errors"], "abiertas": drc["unconnected"], "por_tipo": drc["by_type"],
                   "primeros": [v for v in drc["first"] if v["severity"] == "error"][:10]}
            layout = Layout.read(board.read_text(encoding="utf-8"))
            if o := layout.outline:
                out["placa_mm"] = [round(o[2] - o[0], 1), round(o[3] - o[1], 1)]
            if picture and (image := picture_of(board, Path(folder))):
                out["_images"] = [image]
        return out

    def look(self) -> dict:
        state = self.do("state")
        layout = self.read()
        o = layout.outline
        lying = _piled(layout)
        out = {"archivo": Path(state["file"]).name, "piezas": len(layout.parts), "tramos": state["tracks"], "zonas": state["zones"],
               "sin_unir": state["unconnected"], "placa_mm": [round(o[2] - o[0], 1), round(o[3] - o[1], 1)] if o else None,
               "bloques": groups_of(layout, self.frames(layout)),
               "sin_colocar": sorted(r for r, p in layout.parts.items() if r in lying or not o or not (o[0] - 3 <= p.x <= o[2] + 3 and o[1] - 3 <= p.y <= o[3] + 3)),
               "en": {r: [round(p.x, 2), round(p.y, 2), p.rot] for r, p in layout.parts.items()}}
        copper = copper_for(layout)
        out["corrientes_supuestas_A"] = {leaf(n): round(a, 2) for n, a in copper.amps.items()}
        try:
            out["faltan_del_esquema"] = [m["ref"] for m in self.do("sync", dry=True)["missing"]]
        except EditorStopped:
            raise
        except EditorError as err:
            out["esquema"] = str(err)
        return out


def _keep_design(path: Path, design: dict) -> None:
    """Pone en el proyecto de la copia las medidas que tiene ahora el editor, que pueden no estar guardadas."""
    project = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    project.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rules", {}).update(design["rules"])
    nets = project["net_settings"] = project.get("net_settings") or {"meta": {"version": 5}}
    had = {c.get("name"): c for c in nets.get("classes") or []}
    nets["classes"] = [{**orders.BASE_CLASS, **had.get(c["name"], {}), **c} for c in design["classes"]]
    nets["netclass_patterns"] = design["patterns"]
    path.write_text(json.dumps(project), encoding="utf-8")


def _box(o: BOX) -> dict:
    return {"x0": o[0], "y0": o[1], "x1": o[2], "y1": o[3]}


def _piled(layout: Layout) -> set[str]:
    """Piezas del mismo lado montadas unas sobre otras por el centro: así las deja KiCad al traerlas."""
    from .model import turn_box
    boxes = []
    for r, p in layout.parts.items():
        b = turn_box(p.court, p.rot)
        boxes.append((r, p.bottom, p.x + (b[0] + b[2]) / 2, p.y + (b[1] + b[3]) / 2, (b[2] - b[0]) / 2, (b[3] - b[1]) / 2))
    out = set()
    for i, a in enumerate(boxes):
        for b in boxes[:i]:
            if a[1] == b[1] and abs(a[2] - b[2]) < max(a[4], b[4]) * 0.7 and abs(a[3] - b[3]) < max(a[5], b[5]) * 0.7:
                out |= {a[0], b[0]}
    return out


def picture_of(board: Path, folder: Path) -> dict | None:
    """Cómo queda, por arriba: para que la IA la mire antes de darla por buena."""
    import base64
    import subprocess
    from ..sim.panel import find_kicad_cli
    cli, png = find_kicad_cli(None), folder / "placa.png"
    if not cli:
        return None
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}
    try:
        subprocess.run([cli, "pcb", "render", "--side", "top", "--quality", "basic", "--background", "opaque", "-w", "1100", "-h", "1100",
                        "--zoom", "0.85", "-o", str(png), str(board)], capture_output=True, timeout=120, **flags)
        return {"media_type": "image/png", "data": base64.b64encode(png.read_bytes()).decode()}
    except (OSError, subprocess.TimeoutExpired):
        return None
