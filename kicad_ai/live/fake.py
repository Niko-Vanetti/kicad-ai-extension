"""Placa en memoria que se porta como KiCad 10 para la sesión en vivo.

Sirve para las pruebas y para la demostración sin KiCad
(python main.py --demo-copiloto). Imita lo importante de la API real:
commits que se aplican enteros o no se aplican, AS_BUSY y marcadores.
"""

from __future__ import annotations

import copy
import itertools
import time
from typing import Any

from .adapter import ApplyError, BoardBusy
from .model import Operation
from .overlay import Primitive
from .snapshot import BoardSnapshot

_uuid = itertools.count(1000)


def _new_id() -> str:
    return f"00000000-0000-0000-0000-{next(_uuid):012d}"


class FakeBoard:
    def __init__(self, items: dict[str, dict[str, Any]] | None = None,
                 outline: list[tuple[float, float]] | None = None, name: str = "demo.kicad_pcb"):
        self.items = items if items is not None else {}
        self.outline = outline or []
        self.name = name
        self.selection: list[str] = []
        self.busy = False
        self.undo_stack: list[str] = []     # mensajes de commit, como el historial de KiCad
        self.markers: dict[str, dict[str, Any]] = {}
        self.fail_next = False

    # ---- lo que haría la persona en KiCad (para las pruebas) -------------

    def user_move(self, ref: str, x_mm: float, y_mm: float) -> None:
        item = next(i for i in self.items.values() if i.get("ref") == ref)
        dx, dy = x_mm - item["x_mm"], y_mm - item["y_mm"]
        item["x_mm"], item["y_mm"] = x_mm, y_mm
        for pad in item.get("pads", []):
            pad["x_mm"] += dx
            pad["y_mm"] += dy
        if item.get("bbox_mm"):
            b = item["bbox_mm"]
            item["bbox_mm"] = [b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy]
        self.undo_stack.append(f"Mover {ref}")

    def user_add_footprint(self, item: dict[str, Any]) -> str:
        item_id = _new_id()
        self.items[item_id] = item
        self.undo_stack.append("Actualizar PCB desde el esquemático")
        return item_id

    # ---- BoardAdapter ------------------------------------------------------

    def _check(self):
        if self.busy:
            raise BoardBusy("KiCad está ocupado")

    def snapshot(self) -> BoardSnapshot:
        self._check()
        return BoardSnapshot(items=copy.deepcopy(self.items), selection=list(self.selection),
                             nets=sorted({p.get("net") for i in self.items.values()
                                          for p in i.get("pads", []) if p.get("net")}),
                             board_name=self.name, outline_mm=list(self.outline),
                             taken_at=time.time())

    def _by_ref(self, ref: str) -> tuple[str, dict[str, Any]]:
        for item_id, item in self.items.items():
            if item.get("type") == "footprint" and item.get("ref") == ref:
                return item_id, item
        raise ApplyError(f"No encuentro {ref} en la placa")

    def apply(self, operations: list[Operation], message: str):
        self._check()
        if self.fail_next:
            self.fail_next = False
            raise ApplyError("KiCad rechazó el cambio (simulado)")
        staged = copy.deepcopy(self.items)
        created: list[str] = []
        modified: list[str] = []
        before: dict[str, dict[str, Any]] = {}
        saved, self.items = self.items, staged
        try:
            for op in operations:
                self._apply_one(op, created, modified, before, saved)
        except Exception:
            self.items = saved          # como drop_commit: no queda nada a medias
            raise
        self.undo_stack.append(message)
        return created, before, modified

    def _apply_one(self, op, created, modified, before, saved):
        a = op.args
        if op.op == "move_footprint":
            item_id, _ = self._by_ref(a["ref"])
            before.setdefault(item_id, copy.deepcopy(saved[item_id]))
            item = self.items[item_id]
            dx, dy = a["x_mm"] - item["x_mm"], a["y_mm"] - item["y_mm"]
            item["x_mm"], item["y_mm"] = a["x_mm"], a["y_mm"]
            if "rot_deg" in a:
                item["rot_deg"] = a["rot_deg"]
            item.pop("unplaced", None)
            for pad in item.get("pads", []):
                pad["x_mm"] += dx
                pad["y_mm"] += dy
            if item.get("bbox_mm"):
                b = item["bbox_mm"]
                item["bbox_mm"] = [b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy]
            modified.append(item_id)
        elif op.op == "add_track":
            pts = a["points"]
            for p0, p1 in zip(pts, pts[1:]):
                item_id = _new_id()
                self.items[item_id] = {"type": "track", "net": a["net"], "layer": a["layer"],
                                       "start": list(p0), "end": list(p1),
                                       "width_mm": a["width_mm"]}
                created.append(item_id)
        elif op.op == "add_arc":
            item_id = _new_id()
            self.items[item_id] = {"type": "arc", "net": a["net"], "layer": a["layer"],
                                   "start": list(a["start"]), "mid": list(a["mid"]),
                                   "end": list(a["end"]), "width_mm": a["width_mm"]}
            created.append(item_id)
        elif op.op == "add_via":
            item_id = _new_id()
            self.items[item_id] = {"type": "via", "net": a.get("net"), "x_mm": a["x_mm"],
                                   "y_mm": a["y_mm"], "diameter_mm": a["diameter_mm"],
                                   "drill_mm": a["drill_mm"]}
            created.append(item_id)
        elif op.op == "set_track_width":
            for item_id in a["ids"]:
                before.setdefault(item_id, copy.deepcopy(saved[item_id]))
                self.items[item_id]["width_mm"] = a["width_mm"]
                modified.append(item_id)
        elif op.op == "delete":
            for item_id in a["ids"]:
                before.setdefault(item_id, copy.deepcopy(saved[item_id]))
                self.items.pop(item_id)
        else:
            raise ApplyError(f"Operación desconocida: {op.op}")

    def restore(self, before, delete_ids, message):
        self._check()
        for item_id in delete_ids:
            self.items.pop(item_id, None)
        for item_id, state in before.items():
            self.items[item_id] = copy.deepcopy(state)
        self.undo_stack.append(message)

    def draw(self, primitives: list[Primitive], group_name: str) -> list[str]:
        self._check()
        ids = []
        for prim in primitives:
            item_id = _new_id()
            self.items[item_id] = {"type": "shape" if prim.shape != "text" else "text",
                                   "layer": prim.layer, "geometry": [prim.shape, prim.points],
                                   "text": prim.text}
            ids.append(item_id)
        group_id = _new_id()
        self.items[group_id] = {"type": "group", "name": group_name, "items": list(ids)}
        self.undo_stack.append("API: marcas de la IA")
        return ids + [group_id]

    def erase(self, ids: list[str], group_name: str) -> None:
        self._check()
        for item_id in ids:
            self.items.pop(item_id, None)
            self.markers.pop(item_id, None)
        self.undo_stack.append("API: borrar marcas de la IA")

    def inject_marker(self, x_mm, y_mm, severity, message, item_ids):
        self._check()
        marker_id = _new_id()
        self.markers[marker_id] = {"x_mm": x_mm, "y_mm": y_mm, "severity": severity,
                                   "message": message, "items": item_ids}
        self.undo_stack.append("API injected DRC marker")
        return marker_id

    def select(self, item_ids: list[str]) -> None:
        self._check()
        self.selection = list(item_ids)

    def copper(self) -> dict[str, dict[str, Any]]:
        self._check()
        return {i: copy.deepcopy(it) for i, it in self.items.items()
                if it.get("type") in ("track", "arc", "via")}

    def items_by_id(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        self._check()
        return {i: copy.deepcopy(self.items[i]) for i in ids if i in self.items}

    def capabilities(self) -> dict[str, Any]:
        return {"kicad": "demostración sin KiCad", "pcb_en_vivo": True,
                "esquematico_en_vivo": False, "colocar_desde_biblioteca": False}


def demo_board() -> FakeBoard:
    """Placa de ejemplo: un regulador U1 con su entrada VBUS desde el conector J1,
    un ESP32 (U2) y un condensador C5 que llegó del esquemático sin colocar."""
    def fp(ref, value, x, y, w, h, pads):
        return {"type": "footprint", "ref": ref, "value": value, "x_mm": x, "y_mm": y,
                "rot_deg": 0.0, "layer": "F.Cu", "locked": False,
                "bbox_mm": [x - w / 2, y - h / 2, x + w / 2, y + h / 2],
                "pads": [{"number": n, "net": net, "x_mm": x + px, "y_mm": y + py}
                         for n, net, px, py in pads]}

    items = {
        _new_id(): fp("J1", "USB_C", 8, 30, 9, 7, [("A4", "VBUS", -2, -2), ("A1", "GND", 2, -2),
                                                    ("A6", "USB_D+", -0.25, -2),
                                                    ("A7", "USB_D-", 0.25, -2)]),
        _new_id(): fp("U1", "AP2112K-3.3", 30, 28, 3, 3, [("1", "VBUS", -1, -1),
                                                          ("2", "GND", -1, 0),
                                                          ("5", "3V3", 1, -1)]),
        _new_id(): fp("U2", "ESP32-C6-WROOM-1", 55, 26, 18, 25, [("2", "3V3", -9, -10),
                                                                 ("1", "GND", -9, -11)]),
        _new_id(): fp("C5", "10uF", 80, 60, 2, 1.2, [("1", "VBUS", -0.5, 0),
                                                       ("2", "GND", 0.5, 0)]),
    }
    t1, t2 = _new_id(), _new_id()
    items[t1] = {"type": "track", "net": "VBUS", "layer": "F.Cu", "start": [6, 28],
                 "end": [29, 27], "width_mm": 0.25}
    items[t2] = {"type": "track", "net": "3V3", "layer": "F.Cu", "start": [31, 27],
                 "end": [46, 16], "width_mm": 0.2}
    return FakeBoard(items, outline=[(0, 0), (70, 0), (70, 50), (0, 50)])


def seed_demo(session) -> None:
    """Lo que verías tras preguntar "¿voy bien?" en la placa de ejemplo."""
    session.refresh()
    session.add_recommendation({
        "kind": "capacitor", "severity": "critical",
        "title": "Condensador de entrada de 10 µF junto a U1",
        "reason": "La entrada del regulador está a 23 mm del conector. En el arranque del "
                  "ESP32 la corriente sube a unos 500 mA y la caída en la pista hace que el "
                  "regulador pierda regulación. Un condensador pegado al pin 1 lo evita.",
        "anchor": {"x_mm": 27.5, "y_mm": 26.0, "layer": "F.Cu", "net": "VBUS",
                   "to_net": "GND", "near_ref": "U1", "near_pad": "1"},
        "evidence": [{"quantity": "corriente pico", "value": 0.5, "unit": "A",
                      "source": "simulator", "detail": "arranque del radio"},
                     {"quantity": "distancia al pin", "value": 23, "unit": "mm", "limit": 3,
                      "source": "rules"}],
        "part": {"value": "10uF", "symbol_lib_id": "Device:C",
                 "footprint_lib_id": "Capacitor_SMD:C_0805_2012Metric"},
    })
    session.add_recommendation({
        "kind": "track_width", "severity": "warning",
        "title": "Ensanchar la pista de 3V3 a 0,4 mm",
        "reason": "Con 0,2 mm y 500 mA de pico la pista sube unos 12 °C y cae 40 mV hasta el "
                  "ESP32.",
        "anchor": {"x_mm": 38.5, "y_mm": 21.5, "layer": "F.Cu", "net": "3V3"},
        "evidence": [{"quantity": "ancho", "value": 0.2, "unit": "mm", "limit": 0.4,
                      "source": "rules"}],
    })
    session.set_marks([
        {"x_mm": 30, "y_mm": 24.5, "text": "VBUS 4,62 V", "severity": "info"},
        {"x_mm": 46, "y_mm": 13.5, "text": "3V3 3,26 V · 480 mA", "severity": "info"},
    ])
