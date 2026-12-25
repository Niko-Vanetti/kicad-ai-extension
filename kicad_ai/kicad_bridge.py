"""Conexión con KiCad 10 a través de la API IPC (paquete kicad-python, módulo kipy).

En KiCad 10 la API IPC solo cubre el editor de PCB y necesita KiCad abierto.
El esquemático se trabaja escribiendo archivos .kicad_sch hasta que KiCad 11
traiga la API de esquemático (ver el plan de arquitectura).

KiCad pasa KICAD_API_SOCKET y KICAD_API_TOKEN al proceso del plugin, y kipy
los lee solo, así que KiCad() no necesita argumentos.
"""

from __future__ import annotations

import math
from typing import Any


class KiCadUnavailable(RuntimeError):
    """KiCad no está abierto, el servidor de API está apagado o kipy falta."""


class NoBoard(KiCadUnavailable):
    """KiCad responde, pero no hay ninguna placa abierta. No es un fallo: es el estado normal
    de quien trabaja solo con el esquema."""

    def __init__(self) -> None:
        super().__init__("No hay ninguna placa abierta en KiCad.")


def _nm_to_mm(value: int) -> float:
    return round(value / 1_000_000, 4)


class KiCadBridge:
    def __init__(self, client_name: str = "kicad-ai") -> None:
        self._client_name = client_name
        self._kicad = None

    def _connect(self):
        if self._kicad is not None:
            return self._kicad
        try:
            from kipy import KiCad
            from kipy.errors import ApiError, ConnectionError as KiConnectionError
        except ImportError as exc:  # pragma: no cover - depende del entorno
            raise KiCadUnavailable(
                "Falta el paquete kicad-python en el entorno del plugin."
            ) from exc
        try:
            kicad = KiCad(client_name=self._client_name)
            kicad.ping()
        except KiConnectionError as exc:
            raise KiCadUnavailable(
                "No pude hablar con KiCad. Abre el editor de PCB y activa "
                "Preferencias > Plugins > Habilitar servidor de API."
            ) from exc
        except ApiError as exc:          # solo el esquemático abierto: nadie atiende la placa
            raise NoBoard() from exc
        self._kicad = kicad
        return kicad

    def _board(self):
        kicad = self._connect()
        from kipy.errors import ApiError, ConnectionError as KiConnectionError
        from kipy.proto.common import ApiStatusCode
        try:
            return kicad.get_board()
        except ApiError as exc:
            if exc.code == ApiStatusCode.AS_BUSY:
                raise KiCadUnavailable("KiCad está ocupado: hay una ventana o una herramienta "
                                       "abierta en la placa.") from exc
            raise NoBoard() from exc
        except KiConnectionError as exc:
            self._kicad = None
            raise KiCadUnavailable("KiCad dejó de responder.") from exc

    # ---- Lecturas -------------------------------------------------------

    def version(self) -> str:
        return str(self._connect().get_version())

    def board_summary(self) -> dict[str, Any]:
        board = self._board()
        footprints = board.get_footprints()
        tracks = board.get_tracks()
        return {
            "board": board.name,
            "copper_layers": board.get_copper_layer_count(),
            "footprints": len(footprints),
            "nets": len(board.get_nets()),
            "tracks": len(tracks),
            "vias": len(board.get_vias()),
            "zones": len(board.get_zones()),
            "total_track_length_mm": round(sum(_track_length_mm(t) for t in tracks), 3),
        }

    def list_footprints(self) -> list[dict[str, Any]]:
        from kipy.util.board_layer import canonical_name

        result = []
        for fp in self._board().get_footprints():
            result.append(
                {
                    "reference": fp.reference_field.text.value,
                    "value": fp.value_field.text.value,
                    "x_mm": _nm_to_mm(fp.position.x),
                    "y_mm": _nm_to_mm(fp.position.y),
                    "rotation_deg": fp.orientation.degrees,
                    "layer": canonical_name(fp.layer),
                }
            )
        return sorted(result, key=lambda item: item["reference"])

    def list_nets(self) -> list[str]:
        return sorted(net.name for net in self._board().get_nets() if net.name)

    def net_track_length(self, net_name: str) -> dict[str, Any]:
        board = self._board()
        tracks = [t for t in board.get_tracks() if t.net.name == net_name]
        if not tracks:
            return {"net": net_name, "segments": 0, "length_mm": 0.0}
        return {
            "net": net_name,
            "segments": len(tracks),
            "length_mm": round(sum(_track_length_mm(t) for t in tracks), 3),
            "widths_mm": sorted({_nm_to_mm(t.width) for t in tracks}),
        }

    # ---- Datos para el simulador ---------------------------------------

    def _pad_owners(self, board) -> dict[str, str]:
        return {_kiid(fp.id): fp.reference_field.text.value for fp in board.get_footprints()}

    def list_pads(self) -> list[dict[str, Any]]:
        """Pads con su referencia, net y posición en mm (para buscar los que
        quedan al alcance de la mano en la prueba de ESD)."""
        board = self._board()
        owners = self._pad_owners(board)
        out = []
        for pad in board.get_pads():
            out.append({"ref": owners.get(_kiid(pad.parent), "?"), "pad": pad.number,
                        "net": pad.net.name, "x_mm": _nm_to_mm(pad.position.x),
                        "y_mm": _nm_to_mm(pad.position.y)})
        return out

    def net_routing(self, net_name: str) -> dict[str, Any]:
        """Geometría de un net: tramos de pista (arcos con su longitud real),
        vías y pads. El simulador saca de aquí la longitud de cada ramal."""
        from kipy.util.board_layer import canonical_name

        board = self._board()
        owners = self._pad_owners(board)
        segments = [{"start": (_nm_to_mm(t.start.x), _nm_to_mm(t.start.y)),
                     "end": (_nm_to_mm(t.end.x), _nm_to_mm(t.end.y)),
                     "length_mm": round(_track_length_mm(t), 4),
                     "layer": canonical_name(t.layer), "width_mm": _nm_to_mm(t.width)}
                    for t in board.get_tracks() if t.net.name == net_name]
        vias = [(_nm_to_mm(v.position.x), _nm_to_mm(v.position.y))
                for v in board.get_vias() if v.net.name == net_name]
        pads = [{"ref": owners.get(_kiid(p.parent), "?"), "pad": p.number,
                 "x_mm": _nm_to_mm(p.position.x), "y_mm": _nm_to_mm(p.position.y)}
                for p in board.get_pads() if p.net.name == net_name]
        return {"net": net_name, "segments": segments, "vias": vias, "pads": pads}

    def stackup_summary(self) -> dict[str, Any]:
        """Grosor de la placa y εr del primer dieléctrico (bajo la capa de
        arriba), para calcular el retardo por mm."""
        stackup = self._board().get_stackup()
        thickness = 0
        er = None
        first_dielectric_nm = None
        for layer in stackup.layers:
            if not layer.enabled:
                continue
            thickness += layer.thickness
            diel = layer.dielectric
            if diel is not None and er is None and diel.layers:
                er = diel.layers[0].epsilon_r or None
                first_dielectric_nm = layer.thickness
        return {"thickness_mm": _nm_to_mm(thickness), "er": er,
                "outer_dielectric_mm": _nm_to_mm(first_dielectric_nm or 0)}

    # ---- Placa completa y marcas de recomendaciones -------------------

    MARK_GROUP = "Simulador: recomendaciones"

    def board_name(self) -> str:
        """Nombre del archivo de la placa abierta; vacío si aún no hay ninguna."""
        return str(self._board().name or "")

    def board_text(self) -> str:
        """La placa abierta, tal como está ahora (también lo no guardado),
        en el formato de archivo de KiCad. El simulador la lee con
        sim.board.Board.from_pcb_text: así tiene pistas, arcos, vías, pads
        con el nombre y el tipo de pin del símbolo, rellenos, stackup y borde
        sin depender de cada llamada de la API."""
        return self._board().get_as_string()

    def mark_recommendations(self, recs: list[dict[str, Any]],
                             layer_name: str = "Cmts.User") -> dict[str, Any]:
        """Dibuja cada recomendación como un círculo y un texto en una capa de
        comentarios, dentro de un grupo, en un solo paso que se deshace con
        Ctrl+Z. No coloca ni mueve componentes: solo dibujo en esa capa."""
        from kipy.board_types import BoardCircle, BoardText, Group
        from kipy.common_types import Text
        from kipy.geometry import Vector2
        from kipy.proto.board.board_types_pb2 import BoardLayer

        board = self._board()
        layer = board.get_layer_by_name(layer_name) if layer_name != "Cmts.User" \
            else BoardLayer.BL_Cmts_User
        self.clear_marks()
        items = []
        for rec in recs:
            x, y = rec.get("x_mm"), rec.get("y_mm")
            if x is None or y is None:
                continue
            red = rec.get("severity") == "rojo"
            circle = BoardCircle()
            circle.layer = layer
            circle.center = Vector2.from_xy_mm(x, y)
            circle.radius_point = Vector2.from_xy_mm(x + (2.0 if red else 1.5), y)
            circle.attributes.stroke.width = 300_000 if red else 200_000
            items.append(circle)
            label = BoardText()
            label.layer = layer
            text = Text(proto_ref=label._proto.text)
            text.value = rec.get("message", "")[:120]
            text.position = Vector2.from_xy_mm(x + 2.5, y)
            text.attributes.size = Vector2.from_xy_mm(0.8, 0.8)
            text.attributes.stroke_width = 120_000
            items.append(label)
        if not items:
            return {"marked": 0}
        commit = board.begin_commit()
        created = board.create_items(items)
        group = Group()
        group._proto.name = self.MARK_GROUP
        group.items = created
        board.create_items(group)
        board.push_commit(commit, "Trace: marcas del simulador")
        return {"marked": len(items) // 2, "layer": layer_name, "group": self.MARK_GROUP}

    def clear_marks(self) -> dict[str, Any]:
        """Borra solo el grupo de marcas del simulador y lo que tiene dentro."""
        board = self._board()
        groups = [g for g in board.get_groups() if g.name == self.MARK_GROUP]
        if not groups:
            return {"removed": 0}
        commit = board.begin_commit()
        removed = 0
        for group in groups:
            inner = list(group.items)
            if inner:
                board.remove_items(inner)
                removed += len(inner)
            board.remove_items(group)
        board.push_commit(commit, "Trace: quitar marcas del simulador")
        return {"removed": removed}


def _track_length_mm(track) -> float:
    # Track.length() y ArcTrack.length() devuelven nm; un arco mide su curva,
    # no la recta entre sus extremos.
    length = getattr(track, "length", None)
    if callable(length):
        return float(length()) / 1_000_000
    dx = track.end.x - track.start.x
    dy = track.end.y - track.start.y
    return math.hypot(dx, dy) / 1_000_000


def _kiid(value) -> str:
    return getattr(value, "value", "") if value is not None else ""
