# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cambios en la hoja abierta, uno a uno y a la vista. Los deshace sch_undo: el Ctrl+Z de la persona es solo para lo suyo."""

from __future__ import annotations

import math
import re
import time
from typing import Callable

from ..pcb import huellas
from . import names, spots, wiring
from .link import EditorBusy, EditorError, EditorLink, EditorStopped, EditorTimeout
from .spots import grow as _grow, net_name, room, touch as _touch
from .wiring import GRID, Box, Cell, Point, cell, mm, snap

PAUSE_S = 0.12      # entre pasos, para que se pueda seguir con la vista
ROOMY = 180.0, 120.0    # hasta este tamaño (mm) el circuito entero se lee en pantalla
FRAMES = 5          # dibujos intermedios de un cable que crece
NUDGE = 6           # celdas que se corre una pieza recién puesta para que su cable salga recto


TITLE = 1.75        # mm por letra del título de un marco
PAGES = (("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594), ("A0", 1189, 841))
CROWDED = 0.35      # parte de la hoja que pueden ocupar las piezas con su aire; con más, se amontonan
_SMALL = re.compile(r"^Device:((?:R|C|L|D|LED|Crystal|Fuse|Polyfuse|FerriteBead|Resonator)(?:_(?:Polarized|"
                    r"Trim|Potentiometer|Schottky|Zener|TVS|Current-regulator|Ferrite|Iron|Coupled|GND\d+))*)"
                    r"((?:_(?:US|Filled|Series_2C|\d{4}))*)$")


def small(lib: str) -> str:
    """El símbolo pequeño equivalente (mismos pines): Device:R -> Device:R_Small."""
    m = _SMALL.match(lib)
    return f"Device:{m[1]}_Small{m[2]}" if m else lib


class SheetError(ValueError):
    """Un paso mal pedido; la IA puede corregirlo."""


class Broken(SheetError):
    """Un retoque dejó la hoja con otras conexiones: no se sigue dibujando encima."""


class NoRoom(SheetError):
    """La pieza no cabe al lado de su pin con lo que hay ahora."""


def _union(boxes) -> Box:
    return min(b[0] for b in boxes), min(b[1] for b in boxes), \
        max(b[2] for b in boxes), max(b[3] for b in boxes)


class LiveSheet:
    def __init__(self, link: EditorLink, pause_s: float = PAUSE_S) -> None:
        self.link = link
        self.pause_s = pause_s
        self.state: dict = {}
        self.touched: Box | None = None     # por dónde se dibujó
        self.seen: Box | None = None        # lo que se está enseñando
        self.guessed: dict[str, str] = {}   # ref -> huella supuesta por defecto
        self.refresh()

    def refresh(self) -> dict:
        self.state = self.link.do("state")
        self.link.sheet = self.state["sheet"]
        self.state["hand"] = self.link.keep_hand(self.state["file"], self.state.get("hand") or [])
        from .cells import take_out
        take_out(self.state)
        from .mirror import keep
        self.state["fixed"] = keep(self.state, self.link.figures)
        return self.state

    def _pause(self, times: float = 1.0) -> None:
        if self.pause_s and not self.link.fast:
            time.sleep(self.pause_s * times)

    # ---- buscar ----

    def symbols(self, ref: str) -> list[dict]:
        found = [s for s in self.state["symbols"] if s["ref"].lower() == ref.strip().lower()]
        if not found:
            here = ", ".join(sorted(s["ref"] for s in self.state["symbols"] if not s["power"])[:30])
            raise SheetError(f"En esta hoja no está {ref}. Hay: {here or 'ninguna pieza'}.")
        return found

    def pin(self, name: str) -> tuple[dict, dict]:
        """«R1.2» o «D1.K»: por número o por nombre del pin."""
        ref, dot, pin = name.strip().partition(".")
        if not dot or not pin:
            raise SheetError(f"«{name}»: escribe pieza.pin, por ejemplo R1.2 o D1.K.")
        parts = self.symbols(ref)
        for key in ("num", "name"):
            hits = [(s, p) for s in parts for p in s["pins"] if p[key].lower() == pin.lower()]
            if len({cell(p["at"]) for _s, p in hits}) > 1:
                nums = ", ".join(p["num"] for _s, p in hits)
                raise SheetError(f"{ref} tiene varios pines {pin} ({nums}): di cuál por su número.")
            if hits:
                return hits[0]
        pins = ", ".join(f"{p['num']}={p['name']}" if p["name"] not in ("", "~", p["num"]) else p["num"]
                         for s in parts for p in s["pins"])
        raise SheetError(f"{ref} no tiene el pin {pin}. Tiene: {pins}.")

    # ---- vista ----

    def _used(self) -> list[Box]:
        return [b for s in self.state["symbols"] for b in (room(s), *s["texts"])] \
            + [o["box"] for o in self.state["others"]] + [la["box"] for la in self.state["labels"]]

    def show(self, box: Box) -> None:
        """Enseña dónde se trabaja, con el circuito entero alrededor si se lee bien."""
        self.touched = _union([box, *([self.touched] if self.touched else [])])
        whole = _grow(_union([box, *self._used()]), 5)
        if whole[2] - whole[0] <= ROOMY[0] and whole[3] - whole[1] <= ROOMY[1]:
            box = whole
        if box != self.seen:
            self.seen = box
            self.link.do("view", x0=box[0], y0=box[1], x1=box[2], y1=box[3])

    # ---- piezas ----

    def _taken(self, but: str = "") -> list[Box]:
        return [room(s) for s in self.state["symbols"] if s["id"] != but] \
            + [o["box"] for o in self.state["others"] if o["kind"] != "frame"] \
            + spots.title_block(self.state["page"], 9)     # y sitio para lo que cuelgue

    def _free_shift(self, part: dict, inset: float = 0.0) -> tuple[float, float] | None:
        """El menor desplazamiento que saca la pieza y sus textos de encima de lo demás."""
        others = [s for s in self.state["symbols"] if s["id"] != part["id"]]
        solid = self._taken(part["id"])
        texts = [t for s in others for t in s["texts"]]
        wires = [(min(w["a"][0], w["b"][0]) - 0.1, min(w["a"][1], w["b"][1]) - 0.1,
                  max(w["a"][0], w["b"][0]) + 0.1, max(w["a"][1], w["b"][1]) + 0.1)
                 for w in self.state["wires"]]
        box = _grow(room(part), -inset)
        around = [_grow(b, GRID * 0.9) for b in solid] + wires
        about = solid + texts + wires + [la["box"] for la in self.state["labels"]]
        # Si con los textos no hay sitio, basta con que quepa la pieza.
        return self._search(box, around + texts, part["texts"], about) or self._search(box, around, [], [])

    def _search(self, box: Box, around: list[Box], own: list[Box], about: list[Box]) -> tuple[float, float] | None:
        def at(b: Box) -> Box:
            return b[0] + x, b[1] + y, b[2] + x, b[3] + y

        step = 2 * GRID
        places = sorted(((dx, dy) for dx in range(-18, 19) for dy in range(-18, 19)),
                        key=lambda d: (d[0] ** 2 + d[1] ** 2, abs(d[1])))
        for dx, dy in places:
            x, y = dx * step, dy * step
            moved = at(box)
            if spots.on_page(moved, self.state["page"]) and not any(_touch(moved, b) for b in around) \
                    and not any(_touch(at(t), b) for t in own for b in about):
                return x, y
        return None

    # ---- hoja ----

    def open(self, title: str) -> str:
        """Entra en la hoja de un cuadro; «/» vuelve a la principal."""
        want = title.strip()
        now = self.link.do("open", name="/" if want.lower() in ("/", "principal", "") else want)
        self.touched = self.seen = None
        self.refresh()
        self._pause(3)
        return str(now.get("sheet") or self.state["sheet"])

    def page(self, size: str) -> str:
        """Cambia el tamaño de la hoja."""
        size = size.strip().upper()
        if size not in [p[0] for p in PAGES]:
            raise SheetError(f"Hoja {size}: valen {', '.join(p[0] for p in PAGES)}.")
        self.link.do("page", size=size)
        self.refresh()
        width, height = self.state["page"]
        return f"la hoja ahora es {size} ({width:.0f}x{height:.0f} mm): reparte los bloques por toda ella"

    def grow_page(self, right: float = 0, bottom: float = 0) -> str:
        """Pasa a la siguiente hoja más grande donde quepa ese punto. Vacío si no se pudo."""
        width, height = self.state["page"]
        for name, w, h in PAGES:
            if w > width + 1 and h > height + 1 and w - spots.EDGE > right and h - spots.EDGE > bottom:
                try:
                    note = self.page(name)
                except EditorError:
                    return ""
                return note if self.state["page"][0] > width else ""
        return ""

    def crowded(self) -> bool:
        width, height = self.state["page"]
        boxes = [_grow(room(s), 7.5) for s in self.state["symbols"] if not s["power"]]
        return sum((b[2] - b[0]) * (b[3] - b[1]) for b in boxes) > CROWDED * width * height

    def _new(self, lib: str, x: float, y: float, order: dict) -> dict:
        """El símbolo, en su versión pequeña si la biblioteca la trae."""
        done = None
        if small(lib) != lib:
            try:
                done = self.link.do("symbol", lib=small(lib), x=snap(x), y=snap(y), **order)
            except (EditorBusy, EditorStopped, EditorTimeout):
                raise
            except EditorError:
                pass
        if done is None:
            done = self.link.do("symbol", lib=lib, x=snap(x), y=snap(y), **order)
        given = str(order.get("footprint") or (order.get("fields") or {}).get("Footprint") or "").strip()
        has_fp = str((done.get("fields") or {}).get("Footprint") or "").strip()
        if not given and not has_fp and not done.get("power"):
            fp = huellas.pick(done.get("lib") or lib, done.get("value") or order.get("value") or "",
                              len(done.get("pins") or ()))
            if fp:
                done = self.link.do("edit", id=done["id"], footprint=fp)
                self.guessed[done["ref"]] = fp
        return done

    def place(self, lib: str, x: float, y: float, facing: Callable[[dict], float | None] | None = None,
              **options) -> tuple[dict, str]:
        """Pone una pieza. Si cae encima de algo, la corre al hueco más cercano. `facing` dice con
        qué giro queda mejor, vista la pieza."""
        order = {k: v for k, v in options.items() if v not in (None, "")}
        done = self._new(lib, x, y, order)
        self._pause()
        note = ""
        if facing and (rot := facing(done)) is not None:
            done = self.link.do("edit", id=done["id"], rot=rot)
            note = f"la giré a {rot:g}° para que su alimentación o su masa salga recta"
        box = room(done)
        if box[2] > self.state["page"][0] - spots.EDGE or box[3] > self.state["page"][1] - spots.EDGE:
            note = "; ".join(filter(None, (note, self.grow_page(box[2], box[3]))))
        # Tocar solo con la punta de un pin es conectar, no estorbar.
        self.link.ours[done["id"]] = tuple(done["at"])
        self.refresh()
        self.letter(near=done)
        done = next(s for s in self.state["symbols"] if s["id"] == done["id"])
        shift = self._free_shift(done, inset=0.2)
        if shift and shift != (0, 0):
            at = done["at"]
            done = self.link.do("edit", id=done["id"], x=snap(at[0] + shift[0]),
                                y=snap(at[1] + shift[1]))
            note = "; ".join(filter(None, (note, "la corrí a un hueco libre")))
        self.link.ours[done["id"]] = tuple(done["at"])
        self.refresh()
        self.show(_grow(room(done), 5))
        self._pause()
        return done, note

    def letter(self, near: dict | None = None) -> int:
        """Coloca los nombres de las piezas que puso la IA; con `near`, solo los de su alrededor."""
        area = _grow(room(near), 15) if near else None
        return names.arrange(self.link, self.state, [
            s for s in self.state["symbols"] if not s["power"] and self._is_ours(s)
            and (area is None or _touch(room(s), area))])

    def letter_all(self) -> str:
        """Limpia las letras de toda la hoja, también de lo que no puso la IA. Las piezas no se mueven."""
        for s in self.state["symbols"]:
            if s["power"] and net_name(s) == "GND" and s["texts"]:
                self.link.do("edit", id=s["id"], names={"size": names.SMALL, "at": {}})
        self.refresh()
        # Quien pide limpiar la hoja deja recolocar también sus nombres y símbolos sueltos.
        self.link.ours.update({i["id"]: tuple(i["at"]) for key in ("symbols", "labels") for i in self.state[key]})
        count = names.arrange(self.link, self.state, [s for s in self.state["symbols"] if not s["power"]])
        self.refresh()
        return f"recoloqué las letras de {count} piezas" if count else ""

    def change(self, ref: str, value: str | None = None, fields: dict | None = None,
               new_ref: str | None = None, footprint: str | None = None) -> None:
        order: dict = {k: v for k, v in (("value", value), ("new_ref", new_ref),
                                         ("footprint", footprint)) if v}
        if fields:
            order["fields"] = {str(k): str(v) for k, v in fields.items()}
        if not order:
            raise SheetError(f"No dijiste qué cambiar en {ref}.")
        for s in self.symbols(ref):
            self.link.do("edit", id=s["id"], **order)
        self.refresh()
        self._pause()

    def delete(self, refs: list[str]) -> None:
        for ref in refs:
            for s in self.symbols(ref):
                for p in s["pins"]:
                    self._release(s, p)
        ids = [s["id"] for ref in refs for s in self.symbols(ref)]
        self.link.do("delete", ids=ids)
        self.refresh()
        self._pause()

    def clear(self) -> str:
        """Vacía la hoja. Las hojas que cuelgan de ella se quedan: borrarlas perdería su dibujo."""
        s = self.refresh()
        ids = [i["id"] for key in ("symbols", "wires", "labels", "junctions") for i in s[key]] \
            + [o["id"] for o in s["others"] if o["kind"] != "sheet"] + [o["id"] for key in ("extras", "cells") for o in s.get(key, [])]
        kept = len(s["others"]) - sum(o["kind"] != "sheet" for o in s["others"])
        if ids:
            self.link.do("delete", ids=ids)
        self.refresh()
        self._pause()
        return f"quedan {kept} subhojas sin tocar" if kept else ""

    def move(self, ref: str, x: float | None, y: float | None, rot: float | None = None,
             mirror: str | None = None) -> list[str]:
        """Mueve una pieza y vuelve a llevar sus cables. Devuelve lo que no pudo unir."""
        [s, *more] = self.symbols(ref)
        if more:
            raise SheetError(f"{ref} tiene varias unidades: muévela a mano.")
        joined = self._joined(s)
        hung = {p["num"]: self._take_hung(s, p, False) for p in s["pins"]}
        [s] = self.symbols(ref)
        ends = {p["num"]: self._release(s, p, touching=True) for p in s["pins"]}
        # Una red que solo seguía en otro pin de esta misma pieza se mueve con ella.
        ends = {num: end for num, end in ends.items() if end is not None and self._stays(end, s["id"])}
        order = {k: v for k, v in (("rot", rot), ("mirror", mirror)) if v is not None}
        if x is not None and y is not None:
            order.update(x=snap(x), y=snap(y))
        done = self.link.do("edit", id=s["id"], **order)
        # En un sitio ocupado un pin quedaría apoyado en otra red.
        shift = self._free_shift(done)
        if shift and shift != (0, 0):
            self.link.do("edit", id=s["id"], x=snap(done["at"][0] + shift[0]),
                         y=snap(done["at"][1] + shift[1]))
        self.refresh()
        self._pause()
        [s] = self.symbols(ref)
        self.show(_grow(room(s), 5))
        now = {p["num"]: cell(p["at"]) for p in s["pins"]}
        self.link.ours[s["id"]] = tuple(s["at"])
        loose = [num for num, end in ends.items() if not self._wire(now[num], end)]
        for first, *rest in joined:
            for num in rest:
                if num not in loose and now[num] not in wiring.cluster_at(self.state, now[first]).cells \
                        and not self._wire(now[first], now[num]):
                    loose.append(num)
        for num, names in hung.items():
            self._hang(f"{ref}.{num}", names)
        return [f"{ref}.{num}" for num in loose]

    def joined_pins(self) -> set[frozenset]:
        return self.pins_joined(self.state)

    @staticmethod
    def pins_joined(state: dict) -> set[frozenset]:
        """Qué pines une una hoja, y con qué alimentación: lo que ningún retoque puede cambiar."""
        parent: dict = {}

        def root(p):
            parent.setdefault(p, p)
            while parent[p] != p:
                p = parent[p]
            return p

        done: set[Cell] = set()
        for s in state["symbols"]:
            for p in s["pins"]:
                c, me = cell(p["at"]), ("pin", s["id"], p["num"]) if not s["power"] else ("red", net_name(s))
                parent[root(me)] = root(("celda", c))
                if c in done:
                    continue
                net = wiring.cluster_at(state, c)
                for q in [cell(q["at"]) for _o, q in net.pins]:
                    done.add(q)
                    parent[root(("celda", q))] = root(("celda", c))
                for la in net.labels:
                    parent[root(("red", la["text"]))] = root(("celda", c))
        for box, p in wiring.ports(state):
            c = cell(p["at"])
            here = root(("pin", box["id"], p["name"]))
            parent[here] = root(("celda", c))
            for _o, q in (near := wiring.cluster_at(state, c)).pins:
                parent[root(("celda", cell(q["at"])))] = root(("celda", c))
            for la in near.labels:
                parent[root(("red", la["text"]))] = root(("celda", c))
            for _o, q in near.ports:
                parent[root(("celda", cell(q["at"])))] = root(("celda", c))
        out: dict = {}
        for key in list(parent):
            if key[0] != "celda":
                out.setdefault(root(key), set()).add(key)
        hidden = {("red", text) for text in state.get("invented", ())}      # nombres puestos en lugar de un cable
        return {frozenset(g - hidden) for g in out.values() if any(k[0] == "pin" for k in g)}

    def keeping_nets(self, change: Callable, good: Callable[[], bool] = lambda: True):
        """Hace un retoque de estética y, si cambia alguna conexión o no queda bien, lo deshace entero."""
        self.refresh()
        was = self.state
        ours, named = dict(self.link.ours), dict(self.link.named)
        error: Exception | None = None
        try:
            out = change()
        except SheetError as err:
            out, error = None, err
        self.refresh()
        names_ = {"invented": self.link.invented}
        same = self.pins_joined({**self.state, **names_}) == self.pins_joined({**was, **names_})
        if same and error:
            raise error
        if same and good():
            return out
        self.roll_back(was, ours, named)
        raise SheetError("Ese retoque no mejoraba el dibujo: lo deshice." if same else "Ese retoque cambiaba una conexión: lo deshice.")

    def roll_back(self, was: dict, ours: dict, named: dict) -> None:
        """Deja la hoja como estaba en `was`."""
        self.refresh()
        # Solo lo de este retoque: ni un paso más, que antes puede haber hojas enteras recién montadas.
        while (extra := self.state["undo"] - was["undo"]) > 0 and self.link.do("undo", steps=min(extra, 40)).get("undone"):
            self.refresh()
        self.link.ours.clear()
        self.link.ours.update(ours)
        self.link.named.clear()
        self.link.named.update(named)
        if self.refresh()["hand"] - was["hand"] or self.state.get("hand_steps", 0) != was.get("hand_steps", 0):
            # La persona cambió algo mientras tanto: reponer la hoja como estaba se lo desharía.
            raise SheetError("La persona cambió esta hoja mientras la ordenaba: la dejé como la dejó.")
        self._put_back(was)
        if self.joined_pins() != self.pins_joined(was):
            raise Broken("Un retoque cambió una conexión y no se pudo deshacer entero: revisa esta hoja con sch_check.")

    def _put_back(self, was: dict) -> None:
        """Repone lo que el deshacer de KiCad no devolvió: entre paso y paso une tramos de cable por su
        cuenta y alguno se pierde."""
        def spot(at) -> tuple:
            return round(at[0], 2), round(at[1], 2)

        def cells(wires: list[dict]) -> set:
            return {frozenset(two) for w in wires for run in [wiring.between(cell(w["a"]), cell(w["b"]))] for two in zip(run, run[1:])}

        def tags(state: dict) -> dict:
            return {(la["text"], la["kind"], spot(la["at"])): la for la in state["labels"]}

        def rails(state: dict) -> dict:
            return {(s["lib"], net_name(s), spot(s["at"]), s["rot"], s["mirror"]): s for s in state["symbols"] if s["power"]}

        now = self.state
        parts = {s["id"]: s for s in now["symbols"] if not s["power"]}
        moved = [s for s in was["symbols"] if not s["power"] and s["id"] in parts
                 and any(s[k] != parts[s["id"]][k] for k in ("at", "rot", "mirror"))]
        rewire = cells(was["wires"]) != cells(now["wires"])
        gone = [i["id"] for kind in (tags, rails) for key, i in kind(now).items() if key not in kind(was)]
        gone += [w["id"] for w in now["wires"]] if rewire else []
        back = [[i for key, i in kind(was).items() if key not in kind(now)] for kind in (tags, rails)]
        if not (moved or gone or rewire or any(back)):
            return
        if gone:
            self.link.do("delete", ids=gone)
        for s in moved:
            self.link.do("edit", id=s["id"], x=s["at"][0], y=s["at"][1], rot=s["rot"], **({"mirror": s["mirror"]} if s["mirror"] else {}))
        for s in back[1]:
            self.link.do("symbol", lib=s["lib"], x=s["at"][0], y=s["at"][1], rot=s["rot"], value=s["value"],
                         **({"mirror": s["mirror"]} if s["mirror"] else {}))
        for w in was["wires"] if rewire else ():
            self.link.do("wire", points=[tuple(w["a"]), tuple(w["b"])])
        for la in back[0]:
            self.link.do("label", x=la["at"][0], y=la["at"][1], text=la["text"], kind=la["kind"], side=la.get("side", "right"),
                         size=names.SMALL)
        self.refresh()

    def _is_ours(self, item: dict) -> bool:
        """Lo puso la IA y sigue donde lo dejó: si lo movió la persona, manda su sitio."""
        return item["id"] not in self.state.get("hand", ()) and self.link.ours.get(item["id"]) == tuple(item["at"])

    def _take_hung(self, s: dict, p: dict, only_ours: bool = True) -> list[tuple[str, str]]:
        """Quita la alimentación y los nombres que solo cuelgan de este pin, para volver a
        ponerlos bien donde quede. Lo que comparte con otra pieza no se toca."""
        net = wiring.cluster_at(self.state, cell(p["at"]))
        power = [o for o, _p in net.pins if o["power"]]
        if len(net.pins) != len(power) + 1 or not (power or net.labels) \
                or any(net_name(o) != o["lib"].split(":")[-1] for o in power) \
                or (only_ours and not all(self._is_ours(i) for i in (*power, *net.labels))):
            return []
        self.link.do("delete", ids=[i["id"] for i in (*net.wires, *power, *net.labels)])
        self.refresh()
        return list(dict.fromkeys([("power", o["lib"]) for o in power]
                                  + [(la["kind"], la["text"]) for la in net.labels]))

    def _hang(self, pin: str, names: list[tuple[str, str]]) -> None:
        for kind, name in names:
            if kind == "power":
                self.power(name, pin)
            else:
                self.label(pin, name, kind)

    def _joined(self, s: dict) -> list[list[str]]:
        """Los pines de una pieza unidos entre sí por cables."""
        groups: list[list[str]] = []
        for p in s["pins"]:
            if not any(p["num"] in g for g in groups):
                near = wiring.cluster_at(self.state, cell(p["at"]))
                groups.append([p["num"], *(q["num"] for o, q in near.pins
                                           if o["id"] == s["id"] and q["num"] != p["num"])])
        return [g for g in groups if len(g) > 1]

    def _stays(self, end: Cell, symbol: str) -> bool:
        rest = wiring.cluster_at(self.state, end)
        return bool(rest.wires or rest.labels or rest.ports or any(o["id"] != symbol for o, _p in rest.pins))

    # ---- cables ----

    def draw(self, points: list[Point]) -> None:
        if self.pause_s and not self.link.fast:
            for part in wiring.grow(points, FRAMES):
                self.link.do("ghost", points=part)
        self.link.do("wire", points=points)
        self.refresh()
        self._pause(0.5)

    def _wire(self, a: Cell, b: Cell) -> bool:
        one, two = wiring.cluster_at(self.state, a), wiring.cluster_at(self.state, b)
        if b in one.cells:
            return True
        path = wiring.find_path(self.state, spots.ends(self.state, one), spots.ends(self.state, two), spots.exits(self.state))
        if path is None:
            return False
        if path:
            self.draw([mm(c) for c in path])
        return True

    def connect(self, a: str, b: str) -> str:
        """Une dos pines. Devuelve una nota si no quedó con un cable directo."""
        (sa, pa), (sb, pb) = self.pin(a), self.pin(b)
        for name, p in ((a, pa), (b, pb)):
            if not wiring.on_grid(p["at"]):
                raise SheetError(f"El pin {name} está fuera de la rejilla de 1,27 mm; mueve la pieza.")
        note = self._line_up(sa, pa, sb, pb)
        # Lo que cuelga de cada pin se aparta para que el cable salga recto, y luego vuelve.
        (sa, pa), (sb, pb) = self.pin(a), self.pin(b)
        hung = [(a, self._take_hung(sa, pa)), (b, self._take_hung(sb, pb))]
        out = self._join(a, b)
        for pin, names in hung:
            self._hang(pin, names)
        return out or note

    def _join(self, a: str, b: str) -> str:
        (sa, pa), (sb, pb) = self.pin(a), self.pin(b)
        self.show(_grow((min(pa["at"][0], pb["at"][0]), min(pa["at"][1], pb["at"][1]),
                         max(pa["at"][0], pb["at"][0]), max(pa["at"][1], pb["at"][1])), 5))
        if self._wire(cell(pa["at"]), cell(pb["at"])):
            return ""
        # Sin camino limpio: el mismo nombre de red en los dos lados.
        near = {n: wiring.cluster_at(self.state, cell(p["at"])).labels for n, p in ((a, pa), (b, pb))}
        old = next((la for las in near.values() for la in las), None)
        name, kind = (old["text"], old["kind"]) if old else (self._net_name(sa, pa), "local")
        for pin, labels in near.items():
            if not any(la["text"] == name for la in labels):
                self.label(pin, name, kind)
        return f"no cabía un cable limpio; los uní con la etiqueta {name}"

    def _net_name(self, s: dict, p: dict) -> str:
        """Un nombre que nadie use en la hoja: repetirlo juntaría dos redes."""
        used = {la["text"].lower() for la in self.state["labels"]} \
            | {o["value"].lower() for o in self.state["symbols"] if o["power"]}
        plain = p["name"] not in ("", "~", p["num"])
        name = f"{s['ref']}_{p['name'] if plain else p['num']}"
        if name.lower() in used and plain:
            name += f"_{p['num']}"
        base, n = name, 2
        while name.lower() in used:
            name, n = f"{base}_{n}", n + 1
        return name

    def _line_up(self, sa: dict, pa: dict, sb: dict, pb: dict) -> str:
        """Corre un poco una pieza que acabamos de poner, aún sin cables, para que el que se le
        va a poner salga recto. Si la persona la movió, se queda donde ella la dejó."""
        a, b = cell(pa["at"]), cell(pb["at"])
        da, db = wiring.outward(pa["at"], sa["body"]), wiring.outward(pb["at"], sb["body"])
        if sa["id"] == sb["id"] or bool(da[0]) != bool(db[0]):
            return ""
        # Enfrentados: misma columna (o fila). Mirando al mismo lado: a la misma altura.
        axis = (1 if da[0] else 0) if da != db else (0 if da[0] else 1)
        off = a[axis] - b[axis]
        if not 0 < abs(off) <= NUDGE:
            return ""
        for s, other, way in ((sb, sa, off), (sa, sb, -off)):
            nets = [wiring.cluster_at(self.state, cell(p["at"])) for p in s["pins"]]
            if len(nets) != 2 or not self._is_ours(s) or s["id"] in self.state["fixed"] \
                    or any(o["id"] != s["id"] and not o["power"] for net in nets for o, _p in net.pins):
                continue
            mine = {i["id"] for net in nets for i in (*net.wires, *net.labels, *(o for o, _p in net.pins))}
            by = [0.0, 0.0]
            by[axis] = way * GRID

            def moved(box) -> Box:
                return box[0] + by[0], box[1] + by[1], box[2] + by[0], box[3] + by[1]

            ghost = {**s, "body": moved(s["body"]), "texts": [moved(t) for t in s["texts"]],
                     "pins": [{**p, "at": [p["at"][0] + by[0], p["at"][1] + by[1]]} for p in s["pins"]]}
            full = self.state
            self.state = {**full, **{key: [i for i in full[key] if i["id"] not in mine]
                                     for key in ("symbols", "wires", "labels")}}
            fits = self._free_shift(ghost, inset=0.2) == (0, 0)
            self.state = full
            if not fits:
                continue
            self.move(s["ref"], s["at"][0] + by[0], s["at"][1] + by[1])
            return f"alineé {s['ref']} con {other['ref']}"
        return ""

    def label(self, pin: str, text: str, kind: str = "local", join: bool = True) -> str:
        """Da nombre a la red de un pin. Si ese nombre ya está al lado, los une con un cable."""
        s, p = self.pin(pin)
        at = cell(p["at"])
        net = wiring.cluster_at(self.state, at)
        if any(la["text"] == text and la["kind"] == kind for la in net.labels):
            return ""
        for la in self.state["labels"] if join else ():
            if la["text"] == text and la["kind"] == kind:
                path = spots.short_path(self.state, net, wiring.cluster_at(self.state, cell(la["at"])))
                if path:
                    self.draw([mm(c) for c in path])
                    return f"{text} ya estaba al lado; los uní con un cable"
        out = wiring.outward(p["at"], s["body"])
        spot = spots.label_spot(self.state, at, out, text, kind, net, spots.ends(self.state, net))
        if spot is None:
            # Encajonado: mejor un cable algo más largo, aunque cruce otro, que un nombre encima.
            for la in self.state["labels"] if join else ():
                if la["text"] == text and la["kind"] == kind:
                    path = spots.short_path(self.state, net, wiring.cluster_at(
                        self.state, cell(la["at"])), 3, 2 * spots.NEAR, 1)
                    if path:
                        self.draw([mm(c) for c in path])
                        return f"uní {text} con un cable: su nombre no cabía"
        points, side = spot or ([at, (at[0] + out[0], at[1] + out[1])], spots.SIDES[out])
        if spot is None and any(c != at for c in wiring.cluster_at(self.state, points[-1]).cells):
            points = [at]       # ahí ya hay otra cosa
        self._tag(points, side, text, kind)
        return "" if spot else f"no había sitio limpio para {text}: revisa que se lea"

    def _tag(self, points: list[Cell], side: str, text: str, kind: str) -> None:
        """La etiqueta en la punta de su cable."""
        if len(points) > 1:
            self.draw([mm(c) for c in points])
        x, y = mm(points[-1])
        done = self.link.do("label", x=x, y=y, text=text, kind=kind, side=side, size=names.SMALL)
        if done.get("id"):
            self.link.ours[done["id"]] = (x, y)
        self.refresh()
        self._pause()

    def unstick(self) -> None:
        """Da su cable corto a cada etiqueta pegada a un pin, a un codo o a otro cable, y aparta las que se leen
        como si fueran de un cable ajeno, menos las de la persona."""
        hand = set(self.state.get("hand", ()))
        for la in [la for la in self.state["labels"] if la["id"] not in hand and (spots.stuck(self.state, la) or spots.misread(self.state, la))]:
            found = self._own_wire(la)
            if found is None:
                continue        # sin sitio: se queda como estaba
            gone, spot = found

            def change(la=la, gone=gone, spot=spot) -> None:
                self.link.do("delete", ids=gone)
                self.refresh()
                self._tag(*spot, la["text"], la["kind"])

            try:
                self.keeping_nets(change)
            except Broken:
                raise
            except SheetError:
                continue

    def _own_wire(self, la: dict) -> tuple[list[str], spots.Spot] | None:
        """Qué se borra y dónde va la etiqueta con su cable. No toca la hoja."""
        at = cell(la["at"])
        bare = {**self.state, "labels": [o for o in self.state["labels"] if o["id"] != la["id"]]}
        net = wiring.cluster_at(bare, at)

        def look(state: dict, start: Cell, net: wiring.Cluster, starts: set[Cell]) -> spots.Spot | None:
            return spots.label_spot(state, start, spots.exits(state).get(start, (1, 0)), la["text"], la["kind"], net, starts)

        tail = [w for w in net.wires if at in (cell(w["a"]), cell(w["b"]))]
        own = len(tail) == 1 and at not in {cell(p["at"]) for _s, p in net.pins}
        # Con un rabillo propio, correrla desde la punta lo dejaría suelto.
        if not own and spots.stuck(self.state, la) and (spot := look(bare, at, net, {at})):
            return [la["id"]], spot
        starts, gone = spots.ends(bare, net), [la["id"]]
        if own:
            # El rabillo que solo llevaba a ella sobra: se busca en el resto de la red.
            bare["wires"] = [w for w in bare["wires"] if w["id"] != tail[0]["id"]]
            at = next(c for c in (cell(tail[0]["a"]), cell(tail[0]["b"])) if c != at)
            net, gone = wiring.cluster_at(bare, at), [*gone, tail[0]["id"]]
            starts = spots.ends(bare, net)
        spot = look(bare, at, net, starts)
        return (gone, spot) if spot else None

    def power(self, name: str, pin: str) -> str:
        """Pone un símbolo de alimentación (GND, +5V, +3V3) y lo une al pin."""
        s, p = self.pin(pin)
        plain = name.split(":")[-1]
        lib = name if ":" in name else f"power:{name}"
        at = cell(p["at"])
        net = wiring.cluster_at(self.state, at)
        if any(o["power"] and net_name(o) == plain for o, _p in net.pins):
            return f"{pin} ya estaba en {plain}"
        out = wiring.outward(p["at"], s["body"])
        down = 1 if spots.is_ground(plain) else -1
        best = spots.power_place(self.state, at, out, plain, down, net)
        if best is None or best[0] > spots.BEND:
            # Recto no cabe: mejor colgar del mismo símbolo si está al lado.
            for o in self.state["symbols"]:
                if o["power"] and net_name(o) == plain and o["pins"]:
                    path = spots.short_path(self.state, net, wiring.cluster_at(self.state, cell(o["pins"][0]["at"])), 1)
                    if path and (best is None or sum(spots.measure(self.state, path)[:2]) < best[0]):
                        self.draw([mm(c) for c in path])
                        return ""
        if best is None:
            self.label(pin, plain, "global")
            return f"no había hueco para el símbolo; puse la etiqueta global {plain}"
        x, y = mm(best[1])
        done = self.link.do("symbol", lib=lib, x=x, y=y)
        if spot := names.best({**self.state, "symbols": []}, done):
            done = self.link.do("edit", id=done["id"], names=names.order(*spot[:2]))
        self.refresh()
        self._pause()
        self.link.ours[done["id"]] = tuple(done["at"])
        if cell(done["pins"][0]["at"]) == best[1]:
            self.draw([mm(c) for c in best[2]])
            return ""
        if self._wire(at, cell(done["pins"][0]["at"])):
            return ""
        self.link.do("delete", ids=[done["id"]])
        self.refresh()
        self.label(pin, plain, "global")
        return f"no cabía el símbolo; puse la etiqueta global {plain}"

    def _release(self, symbol: dict, pin: dict, touching: bool = False) -> Cell | None:
        """Suelta un pin de su red y la deja entera sin él. Devuelve dónde quedó la red.

        Con `touching` cuenta también lo que se apoya en el propio pin (la pieza se va a mover)."""
        start = cell(pin["at"])
        # Donde la red tiene algo más: nudos, etiquetas, pines y finales de cable.
        stops = {cell(at): at for at in
                 [j["at"] for j in self.state["junctions"]] + [la["at"] for la in self.state["labels"]]
                 + [p["at"] for s in self.state["symbols"] for p in s["pins"]]
                 + [p["at"] for _o, p in wiring.ports(self.state)]}
        wires = {w["id"]: (cell(w["a"]), cell(w["b"]), w) for w in self.state["wires"]}
        gone: list[str] = []
        ends: list[Cell] = []
        keep: list[list] = []
        for first in [k for k, w in wires.items() if start in w[:2]]:
            # Cada cable se quita desde el pin hasta donde la red sigue por otro lado.
            key, here = first, start
            while key not in gone:
                a, b, w = wires[key]
                far, far_at = (b, w["b"]) if here == a else (a, w["a"])
                gone.append(key)
                left = {k: v for k, v in wires.items() if k not in gone}
                points = {**stops, **{c: at for u, v, o in left.values()
                                      for c, at in ((u, o["a"]), (v, o["b"]))}}
                middle = [c for c in points if c not in (here, far) and wiring.on_segment(c, here, far)]
                if middle:      # algo se apoya en medio: el resto del cable se queda
                    here = min(middle, key=lambda c: abs(c[0] - here[0]) + abs(c[1] - here[1]))
                    keep.append([points[here], far_at])
                    break
                here = far
                nexts = [k for k, v in left.items() if here in v[:2]]
                if here in stops or len(nexts) != 1 \
                        or any(wiring.on_segment(here, *v[:2]) for k, v in left.items() if k not in nexts):
                    break
                key = nexts[0]
            ends.append(here)
        if touching and (any(cell(la["at"]) == start for la in self.state["labels"])
                         or any(cell(p["at"]) == start for s in self.state["symbols"]
                                if s["id"] != symbol["id"] for p in s["pins"])):
            ends.insert(0, start)
        if gone:
            self.link.do("delete", ids=gone)
            for points in keep:
                self.link.do("wire", points=points)
            self.refresh()
            self._pause(0.5)
        alive = []
        for end in ends:
            rest = wiring.cluster_at(self.state, end)
            if rest.wires or rest.pins or rest.labels or rest.ports:
                # En medio de un cable podría cruzar otra red después; en un extremo, no.
                tips = {cell(w[k]) for w in rest.wires for k in "ab"} | {cell(p["at"]) for _s, p in rest.pins} \
                    | {cell(la["at"]) for la in rest.labels} | {cell(p["at"]) for _o, p in rest.ports}
                alive.append(min(tips, key=lambda c: (abs(c[0] - end[0]) + abs(c[1] - end[1]), c)))
        # Si el pin hacía de unión entre varios cables, se unen entre ellos.
        for other in alive[1:]:
            self._wire(alive[0], other)
        return alive[0] if alive else None

    def unused(self, pins: list[str]) -> None:
        """Marca con una X las patillas que no se usan. Con algo ya unido, no."""
        for name in pins:
            s, p = self.pin(name)
            net = wiring.cluster_at(self.state, cell(p["at"]))
            if net.wires or net.labels or len(net.pins) > 1:
                raise SheetError(f"{name} está unido a algo: la X es para una patilla que se queda al aire.")
            if not p.get("nc"):
                self.link.do("nc", id=s["id"], num=p["num"])
        self.refresh()

    def disconnect(self, pins: list[str]) -> None:
        for name in pins:
            s, p = self.pin(name)
            end = self._release(s, p)
            if end is None:
                continue
            # Un símbolo de alimentación que se queda solo se va con su cable.
            rest = wiring.cluster_at(self.state, end)
            if not rest.wires and len(rest.pins) == 1 and rest.pins[0][0]["power"]:
                self.link.do("delete", ids=[rest.pins[0][0]["id"]])
                self.refresh()

    # ---- limpieza ----

    @staticmethod
    def _pins_of(cluster: wiring.Cluster) -> set[str]:
        return {f"{s['ref']}.{p['num']}" for s, p in cluster.pins if not s["power"]}

    def loose_items(self, state: dict | None = None) -> dict[str, tuple[str, dict, set[str]]]:
        """Etiquetas, cables y símbolos de alimentación que no llegan a ningún pin de una pieza:
        id -> (tipo, item, pines de su red). Lo mismo que el ERC daría por suelto."""
        state = state or self.state
        found: list[wiring.Cluster] = []

        def net_at(c: Cell) -> wiring.Cluster:
            for net in found:
                if c in net.cells:
                    return net
            net = wiring.cluster_at(state, c)
            found.append(net)
            return net

        items = [("label", la, cell(la["at"])) for la in state["labels"]] \
            + [("wire", w, cell(w["a"])) for w in state["wires"]] \
            + [("power", s, cell(s["pins"][0]["at"])) for s in state["symbols"]
               if s["power"] and s["pins"]]
        out = {}
        for kind, item, at in items:
            pins = self._pins_of(net_at(at))
            out[item["id"]] = (kind, item, pins)
        return out

    def tidy(self, start: dict) -> list[str]:
        """Al terminar: lo que nuestros pasos dejaron suelto se borra o vuelve con su red.

        `start` es la hoja antes de los pasos. Lo que la persona ya tenía suelto no se toca. Una
        etiqueta suelta vuelve a la red que nombraba si sus pines siguen juntos; si no, se quita."""
        before = self.loose_items(start)
        was_loose = {i for i, (_k, _it, pins) in before.items() if not pins}
        notes: list[str] = []
        now = self.loose_items(self.refresh())
        labels = [(i, it) for i, (k, it, pins) in now.items()
                  if k == "label" and not pins and i not in was_loose and i not in self.state["hand"]]
        for item_id, la in labels:
            named = before.get(item_id, ("", None, set()))[2]
            self.link.do("delete", ids=[item_id])
            self.refresh()
            here = {p: wiring.cluster_at(self.state, cell(self.pin(p)[1]["at"]))
                    for p in sorted(named) if self._exists(p)}
            best = max(here, key=lambda p: (len(self._pins_of(here[p]) & named), p), default=None)
            if best is None:
                notes.append(f"quité la etiqueta {la['text']}: su red ya no existe")
                continue
            texts = {x["text"] for x in here[best].labels}
            if la["text"] in texts:
                continue
            if texts:
                notes.append(f"quité la etiqueta {la['text']}: su red ya se llama "
                             + ", ".join(sorted(texts)))
                continue
            self.label(best, la["text"], la.get("kind") or "local")
            notes.append(f"volví a poner la etiqueta {la['text']} en su red, junto a {best}")
        now = self.loose_items(self.refresh())
        gone = [i for i, (k, _it, pins) in now.items()
                if k in ("wire", "power") and not pins and i not in was_loose and i not in self.state["hand"]]
        if gone:
            self.link.do("delete", ids=gone)
            self.refresh()
            wires = sum(1 for i in gone if now[i][0] == "wire")
            power = len(gone) - wires
            parts = [f"{wires} cables" if wires else "", f"{power} símbolos de alimentación" if power else ""]
            notes.append("quité " + " y ".join(p for p in parts if p) + " que ya no llegaban a ningún pin")
        return notes

    def polish(self) -> None:
        """Vuelve a poner los nombres y la alimentación nuestros que hayan quedado encima de algo
        o con un codo que ya no hace falta, y deja un solo símbolo por línea."""
        for item in [*self.state["labels"], *(s for s in self.state["symbols"] if s["power"] and s["pins"])]:
            is_power = "pins" in item
            here = {i["id"] for key in ("symbols", "labels") for i in self.state[key]}
            if item["id"] not in here or not self._is_ours(item) or (is_power and item["rot"] in (90, 270)):
                continue        # el acostado junto a su patilla ya está en su sitio
            net = wiring.cluster_at(self.state, cell(item["pins"][0]["at"] if is_power else item["at"]))
            if is_power and any(o["power"] and o["id"] != item["id"] and net_name(o) == net_name(item)
                                for o, _p in net.pins):
                self._release(item, item["pins"][0])
                self.link.do("delete", ids=[item["id"]])
                self.refresh()
                continue
            pins = [(s, p) for s, p in net.pins if not s["power"]]
            if len(pins) != 1 or len(net.labels) + len(net.pins) != 2:
                continue
            busy = spots.Occupied(self.state, {item["id"], *(w["id"] for w in net.wires)})
            boxes = [_grow(b, -0.4) for b in (item["texts"] if is_power else [item["box"]])]
            ends = [cell(w[k]) for w in net.wires for k in "ab"]
            straight = not ends or any(len({e[k] for e in ends}) == 1 for k in (0, 1))     # sin cable, pegado al pin
            twin = not is_power and any(
                la["text"] == item["text"] and la["kind"] == item["kind"] and cell(la["at"]) not in net.cells
                and spots.short_path(self.state, net, wiring.cluster_at(self.state, cell(la["at"])))
                for la in self.state["labels"])
            if straight and not twin and all(busy.free(b) for b in boxes):
                continue
            [(s, p)] = pins
            self._hang(f"{s['ref']}.{p['num']}", self._take_hung(s, p))

    # ---- bloques ----

    def _framed(self, title: str) -> dict[str, Box]:
        """El título y el marco de un bloque ya dibujado: id -> caja."""
        for t in self.state["others"]:
            if t["kind"] == "text" and t.get("text") == title:
                for f in self.state["others"]:
                    if f["kind"] == "frame" and abs(f["box"][0] - t["box"][0]) < 4 \
                            and abs(f["box"][1] - t["box"][1]) < 4:
                        return {f["id"]: f["box"], t["id"]: t["box"]}
        return {}

    def _group(self, refs: list[str]) -> tuple[dict[str, dict[str, dict]], bool]:
        """Unas piezas con su alimentación, sus nombres y los cables entre ellas, y si alguno de
        sus cables sale hacia otra pieza."""
        names = {r.strip().lower() for r in refs}
        parts = [s for r in refs for s in self.symbols(r)]
        out: dict[str, dict[str, dict]] = {"symbols": {s["id"]: s for s in parts}, "wires": {}, "labels": {}}
        leaves = False
        for s in parts:
            for p in s["pins"]:
                net = wiring.cluster_at(self.state, cell(p["at"]))
                if any(not o["power"] and o["ref"].lower() not in names for o, _p in net.pins):
                    leaves = True
                    continue
                out["symbols"].update({o["id"]: o for o, _p in net.pins})
                out["wires"].update({w["id"]: w for w in net.wires})
                out["labels"].update({la["id"]: la for la in net.labels})
        return out, leaves

    @staticmethod
    def _extent(group: dict[str, dict[str, dict]]) -> Box:
        return _union([b for s in group["symbols"].values() for b in (room(s), *s["texts"])]
                      + [spots.line(w["a"], w["b"]) for w in group["wires"].values()]
                      + [la["box"] for la in group["labels"].values()])

    def _frame(self, title: str, box: Box) -> None:
        """Dibuja el marco, o lo cambia si ya no está justo ahí."""
        old = self._framed(title)
        if not old or max(abs(a - b) for a, b in zip(next(iter(old.values())), box)) > 0.5:
            if old:
                out = next(iter(old.values()))          # y los cuadros de dentro, que se dibujan al final
                inner = [c["id"] for c in self.state["cells"] if c["id"] not in self.state["hand"]
                         and out[0] <= c["box"][0] and out[1] <= c["box"][1] and c["box"][2] <= out[2] and c["box"][3] <= out[3]]
                self.link.do("delete", ids=[*old, *inner])
            self.link.do("block", x0=box[0], y0=box[1], x1=box[2], y1=box[3], text=title)
            self.refresh()
            self.show(box)
            self._pause()

    def block(self, title: str, refs: list[str]) -> str:
        """Enmarca unas piezas y les pone título; si pisan otro bloque, las aparta juntas. Con el
        mismo título, rehace el marco."""
        group, leaves = self._group(refs)
        inner = self._extent(group)
        old = self._framed(title)
        ids = {*old, *(i for kind in group.values() for i in kind)}
        frames = [_grow(o["box"], GRID / 2) for o in self.state["others"]
                  if o["kind"] == "frame" and o["id"] not in old]
        seen = spots.Occupied(self.state, ids)
        others = [(s["ref"], s["body"]) for s in self.state["symbols"] if s["id"] not in ids]

        def around(by: float) -> Box:
            # Nunca más estrecho que su título.
            more = max(0.0, len(title) * TITLE + 3 - (inner[2] - inner[0] + 2 * by))
            # En la rejilla: así los marcos vecinos quedan alineados justo.
            return (math.floor((inner[0] - by) / GRID) * GRID, math.floor((inner[1] - by - 4) / GRID) * GRID,
                    math.ceil((inner[2] + by + more) / GRID) * GRID, math.ceil((inner[3] + by) / GRID) * GRID)

        def fits(b: Box) -> bool:
            return spots.on_page(b, self.state["page"]) \
                and not any(_touch(b, f) for f in frames) and not any(_touch(b, o) for o in seen.boxes)

        box = next((b for b in map(around, (3.0, 1.5)) if fits(b)), None)
        if box is None:
            box = around(3.0)
            parts = [s for s in group["symbols"].values() if not s["power"]]
            while not leaves and all(self._is_ours(s) for s in parts):
                step = 2 * GRID
                far = sorted(((dx * step, dy * step) for dx in range(-110, 111) for dy in range(-75, 76)),
                             key=lambda d: d[0] ** 2 + d[1] ** 2)
                # Ni encima de un cable ajeno: un pin apoyado en él uniría dos redes.
                shift = next((d for d in far for b in [(box[0] + d[0], box[1] + d[1], box[2] + d[0], box[3] + d[1])]
                              if fits(b) and not any(_touch(b, w) for w in seen.wires)), None)
                if shift:
                    self._shift(group, *shift)
                    box = box[0] + shift[0], box[1] + shift[1], box[2] + shift[0], box[3] + shift[1]
                if shift or not self.grow_page():
                    break
                seen = spots.Occupied(self.state, ids)      # el cajetín se fue a otra esquina
        self.link.blocks[title] = list(refs)
        self._frame(title, box)
        hit = [ref for ref, b in others if _touch(box, b)]
        if not hit and not any(_touch(box, f) for f in frames):
            return ""
        why = "; sus cables llegan a otro bloque, únelos con etiquetas (label) para poder apartarlo" \
            if leaves else ""
        return f"el marco {title} pisa " + (", ".join(hit[:5]) if hit else "otro marco") \
            + ": separa los bloques" + why

    def _shift(self, group: dict[str, dict[str, dict]], dx: float, dy: float) -> None:
        """Lleva un grupo entero a otro sitio sin cambiar su dibujo."""
        self.link.do("delete", ids=[*group["wires"], *group["labels"]])
        for s in group["symbols"].values():
            done = self.link.do("edit", id=s["id"], x=snap(s["at"][0] + dx), y=snap(s["at"][1] + dy))
            self.link.ours[s["id"]] = tuple(done["at"])
        for w in group["wires"].values():
            self.link.do("wire", points=[(round(w[k][0] + dx, 4), round(w[k][1] + dy, 4)) for k in "ab"])
        for la in group["labels"].values():
            at = round(la["at"][0] + dx, 4), round(la["at"][1] + dy, 4)
            done = self.link.do("label", x=at[0], y=at[1], text=la["text"], kind=la["kind"],
                                side=la.get("side", "right"), size=names.SMALL)
            if done.get("id"):
                self.link.ours[done["id"]] = at
        self.refresh()
        self._pause()

    def reframe(self) -> list[str]:
        """Los marcos siguen a sus piezas cuando se movieron o cambió lo que cuelga de ellas."""
        notes = []
        for title, refs in list(self.link.blocks.items()):
            here = [r for r in refs if any(s["ref"].lower() == r.strip().lower() for s in self.state["symbols"])]
            if not here or not self._framed(title):
                del self.link.blocks[title]         # lo quitó la persona, o ya no hay nada dentro
                continue
            if note := self.block(title, here):
                notes.append(note)
        if notes and self._spread():
            return ["repartí los bloques por la hoja para que no se pisen"]
        return notes

    def hold(self) -> None:
        """Los marcos abarcan todo lo de sus piezas, etiquetas incluidas. Solo crecen: nada cambia de sitio."""
        from . import tree
        for title, refs in tree.titles_of(self.refresh()).items():
            old = self._framed(title)
            if not refs or old.keys() & self.state["hand"]:
                continue
            group, _leaves = self._group(refs)
            box, inner = next(iter(old.values())), self._extent(group)
            if box[0] <= inner[0] and box[1] <= inner[1] and inner[2] <= box[2] and inner[3] <= box[3]:
                continue
            self._frame(title, (min(box[0], inner[0] - 1.5), min(box[1], inner[1] - 5.5), max(box[2], inner[2] + 1.5), max(box[3], inner[3] + 1.5)))

    def _spread(self) -> bool:
        """Reparte todos los bloques a la vez cuando de uno en uno no cupieron."""
        groups: dict[str, tuple[dict, Box]] = {}
        ids: set[str] = set()
        for title, refs in self.link.blocks.items():
            group, leaves = self._group(refs)
            if leaves or not all(self._is_ours(s) for s in group["symbols"].values() if not s["power"]):
                return False
            inner = self._extent(group)
            groups[title] = group, (inner[0] - 3, inner[1] - 7, inner[2] + 3, inner[3] + 3)
            ids |= {*self._framed(title), *(i for kind in group.values() for i in kind)}
        width, height = self.state["page"]
        seen = spots.Occupied(self.state, ids)
        fixed = [*seen.boxes, *seen.wires,
                 *(o["box"] for o in self.state["others"] if o["kind"] == "frame" and o["id"] not in ids)]
        step = 2 * GRID
        # Primero moviendo lo menos posible; si no, apretándolos desde arriba a la izquierda.
        tries: list[tuple[Callable, Callable]] = [
            (lambda b: (b[0] - b[2]) * (b[3] - b[1]), lambda b, x, y: (x - b[0]) ** 2 + (y - b[1]) ** 2),
            (lambda b: b[0] + b[1], lambda b, x, y: x + y),
            (lambda b: b[0], lambda b, x, y: (x, y)),
            (lambda b: (b[0] - b[2]) * (b[3] - b[1]), lambda b, x, y: (x, y)),
            (lambda b: b[1] - b[3], lambda b, x, y: (y, x))]
        for order, taste in tries:
            put: dict[str, tuple[float, float]] = {}
            taken = list(fixed)
            for title, (_g, b) in sorted(groups.items(), key=lambda g: order(g[1][1])):
                best = None
                x0, y0 = b[0] - int((b[0] - 11.5) / step) * step, b[1] - int((b[1] - 11.5) / step) * step
                for i in range(int((width - 11.5 - x0 - (b[2] - b[0])) / step) + 1):
                    for j in range(int((height - 11.5 - y0 - (b[3] - b[1])) / step) + 1):
                        x, y = x0 + i * step, y0 + j * step
                        here = x, y, x + b[2] - b[0], y + b[3] - b[1]
                        cost = taste(b, x, y)
                        if (best is None or cost < best[0]) and not any(_touch(here, t) for t in taken):
                            best = cost, here
                if best is None:
                    break
                taken.append(_grow(best[1], GRID))
                put[title] = best[1][0] - b[0], best[1][1] - b[1]
            else:
                for title, (group, b) in groups.items():
                    dx, dy = put[title]
                    if abs(dx) + abs(dy) > 0.1:
                        self._shift(group, dx, dy)
                    self._frame(title, (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy))
                return True
        return False

    def _exists(self, pin: str) -> bool:
        try:
            self.pin(pin)
            return True
        except SheetError:
            return False

    def finish(self) -> None:
        try:
            if self.touched:
                self.refresh()
                self.show(self.touched)
            self.link.do("finish")
        except EditorError:
            pass
