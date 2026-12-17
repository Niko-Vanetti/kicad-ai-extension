"""Descripción de un módulo ya hecho (ESC, BEC, GPS, cargador...) que se
acopla a la placa: forma, agujeros, conectores y comportamiento eléctrico,
todo leído de su datasheet.

La IA llena esta descripción a partir del dibujo mecánico y las tablas del
datasheet. Cada grupo de datos dice de qué página sale. Aquí se comprueba
que los números sean coherentes antes de tocar el proyecto.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

ROLES = ("gnd", "power_in", "power_out", "digital_in", "digital_out", "analog_in",
         "analog_out", "bidir", "nc")
CONNECTOR_TYPES = ("pin_header", "pin_socket", "jst_sh", "jst_gh", "jst_ph", "jst_xh",
                   "pads")
MATES = ("board_socket", "board_header", "cable", "wire", "none")
ORIGINS = ("fabricante", "propio")
# Patrones de montaje habituales (distancia entre centros, mm). Sirven solo
# para avisar de una lectura dudosa del datasheet; nunca se corrige el dato.
COMMON_PATTERNS = (16.0, 20.0, 25.5, 30.5, 45.0)
SCREW_CLEARANCE = {"M2": 2.2, "M2.5": 2.7, "M3": 3.2, "M4": 4.3}
SCREW_DIAMETER = {"M2": 2.0, "M2.5": 2.5, "M3": 3.0, "M4": 4.0}


def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    if not text:
        raise ValueError("El nombre no puede quedar vacío")
    return text


@dataclass
class Pin:
    number: str
    signal: str
    x: float          # marco local: vista superior, mm, y hacia abajo
    y: float


@dataclass
class Connector:
    id: str
    type: str
    pitch: float
    rows: int
    pins: list[Pin]
    facing: str = "down"           # hacia dónde salen los pines del módulo
    mate: str = "board_socket"     # qué lleva nuestra placa
    orientation: str = "vertical"  # para JST: vertical u horizontal
    cable: str = "1:1"             # cable: pin 1 con pin 1, o invertido
    lead: float | None = None      # diagonal de la pata (mm), del datasheet del conector
    mate_float: float | None = None  # juego de acople (mm), del datasheet del conector

    @property
    def count(self) -> int:
        return len(self.pins)


@dataclass
class Hole:
    id: str
    x: float
    y: float
    diameter: float
    screw: str | None = None
    plated: bool = False
    signal: str | None = None


@dataclass
class ModuleSpec:
    name: str
    manufacturer: str
    mpn: str
    outline: list[tuple[float, float]]           # marco local
    connectors: list[Connector]
    holes: list[Hole]
    signals: dict[str, dict[str, Any]]
    thickness: float = 1.6
    height_top: float | None = None
    height_bottom: float | None = None
    position_tol: float | None = None
    hole_tol: float | None = None
    datasheet: dict[str, str] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    origin: str = "fabricante"
    model3d: dict[str, Any] | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return f"modulo/{slug(self.manufacturer)}/{slug(self.mpn)}"

    @property
    def short(self) -> str:
        return slug(self.mpn)

    def pin(self, connector_id: str, number: str) -> Pin:
        for c in self.connectors:
            if c.id == connector_id:
                for p in c.pins:
                    if p.number == number:
                        return p
        raise KeyError(f"{connector_id}.{number}")

    def bbox(self) -> tuple[float, float, float, float]:
        xs = [p[0] for p in self.outline]
        ys = [p[1] for p in self.outline]
        return min(xs), min(ys), max(xs), max(ys)

    def used_signals(self) -> list[str]:
        """Señales que llegan a nuestra placa, en orden estable."""
        seen: dict[str, None] = {}
        for c in self.connectors:
            if c.mate in ("board_socket", "board_header", "cable"):
                for p in c.pins:
                    if self.signals.get(p.signal, {}).get("role") != "nc":
                        seen.setdefault(p.signal, None)
        for h in self.holes:
            if h.signal:
                seen.setdefault(h.signal, None)
        return list(seen)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.raw)


# ------------------------------------------------------------ lectura ----

def _frame(drawing: dict) -> tuple[int, int]:
    """Signos para pasar del dibujo del datasheet al marco local
    (vista superior, y hacia abajo como en KiCad)."""
    sx = -1 if drawing.get("view", "top") == "bottom" else 1
    sy = -1 if drawing.get("y_axis", "up") == "up" else 1
    return sx, sy


def _num(d: dict, key: str, where: str, errors: list[str], required=True) -> float | None:
    v = d.get(key)
    if v is None:
        if required:
            errors.append(f"{where}: falta {key}")
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        errors.append(f"{where}: {key} debe ser un número")
        return None


def _connector_pins(c: dict, where: str, tf, errors: list[str]) -> list[Pin]:
    pins: list[Pin] = []
    if c.get("pins") and all("x" in p and "y" in p for p in c["pins"]):
        for p in c["pins"]:
            x, y = tf(float(p["x"]), float(p["y"]))
            pins.append(Pin(str(p["number"]), str(p.get("signal", "")), x, y))
        return pins
    # Tira regular: pin 1, dirección de la fila y, si hay dos filas,
    # dirección hacia la segunda fila. Numeración de KiCad: con dos filas,
    # impares en la primera y pares en la segunda.
    first = c.get("pin1")
    count = c.get("count") or len(c.get("pins") or [])
    if not first or not count:
        errors.append(f"{where}: da la posición de cada pin o pin1 + count + along")
        return pins
    pitch = float(c.get("pitch", 2.54))
    rows = int(c.get("rows", 1))
    ax, ay = c.get("along", [1, 0])
    bx, by = c.get("across", [0, 1])
    names = {str(p["number"]): p.get("signal", "") for p in c.get("pins") or []}
    per_row = int(count) // rows
    for i in range(int(count)):
        row, col = (i % rows, i // rows) if rows > 1 else (0, i)
        x = float(first[0]) + (ax * col + bx * row) * pitch
        y = float(first[1]) + (ay * col + by * row) * pitch
        n = str(i + 1)
        lx, ly = tf(x, y)
        pins.append(Pin(n, str(names.get(n, "")), lx, ly))
    if rows > 1 and per_row * rows != int(count):
        errors.append(f"{where}: {count} pines no se reparten en {rows} filas")
    return pins


def parse_spec(d: dict[str, Any]) -> tuple[ModuleSpec | None, list[str], list[str]]:
    """Lee la descripción y devuelve (módulo, errores, avisos)."""
    errors: list[str] = []
    warnings: list[str] = []
    for key in ("name", "manufacturer", "mpn", "outline", "connectors", "signals"):
        if not d.get(key):
            errors.append(f"falta {key}")
    if errors:
        return None, errors, warnings
    sx, sy = _frame(d.get("drawing", {}))

    def tf(x: float, y: float) -> tuple[float, float]:
        return round(sx * x, 4), round(sy * y, 4)

    out = d["outline"]
    if "polygon" in out:
        outline = [tf(float(x), float(y)) for x, y in out["polygon"]]
    elif "corners" in out:
        (x1, y1), (x2, y2) = out["corners"]
        a, b = tf(float(x1), float(y1)), tf(float(x2), float(y2))
        outline = [(min(a[0], b[0]), min(a[1], b[1])), (max(a[0], b[0]), min(a[1], b[1])),
                   (max(a[0], b[0]), max(a[1], b[1])), (min(a[0], b[0]), max(a[1], b[1]))]
    else:
        errors.append("outline: usa corners [[x1,y1],[x2,y2]] o polygon [[x,y],...]")
        outline = []
    if outline and len(outline) < 3:
        errors.append("outline: el contorno necesita al menos 3 puntos")

    connectors: list[Connector] = []
    for c in d["connectors"]:
        where = f"conector {c.get('id', '?')}"
        if c.get("type") not in CONNECTOR_TYPES:
            errors.append(f"{where}: type debe ser {', '.join(CONNECTOR_TYPES)}")
            continue
        mate = c.get("mate", "board_socket" if c["type"] == "pin_header" else "cable")
        if mate not in MATES:
            errors.append(f"{where}: mate debe ser {', '.join(MATES)}")
            continue
        pins = _connector_pins(c, where, tf, errors)
        connectors.append(Connector(
            id=str(c["id"]), type=c["type"], pitch=float(c.get("pitch", 2.54)),
            rows=int(c.get("rows", 1)), pins=pins, facing=c.get("facing", "down"),
            mate=mate, orientation=c.get("orientation", "vertical"),
            cable=c.get("cable", "1:1"), lead=c.get("lead"), mate_float=c.get("mate_float")))

    holes: list[Hole] = []
    for h in d.get("mounting_holes", []):
        where = f"agujero {h.get('id', '?')}"
        x, y = _num(h, "x", where, errors), _num(h, "y", where, errors)
        dia = _num(h, "diameter", where, errors)
        if None in (x, y, dia):
            continue
        screw = h.get("screw")
        if screw and screw not in SCREW_CLEARANCE:
            errors.append(f"{where}: tornillo {screw} desconocido; hay {', '.join(SCREW_CLEARANCE)}")
        lx, ly = tf(x, y)
        holes.append(Hole(str(h["id"]), lx, ly, dia, screw, bool(h.get("plated", False)),
                          h.get("signal")))

    signals = {str(k): dict(v) for k, v in d["signals"].items()}
    for name, sig in signals.items():
        if sig.get("role") not in ROLES:
            errors.append(f"señal {name}: role debe ser {', '.join(ROLES)}")

    mech = d.get("mechanical", {})
    spec = ModuleSpec(
        name=str(d["name"]), manufacturer=str(d["manufacturer"]), mpn=str(d["mpn"]),
        outline=outline, connectors=connectors, holes=holes, signals=signals,
        thickness=float(mech.get("thickness", 1.6)), height_top=mech.get("height_top"),
        height_bottom=mech.get("height_bottom"), position_tol=mech.get("position_tol"),
        hole_tol=mech.get("hole_tol"), datasheet=dict(d.get("datasheet", {})),
        sources=dict(d.get("sources", {})), origin=d.get("origin", "fabricante"),
        model3d=d.get("model3d"), raw=dict(d))
    if spec.origin not in ORIGINS:
        errors.append("origin debe ser " + " o ".join(ORIGINS))
    errors += _check_geometry(spec, warnings)
    errors += _check_sources(spec)
    errors += _check_electrical(spec, warnings)
    return (spec if not errors else None), errors, warnings


# ------------------------------------------------------ comprobaciones ----

def point_in_polygon(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xc = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xc > x:
                inside = not inside
    return inside


def distance_to_polygon_edge(x: float, y: float, poly: list[tuple[float, float]]) -> float:
    best = math.inf
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(x - (x1 + t * dx), y - (y1 + t * dy)))
    return best


def _check_geometry(spec: ModuleSpec, warnings: list[str]) -> list[str]:
    errors: list[str] = []
    if not spec.outline:
        return errors
    for h in spec.holes:
        if not point_in_polygon(h.x, h.y, spec.outline):
            errors.append(f"el agujero {h.id} queda fuera del contorno del módulo")
        elif distance_to_polygon_edge(h.x, h.y, spec.outline) < h.diameter / 2:
            errors.append(f"el agujero {h.id} corta el borde del módulo")
        if h.screw and h.diameter + 1e-9 < SCREW_DIAMETER[h.screw]:
            errors.append(f"el agujero {h.id} ({h.diameter} mm) es menor que un tornillo {h.screw}")
    for c in spec.connectors:
        nums = [p.number for p in c.pins]
        if len(set(nums)) != len(nums):
            errors.append(f"{c.id}: hay números de pin repetidos")
        for p in c.pins:
            if c.mate in ("board_socket", "board_header") and not point_in_polygon(p.x, p.y, spec.outline):
                errors.append(f"{c.id} pin {p.number} queda fuera del contorno")
            if not p.signal:
                errors.append(f"{c.id} pin {p.number}: falta la señal")
            elif p.signal not in spec.signals:
                errors.append(f"{c.id} pin {p.number}: la señal {p.signal} no está en signals")
        if c.mate in ("board_socket", "board_header") and len(c.pins) > 1:
            gaps = _row_gaps(c)
            off = [g for g in gaps if abs(g - c.pitch) > 0.02]
            if off:
                errors.append(f"{c.id}: hay pines separados {off[0]:.3f} mm y el paso es {c.pitch} mm")
    # patrón de montaje: aviso si se parece mucho a uno habitual sin serlo
    for a in range(len(spec.holes)):
        for b in range(a + 1, len(spec.holes)):
            h1, h2 = spec.holes[a], spec.holes[b]
            for dist in (abs(h1.x - h2.x), abs(h1.y - h2.y)):
                for pat in COMMON_PATTERNS:
                    if 0.02 < abs(dist - pat) < 0.6:
                        warnings.append(
                            f"{h1.id}-{h2.id} quedan a {dist:.2f} mm; el patrón habitual es "
                            f"{pat} mm. Revisa la cota en el datasheet.")
    if spec.position_tol is None:
        warnings.append("el datasheet no da tolerancia de posición; las cuentas de ajuste "
                        "no pueden garantizar el peor caso")
    return errors


def _row_gaps(c: Connector) -> list[float]:
    pts = sorted(((p.x, p.y) for p in c.pins))
    gaps = []
    for p in pts:
        near = sorted(math.hypot(p[0] - q[0], p[1] - q[1]) for q in pts if q != p)
        if near:
            gaps.append(round(near[0], 4))
    return gaps


def _check_sources(spec: ModuleSpec) -> list[str]:
    need = ["outline"]
    if spec.holes:
        need.append("mounting_holes")
    need += [f"connectors.{c.id}" for c in spec.connectors]
    need += [f"signals.{s}" for s, v in spec.signals.items() if v.get("role") not in ("nc", "gnd")]
    missing = [k for k in need if k not in spec.sources]
    return [f"falta de qué página del datasheet sale {k} (sources)" for k in missing]


def _check_electrical(spec: ModuleSpec, warnings: list[str]) -> list[str]:
    errors: list[str] = []
    grounds = [s for s, v in spec.signals.items() if v.get("role") == "gnd"]
    if not grounds:
        errors.append("ninguna señal tiene role gnd: el módulo necesita su tierra")
    for name, s in spec.signals.items():
        role = s.get("role")
        if role == "power_out" and s.get("from") not in spec.signals:
            errors.append(f"{name}: una salida de potencia necesita from = la entrada que la alimenta")
        if role == "power_out" and "vout" not in s:
            errors.append(f"{name}: falta vout")
        if role == "analog_out" and s.get("sense") and s["sense"] not in spec.signals:
            errors.append(f"{name}: sense debe ser una entrada de potencia del módulo")
        if role == "power_in" and "i_max" not in s:
            warnings.append(f"{name}: sin i_max no puedo comprobar el ancho de pista ni el conector")
    return errors


def schema() -> dict[str, Any]:
    """Qué debe sacar la IA del datasheet del módulo."""
    return {
        "rules": [
            "Copia las cotas del dibujo mecánico tal como están, en mm. No redondees.",
            "Di si el dibujo es vista superior o inferior (drawing.view) y si el eje y "
            "sube o baja (drawing.y_axis). Todas las cotas desde el mismo origen del dibujo.",
            "Para cada grupo (outline, mounting_holes, connectors.<id>, signals.<nombre>, "
            "mechanical) di la página y la figura o tabla en sources.",
            "No inventes: si falta un dato (tolerancias, altura de componentes), déjalo fuera. "
            "Las cuentas dirán qué falta.",
            "Un conector regular se puede dar con pin1, count, along (dirección de la fila), "
            "across (hacia la segunda fila) y pitch, más la señal de cada número de pin.",
            "mate dice qué lleva nuestra placa: board_socket (zócalo hembra para los pines "
            "del módulo), board_header (pines macho), cable (conector igual unido por cable), "
            "wire (cables soldados, nada en nuestra placa) o none.",
            "mechanical: thickness (grosor de la placa del módulo), height_top y "
            "height_bottom (altura de sus piezas por cada cara), position_tol y hole_tol "
            "(tolerancias del módulo según su datasheet) y stack_height (altura entre "
            "nuestra placa y la del módulo: zócalo o separadores).",
        ],
        "example": EXAMPLE,
        "roles": {
            "gnd": "tierra del módulo",
            "power_in": "entrada de alimentación: v_min, v_max, i_idle, i_max, c_in, esr_in",
            "power_out": "salida regulada (BEC): from, vout, i_max, r_out, efficiency, dropout",
            "digital_in": "entrada lógica: vil, vih, v_max, r_in, pull (up/down/none), c_in",
            "digital_out": "salida lógica: voh, vol, r_out, open_drain",
            "analog_in": "entrada analógica: r_in, c_in, v_max",
            "analog_out": "salida analógica: gain (V/A), offset, sense (entrada medida), r_out",
            "bidir": "pin bidireccional (UART half-duplex, I2C): como digital_in y digital_out",
            "nc": "sin conexión",
        },
    }


# Ejemplo ilustrativo: un ESC 4 en 1 inventado con el patrón de 30,5 mm.
# No describe ningún producto real.
EXAMPLE: dict[str, Any] = {
    "name": "ESC 4 en 1 de ejemplo",
    "manufacturer": "Ejemplo",
    "mpn": "ESC4IN1-DEMO",
    "datasheet": {"url": "", "revision": "demo"},
    "drawing": {"view": "top", "y_axis": "down"},
    "outline": {"corners": [[0, 0], [36, 36]]},
    "mechanical": {"thickness": 1.6, "height_top": 4.5, "height_bottom": 1.2,
                   "position_tol": 0.1, "hole_tol": 0.05, "stack_height": 8.5},
    "mounting_holes": [
        {"id": "MH1", "x": 2.75, "y": 2.75, "diameter": 3.2, "screw": "M3"},
        {"id": "MH2", "x": 33.25, "y": 2.75, "diameter": 3.2, "screw": "M3"},
        {"id": "MH3", "x": 33.25, "y": 33.25, "diameter": 3.2, "screw": "M3"},
        {"id": "MH4", "x": 2.75, "y": 33.25, "diameter": 3.2, "screw": "M3"},
    ],
    "connectors": [
        {"id": "J1", "type": "jst_sh", "pitch": 1.0, "rows": 1, "mate": "cable",
         "orientation": "horizontal", "cable": "1:1", "pin1": [14.5, 31.0], "count": 8,
         "along": [1, 0],
         "pins": [{"number": "1", "signal": "VBAT"}, {"number": "2", "signal": "GND"},
                  {"number": "3", "signal": "CURR"}, {"number": "4", "signal": "TLM"},
                  {"number": "5", "signal": "M1"}, {"number": "6", "signal": "M2"},
                  {"number": "7", "signal": "M3"}, {"number": "8", "signal": "M4"}]},
        # tira de pines macho 2x4 hacia abajo: en tu placa va un zócalo debajo
        {"id": "J2", "type": "pin_header", "pitch": 2.54, "rows": 2, "mate": "board_socket",
         "pin1": [10.0, 10.0], "count": 8, "along": [0, 1], "across": [1, 0],
         "pins": [{"number": "1", "signal": "GND"}, {"number": "2", "signal": "BEC5V"},
                  {"number": "3", "signal": "SDA"}, {"number": "4", "signal": "SCL"},
                  {"number": "5", "signal": "GND"}, {"number": "6", "signal": "NC1"},
                  {"number": "7", "signal": "LED"}, {"number": "8", "signal": "GND"}]},
    ],
    "signals": {
        "GND": {"role": "gnd"},
        "VBAT": {"role": "power_in", "v_min": 7.0, "v_max": 25.2, "i_idle": 0.03,
                 "i_max": 1.0, "c_in": 1e-6, "esr_in": 0.05},
        "CURR": {"role": "analog_out", "sense": "VBAT", "gain": 0.01, "offset": 0.0,
                 "r_out": 1000.0},
        "TLM": {"role": "digital_out", "voh": 3.3, "vol": 0.0, "r_out": 100.0},
        "M1": {"role": "digital_in", "vil": 0.8, "vih": 2.0, "v_max": 5.0,
               "r_in": 10000.0, "pull": "down", "c_in": 10e-12},
        "M2": {"role": "digital_in", "vil": 0.8, "vih": 2.0, "v_max": 5.0,
               "r_in": 10000.0, "pull": "down", "c_in": 10e-12},
        "M3": {"role": "digital_in", "vil": 0.8, "vih": 2.0, "v_max": 5.0,
               "r_in": 10000.0, "pull": "down", "c_in": 10e-12},
        "M4": {"role": "digital_in", "vil": 0.8, "vih": 2.0, "v_max": 5.0,
               "r_in": 10000.0, "pull": "down", "c_in": 10e-12},
        "BEC5V": {"role": "power_out", "from": "VBAT", "vout": 5.0, "i_max": 2.0, "r_out": 0.05},
        "SDA": {"role": "bidir", "r_in": 47000.0},
        "SCL": {"role": "digital_in", "r_in": 47000.0},
        "LED": {"role": "digital_in", "r_in": 10000.0},
        "NC1": {"role": "nc"},
    },
    "sources": {"outline": "ejemplo", "mounting_holes": "ejemplo", "connectors.J1": "ejemplo",
                "signals.VBAT": "ejemplo", "signals.CURR": "ejemplo", "signals.TLM": "ejemplo",
                "signals.M1": "ejemplo", "signals.M2": "ejemplo", "signals.M3": "ejemplo",
                "signals.M4": "ejemplo", "mechanical": "ejemplo",
                "connectors.J2": "ejemplo", "signals.BEC5V": "ejemplo", "signals.SDA": "ejemplo",
                "signals.SCL": "ejemplo", "signals.LED": "ejemplo"},
}
