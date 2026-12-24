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
ROOMY = 180.0, 120.0    # hasta este tamaño (mm) el circuito entero se lee en pantalla
FRAMES = 5          # dibujos intermedios de un cable que crece


class SheetError(ValueError):
    """Un paso mal pedido; la IA puede corregirlo."""


def _grow(box, by: float) -> Box:
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def _touch(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _union(boxes) -> Box:
    return min(b[0] for b in boxes), min(b[1] for b in boxes), \
        max(b[2] for b in boxes), max(b[3] for b in boxes)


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
        self.touched: Box | None = None     # por dónde se dibujó
        self.seen: Box | None = None        # lo que se está enseñando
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
            + [o["box"] for o in self.state["others"]]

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
        spots = sorted(((dx, dy) for dx in range(-14, 15) for dy in range(-14, 15)),
                       key=lambda d: (d[0] ** 2 + d[1] ** 2, abs(d[1])))
        width, height = self.state["page"]
        for dx, dy in spots:
            x, y = dx * step, dy * step
            moved = at(box)
            inside = moved[0] > 10 and moved[1] > 10 and moved[2] < width - 10 and moved[3] < height - 10
            if (inside or (dx, dy) == (0, 0)) and not any(_touch(moved, b) for b in around) \
                    and not any(_touch(at(t), b) for t in own for b in about):
                return x, y
        return None

    def place(self, lib: str, x: float, y: float, **options) -> tuple[dict, str]:
        """Pone una pieza. Si cae encima de algo, la corre al hueco más cercano."""
        order = {k: v for k, v in options.items() if v not in (None, "")}
        done = self.link.do("symbol", lib=lib, x=snap(x), y=snap(y), **order)
        self._pause()
        note = ""
        # Tocar solo con la punta de un pin es conectar, no estorbar.
        shift = self._free_shift(done, inset=0.2)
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
                    self._release(s, p)
        ids = [s["id"] for ref in refs for s in self.symbols(ref)]
        self.link.do("delete", ids=ids)
        self.refresh()
        self._pause()

    def clear(self) -> str:
        """Vacía la hoja. Las hojas que cuelgan de ella se quedan: borrarlas perdería su dibujo."""
        s = self.refresh()
        ids = [i["id"] for key in ("symbols", "wires", "labels", "junctions") for i in s[key]] \
            + [o["id"] for o in s["others"] if o["kind"] != "sheet"]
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
        loose = [num for num, end in ends.items() if not self._wire(now[num], end)]
        for first, *rest in joined:
            for num in rest:
                if num not in loose and now[num] not in wiring.cluster_at(self.state, now[first]).cells \
                        and not self._wire(now[first], now[num]):
                    loose.append(num)
        return [f"{ref}.{num}" for num in loose]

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
        return bool(rest.wires or rest.labels or any(o["id"] != symbol for o, _p in rest.pins))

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
        if b in one.cells:
            return True
        path = wiring.find_path(self.state, self._ends(one), self._ends(two), self._exits())
        if path is None:
            return False
        if path:
            self.draw([mm(c) for c in path])
        return True

    def _ends(self, net: wiring.Cluster) -> set[Cell]:
        """Dónde puede empezar un cable: no en un cruce, que juntaría la otra red."""
        mine = {w["id"] for w in net.wires}
        others = [(cell(w["a"]), cell(w["b"])) for w in self.state["wires"] if w["id"] not in mine]
        return {c for c in net.cells if not any(wiring.on_segment(c, *w) for w in others)}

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
            self.label(pin, name.split(":")[-1], "global")
            return f"no había hueco para el símbolo; puse la etiqueta global {name.split(':')[-1]}"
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

    def _release(self, symbol: dict, pin: dict, touching: bool = False) -> Cell | None:
        """Suelta un pin de su red y la deja entera sin él. Devuelve dónde quedó la red.

        Con `touching` cuenta también lo que se apoya en el propio pin (la pieza se va a mover)."""
        start = cell(pin["at"])
        # Donde la red tiene algo más: nudos, etiquetas, pines y finales de cable.
        stops = {cell(at): at for at in
                 [j["at"] for j in self.state["junctions"]] + [la["at"] for la in self.state["labels"]]
                 + [p["at"] for s in self.state["symbols"] for p in s["pins"]]}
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
            if rest.wires or rest.pins or rest.labels:
                # En medio de un cable podría cruzar otra red después; en un extremo, no.
                tips = {cell(w[k]) for w in rest.wires for k in "ab"} | {cell(p["at"]) for _s, p in rest.pins} \
                    | {cell(la["at"]) for la in rest.labels}
                alive.append(min(tips, key=lambda c: (abs(c[0] - end[0]) + abs(c[1] - end[1]), c)))
        # Si el pin hacía de unión entre varios cables, se unen entre ellos.
        for other in alive[1:]:
            self._wire(alive[0], other)
        return alive[0] if alive else None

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
                  if k == "label" and not pins and i not in was_loose]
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
                if k in ("wire", "power") and not pins and i not in was_loose]
        if gone:
            self.link.do("delete", ids=gone)
            self.refresh()
            wires = sum(1 for i in gone if now[i][0] == "wire")
            power = len(gone) - wires
            parts = [f"{wires} cables" if wires else "", f"{power} símbolos de alimentación" if power else ""]
            notes.append("quité " + " y ".join(p for p in parts if p) + " que ya no llegaban a ningún pin")
        return notes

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
