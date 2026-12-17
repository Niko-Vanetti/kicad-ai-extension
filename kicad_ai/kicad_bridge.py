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


def _track_length_mm(track) -> float:
    dx = track.end.x - track.start.x
    dy = track.end.y - track.start.y
    return math.hypot(dx, dy) / 1_000_000
