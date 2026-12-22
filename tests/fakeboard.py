"""Placa de prueba para los módulos: guarda objetos reales de kipy (los
mismos que devuelve KiCad 10) y los pasa por su forma serializada en cada
lectura y escritura, como hace la API de verdad."""

from __future__ import annotations

import itertools
import uuid

from kipy.board_types import (BoardSegment, BoardShape, BoardText, Field, FootprintInstance, Group, Pad,
                              to_concrete_board_shape)
from kipy.geometry import Angle, Vector2
from kipy.proto.board import board_types_pb2 as bt

_ids = itertools.count(1)


def _kiid(obj):
    obj._proto.id.value = str(uuid.uuid4())


def make_footprint(pads, ref, fields, x=0.0, y=0.0, layer="F"):
    """pads: lista de (número, x, y, taladro) en el marco del footprint."""
    fp = FootprintInstance()
    fp._proto.id.value = str(uuid.uuid4())
    fp._proto.layer = bt.BL_F_Cu if layer == "F" else bt.BL_B_Cu
    fp._proto.position.CopyFrom(Vector2.from_xy_mm(x, y).proto)
    fp.reference_field.text.value = ref
    for num, px, py, drill in pads:
        p = Pad()
        p._proto.id.value = str(uuid.uuid4())
        p.number = num
        p.position = Vector2.from_xy_mm(x + px, y + py)
        if drill:
            p.padstack.drill.diameter = Vector2.from_xy_mm(drill, drill)
            layer = p.padstack._add_copper_layer(bt.BL_F_Cu)
            layer.size.CopyFrom(Vector2.from_xy_mm(drill, drill).proto)
        fp.definition.add_item(p)
    for name, value in fields.items():
        f = Field()
        f.name = name
        f.text.value = value
        fp.definition.add_item(f)
    return FootprintInstance(fp.proto)


class FakeBoard:
    def __init__(self, footprints, shapes=()):
        self.fps = {fp.id.value: fp.proto for fp in footprints}
        self.shapes = list(shapes)
        self.groups = []
        self.commits = []
        self.dropped = 0
        self._open = False
        self._touched: set[str] = set()
        self._new_groups: list = []

    def get_footprints(self):
        return [FootprintInstance(p) for p in self.fps.values()]

    def get_shapes(self):
        return [to_concrete_board_shape(s) for s in self.shapes if isinstance(s, BoardShape)]

    def get_groups(self):
        return list(self.groups)

    def update_items(self, items):
        for it in items:
            if self._open:
                self._touched.add(it.id.value)
            self.fps[it.id.value] = FootprintInstance(it.proto).proto
        return items

    def create_items(self, items):
        out = []
        for it in items:
            it._proto.id.value = str(uuid.uuid4())
            if isinstance(it, Group):
                self.groups.append(it)
                if self._open:
                    self._new_groups.append(it)
            else:
                self.shapes.append(it)
            if self._open and not isinstance(it, Group):
                self._touched.add(it.id.value)
            out.append(it)
        return out

    def remove_items(self, items):
        ids = {i.id.value for i in items}
        self.shapes = [s for s in self.shapes if s.id.value not in ids]
        self.groups = [g for g in self.groups if g.id.value not in ids]

    def flip_items(self, items):
        """Como KiCad (volteo izquierda-derecha): espeja en x alrededor de la
        posición del footprint y la orientación pasa a 180 - orientación."""
        for it in items:
            fp = FootprintInstance(self.fps[it.id.value])
            cx = fp.position.x
            for pad in fp.definition.pads:
                pad.position = Vector2.from_xy(2 * cx - pad.position.x, pad.position.y)
            ang = Angle.from_degrees(180 - fp.orientation.degrees)
            ang.normalize180()
            fp._proto.orientation.CopyFrom(ang.proto)
            fp._proto.layer = bt.BL_B_Cu if fp.layer == bt.BL_F_Cu else bt.BL_F_Cu
            self.fps[it.id.value] = fp.proto

    def begin_commit(self):
        self._open = True
        self._touched = set()
        self._new_groups = []
        return object()

    def _close(self):
        self._open = False
        self._touched = set()
        self._new_groups = []

    def push_commit(self, commit, message=""):
        # Como KiCad 10.0.9: un grupo creado en el mismo paso pierde los miembros que
        # se movieron o se crearon en ese paso.
        for g in self._new_groups:
            g.items = [i for i in g.items if i.id.value not in self._touched]
        self.commits.append(message)
        self._close()

    def drop_commit(self, commit):
        self.dropped += 1
        self._close()
