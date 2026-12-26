"""Placas pequeñas armadas en memoria para probar kicad_ai/pcb sin KiCad ni red."""

from __future__ import annotations

from kicad_ai.pcb.model import BOX, Layout, Pad, Part
from kicad_ai.sim.board import Board, Seg, Via

_SEQ = 0


def _uid(prefix: str = "id") -> str:
    global _SEQ
    _SEQ += 1
    return f"{prefix}-{_SEQ}"


def pad(n: str, net: str, x: float, y: float, w: float = 0.8, h: float = 0.9,
        drill: float = 0.0, name: str = "", shape: str = "roundrect") -> Pad:
    return Pad(n=n, net=net, x=x, y=y, w=w, h=h, name=name, drill=drill, shape=shape)


def smd_2pin(ref: str, value: str, net1: str, net2: str, lib: str = "Resistor_SMD:R_0603_1608Metric",
             x: float = 0.0, y: float = 0.0, rot: float = 0.0, sheet: str = "",
             locked: bool = False, bottom: bool = False) -> Part:
    """Pieza SMD pequeña de dos patillas (0603)."""
    pads = [pad("1", net1, -0.8, 0.0, 0.8, 0.95), pad("2", net2, 0.8, 0.0, 0.8, 0.95)]
    body = (-0.8, -0.45, 0.8, 0.45)
    court = (-1.45, -0.75, 1.45, 0.75)
    return Part(id=_uid(ref), ref=ref, value=value, lib=lib, x=x, y=y, rot=rot,
                bottom=bottom, locked=locked, sheet=sheet, court=court, body=body, pads=pads)


def chip(ref: str, value: str, nets: list[str], lib: str = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
         x: float = 0.0, y: float = 0.0, rot: float = 0.0, sheet: str = "",
         locked: bool = False) -> Part:
    """Integrado SOIC-like con los pines repartidos a izquierda y derecha."""
    half = (len(nets) + 1) // 2
    pitch = 1.27
    pads = []
    for i, net in enumerate(nets):
        if i < half:
            py = (i - (half - 1) / 2) * pitch
            pads.append(pad(str(i + 1), net, -2.7, py, 1.5, 0.6))
        else:
            j = len(nets) - 1 - i
            py = (j - (len(nets) - half - 1) / 2) * pitch
            pads.append(pad(str(i + 1), net, 2.7, py, 1.5, 0.6))
    h = max(2.45, half * pitch / 2 + 0.6)
    body = (-1.95, -h, 1.95, h)
    court = (-3.7, -(h + 0.25), 3.7, h + 0.25)
    return Part(id=_uid(ref), ref=ref, value=value, lib=lib, x=x, y=y, rot=rot,
                bottom=False, locked=locked, sheet=sheet, court=court, body=body, pads=pads)


def connector(ref: str, value: str, nets: list[str], mouth: tuple[int, int] = (0, 1),
              drill: float = 1.0, pitch: float = 2.54, x: float = 0.0, y: float = 0.0,
              rot: float = 0.0, lib: str = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical") -> Part:
    """Conector de cable con bornes THT (por defecto) y boca orientada según `mouth`."""
    span = (len(nets) - 1) * pitch
    pads = [pad(str(i + 1), net, -span / 2 + i * pitch, 0.0, 1.7, 1.7, drill=drill, shape="circle")
            for i, net in enumerate(nets)]
    half_x = span / 2 + 1.5
    body = (-half_x, -2.0, half_x, 2.0)
    court = (-half_x - 0.3, -2.3, half_x + 0.3, 2.3)
    lip = 2.0 if mouth[1] else half_x
    return Part(id=_uid(ref), ref=ref, value=value, lib=lib, x=x, y=y, rot=rot,
                bottom=False, locked=False, sheet="", court=court, body=body, pads=pads,
                mouth=mouth, lip=lip)


def radio_module(ref: str = "U1", value: str = "ESP32-WROOM", x: float = 0.0, y: float = 0.0,
                 rot: float = 0.0) -> Part:
    """Módulo con zona de antena que sobresale hacia arriba (y < -4)."""
    nets = ["+3V3", "GND", "TX", "RX", "IO1", "IO2"]
    pads = [pad(str(i + 1), net, -4.0 + i * 1.6, 3.0, 0.9, 1.2) for i, net in enumerate(nets)]
    body = (-5.0, -4.0, 5.0, 4.0)
    antenna: BOX = (-5.0, -9.0, 5.0, -4.0)
    court = (-5.5, -4.5, 5.5, 4.5)
    return Part(id=_uid(ref), ref=ref, value=value, lib="RF_Module:ESP32-WROOM-32",
                x=x, y=y, rot=rot, bottom=False, locked=False, sheet="", court=court,
                body=body, pads=pads, mouth=(0, -1), lip=4.0, antenna=antenna, away=antenna)


def mounting_hole(ref: str, x: float = 0.0, y: float = 0.0, diameter: float = 3.2) -> Part:
    r = diameter / 2
    return Part(id=_uid(ref), ref=ref, value="MountingHole",
                lib="MountingHole:MountingHole_3.2mm_M3", x=x, y=y, rot=0.0,
                bottom=False, locked=False, sheet="", court=(-r - 0.5, -r - 0.5, r + 0.5, r + 0.5),
                body=(-r, -r, r, r), pads=[])


def layout_of(*parts: Part) -> Layout:
    return Layout(parts={p.ref: p for p in parts}, tree=["kicad_pcb"])


def board_of(outline: BOX, segs: list[Seg] = (), vias: list[Via] = ()) -> Board:
    """Board de kicad_ai.sim.board (su outline es xmin, xmax, ymin, ymax)."""
    x0, y0, x1, y1 = outline
    return Board(segs=list(segs), vias=list(vias), outline=(x0, x1, y0, y1))
