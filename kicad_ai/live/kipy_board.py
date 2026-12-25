"""Adaptador real: la sesión en vivo sobre KiCad 10 con la API IPC (kipy).

Lo que la API de KiCad 10 permite y se usa aquí (comprobado en el código de
la rama 10.0 de KiCad y en kicad-python 0.9.3):
- Leer huellas, pads, pistas, arcos, vías, zonas, grupos y la selección.
- Crear, cambiar y borrar items dentro de un commit (begin_commit /
  push_commit / drop_commit): todo el cambio es un solo paso de deshacer
  con el mensaje que se le da ("IA: Capacitor de desacoplo junto a U3").
- Marcadores de DRC (InjectDrcError), seleccionar items, capas visibles.
Lo que no permite en KiCad 10:
- Avisar de cambios: no hay eventos, por eso la sesión sondea.
- Colocar una huella desde una biblioteca ni editar el esquemático: eso
  llega con KiCad 11 (PlaceFootprintFromLibrary y la API del esquemático).
- Mientras la persona usa una herramienta o tiene un diálogo abierto, KiCad
  responde AS_BUSY: se reintenta después.

Nada de este archivo se ha probado contra KiCad abierto todavía.
"""

from __future__ import annotations

from typing import Any

from .adapter import ApplyError, BoardBusy, BoardGone
from .model import Operation
from .overlay import TEXT_MM, Primitive
from .snapshot import BoardSnapshot

NM = 1_000_000


def _mm(v: int | float) -> float:
    return round(v / NM, 4)


class KipyBoard:
    def __init__(self, client_name: str = "kicad-ai-live") -> None:
        self._client_name = client_name
        self._kicad = None
        self._version = None

    # ---- conexión y errores ---------------------------------------------

    def _connect(self):
        if self._kicad is not None:
            return self._kicad
        try:
            from kipy import KiCad
            from kipy.errors import ApiError
            from kipy.errors import ConnectionError as KiConnectionError
        except ImportError as exc:
            raise BoardGone("Falta el paquete kicad-python en el entorno del plugin.") from exc
        try:
            kicad = KiCad(client_name=self._client_name)
            self._version = kicad.get_version()
        except KiConnectionError as exc:
            raise BoardGone("KiCad no responde. Abre el editor de PCB y activa el servidor "
                            "de API en Preferencias > Plugins.") from exc
        except ApiError as exc:          # con solo el esquema abierto no contesta ni la versión
            raise BoardGone("No hay ninguna placa abierta en KiCad.") from exc
        self._kicad = kicad
        return kicad

    def _call(self, fn, *args, **kwargs):
        from kipy.errors import ApiError
        from kipy.errors import ConnectionError as KiConnectionError
        from kipy.proto.common import ApiStatusCode
        try:
            return fn(*args, **kwargs)
        except ApiError as exc:
            if exc.code == ApiStatusCode.AS_BUSY:
                raise BoardBusy(str(exc)) from exc
            raise ApplyError(str(exc)) from exc
        except KiConnectionError as exc:
            self._kicad = None
            raise BoardGone(str(exc)) from exc

    def _board(self):
        kicad = self._connect()
        try:
            return self._call(kicad.get_board)
        except ApplyError as exc:        # solo el esquema abierto: nadie atiende la placa
            raise BoardGone("No hay ninguna placa abierta en KiCad.") from exc

    # ---- foto ---------------------------------------------------------------

    def snapshot(self) -> BoardSnapshot:
        from kipy.util.board_layer import canonical_name

        board = self._board()
        footprints = self._call(board.get_footprints)
        pads = self._call(board.get_pads)
        owners: dict[str, list[dict[str, Any]]] = {}
        for pad in pads:
            parent = getattr(pad.parent, "value", "") if getattr(pad, "parent", None) else ""
            owners.setdefault(parent, []).append({
                "number": pad.number, "net": pad.net.name,
                "x_mm": _mm(pad.position.x), "y_mm": _mm(pad.position.y)})
        boxes = self._call(board.get_item_bounding_box, list(footprints)) if footprints else []
        items: dict[str, dict[str, Any]] = {}
        for fp, box in zip(footprints, boxes):
            fid = fp.id.value
            entry = {"type": "footprint", "ref": fp.reference_field.text.value,
                     "value": fp.value_field.text.value, "x_mm": _mm(fp.position.x),
                     "y_mm": _mm(fp.position.y), "rot_deg": round(fp.orientation.degrees, 3),
                     "layer": canonical_name(fp.layer), "locked": bool(fp.locked),
                     "pads": owners.get(fid, [])}
            if box is not None:
                entry["bbox_mm"] = [_mm(box.pos.x), _mm(box.pos.y),
                                    _mm(box.pos.x + box.size.x), _mm(box.pos.y + box.size.y)]
            items[fid] = entry
        for item in [*self._call(board.get_tracks), *self._call(board.get_vias)]:
            items[item.id.value] = self._copper_entry(item)
        for z in self._call(board.get_zones):
            net = getattr(getattr(z, "net", None), "name", "")
            items[z.id.value] = {"type": "zone", "net": net, "name": z.name,
                                 "layers": [canonical_name(x) for x in z.layers],
                                 "outline_hash": str(hash(z.outline.proto.SerializeToString()))}
        for g in self._call(board.get_groups):
            items[g.id.value] = {"type": "group", "name": g.name,
                                 "items": sorted(i.value for i in g.proto.items)}
        selection = [s.id.value for s in self._call(board.get_selection)
                     if getattr(s, "id", None) is not None]
        return BoardSnapshot(items=items, selection=selection,
                             nets=[n.name for n in self._call(board.get_nets) if n.name],
                             board_name=board.name, outline_mm=self._outline(board))

    @staticmethod
    def _copper_entry(item) -> dict[str, Any]:
        """Una pista, un arco o una vía en el formato de la foto."""
        from kipy.util.board_layer import canonical_name
        if hasattr(item, "drill_diameter"):
            return {"type": "via", "net": item.net.name, "x_mm": _mm(item.position.x),
                    "y_mm": _mm(item.position.y), "diameter_mm": _mm(item.diameter),
                    "drill_mm": _mm(item.drill_diameter)}
        kind = "arc" if hasattr(item, "mid") else "track"
        entry = {"type": kind, "net": item.net.name, "layer": canonical_name(item.layer),
                 "start": [_mm(item.start.x), _mm(item.start.y)],
                 "end": [_mm(item.end.x), _mm(item.end.y)], "width_mm": _mm(item.width)}
        if kind == "arc":
            entry["mid"] = [_mm(item.mid.x), _mm(item.mid.y)]
        return entry

    def copper(self) -> dict[str, dict[str, Any]]:
        board = self._board()
        return {i.id.value: self._copper_entry(i)
                for i in [*self._call(board.get_tracks), *self._call(board.get_vias)]}

    def items_by_id(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        from kipy.board_types import ArcTrack, Track, Via
        from kipy.proto.common.types import KIID
        if not ids:
            return {}
        board = self._board()
        found = self._call(board.get_items_by_id, [KIID(value=i) for i in ids])
        return {i.id.value: self._copper_entry(i) for i in found
                if isinstance(i, (Track, ArcTrack, Via))}

    def _outline(self, board) -> list[tuple[float, float]]:
        from kipy.proto.board.board_types_pb2 import BoardLayer
        xs, ys = [], []
        for shape in self._call(board.get_shapes):
            if shape.layer != BoardLayer.BL_Edge_Cuts:
                continue
            box = self._call(board.get_item_bounding_box, shape)
            if box is None:
                continue
            xs += [box.pos.x, box.pos.x + box.size.x]
            ys += [box.pos.y, box.pos.y + box.size.y]
        if not xs:
            return []
        x0, x1, y0, y1 = _mm(min(xs)), _mm(max(xs)), _mm(min(ys)), _mm(max(ys))
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

    # ---- cambios --------------------------------------------------------------

    def _commit(self, board, message: str, body):
        commit = self._call(board.begin_commit)
        try:
            result = body()
        except Exception as exc:
            try:
                board.drop_commit(commit)
            finally:
                if isinstance(exc, (BoardBusy, ApplyError)):
                    raise
                raise ApplyError(f"{type(exc).__name__}: {exc}") from exc
        # Así reconoce el editor sus pasos: Ctrl+Z solo deshace los de la persona.
        self._call(board.push_commit, commit, f"Trace: {message}")
        return result

    def _footprint(self, board, ref: str):
        for fp in self._call(board.get_footprints):
            if fp.reference_field.text.value == ref:
                return fp
        raise ApplyError(f"No encuentro {ref} en la placa")

    def _net(self, board, name: str | None):
        from kipy.board_types import Net
        if not name:
            return Net()
        for net in self._call(board.get_nets):
            if net.name == name:
                return net
        raise ApplyError(f"La placa no tiene el net {name}")

    @staticmethod
    def _snapshot_of(item) -> dict[str, Any]:
        return {"class": type(item).__name__, "proto": item.proto.SerializeToString().hex()}

    def apply(self, operations: list[Operation], message: str):
        from kipy.board_types import ArcTrack, Track, Via
        from kipy.geometry import Angle, Vector2
        from kipy.proto.common.types import KIID
        from kipy.util.board_layer import layer_from_canonical_name

        board = self._board()
        created: list[str] = []
        modified: list[str] = []
        before: dict[str, dict[str, Any]] = {}

        def body():
            for op in operations:
                a = op.args
                if op.op == "move_footprint":
                    fp = self._footprint(board, a["ref"])
                    before.setdefault(fp.id.value, self._snapshot_of(fp))
                    fp.position = Vector2.from_xy_mm(a["x_mm"], a["y_mm"])
                    if "rot_deg" in a:
                        fp.orientation = Angle.from_degrees(a["rot_deg"])
                    self._call(board.update_items, fp)
                    modified.append(fp.id.value)
                elif op.op == "add_track":
                    net = self._net(board, a["net"])
                    tracks = []
                    for p0, p1 in zip(a["points"], a["points"][1:]):
                        t = Track()
                        t.start = Vector2.from_xy_mm(*p0)
                        t.end = Vector2.from_xy_mm(*p1)
                        t.width = int(a["width_mm"] * NM)
                        t.layer = layer_from_canonical_name(a["layer"])
                        t.net = net
                        tracks.append(t)
                    created.extend(i.id.value for i in self._call(board.create_items, tracks))
                elif op.op == "add_arc":
                    arc = ArcTrack()
                    arc.start = Vector2.from_xy_mm(*a["start"])
                    arc.mid = Vector2.from_xy_mm(*a["mid"])
                    arc.end = Vector2.from_xy_mm(*a["end"])
                    arc.width = int(a["width_mm"] * NM)
                    arc.layer = layer_from_canonical_name(a["layer"])
                    arc.net = self._net(board, a["net"])
                    created.extend(i.id.value for i in self._call(board.create_items, arc))
                elif op.op == "add_via":
                    v = Via()
                    v.position = Vector2.from_xy_mm(a["x_mm"], a["y_mm"])
                    v.net = self._net(board, a.get("net"))
                    v.diameter = int(a["diameter_mm"] * NM)
                    v.drill_diameter = int(a["drill_mm"] * NM)
                    created.extend(i.id.value for i in self._call(board.create_items, v))
                elif op.op == "set_track_width":
                    found = self._call(board.get_items_by_id, [KIID(value=i) for i in a["ids"]])
                    for t in found:
                        before.setdefault(t.id.value, self._snapshot_of(t))
                        t.width = int(a["width_mm"] * NM)
                        modified.append(t.id.value)
                    self._call(board.update_items, list(found))
                elif op.op == "delete":
                    found = self._call(board.get_items_by_id, [KIID(value=i) for i in a["ids"]])
                    for item in found:
                        before[item.id.value] = self._snapshot_of(item)
                    self._call(board.remove_items, list(found))
                else:
                    raise ApplyError(f"Operación desconocida: {op.op}")

        self._commit(board, message, body)
        return created, before, modified

    def restore(self, before, delete_ids, message):
        import kipy.board_types as bt
        from kipy.proto.common.types import KIID

        board = self._board()

        def body():
            if delete_ids:
                self._call(board.remove_items_by_id, [KIID(value=i) for i in delete_ids])
            existing = {i.id.value for i in self._call(
                board.get_items_by_id, [KIID(value=i) for i in before])} if before else set()
            for item_id, state in before.items():
                cls = getattr(bt, state["class"])
                item = cls()
                item.proto.ParseFromString(bytes.fromhex(state["proto"]))
                if item_id in existing:
                    self._call(board.update_items, item)
                else:
                    self._call(board.create_items, item)

        self._commit(board, message, body)

    # ---- marcas -----------------------------------------------------------

    def draw(self, primitives: list[Primitive], group_name: str) -> list[str]:
        from kipy.board_types import BoardCircle, BoardSegment, BoardText, Group
        from kipy.geometry import Vector2
        from kipy.util.board_layer import layer_from_canonical_name

        board = self._board()

        def body():
            shapes = []
            for prim in primitives:
                layer = layer_from_canonical_name(prim.layer)
                if prim.shape == "circle":
                    s = BoardCircle()
                    s.center = Vector2.from_xy_mm(*prim.points[0])
                    s.radius_point = Vector2.from_xy_mm(*prim.points[1])
                elif prim.shape == "line":
                    s = BoardSegment()
                    s.start = Vector2.from_xy_mm(*prim.points[0])
                    s.end = Vector2.from_xy_mm(*prim.points[1])
                else:
                    s = BoardText()
                    s.position = Vector2.from_xy_mm(*prim.points[0])
                    s.value = prim.text
                    s.attributes.size = Vector2.from_xy_mm(TEXT_MM, TEXT_MM)
                    s.attributes.stroke_width = int(TEXT_MM * 0.15 * NM)
                    s.layer = layer
                    shapes.append(s)
                    continue
                s.layer = layer
                s.attributes.stroke.width = int(prim.width_mm * NM)
                shapes.append(s)
            made = self._call(board.create_items, shapes)
            group = Group()
            group.proto.name = group_name
            group.items = made
            made_group = self._call(board.create_items, group)
            return [i.id.value for i in made] + [g.id.value for g in made_group]

        return self._commit(board, "IA: marcas de recomendaciones", body)

    def erase(self, ids: list[str], group_name: str) -> None:
        from kipy.proto.common.types import KIID
        if not ids:
            return
        board = self._board()
        # Sin commit propio: una sola llamada ya es un solo paso de deshacer
        self._call(board.remove_items_by_id, [KIID(value=i) for i in ids])

    def inject_marker(self, x_mm, y_mm, severity, message, item_ids):
        from kipy.proto.board import board_commands_pb2 as bc
        from kipy.proto.common.types import KIID

        board = self._board()
        cmd = bc.InjectDrcError()
        cmd.board.CopyFrom(board.document)
        cmd.severity = bc.DrcSeverity.DRS_ERROR if severity in ("error", "critical") \
            else bc.DrcSeverity.DRS_WARNING
        cmd.message = message
        cmd.position.x_nm = int(x_mm * NM)
        cmd.position.y_nm = int(y_mm * NM)
        cmd.items.extend(KIID(value=i) for i in item_ids)
        # Ojo: KiCad hace Push del commit en curso del cliente, así que nunca
        # se llama con un commit abierto.
        resp = self._call(board.client.send, cmd, bc.InjectDrcErrorResponse)
        return resp.marker.value or None

    def select(self, item_ids: list[str]) -> None:
        from kipy.proto.common.types import KIID
        board = self._board()
        items = self._call(board.get_items_by_id, [KIID(value=i) for i in item_ids])
        self._call(board.clear_selection)
        if items:
            self._call(board.add_to_selection, list(items))

    def capabilities(self) -> dict[str, Any]:
        version = self._version
        major = getattr(version, "major", 10) if version else 10
        return {
            "kicad": str(version) if version else "sin conectar",
            "pcb_en_vivo": True,
            "eventos": False,
            "esquematico_en_vivo": major >= 11,
            "colocar_desde_biblioteca": major >= 11,
            "autorrutado": "Freerouting (libre) con DSN/SES desde el menú de KiCad 10",
        }
