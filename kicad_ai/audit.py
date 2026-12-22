"""Auditoría de una placa contra criterios publicados y las reglas de la persona.

Cada comprobación dice de dónde sale su límite y de qué clase es:

- ``norma``: norma, datasheet o guía oficial.
- ``fábrica``: capacidad publicada por la fábrica (perfil de kicad_ai/fab).
- ``práctica``: recomendación repetida en la bibliografía; admite excepciones.
- ``estilo``: preferencia de la persona. No es un fallo eléctrico.

La salida sigue la matriz de 27 filas del manual de la skill niko-pcb. Lo que no
se puede decidir leyendo el archivo sale como ``manual`` con la evidencia que
falta: un archivo sin avisos no demuestra que la placa funcione.

    python -m kicad_ai.audit placa.kicad_pcb
    python -m kicad_ai.audit placa.kicad_pcb --cli --md informe.md --json informe.json
    python -m kicad_ai.audit placa.kicad_pcb --voltaje VBAT=25.2 --mecanica contrato.json

Solo lee: nunca modifica el proyecto.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .calculators import ipc2221_spacing
from .fab.pcbfile import _footprint
from .fab.profile import load_fab
from .sim.board import (GND_RE, POWER_RE, TVS_RE, Board, Pad, _kid, _kids, _num, _point_seg,
                        _rot, is_connector, is_ic, parse_value, rail_voltage)

OK, FAIL, WARN, MANUAL, NA = "ok", "falla", "aviso", "manual", "no_aplica"
STATUS_NAMES = {OK: "Cumple", FAIL: "Falla", WARN: "Revisar", MANUAL: "Pendiente de persona",
                NA: "No aplica"}

SOURCES = {
    "ipc2221": "IPC-2221, tabla 6-1 (valores de la calculadora de KiCad)",
    "retorno": "Ott, «Electromagnetic Compatibility Engineering»; Johnson y Graham, "
               "«High-Speed Digital Design»",
    "desacoplo": "Ott, cap. 11; Bogatin, «Signal and Power Integrity – Simplified»",
    "usbc": "USB Type-C Specification: Rd de 5,1 kΩ en cada CC",
    "i2c": "NXP UM10204 y TI SLVA689",
    "esp": "Espressif, ESP Hardware Design Guidelines",
    "ipc6012": "Regla de la fábrica; IPC-6012 fija el anillo mínimo ya fabricado",
    "termica": "Notas de disipación por vías de los fabricantes (p. ej. TI SLMA002)",
    "flex": "Guías de fisura por flexión de los fabricantes de MLCC",
    "niko": "Manual Maestro PCB (preferencia de la persona)",
    "acida": "Práctica de fabricación: los ángulos agudos retienen el ácido",
    "cristal": "Guías de hardware de los fabricantes de MCU",
    "dft": "Práctica de prueba y encendido",
}

# Redes con flancos rápidos, donde importa el camino de retorno.
FAST_RE = re.compile(r"(?<![A-Z])(S?CLK|SCK|MCLK|BCLK|XTAL|OSC|MOSI|MISO|SDIO|QSPI|DSHOT|DSI|CSI|"
                     r"RMII|USB\w*|D[+-]|DP|DM|DN|LVDS|HDMI|ETH)(?![A-Z])", re.I)
CONTROL_RE = re.compile(r"USB\w*[_ ]?(DET|EN|OC|ID|VBUS|PWR|CC\d?)$|VBUS", re.I)
# Medidas y mandos de un riel: llevan su nombre, pero no alimentan nada.
SENSE_RE = re.compile(r"ADC|SENSE|_SNS|_EN$|_PG$|PGOOD|_FB$|_DET$", re.I)
MAX_SPOTS = 8


@dataclass
class Spot:
    x_mm: float
    y_mm: float
    layer: str
    text: str
    nets: list[str] = field(default_factory=list)
    ref: str = ""


@dataclass
class Check:
    id: str
    row: int                 # fila de la matriz del manual
    title: str
    status: str
    kind: str                # norma, fábrica, práctica o estilo
    limit: str
    result: str
    source: str
    spots: list[Spot] = field(default_factory=list)
    total: int = 0

    def to_dict(self) -> dict:
        return {**self.__dict__, "status_name": STATUS_NAMES[self.status],
                "spots": [dict(s.__dict__) for s in self.spots]}


# Lo que ningún archivo de placa puede cerrar solo. Las filas que además tienen
# comprobaciones automáticas dicen aquí qué parte queda.
MANUAL_ROWS = {
    2: ("TVS, reguladores y antipolaridad", "Vclamp a la corriente real y máximos absolutos de cada ficha"),
    3: ("Fusibles", "Ruptura en CC, I²t y retención mecánica"),
    4: ("Protección por capas", "Recorrer entrada, periféricos y rieles en el esquema"),
    5: ("OR-ing y fuga en caliente", "Curva de fuga del diodo a su temperatura real"),
    6: ("Ventana de los rieles", "Cálculo de peor caso y medida con osciloscopio"),
    7: ("TVS en rieles regulados", "VRWM y fuga en caliente de la ficha"),
    8: ("Estabilidad y EMC de los reguladores", "Bode calculado o medido y lazo caliente sobre la captura"),
    9: ("Condensadores: capacidad real y vida", "Capacidad con tensión y temperatura, y vida de los electrolíticos"),
    10: ("Inductores y MOSFET", "Isat, Irms, RDS(on) en caliente y SOA de las fichas"),
    11: ("USB: capacidad en VBUS e impedancia", "C_VBUS ≤ 10 µF y 90 Ω calculados con el stackup pedido"),
    12: ("Niveles lógicos, Kelvin y ADC", "Tabla VIH/VIL/VOH/VOL y error del ADC"),
    13: ("ESD y tiempos de los buses", "Capacitancia del array ESD, su VP y tiempo de subida del I2C"),
    14: ("Corriente en pistas y vías", "Corriente por red y elevación de temperatura"),
    16: ("Pasta, máscara y balance de cobre", "Esténcil del pad expuesto, dique de máscara y balance por capa"),
    19: ("Encaje mecánico", "STEP de la placa contra la carcasa, con conectores enchufados"),
    20: ("Conectores THT y filas", "Pines de cada tira contra el módulo real"),
    21: ("Símbolos y huellas propios", "Pin a pin y cota a cota contra la ficha"),
    22: ("Orientación de la cara superior", "Vista previa 3D de la fábrica, pieza por pieza"),
    23: ("Orientación de la cara inferior y THT", "Vista previa 3D volteada y plano de la huella"),
    24: ("Fabricación y encendido", "BOM contra CPL, paquete de archivos y plan de prueba"),
    25: ("Temporización e igualación", "Presupuesto en ps por grupo, reglas length/skew e informe de retardos"),
    26: ("EMC y ESD de sistema", "Filtro y ESD en cada cable que sale, nivel IEC 61000-4-2 y precumplimiento"),
    27: ("Térmica y revisiones", "T_J en caja cerrada, medida en el prototipo, y revisiones de fase cerradas"),
}


# ---------------------------------------------------------------------------
# Ayudas


def _is_gnd(net: str) -> bool:
    name = net.rsplit("/", 1)[-1]
    return bool(GND_RE.match(net) or GND_RE.match(name) or re.search(r"(^|[-_])GND$", name, re.I))


def _is_supply(net: str) -> bool:
    name = net.rsplit("/", 1)[-1].strip()
    if SENSE_RE.search(name):
        return False
    return not _is_gnd(net) and (rail_voltage(name) is not None or bool(POWER_RE.match(name)))


def _is_fast(net: str) -> bool:
    name = net.rsplit("/", 1)[-1]
    return bool(FAST_RE.search(name)) and not CONTROL_RE.search(name) and not _is_supply(net)


def _pad_seg(p: Pad) -> float:
    return max(p.size) / 2


def _through(p: Pad) -> bool:
    return any(l == "*.Cu" for l in p.layers) or {"F.Cu", "B.Cu"} <= set(p.layers)


def _check(cid, row, title, kind, limit, source, spots, *, fail=WARN, ok_text="Sin hallazgos.",
           noun="sitios") -> Check:
    spots = list(spots)
    if not spots:
        return Check(cid, row, title, OK, kind, limit, ok_text, SOURCES.get(source, source))
    return Check(cid, row, title, fail, kind, limit, f"{len(spots)} {noun}. {spots[0].text}.",
                 SOURCES.get(source, source), spots[:MAX_SPOTS], len(spots))


def _na(cid, row, title, kind, limit, source, why) -> Check:
    return Check(cid, row, title, NA, kind, limit, why, SOURCES.get(source, source))


class _Poly:
    """Relleno de una zona, con sus lados repartidos por franjas de Y."""

    BAND = 1.0

    def __init__(self, net: str, pts: list[tuple[float, float]]):
        self.net = net
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.box = (min(xs), min(ys), max(xs), max(ys))
        self.bands: dict[int, list] = defaultdict(list)
        for a, b in zip(pts, pts[1:] + pts[:1]):
            if a[1] == b[1]:
                continue
            lo, hi = sorted((a[1], b[1]))
            for k in range(math.floor(lo / self.BAND), math.floor(hi / self.BAND) + 1):
                self.bands[k].append((a, b))

    def contains(self, x: float, y: float) -> bool:
        x0, y0, x1, y1 = self.box
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return False
        inside = False
        for (ax, ay), (bx, by) in self.bands.get(math.floor(y / self.BAND), ()):
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
        return inside


class _Raw:
    """Lo que la revisión necesita y Board no guarda."""

    def __init__(self, board: Board):
        t = board.tree
        self.footprints: dict[str, object] = {}
        self.nodes: dict[str, list] = {}
        self.silk: dict[str, dict] = {}
        self.pads: list[dict] = []
        self.polys: dict[str, list[_Poly]] = defaultdict(list)
        self.has_stackup = False
        for node in _kids(t, "footprint"):
            fp = _footprint(node)
            if fp is None:
                continue
            self.footprints[fp.ref] = fp
            self.nodes[fp.ref] = node
            at = _kid(node, "at")
            for prop in _kids(node, "property"):
                if len(prop) > 2 and prop[1] == "Reference":
                    font = _kid(_kid(prop, "effects") or ["effects"], "font") or ["font"]
                    size, thick = _kid(font, "size"), _kid(font, "thickness")
                    hide = _kid(prop, "hide")
                    self.silk[fp.ref] = {
                        "layer": (_kid(prop, "layer") or ["", ""])[1],
                        "hidden": bool(hide and (len(hide) < 2 or hide[1] == "yes")),
                        "h": _num(size, 1, 1.0) if size else 1.0,
                        "t": _num(thick, 1, 0.15) if thick else 0.15}
            for pad in _kids(node, "pad"):
                pat, size, drill = _kid(pad, "at"), _kid(pad, "size"), _kid(pad, "drill")
                dx, dy = _rot(_num(pat), _num(pat, 2), _num(at, 3))
                nums = [float(v) for v in (drill or [])[1:]
                        if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v)]
                net = _kid(pad, "net")
                lays = _kid(pad, "layers")
                self.pads.append({
                    "ref": fp.ref, "pad": pad[1], "type": pad[2] if len(pad) > 2 else "",
                    "x": _num(at) + dx, "y": _num(at, 2) + dy,
                    "w": _num(size, 1, 1.0), "h": _num(size, 2, 1.0),
                    "drill": min(nums) if nums else 0.0, "net": net[-1] if net else "",
                    "layers": list(lays[1:]) if lays else []})
        names = {n[1]: n[2] for n in _kids(t, "net") if len(n) > 2}
        for z in _kids(t, "zone"):
            net = _kid(z, "net_name") or _kid(z, "net")
            net = names.get(net[-1], net[-1]) if net and len(net) > 1 else ""
            for poly in _kids(z, "filled_polygon"):
                pts = [(_num(q), _num(q, 2)) for q in _kids(_kid(poly, "pts") or [""], "xy")]
                lay = _kid(poly, "layer")
                if len(pts) > 2 and lay:
                    self.polys[lay[1]].append(_Poly(net, pts))
        setup = _kid(t, "setup")
        self.has_stackup = bool(setup and _kid(setup, "stackup"))

    def by_ref(self) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = defaultdict(list)
        for p in self.pads:
            out[p["ref"]].append(p)
        return out


# ---------------------------------------------------------------------------
# Pistas y vías


def check_angles(b: Board) -> list[Check]:
    """Tramos fuera de 45° y giros de más de 45° (fila 17)."""
    straight = [s for s in b.segs if s.mid is None and s.length_mm >= 0.05]
    odd = []
    for s in straight:
        ang = math.degrees(math.atan2(s.b[1] - s.a[1], s.b[0] - s.a[0])) % 45
        # un tramo corto no puede dar un ángulo exacto con la rejilla de KiCad
        tol = max(0.5, math.degrees(math.atan2(0.002, s.length_mm)))
        if min(ang, 45 - ang) > tol:
            odd.append(Spot((s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2, s.layer,
                            f"{s.net}: tramo de {s.length_mm:.2f} mm a "
                            f"{min(ang, 45 - ang):.1f}° de la rejilla de 45°", [s.net]))
    ends: dict[tuple, list] = defaultdict(list)
    for s in straight:
        for p, q in ((s.a, s.b), (s.b, s.a)):
            ends[(s.net, s.layer, round(p[0], 3), round(p[1], 3))].append((p, q, s))
    for s in b.segs:            # un arco que llega al vértice hace el giro suave
        if s.mid is not None:
            for p in (s.a, s.b):
                ends[(s.net, s.layer, round(p[0], 3), round(p[1], 3))].append((p, None, s))
    anchors: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    for v in b.vias:
        anchors[v.net].append((v.x, v.y, v.size_mm / 2))
    for p in b.pads:
        anchors[p.net].append((p.x, p.y, _pad_seg(p)))
    right, acute = [], []
    for (net, layer, x, y), group in ends.items():
        if len(group) != 2 or any(q is None for _, q, _ in group):
            continue
        if any(math.hypot(x - ax, y - ay) <= r for ax, ay, r in anchors[net]):
            continue
        (p, q1, _), (_, q2, _) = group
        a1 = math.atan2(q1[1] - p[1], q1[0] - p[0])
        a2 = math.atan2(q2[1] - p[1], q2[0] - p[0])
        inner = abs((math.degrees(a1 - a2) + 180) % 360 - 180)
        if inner < 1:            # tramos superpuestos, no un giro
            continue
        if inner < 88:
            acute.append(Spot(x, y, layer, f"{net}: ángulo interior de {inner:.0f}°", [net]))
        elif inner < 134:
            right.append(Spot(x, y, layer, f"{net}: ángulo interior de {inner:.0f}°", [net]))
    return [
        _check("angulo_agudo", 17, "Ángulos agudos en pistas", "práctica", "≥ 90° interior", "acida",
               acute, noun="vértices"),
        _check("giro_90", 17, "Esquinas de 90°", "estilo", "≥ 135° interior", "niko", right,
               noun="vértices"),
        _check("rejilla_45", 17, "Tramos fuera de 0/45/90/135°", "estilo", "0 tramos", "niko", odd,
               noun="tramos"),
    ]


def check_holes(b: Board, raw: _Raw, layers: int, fab) -> list[Check]:
    """Anillo y taladro contra la fábrica (fila 14)."""
    rules = fab.data["rules"]
    ring = rules["annular_ring"]["multilayer_1oz" if layers > 2 else "two_layer_1oz"]
    via_ring = rules["via_annular"]
    free = 0.2 if layers >= 6 else 0.3
    bad, thin, drills, costly = [], [], [], []
    items = [(v.x, v.y, v.net, "", v.drill_mm, v.size_mm, via_ring) for v in b.vias]
    # Un pad sin red y sin cobre alrededor es un agujero mecánico, y la vía térmica
    # dibujada dentro de un pad SMD tiene el cobre del pad como anillo.
    big = defaultdict(list)
    for p in raw.pads:
        if p["type"] == "smd":
            big[p["ref"], p["pad"]].append(p)

    def inside(p) -> bool:
        return any(math.hypot(p["x"] - q["x"], p["y"] - q["y"]) < max(q["w"], q["h"]) / 2
                   for q in big[p["ref"], p["pad"]])

    items += [(p["x"], p["y"], p["net"], f"{p['ref']}.{p['pad']}", p["drill"], min(p["w"], p["h"]),
               ring) for p in raw.pads if p["type"] == "thru_hole" and p["drill"]
              and (p["net"] or min(p["w"], p["h"]) > p["drill"] + 1e-6) and not inside(p)]
    for x, y, net, name, drill, size, lim in items:
        r = (size - drill) / 2
        nets = [net] if net else []
        spot = Spot(x, y, "F.Cu", f"{name or 'vía'} de {net or 'sin red'}: anillo de {r:.3f} mm "
                    f"(mínimo {lim['min']})", nets)
        if r < lim["min"] - 1e-6:
            bad.append((r, spot))
        elif r < lim["recommended"] - 1e-6:
            thin.append((r, spot))
        if not name:
            note = Spot(x, y, "F.Cu", f"Vía de {net}: taladro de {drill:.2f} mm", nets)
            if drill < rules["via_hole"] - 1e-6:
                drills.append(note)
            elif drill < free - 1e-6:
                costly.append(note)
    bad, thin = ([s for _, s in sorted(lst, key=lambda t: t[0])] for lst in (bad, thin))
    return [
        _check("anillo_min", 14, "Anillo por debajo del mínimo", "fábrica",
               f"vías ≥ {via_ring['min']} mm y pads PTH ≥ {ring['min']} mm ({fab.name}, "
               f"{layers} capas, 1 oz)", "ipc6012", bad, fail=FAIL, noun="taladros"),
        _check("anillo_rec", 14, "Anillo por debajo de lo recomendado", "fábrica",
               f"vías ≥ {via_ring['recommended']} mm y pads PTH ≥ {ring['recommended']} mm "
               f"({fab.name})", "ipc6012", thin, noun="taladros"),
        _check("taladro_min", 14, "Taladro por debajo del mínimo", "fábrica",
               f"≥ {rules['via_hole']} mm", fab.name, drills, fail=FAIL, noun="vías"),
        _check("taladro_coste", 14, "Taladro que puede encarecer el pedido", "estilo",
               f"≥ {free} mm con {layers} capas", "niko", costly, noun="vías"),
    ]


def check_return(b: Board, raw: _Raw) -> list[Check]:
    """Plano continuo bajo señales rápidas y vía de tierra en cada cambio de capa (fila 15)."""
    fast = [s for s in b.segs if _is_fast(s.net)]
    lim1, lim2 = "plano bajo toda la pista (hueco < 1,5 mm)", "vía o pad de GND a ≤ 1,5 mm"
    t1, t2 = "Plano de retorno interrumpido", "Cambio de capa sin vía de tierra"
    if not fast:
        why = "No reconozco redes rápidas por su nombre; revísalo a mano"
        return [_na("plano_retorno", 15, t1, "práctica", lim1, "retorno", why),
                _na("via_retorno", 15, t2, "práctica", lim2, "retorno", why)]
    order = list(b.layers)
    gaps: list[tuple[float, Spot]] = []
    if not raw.polys:
        plane = Check("plano_retorno", 15, t1, MANUAL, "práctica", lim1,
                      "La placa no tiene zonas rellenas guardadas: rellénalas (B) y repite",
                      SOURCES["retorno"])
    else:
        pads = defaultdict(list)
        for p in b.pads:
            pads[p.net].append(p)
        for s in fast:
            if s.layer not in order or s.length_mm < 0.2:
                continue
            i = order.index(s.layer)
            near = [order[k] for k in (i - 1, i + 1) if 0 <= k < len(order)]
            polys = [q for lay in near for q in raw.polys.get(lay, ())
                     if _is_gnd(q.net) or _is_supply(q.net)]
            n = max(2, math.ceil(s.length_mm / 0.25))
            run = best = 0.0
            where = s.a
            for k in range(n + 1):
                f = k / n
                x, y = s.a[0] + (s.b[0] - s.a[0]) * f, s.a[1] + (s.b[1] - s.a[1]) * f
                if any(q.contains(x, y) for q in polys) or any(
                        math.hypot(x - p.x, y - p.y) < _pad_seg(p) + 0.8 for p in pads[s.net]):
                    run = 0.0
                    continue
                run += s.length_mm / n
                if run > best:
                    best, where = run, (x, y)
            if best >= 1.5:
                gaps.append((best, Spot(*where, s.layer, f"{s.net}: {best:.1f} mm seguidos sin "
                                        f"plano en {' ni '.join(near)}", [s.net])))
        gaps.sort(key=lambda g: -g[0])
        plane = _check("plano_retorno", 15, t1, "práctica", lim1, "retorno",
                       [g[1] for g in gaps], noun="tramos")
    grounds = [(v.x, v.y) for v in b.vias if _is_gnd(v.net)]
    grounds += [(p.x, p.y) for p in b.pads if _is_gnd(p.net) and _through(p)]
    lonely = []
    for v in b.vias:
        if not _is_fast(v.net):
            continue
        d = min((math.hypot(v.x - x, v.y - y) for x, y in grounds), default=math.inf)
        if d > 1.5:
            far = f"a {d:.2f} mm" if d < 1e6 else "inexistente"
            lonely.append(Spot(v.x, v.y, "F.Cu", f"{v.net}: vía de GND más cercana {far}", [v.net]))
    return [plane, _check("via_retorno", 15, t2, "práctica", lim2, "retorno", lonely, noun="vías")]


def check_voltage(b: Board, voltages: dict[str, float]) -> Check:
    """Separación entre pistas y vías por tensión (fila 15)."""
    title, lim = "Separación por tensión", "IPC-2221 caso B4 fuera y B1 dentro"
    volts: dict[str, float] = {}
    unknown = []
    for net in b.nets():
        short = net.rsplit("/", 1)[-1]
        v = voltages.get(net, voltages.get(short))
        if v is None:
            v = 0.0 if _is_gnd(net) else rail_voltage(short)
        if v is not None:
            volts[net] = v
        elif _is_supply(net):
            unknown.append(short)
    ask = f" Sin tensión conocida: {', '.join(unknown[:6])} (usa --voltaje)." if unknown else ""
    # cuenta la diferencia entre redes: +24 V y -24 V son 48 V
    low, top = min([0.0, *volts.values()]), max([0.0, *volts.values()])
    high = {n for n, v in volts.items() if max(v - low, top - v) > 30 and v}
    if not high:
        return Check("tension", 15, title, MANUAL if unknown else NA, "norma", lim,
                     "Ninguna pareja de redes conocidas supera 30 V." + ask, SOURCES["ipc2221"])
    shapes = [(s.net, s.layer, s.a, s.b, s.width_mm / 2) for s in b.segs]
    for v in b.vias:
        shapes += [(v.net, lay, (v.x, v.y), (v.x, v.y), v.size_mm / 2) for lay in b.layers]
    spots, needs = [], {}
    for net, lay, a, c, w in [s for s in shapes if s[0] in high]:
        case = "B4" if lay in ("F.Cu", "B.Cu") else "B1"
        for net2, lay2, a2, c2, w2 in shapes:
            if lay2 != lay or net2 == net:
                continue
            if (min(a2[0], c2[0]) > max(a[0], c[0]) + 5 or max(a2[0], c2[0]) < min(a[0], c[0]) - 5
                    or min(a2[1], c2[1]) > max(a[1], c[1]) + 5
                    or max(a2[1], c2[1]) < min(a[1], c[1]) - 5):
                continue
            # una red sin tensión conocida se toma a 0 V: es el peor caso
            dv = abs(volts[net] - volts.get(net2, 0.0))
            need = needs.get((dv, case))
            if need is None:
                need = needs[dv, case] = ipc2221_spacing(dv, case)["spacing_mm"]
            d = min(_point_seg(a, a2, c2), _point_seg(c, a2, c2), _point_seg(a2, a, c),
                    _point_seg(c2, a, c)) - w - w2
            if d < need - 1e-3:
                spots.append(Spot(*a, lay, f"{net} y {net2}: {max(d, 0):.2f} mm, hacen falta "
                                  f"{need:.2f} mm", [net, net2]))
    out = _check("tension", 15, title, "norma", lim, "ipc2221", spots, fail=FAIL, noun="parejas")
    out.result += " Mide pistas y vías; pads y zonas los cubre el DRC con su clase." + ask
    return out


# ---------------------------------------------------------------------------
# Piezas


def check_decoupling(b: Board) -> Check:
    """Distancia de cada pin de alimentación a su condensador (fila 18)."""
    title, lim = "Desacoplo junto al pin", "≤ 4 mm entre bordes de pad"
    caps: dict[str, list[Pad]] = defaultdict(list)
    grounded = {p.ref for p in b.pads if re.match(r"^C\d", p.ref) and _is_gnd(p.net)}
    for p in b.pads:
        if p.ref in grounded and not _is_gnd(p.net):
            caps[p.net].append(p)
    worst: dict[tuple[str, str], tuple[float, Pad, str]] = {}
    seen, modules = False, set()
    esd = {ref for ref, part in b.parts.items() if TVS_RE.search(f"{part.value} {part.footprint}")}
    for p in b.pads:
        if p.ref in esd:          # el pin VP de un array ESD no pide desacoplo de 4 mm
            continue
        if not (is_ic(b, p.ref) and p.net and p.is_supply_pin and p.pintype != "power_out"
                and not _is_gnd(p.net) and not p.net.startswith("unconnected")
                and not SENSE_RE.search(p.net)):
            continue
        if _through(p):           # módulo enchufable: trae su propio desacoplo
            modules.add(p.ref)
            continue
        seen = True
        best = min(((max(0.0, math.hypot(p.x - c.x, p.y - c.y) - min(p.size) / 2 - min(c.size) / 2),
                     c.ref) for c in caps[p.net]), default=(math.inf, ""))
        key = (p.ref, p.net)
        if best[0] > 4.0 and best[0] > worst.get(key, (0,))[0]:
            worst[key] = (best[0], p, best[1])
    if not seen:
        return _na("desacoplo", 18, title, "práctica", lim, "desacoplo",
                   "No hay integrados con pin de alimentación identificado")
    spots = []
    for (ref, net), (d, p, cap) in sorted(worst.items(), key=lambda kv: -kv[1][0]):
        text = (f"{ref}.{p.pad} ({net}): el más cercano es {cap}, a {d:.1f} mm" if cap
                else f"{ref}.{p.pad} ({net}): la red no tiene condensador a GND")
        spots.append(Spot(p.x, p.y, p.layers[0], text, [net], ref))
    out = _check("desacoplo", 18, title, "práctica", lim, "desacoplo", spots, noun="pines")
    if modules:
        out.result += (f" Módulos THT sin medir (comprueba su propio desacoplo): "
                       f"{', '.join(sorted(modules))}.")
    return out


def check_flex(b: Board, raw: _Raw) -> Check:
    """MLCC grandes cerca del borde o de un tornillo (fila 9)."""
    title, lim = "MLCC expuestos a flexión", "≥ 3 mm del borde (5 mm si ≥ 1206) y 5 mm de tornillos"
    screws = [p for p in raw.pads if "mountinghole" in raw.footprints[p["ref"]].lib_id.lower()
              and p["drill"] >= 2]
    spots = []
    for ref, fp in raw.footprints.items():
        m = re.search(r"C_(0805|1206|1210|1812|2220)", fp.lib_id)
        if not m:
            continue
        need = 3.0 if m.group(1) == "0805" else 5.0
        edge = b.edge_distance(fp.x, fp.y)
        if edge is not None and edge < need:
            spots.append(Spot(fp.x, fp.y, fp.layer, f"{ref} ({m.group(1)}) a {edge:.1f} mm del borde",
                              ref=ref))
            continue
        for s in screws:
            d = math.hypot(fp.x - s["x"], fp.y - s["y"]) - s["drill"] / 2
            if d < 5.0:
                spots.append(Spot(fp.x, fp.y, fp.layer,
                                  f"{ref} ({m.group(1)}) a {d:.1f} mm de {s['ref']}", ref=ref))
                break
    return _check("flexion", 9, title, "práctica", lim, "flex", spots, noun="condensadores")


def check_usb_c(b: Board) -> Check:
    """Rd independientes en CC1 y CC2 (fila 11)."""
    title, lim = "USB-C: resistencias CC", "5,1 kΩ a GND en cada CC, sin compartir"
    cc: dict[str, dict[str, Pad]] = defaultdict(dict)
    for p in b.pads:
        m = re.search(r"(?:^|[-_/])CC([12])\b", p.function or "", re.I) or re.search(
            r"[-_/]CC([12])\b", p.net, re.I)
        if m and p.net and is_connector(b, p.ref):
            cc[p.ref][m.group(1)] = p
    if not cc:
        return _na("usb_c", 11, title, "norma", lim, "usbc", "No hay receptáculo USB-C con pines CC")
    spots, chips = [], []
    for ref, pins in cc.items():
        if len(pins) == 2 and pins["1"].net == pins["2"].net:
            p = pins["1"]
            spots.append(Spot(p.x, p.y, p.layers[0], f"{ref}: CC1 y CC2 comparten red", [p.net], ref))
            continue
        for k, p in sorted(pins.items()):
            others = {q.ref for q in b.pads_of(p.net)} - {ref}
            if any(is_ic(b, r) for r in others):
                chips.append(ref)
                continue
            good = [r for r in others if re.match(r"^R\d", r)
                    and any(_is_gnd(q.net) for q in b.pads if q.ref == r)
                    and abs((parse_value(b.parts[r].value) or 0) - 5100) <= 510]
            if not good:
                have = ", ".join(f"{r}={b.parts[r].value}" for r in sorted(others)) or "nada"
                spots.append(Spot(p.x, p.y, p.layers[0], f"{ref} CC{k}: no veo 5,1 kΩ a GND ({have})",
                                  [p.net], ref))
    out = _check("usb_c", 11, title, "norma", lim, "usbc", spots, fail=FAIL, noun="pines")
    if chips and not spots:
        out.status, out.result = MANUAL, f"{', '.join(sorted(set(chips)))} lleva CC a un integrado"
    return out


def check_i2c(b: Board) -> Check:
    """Pull-up de cada línea I2C (fila 13)."""
    title, lim = "I2C: resistencias de pull-up", "(VDD − 0,4 V)/3 mA ≤ R ≤ 10 kΩ"
    nets = [n for n in b.nets() if re.search(r"(?<![A-Z])(SDA|SCL)\d*$", n.strip(), re.I)
            and not n.startswith("unconnected")]
    if not nets:
        return _na("i2c", 13, title, "norma", lim, "i2c", "No hay redes SDA ni SCL")
    by_ref: dict[str, list[Pad]] = defaultdict(list)
    for p in b.pads:
        by_ref[p.ref].append(p)
    spots = []
    for net in nets:
        inv, rail = 0.0, 3.3
        for p in b.pads_of(net):
            if re.match(r"^R\d", p.ref):
                for q in by_ref[p.ref]:
                    r = parse_value(b.parts[p.ref].value)
                    if q.net != net and _is_supply(q.net) and r:
                        inv += 1 / r
                        rail = rail_voltage(q.net.rsplit("/", 1)[-1]) or rail
        first = b.pads_of(net)[0] if b.pads_of(net) else None
        if first is None:
            continue
        low = (rail - 0.4) / 0.003
        if not inv:
            text = f"{net}: sin pull-up en la placa (¿lo trae el módulo?)"
        elif 1 / inv < low:
            text = f"{net}: {1 / inv:.0f} Ω, por debajo de {low:.0f} Ω"
        elif 1 / inv > 10000:
            text = f"{net}: {1 / inv:.0f} Ω, demasiado alto"
        else:
            continue
        spots.append(Spot(first.x, first.y, first.layers[0], text, [net], first.ref))
    out = _check("i2c", 13, title, "norma", lim, "i2c", spots, noun="líneas")
    out.result += " El máximo real depende de la capacidad del bus (calc_i2c_pullup)."
    return out


def check_esp_reset(b: Board) -> Check:
    """RC de EN/CHIP_PU en un ESP32 (fila 11)."""
    title, lim = "ESP32: RC en EN", "10 kΩ a 3V3 y 1 µF a GND"
    pins = [p for p in b.pads if re.fullmatch(r"EN|CHIP_PU|CHIP_EN", p.function or "", re.I)
            and p.ref in b.parts and re.search(r"ESP32", b.parts[p.ref].value + b.parts[p.ref].footprint,
                                               re.I)]
    if not pins:
        return _na("esp_en", 11, title, "norma", lim, "esp", "No hay un ESP32 con pin EN")
    spots = []
    for p in pins:
        refs = {q.ref for q in b.pads_of(p.net)} - {p.ref}
        cap = sum(parse_value(b.parts[r].value) or 0 for r in refs if re.match(r"^C\d", r))
        res = [parse_value(b.parts[r].value) or 0 for r in refs if re.match(r"^R\d", r)
               and any(_is_supply(q.net) for q in b.pads if q.ref == r)]
        bad = []
        if not res:
            bad.append("sin pull-up")
        if not 0.5e-6 <= cap <= 2.2e-6:
            bad.append(f"condensador de {cap * 1e6:.2g} µF" if cap else "sin condensador")
        if bad:
            spots.append(Spot(p.x, p.y, p.layers[0], f"{p.ref} EN: {' y '.join(bad)}", [p.net], p.ref))
    return _check("esp_en", 11, title, "norma", lim, "esp", spots, noun="pines")


def check_crystal(b: Board) -> Check:
    title, lim = "Cristal junto al integrado", "≤ 10 mm"
    spots, seen = [], False
    for ref in [r for r in b.parts if re.match(r"^(Y|X)\d", r)]:
        for p in [q for q in b.pads if q.ref == ref and q.net and not _is_gnd(q.net)]:
            ds = [math.hypot(p.x - q.x, p.y - q.y) for q in b.pads_of(p.net) if is_ic(b, q.ref)]
            if ds:
                seen = True
                if min(ds) > 10:
                    spots.append(Spot(p.x, p.y, p.layers[0], f"{ref}.{p.pad} a {min(ds):.1f} mm",
                                      [p.net], ref))
    if not seen:
        return _na("cristal", 15, title, "práctica", lim, "cristal", "No hay cristal discreto")
    return _check("cristal", 15, title, "práctica", lim, "cristal", spots, noun="pines")


def check_thermal_pads(b: Board, raw: _Raw) -> list[Check]:
    """Máscara abierta y vías térmicas en los pads expuestos (fila 16)."""
    spots, mask, found = [], [], 0
    vias = [(v.x, v.y, v.net) for v in b.vias]
    for ref, pads in raw.by_ref().items():
        smd = [p for p in pads if p["type"] == "smd" and any(l.endswith(".Cu") for l in p["layers"])]
        if not is_ic(b, ref) or len(smd) < 6:
            continue
        big = max(smd, key=lambda p: p["w"] * p["h"])
        area = big["w"] * big["h"]
        typical = sorted(p["w"] * p["h"] for p in smd)[len(smd) // 2]
        if area < 4 or area < 4 * typical:
            continue
        found += 1
        side = raw.footprints[ref].layer.split(".")[0]      # la cara donde se suelda
        near = [p for p in pads if math.hypot(p["x"] - big["x"], p["y"] - big["y"]) < 0.5]
        if f"{side}.Cu" in {l for p in near for l in p["layers"]} and not any(
                l in (f"{side}.Mask", "*.Mask") for p in near for l in p["layers"]):
            mask.append(Spot(big["x"], big["y"], f"{side}.Cu", f"{ref}.{big['pad']}: sin apertura de "
                             "máscara", [big["net"]], ref))
        r = math.hypot(big["w"], big["h"]) / 2
        n = sum(1 for x, y, net in vias if net == big["net"]
                and math.hypot(x - big["x"], y - big["y"]) <= r)
        n += sum(1 for p in pads if p["type"] == "thru_hole" and p["net"] == big["net"]
                 and math.hypot(p["x"] - big["x"], p["y"] - big["y"]) <= r)
        want = max(4, round(area / 1.44 / 2))        # la mitad de una rejilla de 1,2 mm
        if big["net"] and n < want:
            spots.append(Spot(big["x"], big["y"], f"{side}.Cu", f"{ref}.{big['pad']} "
                              f"({area:.1f} mm²): {n} vías, se esperan unas {want}", [big["net"]], ref))
    lim = "vías en rejilla de unos 1,2 mm"
    if not found:
        why = "No hay integrados con pad expuesto"
        return [_na("ep_vias", 16, "Vías térmicas del pad expuesto", "práctica", lim, "termica", why)]
    return [_check("ep_vias", 16, "Vías térmicas del pad expuesto", "práctica", lim, "termica", spots,
                   noun="pads"),
            _check("ep_mascara", 16, "Máscara abierta en el pad expuesto", "práctica", "abierta",
                   "termica", mask, fail=FAIL, noun="pads")]


def check_assembly(b: Board, raw: _Raw, fab) -> list[Check]:
    """Serigrafía, fiduciales, puntos de prueba y tornillos (filas 16, 18, 19 y 24)."""
    rules = fab.data["rules"]
    hidden, small = [], []
    for ref, t in raw.silk.items():
        fp = raw.footprints[ref]
        if fp.board_only or not re.match(r"^(?!FID|LOGO)[A-Z]+\d", ref) or "mountinghole" in fp.lib_id.lower():
            continue
        if t["hidden"] or not t["layer"].endswith("SilkS"):
            hidden.append(Spot(fp.x, fp.y, fp.layer, f"{ref} no se imprime", ref=ref))
        elif t["h"] < 0.8 - 1e-6 or t["t"] < rules["silk_line_width"] - 1e-6:
            small.append(Spot(fp.x, fp.y, fp.layer,
                              f"{ref}: {t['h']:.2f} mm de alto y trazo de {t['t']:.2f} mm", ref=ref))
    out = [
        _check("silk_visible", 18, "Referencias visibles", "estilo", "100 %", "niko", hidden,
               noun="piezas"),
        _check("silk_legible", 18, "Referencias imprimibles", "fábrica",
               f"alto ≥ 0,8 mm ({fab.name} publica {rules['silk_text_height']} mm) y trazo ≥ "
               f"{rules['silk_line_width']} mm", fab.name, small, noun="textos"),
    ]
    fine = []
    for ref, pads in raw.by_ref().items():
        smd = [p for p in pads if p["type"] == "smd" and p["net"]]
        if len(smd) >= 8:
            pitch = min((math.hypot(p["x"] - q["x"], p["y"] - q["y"]) for i, p in enumerate(smd)
                         for q in smd[i + 1:] if p["pad"] != q["pad"]
                         and p["w"] * p["h"] < 3 and q["w"] * q["h"] < 3), default=9)
            if 0.2 < pitch <= 0.5 + 1e-3:
                fine.append(ref)
    n = sum("fiducial" in f.lib_id.lower() for f in raw.footprints.values())
    lim = "3 globales si hay paso ≤ 0,5 mm"
    if not fine:
        out.append(_na("fiduciales", 16, "Fiduciales", "práctica", lim, "dft", "No hay paso fino"))
    else:
        out.append(Check("fiduciales", 16, "Fiduciales", OK if n >= 3 else WARN, "práctica", lim,
                         f"{n} fiduciales; paso fino en {', '.join(sorted(fine)[:5])}. En panel "
                         "pueden ir en los bordes.", SOURCES["dft"]))
    rails = sorted(net for net in b.nets() if _is_supply(net) or _is_gnd(net))
    tested = {p.net for p in b.pads if re.match(r"^TP\d*", p.ref)}
    missing = [net for net in rails if net not in tested]
    out.append(_check("puntos_prueba", 19, "Punto de prueba por riel", "práctica", "1 por riel", "dft",
                      [Spot(p.x, p.y, p.layers[0], f"{net} sin punto de prueba", [net])
                       for net in missing for p in b.pads_of(net)[:1]], noun="rieles"))
    screws = []
    for h in raw.pads:
        if "mountinghole" not in raw.footprints[h["ref"]].lib_id.lower() or h["drill"] < 2:
            continue
        keep = 1.25 * h["drill"]                    # Ø 8 mm para un M3 de 3,2 mm
        hits = [s for s in b.segs if s.net != h["net"] and not _is_gnd(s.net)
                and _point_seg((h["x"], h["y"]), s.a, s.b) - s.width_mm / 2 < keep]
        if hits:
            screws.append(Spot(h["x"], h["y"], hits[0].layer,
                               f"{h['ref']}: {hits[0].net} pasa bajo la cabeza del tornillo",
                               sorted({s.net for s in hits}), h["ref"]))
    out.append(_check("tornillos", 19, "Cobre bajo la cabeza de los tornillos", "práctica",
                      "libre hasta 1,25 × taladro del centro", "niko", screws, noun="taladros"))
    from .fab.assembly import part_number
    blank = []
    for fp in raw.footprints.values():
        if (fp.exclude_from_bom or fp.dnp or fp.board_only
                or re.match(r"^(TP|H|FID|MH|JP|LOGO|REF)\d*", fp.ref, re.I)):
            continue
        mpn = any(re.fullmatch(r"MPN|PART_?NUMBER|Manufacturer.?Part.*", k, re.I) and v.strip()
                  for k, v in fp.fields.items())
        if not mpn and not part_number(fp, fab):
            blank.append(Spot(fp.x, fp.y, fp.layer, f"{fp.ref} ({fp.value})", ref=fp.ref))
    out.append(_check("bom", 24, "Piezas sin MPN ni código de proveedor", "práctica", "0 piezas",
                      "niko", blank, noun="piezas"))
    return out


def check_stackup(b: Board, raw: _Raw, layers: int) -> Check:
    title, lim = "Stackup y plano de tierra", "stackup definido y un plano GND junto a cada capa de señal"
    bad = []
    if not raw.has_stackup:
        bad.append("el archivo no define el stackup")
    order = list(b.layers)
    length = defaultdict(float)
    for s in b.segs:
        if not _is_gnd(s.net) and not _is_supply(s.net):
            length[s.layer] += s.length_mm
    planes = {lay for lay, polys in raw.polys.items() if any(_is_gnd(q.net) for q in polys)}
    if layers >= 4 and raw.polys:
        for i, lay in enumerate(order):
            near = {order[k] for k in (i - 1, i + 1) if 0 <= k < len(order)}
            if length[lay] > 50 and not near & planes:
                bad.append(f"{lay} lleva señales y no tiene GND en la capa vecina")
    elif not planes:
        bad.append("no hay zona de GND rellena")
    return Check("stackup", 15, title, WARN if bad else OK, "práctica", lim,
                 "; ".join(bad) or f"{layers} capas, GND en {', '.join(sorted(planes))}",
                 SOURCES["retorno"])


# ---------------------------------------------------------------------------
# ERC y DRC


def check_kicad(board_path: str, runner=None, cli: str | None = None) -> list[Check]:
    """ERC y DRC con paridad de KiCad, sobre una copia temporal (fila 1)."""
    from .fab.gerbers import _run, find_kicad_cli
    cli, runner = cli or find_kicad_cli(), runner or _run
    src = Path(board_path)
    lim = "0 errores y 0 advertencias"
    if not cli:
        return [Check("erc_drc", 1, "ERC, DRC y paridad", MANUAL, "norma", lim,
                      "No encontré kicad-cli", "KiCad")]
    out = []
    with tempfile.TemporaryDirectory(prefix="kicad-ai-audit-") as tmp:
        for f in src.parent.rglob("*"):
            if f.suffix in (".kicad_pcb", ".kicad_sch", ".kicad_pro", ".kicad_dru", ".kicad_sym",
                            ".kicad_mod", ".kicad_wks") or f.name in ("sym-lib-table",
                                                                       "fp-lib-table"):
                if f.suffix == ".kicad_pcb" and f != src:
                    continue
                dst = Path(tmp) / f.relative_to(src.parent)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dst)
        pcb, sch = Path(tmp) / src.name, Path(tmp) / (src.stem + ".kicad_sch")
        jobs = [("drc", "DRC y paridad", pcb, ["pcb", "drc", "--refill-zones", "--schematic-parity",
                                                "--all-track-errors"])]
        if sch.is_file():
            jobs.insert(0, ("erc", "ERC", sch, ["sch", "erc"]))
        else:
            out.append(Check("erc", 1, "ERC", MANUAL, "norma", lim,
                             f"No hay {src.stem}.kicad_sch junto a la placa", "KiCad"))
        for cid, title, file, args in jobs:
            rep = Path(tmp) / f"{cid}.json"
            res = runner([cli, *args, "--severity-all", "--format", "json", "-o", str(rep), str(file)])
            if not rep.is_file():
                out.append(Check(cid, 1, title, MANUAL, "norma", lim, "kicad-cli no terminó: "
                                 + (res.stderr or "").strip()[-200:], "KiCad"))
                continue
            data = json.loads(rep.read_text(encoding="utf-8"))
            items = list(data.get("violations", []))
            for sheet in data.get("sheets", []):
                items += sheet.get("violations", [])
            for key in ("unconnected_items", "schematic_parity"):
                items += data.get(key, [])
            live = [i for i in items if not i.get("excluded")]
            kinds: dict[str, int] = defaultdict(int)
            for i in live:
                kinds[i.get("type", "?")] += 1
            errors = sum(i.get("severity") == "error" for i in live)
            text = f"{errors} errores y {len(live) - errors} advertencias"
            if kinds:
                text += ": " + ", ".join(f"{k} {n}" for k, n in
                                         sorted(kinds.items(), key=lambda kv: -kv[1])[:6])
            if len(items) > len(live):
                text += f". {len(items) - len(live)} excluidas a mano: revísalas una por una"
            out.append(Check(cid, 1, title, FAIL if errors else WARN if live else OK, "norma", lim,
                             text, "KiCad", total=len(live)))
    return out


# ---------------------------------------------------------------------------


def audit_board(b: Board, voltages: dict[str, float] | None = None, fab_id: str = "jlcpcb",
                board_path: str | None = None, run_cli: bool = False, runner=None) -> dict:
    """Todas las comprobaciones y las filas que quedan para una persona."""
    if b.tree is None:
        raise ValueError("La auditoría necesita el archivo .kicad_pcb completo.")
    raw, fab = _Raw(b), load_fab(fab_id)
    declared = _kid(b.tree, "layers")
    layers = sum(1 for l in (declared or [])[1:] if isinstance(l, list) and len(l) > 1
                 and str(l[1]).endswith(".Cu")) or len(b.layers) or 2
    checks: list[Check] = []
    if run_cli and board_path:
        checks += check_kicad(board_path, runner)
    else:
        checks.append(Check("erc_drc", 1, "ERC, DRC y paridad", MANUAL, "norma",
                            "0 errores y 0 advertencias", "No se ejecutó (añade --cli)", "KiCad"))
    checks.append(check_flex(b, raw))
    checks += [check_usb_c(b), check_esp_reset(b), check_i2c(b)]
    checks += check_holes(b, raw, layers, fab)
    checks += [check_stackup(b, raw, layers), *check_return(b, raw), check_crystal(b),
               check_voltage(b, voltages or {})]
    checks += check_thermal_pads(b, raw)
    checks += check_angles(b)
    checks.append(check_decoupling(b))
    checks += check_assembly(b, raw, fab)
    for row, (title, need) in MANUAL_ROWS.items():
        checks.append(Check(f"fila_{row}", row, title, MANUAL, "norma", "ver matriz del manual",
                            f"Falta: {need}", "Manual Maestro PCB, sección 10"))
    checks.sort(key=lambda c: c.row)
    counts = {s: sum(c.status == s for c in checks) for s in STATUS_NAMES}
    verdict = ("No liberar: hay fallos" if counts[FAIL] else
               "No liberar todavía: quedan avisos o filas pendientes de una persona")
    return {"source": b.source, "fab": fab.name, "layers": layers, "counts": counts,
            "verdict": verdict, "checks": [c.to_dict() for c in checks]}


def mechanical_contract(b: Board) -> dict:
    """Datos para la carcasa (skill niko-cad): contorno, taladros, conectores y tres
    puntos no alineados para comprobar escala, giro y reflexión en el CAD.

    Origen en la esquina superior izquierda del contorno, X a la derecha e Y hacia
    abajo, vista desde la cara superior, en mm."""
    if b.tree is None or not b.outline:
        raise ValueError("La placa no tiene contorno en Edge.Cuts.")
    raw = _Raw(b)
    x0, x1, y0, y1 = b.outline

    def rel(x, y):
        return [round(x - x0, 3), round(y - y0, 3)]

    holes = [{"ref": p["ref"], "xy": rel(p["x"], p["y"]), "drill_mm": p["drill"]}
             for p in raw.pads if p["drill"] >= 2 and (
                 "mountinghole" in raw.footprints[p["ref"]].lib_id.lower()
                 or p["type"] == "np_thru_hole")]
    conns = []
    for ref, part in b.parts.items():
        if is_connector(b, ref):
            pin1 = next((p for p in b.pads if p.ref == ref and p.pad in ("1", "A1")), None)
            conns.append({"ref": ref, "value": part.value, "xy": rel(part.x, part.y),
                          "side": "arriba" if part.layer == "F.Cu" else "abajo",
                          "rotation": raw.footprints[ref].rotation if ref in raw.footprints else 0,
                          "pin1_xy": rel(pin1.x, pin1.y) if pin1 else None,
                          "edge_mm": round(b.edge_distance(part.x, part.y), 2)})
    pts = [(h["ref"], h["xy"]) for h in holes] + [(c["ref"], c["xy"]) for c in conns]
    best, area = [], 0.0
    pts = pts[:40]
    for i, p in enumerate(pts):
        for j in range(i + 1, len(pts)):
            for q in pts[j + 1:]:
                (ax, ay), (bx, by), (cx, cy) = p[1], pts[j][1], q[1]
                s = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2
                if s > area + 1e-6:
                    best, area = [p, pts[j], q], s
    return {"source": b.source, "units": "mm",
            "origin": "esquina superior izquierda del contorno, vista superior, Y hacia abajo",
            "size_mm": [round(x1 - x0, 3), round(y1 - y0, 3)], "thickness_mm": b.thickness_mm,
            "holes": holes, "connectors": conns,
            "check_points": [{"ref": r, "xy": xy} for r, xy in best],
            "missing": ["Alturas de componentes: salen del STEP de KiCad",
                        "Volumen del conector enchufado y curvatura del cable",
                        "Dirección de inserción de cada conector"]}


def to_markdown(rep: dict) -> str:
    c = rep["counts"]
    lines = [f"# Auditoría de {Path(rep['source']).name}", "",
             f"**{rep['verdict']}.** {c[FAIL]} fallos, {c[WARN]} por revisar, {c[MANUAL]} pendientes "
             f"de una persona, {c[OK]} cumplen y {c[NA]} no aplican. Fábrica: {rep['fab']}, "
             f"{rep['layers']} capas.", "",
             "| Fila | Comprobación | Resultado | Clase | Límite | Evidencia | Fuente |",
             "|---:|---|---|---|---|---|---|"]

    def esc(text) -> str:
        return str(text).replace("|", "\\|").replace("\n", " ")

    for k in rep["checks"]:
        lines.append("| " + " | ".join(esc(v) for v in (
            k["row"], k["title"], k["status_name"], k["kind"], k["limit"], k["result"],
            k["source"])) + " |")
    for k in rep["checks"]:
        if k["spots"]:
            shown = f" (primeros {len(k['spots'])} de {k['total']})" if k["total"] > len(
                k["spots"]) else ""
            lines += ["", f"## {k['title']}{shown}", ""]
            lines += [f"- {s['layer']} ({s['x_mm']:.2f}, {s['y_mm']:.2f}): {s['text']}"
                      for s in k["spots"]]
    lines += ["", "Las comprobaciones de clase «estilo» son preferencias, no fallos eléctricos. "
              "Este informe solo lee el archivo: no sustituye la simulación, la vista previa de la "
              "fábrica ni las medidas en la placa."]
    return "\n".join(lines) + "\n"


def register_audit_tools(tool, bridge) -> None:
    def load(args) -> Board:
        path = args.get("pcb_path")
        return (Board.from_pcb_file(path) if path
                else Board.from_pcb_text(bridge.board_text(), source="KiCad (placa abierta)"))

    pcb = {"pcb_path": {"type": "string",
                        "description": "Ruta del .kicad_pcb. Vacío = la placa abierta en KiCad."}}

    @tool("audit_board",
          "Audita la placa contra la matriz de 27 filas del manual: anillos, retorno, desacoplo, "
          "USB-C, I2C, térmica, serigrafía, BOM... Cada resultado trae límite, fuente y clase "
          "(norma, fábrica, práctica o estilo). Las filas 'manual' no están comprobadas: dilo.",
          {**pcb,
           "voltages": {"type": "object", "additionalProperties": {"type": "number"},
                        "description": "Tensión máxima de redes sin número en el nombre, "
                                       "p. ej. {\"VBAT\": 25.2}"},
           "kicad_checks": {"type": "boolean",
                            "description": "Correr también ERC y DRC (necesita pcb_path)"}})
    def _(args):
        return audit_board(load(args), args.get("voltages"), board_path=args.get("pcb_path"),
                           run_cli=bool(args.get("kicad_checks")))

    @tool("board_mechanical_contract",
          "Contorno, taladros, conectores y puntos de control de la placa para diseñar su carcasa.",
          pcb)
    def _(args):
        return mechanical_contract(load(args))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kicad_ai.audit", description="Audita un .kicad_pcb")
    ap.add_argument("pcb")
    ap.add_argument("--cli", action="store_true", help="correr también ERC y DRC con kicad-cli")
    ap.add_argument("--voltaje", action="append", default=[], metavar="RED=V")
    ap.add_argument("--fabrica", default="jlcpcb")
    ap.add_argument("--md", help="guardar el informe en Markdown")
    ap.add_argument("--json", help="guardar el informe en JSON")
    ap.add_argument("--mecanica", help="guardar los datos para la carcasa en JSON")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    volts = {}
    for item in a.voltaje:
        net, eq, v = item.rpartition("=")
        try:
            volts[net] = float(v)
        except ValueError:
            eq = ""
        if not eq or not net:
            ap.error(f"--voltaje espera RED=V, por ejemplo VBAT=25.2 (recibí {item})")
    board = Board.from_pcb_file(a.pcb)
    rep = audit_board(board, volts, a.fabrica, a.pcb, a.cli)
    md = to_markdown(rep)
    if a.md:
        Path(a.md).write_text(md, encoding="utf-8")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    if a.mecanica:
        Path(a.mecanica).write_text(json.dumps(mechanical_contract(board), ensure_ascii=False,
                                               indent=2), encoding="utf-8")
    if not a.md:
        print(md)
    else:
        print(rep["verdict"], rep["counts"])
    return 1 if rep["counts"][FAIL] else 0


if __name__ == "__main__":
    raise SystemExit(main())
