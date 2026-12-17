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
            from kipy.errors import ConnectionError as KiConnectionError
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
        self._kicad = kicad
        return kicad

    def _board(self):
        return self._connect().get_board()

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
