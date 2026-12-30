"""Editor de esquemas de mentira: contesta las mismas órdenes que ai_sch_drawer.cpp."""

from __future__ import annotations

import atexit
import copy
import math
import os
import shutil
import tempfile
from pathlib import Path

from kicad_ai.draw.link import EditorLink
from kicad_ai.draw import names as lettering
from kicad_ai.draw.spots import label_box

HOME = tempfile.mkdtemp(prefix="kicad_ai_draw_")     # lo que la IA apunta de estas hojas no va a los datos de nadie
os.environ["KICAD_AI_HOME"] = HOME
atexit.register(shutil.rmtree, HOME, ignore_errors=True)

# cuerpo (x0, y0, x1, y1) y pines {número: (nombre, x, y)} en rotación 0
LIBS = {
    "Device:R": ((-1.02, -2.54, 1.02, 2.54), {"1": ("", 0, -3.81), "2": ("", 0, 3.81)}, "R"),
    "Device:C_Small": ((-1.0, -0.5, 1.0, 0.5), {"1": ("", 0, -2.54), "2": ("", 0, 2.54)}, "C"),
    "Test:Chip": ((-7.62, -7.62, 7.62, 7.62), {
        "1": ("VDD", -10.16, -5.08), "2": ("CFG", -10.16, 0), "3": ("GND", 0, 10.16),
        "4": ("OUT", 10.16, -5.08), "5": ("VM", 0, -10.16)}, "U"),
    "Test:Usb": ((-10.16, -17.78, 10.16, 17.78), {
        "A4": ("VBUS", 15.24, -15.24), "A5": ("CC1", 15.24, -10.16), "B5": ("CC2", 15.24, -7.62),
        "A7": ("D-", 15.24, -2.54), "B7": ("D-", 15.24, 0), "A6": ("D+", 15.24, 2.54), "B6": ("D+", 15.24, 5.08),
        "A1": ("GND", 0, 22.86), "SH": ("SHIELD", -7.62, 22.86)}, "J"),
    "Test:Esd": ((-2.54, -4.06, 2.54, 4.06), {
        "1": ("IO1", -5.08, -1.27), "3": ("IO2", -5.08, 1.27), "6": ("IO1", 5.08, -1.27), "4": ("IO2", 5.08, 1.27),
        "5": ("VBUS", 0, -6.35), "2": ("GND", 0, 6.35)}, "U"),
    "Test:Driver": ((-12.7, -15.24, 12.7, 15.24), {
        "1": ("DVDD", -5.08, -17.78), "13": ("VM", -2.54, -17.78),
        "3": ("MODE", -15.24, -7.62), "4": ("SR", -15.24, -5.08), "5": ("~{ITRIP}", -15.24, -2.54), "6": ("~{OL}", -15.24, 0),
        "7": ("EN", -15.24, 2.54), "8": ("PH", -15.24, 5.08), "9": ("DISABLE", -15.24, 7.62), "11": ("~{SLEEP}", -15.24, 10.16),
        "2": ("OUT1", 15.24, -7.62), "14": ("OUT2", 15.24, -5.08), "24": ("GND", 0, 17.78)}, "U"),
    "Device:C": ((-2.03, -0.76, 2.03, 0.76), {"1": ("", 0, -3.81), "2": ("", 0, 3.81)}, "C"),
    "Device:D": ((-1.27, -1.27, 1.27, 1.27), {"1": ("K", -3.81, 0), "2": ("A", 3.81, 0)}, "D"),
    "Simulation_SPICE:VSIN": ((-2.54, -2.54, 2.54, 2.54),
                              {"1": ("", 0, -5.08), "2": ("", 0, 5.08)}, "V"),
    "Connector:Screw_Terminal_01x02": ((-1.27, -3.81, 1.27, 1.27), {"1": ("Pin_1", -5.08, 0), "2": ("Pin_2", -5.08, 2.54)}, "J"),
    "Connector:TestPoint": ((-0.76, -4.06, 0.76, -2.54), {"1": ("1", 0, 0)}, "TP"),
    "power:GND": ((-1.27, 0, 1.27, 2.54), {"1": ("", 0, 0)}, "#PWR"),
    "power:+5V": ((-1.27, -2.54, 1.27, 0), {"1": ("", 0, 0)}, "#PWR"),
}


def _turn(x, y, rot):
    a = math.radians(-rot)          # en pantalla la Y crece hacia abajo
    return (round(x * math.cos(a) - y * math.sin(a), 4), round(x * math.sin(a) + y * math.cos(a), 4))


def _flip(p, way):
    return (p[0], -p[1]) if way == "x" else (-p[0], p[1]) if way == "y" else p


def _flipped(rot, had, more):
    """Lo que KiCad dice de una pieza al espejarla otra vez: la primera orientación de su lista que da lo mismo."""
    want = [_flip(_flip(_turn(x, y, rot), had), more) for x, y in ((1, 0), (0, 1))]
    return next((r, f) for r, f in [(r, "") for r in (0, 90, 180, 270)] + [(r, "x") for r in (0, 90, 270)] + [(r, "y") for r in (0, 90, 180, 270)]
                if [_flip(_turn(x, y, r), f) for x, y in ((1, 0), (0, 1))] == want)


class FakeEditor:
    def __init__(self) -> None:
        for name in ("de-la-ia.json", "a-mano.json"):       # hoja nueva: sin lo apuntado en la de otra prueba
            (Path(HOME) / name).unlink(missing_ok=True)
        self.items: dict[str, dict] = {}
        self.wires: dict[str, dict] = {}
        self.labels: dict[str, dict] = {}
        self.others: list[dict] = []
        self.log: list[dict] = []
        self.busy = 0
        self.person = None      # {"here", "box", "block"}: dónde trabaja la persona
        self.hand: list[str] = []       # lo que colocó la persona, y cuántos pasos lleva
        self.hand_steps = 0
        self.page = [297, 210]
        self.here, self.saved = "/", {}         # la hoja abierta y las demás
        self.boxes: dict[str, dict] = {}        # cuadros de la hoja principal
        self.texts: list | None = None      # caja de los textos respecto a la pieza
        self.n = 0
        self.past: list[tuple] = []
        self.link = EditorLink()
        self.link.attach(self._order)

    def person_moves(self, ref: str, dx: float, dy: float) -> None:
        """La persona arrastra una pieza con el ratón: no pasa por las órdenes de la IA."""
        item = next(i for i in self.items.values() if self._symbol(i)["ref"] == ref)
        item["x"], item["y"] = item["x"] + dx, item["y"] + dy
        self.hand.append(self._symbol(item)["id"])
        self.hand_steps += 1

    def _order(self, call: int, order: dict) -> None:
        self.log.append(order)
        self.link.answer(call, self.do(order))

    def _bags(self) -> tuple:
        return self.items, self.wires, self.labels, self.others, self.page

    def _id(self) -> str:
        self.n += 1
        return f"id{self.n}"

    def do(self, o: dict) -> dict:
        op = o["op"]
        if op != "state" and self.busy:
            self.busy -= 1
            return {"ok": False, "busy": True, "error": "La persona está usando una herramienta."}
        if op == "state":
            return {"ok": True, **self.state()}
        if op == "open":
            name = "/" if o["name"] == "/" else next((self.path(b) for b in self.boxes if b.lower() == o["name"].lower()), "")
            if not name:
                return {"ok": False, "error": f"No hay ninguna hoja «{o['name']}»."}
            self.saved[self.here] = self._bags()
            self.here = name
            self.items, self.wires, self.labels, self.others, self.page = self.saved.pop(name, ({}, {}, {}, [], [297, 210]))
            return {"ok": True, "sheet": name}
        if op == "sheet":
            moved, inside = {}, self.saved.setdefault(f"{self.here}{o['name']}/", ({}, {}, {}, [], list(self.page)))
            names = {p["name"] for p in o["pins"]}
            for key in o.get("take") or []:
                new = moved[key] = self._id()
                for k, bag in enumerate((self.items, self.wires, self.labels)):
                    if key in bag:
                        inside[k][new] = {**bag.pop(key), **({"id": new} if k == 0 else {})}
                        if k == 2 and inside[k][new]["text"] in names:
                            inside[k][new]["kind"] = "hier"
                for x in [x for x in self.others if x["id"] == key]:
                    self.others.remove(x)
                    inside[3].append({**x, "id": new})
            box = [o["x"], o["y"], o["x"] + o["w"], o["y"] + o["h"]]
            self.boxes[o["name"]] = {"id": f"caja {o['name']}", "kind": "sheet", "text": o["name"], "box": box, "parent": self.here,
                                     "body": box, "pins": [{"name": p["name"], "type": p["type"], "at": [
                                         box[2] if p["side"] == "right" else box[0], p["y"]]} for p in o["pins"]]}
            return {"ok": True, "moved": moved, **self.boxes[o["name"]]}
        if op == "undo":
            if not self.past:
                return {"ok": True, "undone": 0}
            steps = min(o.get("steps", 1), len(self.past))
            for _ in range(steps):
                self.items, self.wires, self.labels, self.others, self.page = self.past.pop()
            return {"ok": True, "undone": steps}
        if op in ("symbol", "edit", "wire", "label", "delete", "block", "page", "nc"):
            self.past.append(copy.deepcopy(self._bags()))
        if op == "page":
            self.page = {"A4": [297, 210], "A3": [420, 297], "A2": [594, 420], "A1": [841, 594],
                         "A0": [1189, 841]}[o["size"]]
            return {"ok": True, "page": self.page}
        if op == "library":
            return {"ok": True}
        if op == "symbol":
            if o["lib"] not in LIBS:
                return {"ok": False, "error": f"No está el símbolo «{o['lib']}» en las bibliotecas."}
            prefix = LIBS[o["lib"]][2]
            used = {i["ref"] for i in self.items.values()}
            ref = o.get("ref") if o.get("ref") and o["ref"] not in used else next(
                f"{prefix}{k}" for k in range(1, 999) if f"{prefix}{k}" not in used)
            key = self._id()
            self.items[key] = {"id": key, "ref": ref, "lib": o["lib"], "x": o["x"], "y": o["y"],
                               "rot": o.get("rot") or 0, "flip": o.get("mirror") or "", "value": o.get("value") or "",
                               "fields": dict(o.get("fields") or {})}
            return {"ok": True, **self._symbol(self.items[key])}
        if op == "edit":
            item = self.items[o["id"]]
            if "rot" in o or o.get("mirror"):
                item.pop("names", None)
            elif "x" in o and item.get("names"):        # al trasladarla, sus letras van con ella
                item["names"] = {**item["names"], "at": {k: [round(v[0] + o["x"] - item["x"], 4), round(v[1] + o["y"] - item["y"], 4), v[2]]
                                                         for k, v in item["names"]["at"].items()}}
            if "names" in o:
                item["names"] = o["names"]
            if "rot" in o:
                item["flip"] = ""           # como SetOrientation: el giro quita el espejo
            for k in ("x", "y", "rot", "value"):
                if k in o:
                    item[k] = o[k]
            if o.get("mirror"):
                item["rot"], item["flip"] = _flipped(item["rot"], item.get("flip") or "", o["mirror"])
            item["fields"].update(o.get("fields") or {})
            item["ref"] = o.get("new_ref") or item["ref"]
            return {"ok": True, **self._symbol(item)}
        if op == "nc":
            self.items[o["id"]].setdefault("nc", []).append(o["num"])
        elif op == "wire":
            for a, b in zip(o["points"], o["points"][1:]):
                self.wires[self._id()] = {"a": list(a), "b": list(b)}
        elif op == "label":
            key = self._id()
            self.labels[key] = {"text": o["text"], "kind": o["kind"], "side": o.get("side", "right"), "at": [o["x"], o["y"]],
                                       "box": list(label_box((o["x"], o["y"]), o["text"], o["kind"],
                                                             o.get("side", "right")))}
            return {"ok": True, "id": key}
        elif op == "block":
            for kind, box in [("frame", [o["x0"], o["y0"], o["x1"], o["y1"]]),
                              ("text", [o["x0"] + 1.5, o["y0"] + 1.5, o["x0"] + 1.5 + 1.7 * len(o["text"]), o["y0"] + 3.5])][:2 if o["text"] else 1]:
                self.others.append({"id": self._id(), "kind": kind, "box": box,
                                    "text": o["text"] if kind == "text" else ""})
        elif op == "delete":
            for name in [n for n, b in self.boxes.items() if b["id"] in o.get("ids", [])]:
                self.saved.pop(self.path(name), None)
                del self.boxes[name]
            self.others = [x for x in self.others if x["id"] not in o.get("ids", [])]
            for key in o.get("ids", []):
                for bag in (self.items, self.wires, self.labels):
                    bag.pop(key, None)
        return {"ok": True}

    # ---- lo que vería KiCad ----

    def path(self, name: str) -> str:
        return f"{self.boxes[name]['parent']}{name}/"

    def _symbol(self, i: dict) -> dict:
        body, pins, _prefix = LIBS[i["lib"]]
        cs = [_turn(x, y, i["rot"]) for x in (body[0], body[2]) for y in (body[1], body[3])]
        cs = [_flip(c, i.get("flip")) for c in cs]
        placed = []
        for num, (name, x, y) in pins.items():
            px, py = _flip(_turn(x, y, i["rot"]), i.get("flip"))
            placed.append({"num": num, "name": name or num, "net": "", "nc": num in i.get("nc", ()),
                           "at": [round(i["x"] + px, 4), round(i["y"] + py, 4)]})
        out = self._bare(i, cs, placed)
        if put := i.get("names"):
            out["texts"] = [list(lettering.text_box(tuple(at), {"Reference": i["ref"], "Value": i["value"]}[k],
                                                    put["size"])) for k, at in put["at"].items()]
        return out

    def _bare(self, i: dict, cs: list, placed: list) -> dict:
        return {"id": i["id"], "ref": i["ref"], "value": i["value"], "lib": i["lib"], "unit": 1,
                "units": 1, "names_out": i["lib"] == "Test:Esd", "power": i["lib"].startswith("power:"), "at": [i["x"], i["y"]],
                "rot": i["rot"], "mirror": i.get("flip") or "", "texts": [[i["x"] + t[0], i["y"] + t[1], i["x"] + t[2], i["y"] + t[3]]
                                                    for t in [self.texts] if t], "pins": placed,
                "fields": dict(i["fields"]),
                "body": [round(v, 4) for v in (i["x"] + min(c[0] for c in cs), i["y"] + min(c[1] for c in cs),
                                               i["x"] + max(c[0] for c in cs), i["y"] + max(c[1] for c in cs))]}

    def nets(self) -> dict[str, frozenset]:
        """Qué pines une KiCad: extremos que coinciden o se apoyan en un cable."""
        parent: dict = {}

        def root(p):
            parent.setdefault(p, p)
            while parent[p] != p:
                p = parent[p]
            return p

        def on(p, w):
            (ax, ay), (bx, by) = w["a"], w["b"]
            return abs((bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax)) < 1e-6 \
                and min(ax, bx) - 1e-6 <= p[0] <= max(ax, bx) + 1e-6 \
                and min(ay, by) - 1e-6 <= p[1] <= max(ay, by) + 1e-6

        pins = {f"{s['ref']}.{p['num']}": (tuple(p["at"]), s) for i in self.items.values()
                for s in [self._symbol(i)] for p in s["pins"]}
        points = [at for at, _s in pins.values()] + [tuple(la["at"]) for la in self.labels.values()]
        for w in self.wires.values():
            points += [tuple(w["a"]), tuple(w["b"])]
        for w in self.wires.values():
            for p in points:
                if on(p, w):
                    parent[root(p)] = root(tuple(w["a"]))
        names = [(la["text"], tuple(la["at"])) for la in self.labels.values()] \
            + [(s["lib"], at) for at, s in pins.values() if s["power"]]
        for name, at in names:
            parent[root(at)] = root(("nombre", name))
        groups: dict = {}
        for name, (at, _s) in pins.items():
            groups.setdefault(root(at), set()).add(name)
        return {name: frozenset(groups[root(at)]) for name, (at, _s) in pins.items()}

    def state(self) -> dict:
        nets = self.nets()
        symbols = [self._symbol(i) for i in self.items.values()]
        for s in symbols:
            for p in s["pins"]:
                p["net"] = "Net-" + min(nets[f"{s['ref']}.{p['num']}"])
        ends: dict = {}
        for w in self.wires.values():
            for p in (tuple(w["a"]), tuple(w["b"])):
                ends[p] = ends.get(p, 0) + 1
        main = self.here == "/"
        boxes = [{**b, "empty": not any(self.saved.get(self.path(n), ({},))[0])} for n, b in self.boxes.items() if b["parent"] == self.here]
        ports = [] if main else [{k: p[k] for k in ("name", "type")} for p in self.boxes[self.here.strip("/").split("/")[-1]]["pins"]]
        return {"person": self.person and {**self.person, "here": self.person.get("sheet", self.here) == self.here}, "file": "C:/p/demo.kicad_sch", "sheet": self.here, "ports": ports, "extras": [],
                "sheets": ["/", *map(self.path, self.boxes)], "page": list(self.page), "modified": True, "undo": len(self.past),
                "hand": list(self.hand), "hand_steps": self.hand_steps,
                "symbols": symbols, "others": [*self.others, *boxes],
                "wires": [{"id": k, "net": "", **w} for k, w in self.wires.items()],
                "labels": [{"id": k, **la} for k, la in self.labels.items()],
                "junctions": [{"id": f"j{i}", "at": list(p)} for i, (p, n) in enumerate(ends.items())
                              if n > 2],
                "refs": [s["ref"] for s in symbols]}
