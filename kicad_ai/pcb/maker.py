# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hace la placa abierta en el editor, a la vista: trae las piezas, las coloca, la rutea y la acaba.

Lo que ya estaba puesto dentro del contorno se respeta; lo nuevo se coloca alrededor."""

from __future__ import annotations

import json
import math
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from ..draw.link import EditorError, EditorLink, EditorStopped
from ..sim.board import Board
from . import huellas, orders, shopping
from .copper import copper_for
from .model import BOX, Layout, Part, leaf, turn, turn_box
from .place import Plan, groups_of, plan_board, slot_in, trodden
from .silk import _moved, old_names
from .swap import crossed, loose, onto

EDITOR = "pcbnew"
PAUSE_BLOCK, PAUSE_NET = 0.35, 0.06     # s, para que se vea cómo se hace
STAGES = ("piezas", "colocar", "rutear", "acabar")
SLOW = 180.0


class Maker:
    def __init__(self, link: EditorLink, pause: float = 1.0) -> None:
        self.link, self.pause = link, pause
        self.steps: list[tuple[str, int]] = []      # lo hecho, por etapas, para poder deshacerlo
        self.start = 0                              # dónde empieza lo del último pcb_make
        self.unfilled = False
        self.blocks: dict[str, list[str]] | None = None     # los que dio la IA en vez de los del esquema
        self.face = ""                              # la única cara con cobre, en una placa de una capa
        self.kept: set[str] | None = None           # si se respetan las pistas que había, las piezas nuevas

    def do(self, op: str, timeout: float = 60.0, **args) -> dict:
        return self.link.do(op, timeout, editor=EDITOR, **args)

    def _wait(self, seconds: float) -> None:
        if not self.link.fast:
            time.sleep(seconds * self.pause)

    def _apply(self, stage: str, order: dict) -> None:
        got = self.do("apply", SLOW, what=str(order.pop("what", stage)), **order)
        done = got.get("steps", 0)
        self.unfilled = self.unfilled or got.get("filled") is False
        if len(self.steps) > self.start and self.steps[-1][0] == stage:
            self.steps[-1] = stage, self.steps[-1][1] + done
        else:
            self.steps.append((stage, done))

    # ---- leer
    def copy(self, folder: str) -> Path:
        out = self.do("snapshot", dir=folder)
        self.source = Path(out["source"])
        return complete(out)

    def read(self) -> Layout:
        with tempfile.TemporaryDirectory(prefix="kicad-ai-placa-") as folder:
            return Layout.read(self.copy(folder).read_text(encoding="utf-8"))

    def layers(self, layout: Layout) -> tuple[str, ...]:
        return (self.face,) if self.face else layout.copper_layers()

    def frames(self, layout: Layout) -> dict[str, list[str]]:
        """Los marcos del esquema: cada uno es un bloque de la placa. De las hojas que no están a la vista, los guardados."""
        try:
            from ..draw.tree import titles_of
            seen = titles_of(self.link.do("state"))
        except EditorStopped:
            raise
        except EditorError:
            seen = {}
        now = {r for refs in seen.values() for r in refs}
        saved = {t: left for t, refs in saved_frames(self.source.with_suffix(".kicad_sch")).items()
                 if t not in seen and (left := [r for r in refs if r not in now])}
        return {t: refs for t, refs in {**seen, **saved}.items() if any(r in layout.parts for r in refs)}

    def rules(self) -> list[dict]:
        """Lo que el datasheet de cada pieza pide cerca."""
        try:
            from ..layout.rules import load_rules
            return load_rules(self.source)
        except (OSError, ValueError):
            return []

    # ---- etapas
    def bring(self, only: list[str] | None = None) -> dict:
        """Las piezas y conexiones del esquema. A una pieza corriente sin huella se le pone la habitual y se dice.
        only: las únicas que pueden cambiar de huella; las demás se quedan con la de la placa."""
        which = {} if only is None else {"only": only}
        self.link.progress("Trayendo las piezas del esquema")
        lost = self.do("sync", dry=True, **which)["missing"]
        given = {m["ref"]: f for m in lost if (f := huellas.pick(m["lib"], m["value"], m["pins"]))}
        left = [m for m in lost if m["ref"] not in given]
        if left:
            return {"faltan_huellas": left}
        out = self.do("sync", SLOW, footprints=given, **which)
        self.steps.append(("piezas", out.get("steps", 0)))
        return {"nuevas": out.get("added", []), "huellas_supuestas": given, "avisos": out.get("notes", []),
                **({"quitadas": gone} if (gone := out.get("removed")) else {})}

    def place(self, layout: Layout, copper, keep: list[str], size: list[float] | None, again: bool,
              blocks: dict[str, list[str]] | None, clear_copper: bool = True) -> Plan:
        outline = layout.outline
        parts = layout.parts
        stay = {r for r in keep if r in parts} | {r for r, p in parts.items() if p.locked}
        if not again:
            stay |= _placed(layout)
        new = [r for r in parts if r not in stay]
        # Al añadir piezas a una placa hecha, las pistas se quedan: solo sobran las que caen bajo un pad.
        tracks = layout.tracks() if stay and not again else []
        self.kept = set(new) if tracks else None
        if not new:
            if clear_copper and (drop := trodden(layout, {}, tracks)):
                self._apply("colocar", {"drop": drop, "what": "quitar pistas pisadas"})
            return Plan({}, outline, {})
        named = blocks or self.frames(layout)
        rules = self.rules()
        before = len(self.steps)
        if self.face and (over := [r for r in orders.one_face(layout)[1] if r in new]):
            self.link.progress("Pasando al lado del cobre las piezas de superficie")
            self._apply("voltear", {"flip": [{"id": parts[r].id} for r in over], "what": "pasar piezas a la cara del cobre"})
            layout = self.read()
            parts = layout.parts
        resize = bool(size) and (again or not stay or not outline)      # si no, el contorno de la persona se queda
        known = None if resize else outline
        if size and not stay:
            known = (148.5 - size[0] / 2, 105 - size[1] / 2, 148.5 + size[0] / 2, 105 + size[1] / 2)
        if stay and not known:
            xs = [parts[r] for r in stay]
            cx = (min(p.x for p in xs) + max(p.x for p in xs)) / 2
            cy = (min(p.y for p in xs) + max(p.y for p in xs)) / 2
            if size and outline:            # el nuevo contorno sale de la misma esquina, corrido lo justo para que quepa lo que se queda
                boxes = [_on_board(p) for p in xs]
                x0 = max(min(outline[0], min(b[0] for b in boxes)), max(b[2] for b in boxes) - size[0])
                y0 = max(min(outline[1], min(b[1] for b in boxes)), max(b[3] for b in boxes) - size[1])
                known = (x0, y0, x0 + size[0], y0 + size[1])
            elif size:
                known = (cx - size[0] / 2, cy - size[1] / 2, cx + size[0] / 2, cy + size[1] / 2)
            else:
                known = (min(p.x for p in xs) - 30, min(p.y for p in xs) - 30, max(p.x for p in xs) + 30, max(p.y for p in xs) + 30)
        if stay and len(new) <= 15:
            self.link.progress("Buscando sitio a las piezas nuevas")
            plan = slot_in(layout, stay, known, rules, named=named, tracks=tracks)
        else:
            plan = plan_board(orders.roomy(layout) if self.face else layout, named, rules, say=self.link.progress, keep=stay, size=known)
        if not plan.clear:                  # amontonadas no sirven: se queda todo como estaba
            if len(self.steps) > before:
                self.undo("voltear")
            return plan
        self.do("view", **_box(plan.outline))
        for order in orders.place_orders(layout, plan, copper, layers=self.layers(layout),
                                         fresh=resize or not outline, clear_copper=clear_copper and self.kept is None,
                                         drop=trodden(layout, plan.at, tracks) + old_names(layout, plan.at)):
            title = order.get("block")
            if title:
                self.link.progress(f"Colocando {title}")
                order["what"] = f"colocar {title}"
            order.pop("block", None)
            self._apply("colocar", order)
            self._wait(PAUSE_BLOCK)
        return plan

    def route(self, copper) -> int:
        self.link.progress("Buscando el camino de las pistas")
        with tempfile.TemporaryDirectory(prefix="kicad-ai-placa-") as folder:
            board = self.copy(folder)
            layout = Layout.read(board.read_text(encoding="utf-8"))
            if layout.outline and orders.ground_of(layout) and not orders.zone_nets(layout):       # se colocó sin rutear
                self._apply("rutear", {**orders.ground_order(layout, copper, layout.outline, self.layers(layout)), "what": "plano de masa"})
                board = self.copy(folder)
            had = Board.from_pcb_file(str(board)) if self.kept is not None else None
            routed, left = orders.route(board, copper, keep=had is not None, face=self.face)
        # Con las mismas medidas con que se buscó el camino, aunque la placa se colocara otro día.
        self._apply("rutear", {**({} if had else {"clear": ["copper"]}), "rules": orders.RULES, "classes": copper.classes(),
                               "what": "preparar las pistas" if had else "quitar pistas"})
        for order in orders.copper_orders(routed, had):
            name = leaf(order.pop("net")) or "red"
            self.link.progress(f"Trazando {name}")
            self._apply("rutear", {**order, "what": f"trazar {name}"})
            self._wait(PAUSE_NET)
        self.routed, self.layout, self.had = routed, layout, had
        return left

    def finish(self, copper) -> list[str]:
        self.link.progress("Rellenando el cobre y poniendo los nombres")
        outline = self.layout.outline
        if outline is None:
            raise EditorError("La placa no tiene contorno (Edge.Cuts).")
        missing: list[str] = []
        stages = groups_of(Layout({r: replace(p, locked=False) for r, p in self.layout.parts.items() if not p.hole}, self.layout.tree),
                           self.blocks or self.frames(self.layout))
        for order in orders.finish_orders(self.layout, self.routed, copper, outline, orders.clearance_of(self.source),
                                          orders.edge_clearance_of(self.source), only=self.kept, had=self.had, face=self.face, stages=stages):
            if order.get("sin_referencia"):
                missing.extend(order.pop("sin_referencia"))
            order["what"] = "acabar la placa"
            self._apply("acabar", order)
            self._wait(PAUSE_BLOCK)
        return missing

    def make(self, stages=STAGES, blocks=None, amps=None, size=None, keep=(), again=False, unshopped=False, layers: int | None = None,
             smallest=True) -> dict:
        """smallest: sin medida ni contorno, la más pequeña que quepa. En falso no se empieza: la medida la decide la persona."""
        out: dict = {}
        self.start, self.kept, self.blocks = len(self.steps), None, blocks
        try:
            if "piezas" in stages:
                if not unshopped and (left := shopping.pending(self.link.do("parts", SLOW)["parts"])):
                    return {"sin_comprar": left, "next": "Primero elige con pcb_shop la pieza de cada una: de ella sale la huella. Después repite."}
                out.update(self.bring())
                if out.get("faltan_huellas"):
                    out["next"] = ("Ponles footprint en el esquema con sch_draw (set) y repite. Si es un integrado, la "
                                   "huella sale de su datasheet; si no existe, la haces con part_make.")
                    return out
            layout = self.read()
            if not layout.parts:
                raise EditorError("La placa no tiene piezas: dibuja antes el esquema.")
            if (many := several(layout)) and "colocar" in stages:
                out |= many
            if "colocar" in stages and not (size or smallest or layout.outline):
                return out | {"falta_medida": True, "next": self.ask_size(layout)}
            from ..fab.service import refresh_rules
            refresh_rules(str(self.source))
            copper = copper_for(layout, amps)
            wide = dict(copper.widths)
            if layers:
                self.face = orders.one_face(layout)[0] if layers == 1 else ""
            if self.face:
                copper = orders.for_home(layout, copper)
            if "colocar" in stages:
                plan = self.place(layout, copper, list(keep), size, again, blocks, clear_copper="rutear" in stages)
                out["bloques"] = plan.blocks
                if not plan.clear:
                    curvo = not size and len(layout.voids()) > 20
                    room = f" Caben en {plan.need[0]:g} x {plan.need[1]:g} mm." if plan.need else ""
                    out["no_cabe"] = ("No todo cabe sin tocarse en ese contorno, así que no moví nada: agranda la placa (size) "
                                      "o quita piezas." + room
                                      + (" Lo que va en el borde necesita un tramo recto, y ese contorno tiene pocos." if curvo else ""))
                    return out
                if size and (o := plan.outline) and max(abs(o[2] - o[0] - size[0]), abs(o[3] - o[1] - size[1])) > 0.1:
                    out["contorno"] = "La placa ya tiene contorno y no lo cambié: con again se hace otra vez a la medida de size."
                if self.kept is not None and "rutear" in stages:
                    out["pistas"] = "Se quedaron las que había. Para trazarlas todas otra vez: stages rutear y acabar."
            if "rutear" in stages:
                out["sin_unir"] = self.route(copper)
                out["capas"] = 1 if self.face else len(layout.copper_layers())
                if self.face and (n := orders.bridges(self.routed, self.face)):
                    out["puentes"] = (f"{n}: en una cara no cabían todas. Las pistas de {'F.Cu' if self.face == 'B.Cu' else 'B.Cu'} no se atacan: son "
                                      "cables soldados entre dos agujeros por la cara de las piezas. Con size algo mayor y again pueden salir menos.")
            if "acabar" in stages:
                if "rutear" not in stages:          # la persona pudo tocarla: se lee otra vez
                    with tempfile.TemporaryDirectory(prefix="kicad-ai-placa-") as folder:
                        board = self.copy(folder)
                        self.layout = Layout.read(board.read_text(encoding="utf-8"))
                        self.routed = Board.from_pcb_file(str(board))
                        self.had = self.routed if self.kept is not None else None
                if missing := self.finish(copper):
                    out["sin_referencia"] = missing
                if self.unfilled:
                    out["sin_rellenar"] = "KiCad no pudo rellenar los vertidos: míralo con pcb_check."
            out["corrientes_supuestas_A"] = {leaf(n): round(copper.amps[n], 2) for n in sorted(copper.guessed)}
            out["anchos_mm"] = {leaf(n): copper.pours.get(n, copper.widths[n]) for n in wide}
        finally:
            self.do("finish")
        out.update(self.check(picture=True))
        if out.get("sin_unir") and not out["abiertas"]:
            out["sin_unir"] = 0             # el enrutador no cuenta lo que une el relleno; KiCad sí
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

    def renew(self, refs: list[str], amps: dict | None = None) -> dict:
        """Trae del esquema las huellas nuevas de piezas ya colocadas y repasa solo las pistas que llegaban a ellas."""
        self.start, self.kept, self.blocks = len(self.steps), None, None
        out: dict = {}
        try:
            before = self.read().parts
            got = self.bring(refs)
            if left := got.get("faltan_huellas"):
                raise EditorError("En el esquema hay piezas sin huella: " + ", ".join(m["ref"] for m in left))
            layout = self.read()
            out |= {"en_el_esquema_y_no_en_la_placa": got["nuevas"]} if got.get("nuevas") else {}
            if stuck := sorted(r for r in refs if r in before and r in layout.parts and before[r].id == layout.parts[r].id
                               and before[r].lib == layout.parts[r].lib):
                out["siguen_igual"] = stuck
            here = {r for r in refs if r in layout.parts}
            if odd := [told for r in sorted(here & set(before)) if (told := crossed(before[r], layout.parts[r]))]:
                out["polaridad"] = odd
            if turned := [{"id": layout.parts[r].id, "x": at[0], "y": at[1], "rot": at[2]} for r in sorted(here & set(before))
                          if before[r].lib != layout.parts[r].lib and (at := onto(before[r], layout.parts[r]))]:
                self._apply("colocar", {"move": turned, "what": "poner cada patilla donde estaba"})
                layout = self.read()
            tracks = layout.tracks()
            if here and tracks and layout.outline:
                at = {r: (p.x, p.y, p.rot) for r in here for p in (layout.parts[r],)}
                if drop := sorted({*trodden(layout, at, tracks), *loose(before, layout, here)}):
                    self._apply("rutear", {"drop": drop, "what": "quitar las pistas de la huella anterior"})
                self.kept = here
                copper = copper_for(layout, amps)
                out["sin_unir"] = self.route(copper)
                if missing := self.finish(copper):
                    out["sin_referencia"] = missing
        finally:
            self.do("finish")
        return out | self.check(picture=True)

    def undo(self, stage: str = "") -> int:
        """Deshace lo último que se hizo, entero, o desde una etapa: «rutear» quita pistas, relleno y letras."""
        if not self.steps:
            return self._undo(1)
        if stage and not any(name == stage for name, _ in self.steps):
            return 0
        popped: list[tuple[str, int]] = []
        count = 0
        floor = 0 if stage or len(self.steps) <= self.start else self.start
        while len(self.steps) > floor:
            name, n = self.steps.pop()
            popped.append((name, n))
            count += n
            if stage and name == stage:
                break
        undone = self._undo(count)
        if undone < count:
            left = undone
            rest: list[tuple[str, int]] = []
            for name, n in popped:
                if left >= n:
                    left -= n
                else:
                    rest.append((name, n - left))
                    left = 0
            self.steps.extend(reversed(rest))
        return undone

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

    def ask_size(self, layout: Layout) -> str:
        area = sum((p.court[2] - p.court[0]) * (p.court[3] - p.court[1]) for p in layout.parts.values())
        side = 5 * math.ceil(math.sqrt(area * 2) / 5)
        return (f"Falta la medida y la decide la persona. Pregúntala con ask_person: primero «Menor tamaño posible» (por lo que ocupan las piezas, unos "
                f"{side:g} x {side:g} mm, o algo más), después una o dos medidas redondas mayores con lo que cambia (cuesta más; más fácil de soldar y de "
                "atornillar) y «Tiene que caber en algo que ya tengo», para que diga la caja o sus medidas. En la misma tarjeta pregunta la "
                "forma: rectangular, o irregular a partir de una imagen, un plano DXF o un 3D cuya ruta pegue aquí. Con lo que conteste: size, smallest, o "
                "pcb_outline si es irregular.")

    def look(self) -> dict:
        state = self.do("state")
        layout = self.read()
        o = layout.outline
        placed = _placed(layout)
        out = {"archivo": Path(state["file"]).name, "piezas": len(layout.parts), "tramos": state["tracks"], "zonas": state["zones"],
               "sin_unir": state["unconnected"], "placa_mm": [round(o[2] - o[0], 1), round(o[3] - o[1], 1)] if o else None,
               "bloques": groups_of(layout, self.frames(layout)),
               "sin_colocar": sorted(r for r in layout.parts if r not in placed),
               "en": {r: [round(p.x, 2), round(p.y, 2), p.rot] for r, p in layout.parts.items()}}
        out |= several(layout)
        copper = copper_for(layout)
        out["corrientes_supuestas_A"] = {leaf(n): round(a, 2) for n, a in copper.amps.items()}
        try:
            out["faltan_del_esquema"] = [m["ref"] for m in self.do("sync", dry=True)["missing"]]
        except EditorStopped:
            raise
        except EditorError as err:
            out["esquema"] = str(err)
        return out


def several(layout: Layout) -> dict:
    """Aviso de que en el archivo hay varias placas, con lo que lleva cada una."""
    found = layout.boards()
    if not found:
        return {}
    told = [{"mm": [round(b["caja"][2] - b["caja"][0], 1), round(b["caja"][3] - b["caja"][1], 1)],
             "esquina": [round(b["caja"][0], 1), round(b["caja"][1], 1)], "cuantas": len(b["piezas"]), "piezas": b["piezas"][:40]} for b in found]
    return {"varias_placas": told,
            "sobre_varias_placas": "Hay más de un contorno en este archivo. Si la persona aún no dijo qué es cada una, pregúntaselo con ask_person antes de "
                                   "cambiar nada: di qué crees que es cada una por sus piezas, y da como opciones que son placas distintas, copias de la misma "
                                   "o que no lo sabe (entonces le pides la carpeta o el repositorio donde se explique)."}


def saved_frames(path: Path, seen: set[Path] | None = None) -> dict[str, list[str]]:
    """Los marcos con título de un esquema guardado y de sus hojas, con las piezas que hay dentro de cada uno."""
    from ..fab.pcbfile import _child, _children, parse_sexpr
    seen = set() if seen is None else seen
    if path in seen:
        return {}
    seen.add(path)
    try:
        tree = parse_sexpr(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, IndexError):
        return {}
    spot = lambda node, key: tuple(float(v) for v in (_child(node, key) or ["", 0, 0])[1:3])
    out: dict[str, list[str]] = {}
    parts = [(str(q[2]), spot(s, "at")) for s in _children(tree, "symbol") for q in _children(s, "property")
             if q[1] == "Reference" and not str(q[2]).startswith("#")]
    texts = [(str(t[1]), spot(t, "at")) for t in _children(tree, "text")]
    for frame in _children(tree, "rectangle"):
        a, b = spot(frame, "start"), spot(frame, "end")
        x0, y0, x1, y1 = min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
        title = next((t for t, (x, y) in texts if abs(x - x0) < 4 and abs(y - y0) < 4), "")
        if title and (refs := [r for r, (x, y) in parts if x0 <= x <= x1 and y0 <= y <= y1]):
            out[title] = refs
    for sheet in _children(tree, "sheet"):
        for q in _children(sheet, "property"):
            if q[1] in ("Sheetfile", "Sheet file"):
                for title, refs in saved_frames(path.parent / str(q[2]), seen).items():
                    out.setdefault(title, refs)
    return out


def complete(shot: dict) -> Path:
    """Junto a la copia de la placa, su proyecto y sus reglas, con las medidas que tiene ahora el editor."""
    source, copy = Path(shot["source"]), Path(shot["path"])
    for ext in (".kicad_pro", ".kicad_dru"):
        if source.with_suffix(ext).is_file():
            copy.with_suffix(ext).write_bytes(source.with_suffix(ext).read_bytes())
    if shot.get("design"):
        _keep_design(copy.with_suffix(".kicad_pro"), shot["design"])
    return copy


def _keep_design(path: Path, design: dict) -> None:
    """Pone en el proyecto de la copia las medidas que tiene ahora el editor, que pueden no estar guardadas."""
    try:
        project = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        project = {}
    project.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rules", {}).update(design["rules"])
    nets = project["net_settings"] = project.get("net_settings") or {"meta": {"version": 5}}
    had = {c.get("name"): c for c in nets.get("classes") or []}
    nets["classes"] = [{**orders.BASE_CLASS, **had.get(c["name"], {}), **c} for c in design["classes"]]
    nets["netclass_patterns"] = design["patterns"]
    path.write_text(json.dumps(project), encoding="utf-8")


def _box(o: BOX) -> dict:
    return {"x0": o[0], "y0": o[1], "x1": o[2], "y1": o[3]}


def _on_board(p: Part) -> BOX:
    """Lo que tiene que quedar dentro del contorno: de lo que va en el borde, solo hasta el borde."""
    b = list(turn_box(p.court, p.rot))
    if p.mouth:
        m = turn(*p.mouth, p.rot)
        k = 0 if abs(m[0]) > abs(m[1]) else 1
        side = k + 2 if m[k] > 0 else k
        b[side] = m[k] * p.lip
    return b[0] + p.x, b[1] + p.y, b[2] + p.x, b[3] + p.y


def _placed(layout: Layout) -> set[str]:
    """Las piezas que ya tienen su sitio: dentro del contorno y sin amontonar."""
    if not layout.outline:
        return set()
    on = {r for r, p in layout.parts.items()
          if layout.contains(p.x, p.y, margin=3.0) or p.pads and all(layout.contains(*p.spot(q)) for q in p.pads)}
    return on - _piled(layout)


def _piled(layout: Layout) -> set[str]:
    """Piezas del mismo lado montadas unas sobre otras: así las deja KiCad al traerlas. Un condensador dentro de un zócalo
    también cae sobre él, pero en otro sitio y sin que se toquen los pads."""
    def touch(p: Part, q: Part) -> bool:
        pads = [[_moved(turn_box(k.box, r.rot), r.x, r.y) for k in r.pads] for r in (p, q)]
        return any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3] for a in pads[0] for b in pads[1])

    boxes = []
    for r, p in layout.parts.items():
        b = turn_box(p.court, p.rot)
        boxes.append((r, p.bottom, p.x + b[0], p.y + b[1], p.x + b[2], p.y + b[3]))
    out = set()
    for i, a in enumerate(boxes):
        aa = (a[4] - a[2]) * (a[5] - a[3])
        for b in boxes[:i]:
            if a[1] != b[1]:
                continue
            w, h = min(a[4], b[4]) - max(a[2], b[2]), min(a[5], b[5]) - max(a[3], b[3])
            ba = (b[4] - b[2]) * (b[5] - b[3])
            p, q = layout.parts[a[0]], layout.parts[b[0]]
            if w > 0 and h > 0 and w * h > 0.5 * min(aa, ba) and (math.dist((p.x, p.y), (q.x, q.y)) < 0.5 or touch(p, q)):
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
