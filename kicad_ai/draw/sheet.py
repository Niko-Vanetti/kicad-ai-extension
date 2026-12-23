# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cambios en la hoja abierta, uno a uno y a la vista. Cada uno se deshace con Ctrl+Z."""

from __future__ import annotations

import time

from . import wiring
from .link import EditorError, EditorLink
from .wiring import GRID, Box, Cell, Point, cell, mm, snap

PAUSE_S = 0.12      # entre pasos, para que se pueda seguir con la vista
FRAMES = 5          # dibujos intermedios de un cable que crece


class SheetError(ValueError):
    """Un paso mal pedido; la IA puede corregirlo."""


def _grow(box, by: float) -> Box:
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def _touch(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def room(symbol: dict) -> Box:
    """Cuerpo y pines de una pieza."""
    xs = [symbol["body"][0], symbol["body"][2], *(p["at"][0] for p in symbol["pins"])]
    ys = [symbol["body"][1], symbol["body"][3], *(p["at"][1] for p in symbol["pins"])]
    return min(xs), min(ys), max(xs), max(ys)


class LiveSheet:
    def __init__(self, link: EditorLink, pause_s: float = PAUSE_S) -> None:
        self.link = link
        self.pause_s = pause_s
        self.state: dict = {}
        self.refresh()

    def refresh(self) -> dict:
        self.state = self.link.do("state")
        return self.state

    def _pause(self, times: float = 1.0) -> None:
        if self.pause_s:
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
            for s in parts:
                for p in s["pins"]:
                    if p[key].lower() == pin.lower():
                        return s, p
        pins = ", ".join(f"{p['num']}={p['name']}" if p["name"] not in ("", "~", p["num"]) else p["num"]
                         for s in parts for p in s["pins"])
        raise SheetError(f"{ref} no tiene el pin {pin}. Tiene: {pins}.")

    # ---- vista ----

    def show(self, box: Box) -> None:
        self.link.do("view", x0=box[0], y0=box[1], x1=box[2], y1=box[3])

    # ---- piezas ----

    def _taken(self, but: str = "") -> list[Box]:
        return [room(s) for s in self.state["symbols"] if s["id"] != but] \
            + [o["box"] for o in self.state["others"]]

    def _free_shift(self, box: Box, but: str) -> tuple[float, float] | None:
        """El menor desplazamiento que saca la pieza de encima de otras y de los cables."""
        boxes = [_grow(b, GRID * 0.9) for b in self._taken(but)]
        for w in self.state["wires"]:
            boxes.append((min(w["a"][0], w["b"][0]) - 0.1, min(w["a"][1], w["b"][1]) - 0.1,
                          max(w["a"][0], w["b"][0]) + 0.1, max(w["a"][1], w["b"][1]) + 0.1))
        step = 2 * GRID
        spots = sorted(((dx, dy) for dx in range(-14, 15) for dy in range(-14, 15)),
                       key=lambda d: (d[0] ** 2 + d[1] ** 2, abs(d[1])))
        width, height = self.state["page"]
        for dx, dy in spots:
            moved = (box[0] + dx * step, box[1] + dy * step, box[2] + dx * step, box[3] + dy * step)
            inside = moved[0] > 10 and moved[1] > 10 and moved[2] < width - 10 and moved[3] < height - 10
            if (inside or (dx, dy) == (0, 0)) and not any(_touch(moved, b) for b in boxes):
                return dx * step, dy * step
        return None

    def place(self, lib: str, x: float, y: float, **options) -> tuple[dict, str]:
        """Pone una pieza. Si cae encima de algo, la corre al hueco más cercano."""
        order = {k: v for k, v in options.items() if v not in (None, "")}
        done = self.link.do("symbol", lib=lib, x=snap(x), y=snap(y), **order)
        self._pause()
        box, note = room(done), ""
        # Tocar solo con la punta de un pin es conectar, no estorbar.
        shift = self._free_shift((box[0] + 0.2, box[1] + 0.2, box[2] - 0.2, box[3] - 0.2), done["id"])
        if shift and shift != (0, 0):
            at = done["at"]
            done = self.link.do("edit", id=done["id"], x=snap(at[0] + shift[0]),
                                y=snap(at[1] + shift[1]))
            note = "la corrí a un hueco libre"
        self.refresh()
        self.show(_grow(room(done), 5))
        self._pause()
        return done, note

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
                    self._release(p)
        ids = [s["id"] for ref in refs for s in self.symbols(ref)]
        self.link.do("delete", ids=ids)
        self.refresh()
        self._pause()

    def move(self, ref: str, x: float | None, y: float | None, rot: float | None = None,
             mirror: str | None = None) -> list[str]:
        """Mueve una pieza y vuelve a llevar sus cables. Devuelve lo que no pudo unir."""
        [s, *more] = self.symbols(ref)
        if more:
            raise SheetError(f"{ref} tiene varias unidades: muévela a mano.")
        ends = {p["num"]: self._release(p) for p in s["pins"]}
        order = {k: v for k, v in (("rot", rot), ("mirror", mirror)) if v is not None}
        if x is not None and y is not None:
            order.update(x=snap(x), y=snap(y))
        self.link.do("edit", id=s["id"], **order)
        self.refresh()
        self._pause()
        loose = []
        for num, end in ends.items():
            if end is None:
                continue
            _s, p = self.pin(f"{ref}.{num}")
            if not self._wire(cell(p["at"]), end):
                loose.append(f"{ref}.{num}")
        return loose

    # ---- cables ----

    def _exits(self) -> dict[Cell, Cell]:
        return {cell(p["at"]): wiring.outward(p["at"], s["body"])
                for s in self.state["symbols"] for p in s["pins"]}

    def draw(self, points: list[Point]) -> None:
        if self.pause_s:
            for part in wiring.grow(points, FRAMES):
                self.link.do("ghost", points=part)
        self.link.do("wire", points=points)
        self.refresh()
        self._pause(0.5)

    def _wire(self, a: Cell, b: Cell) -> bool:
        one, two = wiring.cluster_at(self.state, a), wiring.cluster_at(self.state, b)
        path = wiring.find_path(self.state, one.cells, two.cells, self._exits())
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
        self.show(_grow((min(pa["at"][0], pb["at"][0]), min(pa["at"][1], pb["at"][1]),
                         max(pa["at"][0], pb["at"][0]), max(pa["at"][1], pb["at"][1])), 5))
        if self._wire(cell(pa["at"]), cell(pb["at"])):
            return ""
        # Sin camino limpio: el mismo nombre de red en los dos lados.
        name = f"{sa['ref']}_{pa['name'] if pa['name'] not in ('', '~') else pa['num']}"
        self.label(a, name)
        self.label(b, name)
        return f"no cabía un cable limpio; los uní con la etiqueta {name}"

    def label(self, pin: str, text: str, kind: str = "local") -> None:
        s, p = self.pin(pin)
        out = wiring.outward(p["at"], s["body"])
        side = {(1, 0): "right", (-1, 0): "left", (0, -1): "up", (0, 1): "down"}[out]
        at = cell(p["at"])
        ahead = [(at[0] + out[0] * i, at[1] + out[1] * i) for i in (1, 2)]
        walls = wiring.Obstacles(self.state, {at})
        busy = len(wiring.cluster_at(self.state, at).cells) > 1
        if not busy and not any(c in walls.hard or c in walls.across for c in ahead):
            self.draw([mm(at), mm(ahead[-1])])
            at = ahead[-1]
        x, y = mm(at)
        self.link.do("label", x=x, y=y, text=text, kind=kind, side=side)
        self.refresh()
        self._pause()

    def power(self, name: str, pin: str) -> str:
        """Pone un símbolo de alimentación (GND, +5V, +3V3) y lo une al pin."""
        s, p = self.pin(pin)
        ground = "GND" in name.upper() or name.upper().startswith("VSS") or name.startswith("-")
        px, py = p["at"]
        out = wiring.outward(p["at"], s["body"])
        down = 1 if ground else -1
        spots = sorted(((dx, dy) for dx in range(-6, 7) for dy in range(0, 7)),
                       key=lambda d: (abs(d[0] - out[0] * 2) + abs(d[1] - (2 if out[1] in (0, down) else 4)),
                                      abs(d[0])))
        taken = [_grow(b, GRID * 0.9) for b in self._taken()]
        walls = wiring.Obstacles(self.state, set())
        for dx, dy in spots:
            x, y = px + dx * GRID, py + down * dy * GRID
            box = (x - 2.6, min(y, y + down * 2.6), x + 2.6, max(y, y + down * 2.6))
            at = cell((x, y))
            if (dx, dy) == (0, 0) or any(_touch(box, b) for b in taken) \
                    or at in walls.hard or at in walls.across:
                continue
            break
        else:
            x, y = px + out[0] * 2 * GRID, py + down * 4 * GRID
        lib = name if ":" in name else f"power:{name}"
        done = self.link.do("symbol", lib=lib, x=snap(x), y=snap(y))
        self.refresh()
        self._pause()
        if self._wire(cell(p["at"]), cell(done["pins"][0]["at"])):
            return ""
        self.link.do("delete", ids=[done["id"]])
        self.refresh()
        self.label(pin, name, "global")
        return f"no cabía el símbolo; puse la etiqueta global {name}"

    def _release(self, pin: dict) -> Cell | None:
        """Suelta un pin de su red y la deja entera sin él. Devuelve dónde quedó la red."""
        start = cell(pin["at"])
        joints = {cell(j["at"]) for j in self.state["junctions"]}
        labels = {cell(la["at"]) for la in self.state["labels"]}
        pins = {cell(p["at"]) for s in self.state["symbols"] for p in s["pins"]}
        wires = [(w["id"], cell(w["a"]), cell(w["b"])) for w in self.state["wires"]]
        gone: list[str] = []
        ends: list[Cell] = []
        for first in [w for w in wires if start in (w[1], w[2])]:
            # Cada cable se quita desde el pin hasta donde la red sigue por otro lado.
            wire, here = first, start
            while True:
                gone.append(wire[0])
                here = wire[2] if here == wire[1] else wire[1]
                left = [w for w in wires if w[0] not in gone]
                nexts = [w for w in left if here in (w[1], w[2])]
                if here in joints or here in labels or here in pins or len(nexts) != 1 \
                        or any(wiring.on_segment(here, w[1], w[2]) for w in left if w not in nexts):
                    break
                wire = nexts[0]
            ends.append(here)
        if not gone:
            return None
        self.link.do("delete", ids=gone)
        self.refresh()
        self._pause(0.5)
        alive = []
        for end in ends:
            rest = wiring.cluster_at(self.state, end)
            if rest.wires or rest.pins or rest.labels:
                alive.append(end)
        # Si el pin hacía de unión entre varios cables, se unen entre ellos.
        for other in alive[1:]:
            self._wire(alive[0], other)
        return alive[0] if alive else None

    def disconnect(self, pins: list[str]) -> None:
        for name in pins:
            _s, p = self.pin(name)
            end = self._release(p)
            if end is None:
                continue
            # Un símbolo de alimentación que se queda solo se va con su cable.
            rest = wiring.cluster_at(self.state, end)
            if not rest.wires and len(rest.pins) == 1 and rest.pins[0][0]["power"]:
                self.link.do("delete", ids=[rest.pins[0][0]["id"]])
                self.refresh()

    def finish(self) -> None:
        try:
            self.link.do("finish")
        except EditorError:
            pass
