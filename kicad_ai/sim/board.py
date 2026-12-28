"""La placa real: geometría, parásitos de cada pista y recomendaciones.

El simulador no se queda en el esquema. Aquí se lee la PCB tal como está
(desde KiCad abierto o desde el archivo .kicad_pcb), se calcula para cada
tramo de pista su resistencia, inductancia, capacidad a plano, impedancia y
retardo con el ancho, el largo, la capa y el stackup reales, y se arma con
eso un circuito de SPICE del net para simularlo.

Con esos circuitos se revisa la placa y se devuelven recomendaciones como
datos: posición, capa, net, pieza sugerida, valor, motivo y los números de la
simulación que lo justifican. La ventana del simulador las pinta sobre la
placa (rojo, amarillo) y el puente de KiCad las puede dibujar como marcas en
una capa de comentarios. Nunca colocan componentes: eso lo decide el usuario
o el copiloto cuando el usuario se lo pide.

Revisiones:
  - desacoplo: caída de tensión en el pin de alimentación de cada integrado
    cuando pide un pico de corriente, con la inductancia del camino real
    hasta su condensador (simulación transitoria en ngspice);
  - corriente en pistas: reparto de la corriente de las cargas por el
    cobre real, densidad frente a IPC-2152 y caída de tensión (punto de
    operación en ngspice);
  - descargas electrostáticas: cada pad al alcance de la mano hasta el pin
    que se daña, con la longitud medida, los condensadores y resistencias que
    ya hay, y dónde poner o mover el TVS (ver esd.py);
  - ferrita en la alimentación de módulos de radio (regla de diseño, no
    simulación: se marca así en `evidence.source`);
  - diferencia de longitud en pares (D+/D-, _P/_N) y su retardo.
"""

from __future__ import annotations

import heapq
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable

from .engine import simulate
from .esd import EsdPath, Tvs, analyze_path
from .schematic import parse_sexpr

RHO_CU = 1.72e-8          # Ω·m a 20 °C
C_MM_PER_PS = 0.299792458  # luz en el vacío
# Una red de una hoja lleva su ruta delante: «/Entrada USB/VBUS» es VBUS.
GND_RE = re.compile(r"^(?:.*/)?((A|D|P)?GND\w*|VSS|0)$", re.I)
# Tierra de protección y blindajes: son el camino de la descarga, no la víctima.
EARTH_RE = re.compile(r"^(?:.*/)?(EARTH|PE|FG|CHASSIS|SHIELD|SHLD)\w*$", re.I)
# Salidas de potencia (motor, bobina, carga): una resistencia en serie les quitaría corriente.
POWER_LINE_RE = re.compile(r"MOTOR|MOT_|^/?M\d+$|^/?(OUT|OUTPUT)\d*$|_OUT|OUT_|PHASE|COIL|"
                           r"LOAD|PNP|NPN|RELAY|RELE|SOLENOID|HEATER", re.I)
# Piezas que son conectores aunque su referencia empiece por U (p. ej. un USB-C "U4").
# Nombres de señal que no son de potencia aunque digan MOTOR u OUT
# (encoder del motor, salida del cristal, medición).
SIGNAL_NET_RE = re.compile(r"ENC|XTAL|OSC|CLK|SENS|ADC|SDA|SCL|RXD?|TXD?|0-10V|4-20MA", re.I)
# Sin "USB" a secas: un USBLC6 es un protector, no un conector.
CONNECTOR_TEXT_RE = re.compile(r"TYPE-?C|USB[_-]?(MICRO|MINI|[ABC])(?![A-Za-z0-9])|RECEPTACLE|CONN|HEADER|PIN_?HEADER|PinHeader|JST|MOLEX|"
                               r"TERMINAL|SCREW|RJ45|IDC|SOCKET", re.I)
POWER_RE = re.compile(r"^(?:.*/)?(\+?\d+V\d*|\+?\d+V|V(CC|DD|IN|BUS|BAT|M|SYS|LED)\w*|"
                      r"\+?3V3\w*|\+?5V\w*|\+?12V\w*|\+?1V8\w*|\+?3\.3V\w*)$", re.I)
TVS_RE = re.compile(r"TVS|ESD|SMBJ|SMAJ|SMF|USBLC|PESD|TPD\d|PRTR|SP0\d|SRV05|D_TVS", re.I)
RF_RE = re.compile(r"nRF24|NRF24|RFM\d|SX12\d|CC1101|HC-12|LORA|RF433|RXB\d|STX\d|433MHZ|E220|E32",
                   re.I)
EXPOSED_RE = re.compile(r"^(J|P|CN|USB|SW|BTN|TP|JOY|KEY|BT)\d", re.I)
IC_RE = re.compile(r"^(U|IC|MOD|M)\d", re.I)
SUPPLY_PIN_RE = re.compile(r"^(A|D|IO|P)?V(CC|DD|IN|BUS|SYS)\w*$|^\+?\d+V\d*$|^3V3\w*$", re.I)


# ---------------------------------------------------------------------------
# Geometría

@dataclass
class Seg:
    net: str
    layer: str
    a: tuple[float, float]
    b: tuple[float, float]
    width_mm: float
    length_mm: float
    mid: tuple[float, float] | None = None


@dataclass
class Via:
    net: str
    x: float
    y: float
    drill_mm: float = 0.3
    size_mm: float = 0.6


@dataclass
class Pad:
    ref: str
    pad: str
    net: str
    x: float
    y: float
    size: tuple[float, float] = (1.0, 1.0)
    layers: tuple[str, ...] = ("F.Cu",)
    function: str = ""        # nombre del pin en el símbolo (3V3, IO8, shell...)
    pintype: str = ""         # tipo eléctrico del pin (power_in, input, passive...)

    @property
    def is_supply_pin(self) -> bool:
        if "power" in self.pintype:
            return True
        if SUPPLY_PIN_RE.match(self.function or ""):
            return True
        # sin datos del símbolo: se decide por el nombre del net
        return not self.pintype and not self.function and bool(POWER_RE.match(self.net))


@dataclass
class Part:
    ref: str
    value: str
    footprint: str
    x: float
    y: float
    layer: str = "F.Cu"


@dataclass
class CopperLayer:
    name: str
    copper_mm: float = 0.035
    h_mm: float = 1.5          # dieléctrico hasta el plano de referencia
    er: float = 4.5
    inner: bool = False
    b_mm: float = 0.0          # separación entre planos (solo capas internas)
    reference: str = ""        # capa que hace de plano, si la hay
    z_mm: float = 0.0          # profundidad del centro del cobre desde la cara de arriba


@dataclass
class Board:
    segs: list[Seg] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    pads: list[Pad] = field(default_factory=list)
    parts: dict[str, Part] = field(default_factory=dict)
    layers: dict[str, CopperLayer] = field(default_factory=dict)
    zones: list[dict] = field(default_factory=list)     # {net, layers}
    thickness_mm: float = 1.6
    outline: tuple[float, float, float, float] | None = None   # xmin xmax ymin ymax
    edges: list[tuple[tuple[float, float], tuple[float, float]]] = field(
        default_factory=list)   # tramos rectos del borde real (curvas en trozos)
    tree: list | None = field(default=None, repr=False, compare=False)   # el .kicad_pcb leído
    source: str = ""
    fab: dict = field(default_factory=dict)   # reglas del fabricante (apply_fab_rules)

    # ---- lectura ------------------------------------------------------

    @classmethod
    def from_pcb_text(cls, text: str, source: str = "") -> "Board":
        return _from_pcb_tree(parse_sexpr(text), source)

    @classmethod
    def from_pcb_file(cls, path: str) -> "Board":
        with open(path, encoding="utf-8") as fh:
            return cls.from_pcb_text(fh.read(), source=path)

    @classmethod
    def from_dict(cls, data: dict) -> "Board":
        """Lo que entrega el puente de KiCad (`KiCadBridge.board_snapshot`)."""
        b = cls(source=data.get("source", "KiCad"))
        b.thickness_mm = data.get("thickness_mm", 1.6)
        b.outline = tuple(data["outline"]) if data.get("outline") else None
        for s in data.get("segments", []):
            b.segs.append(Seg(s["net"], s["layer"], tuple(s["start"]), tuple(s["end"]),
                              s["width_mm"], s["length_mm"],
                              tuple(s["mid"]) if s.get("mid") else None))
        for v in data.get("vias", []):
            b.vias.append(Via(v["net"], v["x_mm"], v["y_mm"], v.get("drill_mm", 0.3),
                              v.get("size_mm", 0.6)))
        for p in data.get("pads", []):
            b.pads.append(Pad(p["ref"], p["pad"], p["net"], p["x_mm"], p["y_mm"],
                              tuple(p.get("size_mm", (1.0, 1.0))),
                              tuple(p.get("layers", ("F.Cu",))),
                              p.get("function", ""), p.get("pintype", "")))
        for f in data.get("footprints", []):
            b.parts[f["ref"]] = Part(f["ref"], f.get("value", ""), f.get("footprint", ""),
                                     f["x_mm"], f["y_mm"], f.get("layer", "F.Cu"))
        b.zones = list(data.get("zones", []))
        b.layers = _layers_from_stack(data.get("stackup", []), b.thickness_mm, b.zones)
        _ensure_layers(b)
        return b

    # ---- consultas ----------------------------------------------------

    def nets(self) -> list[str]:
        return sorted({p.net for p in self.pads if p.net} | {s.net for s in self.segs})

    def pads_of(self, net: str) -> list[Pad]:
        return [p for p in self.pads if p.net == net]

    def edge_distance(self, x: float, y: float) -> float | None:
        if not self.outline:
            return None
        x0, x1, y0, y1 = self.outline
        box = min(x - x0, x1 - x, y - y0, y1 - y)
        if not self.edges or box < 0:
            return box
        return min(_point_seg((x, y), a, b) for a, b in self.edges)

    def has_plane(self, net: str) -> bool:
        return any(z["net"] == net for z in self.zones)

    def geometry(self) -> dict:
        """Lo que la ventana necesita para dibujar la placa."""
        return {
            "outline": self.outline,
            "segments": [{"net": s.net, "layer": s.layer, "a": s.a, "b": s.b,
                          "w": s.width_mm} for s in self.segs],
            "vias": [{"net": v.net, "x": v.x, "y": v.y, "d": v.size_mm} for v in self.vias],
            "pads": [{"ref": p.ref, "pad": p.pad, "net": p.net, "x": p.x, "y": p.y,
                      "w": p.size[0], "h": p.size[1],
                      "back": all(l.startswith("B.") for l in p.layers)} for p in self.pads],
            "parts": [{"ref": f.ref, "value": f.value, "x": f.x, "y": f.y}
                      for f in self.parts.values()],
            "layers": list(self.layers),
            "source": self.source,
        }


def _num(node, i=1, default=0.0) -> float:
    try:
        return float(node[i])
    except (IndexError, TypeError, ValueError):
        return default


def _kids(node, name):
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == name]


def _kid(node, name):
    k = _kids(node, name)
    return k[0] if k else None


def _net_of(node, names: dict[str, str]) -> str:
    n = _kid(node, "net")
    if not n or len(n) < 2:
        return ""
    if len(n) > 2:                      # (net 5 "/X") en archivos de KiCad 9
        return n[2]
    return names.get(n[1], n[1])        # (net "/X") o (net 5)


def _rot(x: float, y: float, deg: float) -> tuple[float, float]:
    a = math.radians(-deg)
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)


def _point_seg(p, a, b) -> float:
    """Distancia de un punto a un tramo recto."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    d2 = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / d2)) if d2 else 0.0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _edge_points(g) -> list[tuple[float, float]]:
    """Puntos de un dibujo de Edge.Cuts en orden; las curvas van en trozos cortos."""
    def at(name):
        q = _kid(g, name)
        return (_num(q), _num(q, 2)) if q else None

    kind, s, e, m, c = g[0], at("start"), at("end"), at("mid"), at("center")
    if kind == "gr_line" and s and e:
        return [s, e]
    if kind == "gr_rect" and s and e:
        return [s, (e[0], s[1]), e, (s[0], e[1]), s]
    if kind == "gr_circle" and c and e:
        r = math.dist(c, e)
        return [(c[0] + r * math.cos(k * math.pi / 32), c[1] + r * math.sin(k * math.pi / 32))
                for k in range(65)]
    if kind == "gr_arc" and s and m and e:
        (x1, y1), (x2, y2), (x3, y3) = s, m, e
        d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
        if abs(d) < 1e-9:
            return [s, e]
        q1, q2, q3 = x1 * x1 + y1 * y1, x2 * x2 + y2 * y2, x3 * x3 + y3 * y3
        ux = (q1 * (y2 - y3) + q2 * (y3 - y1) + q3 * (y1 - y2)) / d
        uy = (q1 * (x3 - x2) + q2 * (x1 - x3) + q3 * (x2 - x1)) / d
        r, a0 = math.dist((ux, uy), s), math.atan2(y1 - uy, x1 - ux)
        full = 2 * math.pi
        to_mid = (math.atan2(y2 - uy, x2 - ux) - a0) % full
        sweep = (math.atan2(y3 - uy, x3 - ux) - a0) % full
        if to_mid > sweep:
            sweep -= full
        return [(ux + r * math.cos(a0 + sweep * k / 16), uy + r * math.sin(a0 + sweep * k / 16))
                for k in range(17)]
    if kind == "gr_poly":
        pts = _kid(g, "pts")
        out = [(_num(q), _num(q, 2)) for q in _kids(pts, "xy")] if pts else []
        return out + out[:1]
    return []


def _arc_length(a, m, b) -> float:
    (x1, y1), (x2, y2), (x3, y3) = a, m, b
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        return math.dist(a, b)
    ux = ((x1 * x1 + y1 * y1) * (y2 - y3) + (x2 * x2 + y2 * y2) * (y3 - y1)
          + (x3 * x3 + y3 * y3) * (y1 - y2)) / d
    uy = ((x1 * x1 + y1 * y1) * (x3 - x2) + (x2 * x2 + y2 * y2) * (x1 - x3)
          + (x3 * x3 + y3 * y3) * (x2 - x1)) / d
    r = math.dist((ux, uy), a)

    def ang(p):
        return math.atan2(p[1] - uy, p[0] - ux)

    def ccw(p, q):
        return (q - p) % (2 * math.pi)

    a1, a2, a3 = ang(a), ang(m), ang(b)
    sweep = ccw(a1, a3) if ccw(a1, a2) < ccw(a1, a3) else 2 * math.pi - ccw(a1, a3)
    return r * sweep


def _layers_from_stack(stack: list[dict], thickness: float, zones: list[dict]
                       ) -> dict[str, CopperLayer]:
    """`stack` en orden de arriba abajo: {name, type, thickness_mm, er}."""
    coppers = [i for i, l in enumerate(stack) if l.get("type") == "copper"]
    plane_layers = {lay for z in zones for lay in z.get("layers", [])
                    if GND_RE.match(z["net"]) or POWER_RE.match(z["net"])}
    out: dict[str, CopperLayer] = {}
    depth, z_at = 0.0, {}
    for i, l in enumerate(stack):
        t_mm = l.get("thickness_mm", 0) or (0.035 if l.get("type") == "copper" else 0)
        z_at[i] = depth + t_mm / 2
        depth += t_mm
    for n, i in enumerate(coppers):
        layer = stack[i]
        above = stack[coppers[n - 1] + 1:i] if n > 0 else []
        below = stack[i + 1:coppers[n + 1]] if n + 1 < len(coppers) else []
        h_up = sum(l.get("thickness_mm", 0) for l in above if l.get("type") == "dielectric")
        h_dn = sum(l.get("thickness_mm", 0) for l in below if l.get("type") == "dielectric")
        er_list = [l.get("er") for l in above + below if l.get("er")]
        er = sum(er_list) / len(er_list) if er_list else 4.5
        inner = 0 < n < len(coppers) - 1
        up_name = stack[coppers[n - 1]]["name"] if n > 0 else ""
        dn_name = stack[coppers[n + 1]]["name"] if n + 1 < len(coppers) else ""
        if inner:
            h, ref = min((h_up, up_name), (h_dn, dn_name))
        else:
            h, ref = (h_dn, dn_name) if n == 0 else (h_up, up_name)
        out[layer["name"]] = CopperLayer(
            layer["name"], layer.get("thickness_mm", 0.035) or 0.035, h or thickness, er,
            inner, (h_up + h_dn) if inner else 0.0,
            ref if ref in plane_layers else "", round(z_at[i], 4))
    return out


def _ensure_layers(board: Board) -> None:
    for s in board.segs:
        if s.layer not in board.layers:
            z = board.thickness_mm if s.layer == "B.Cu" else 0.0
            board.layers[s.layer] = CopperLayer(s.layer, h_mm=board.thickness_mm, z_mm=z)


def _from_pcb_tree(t, source: str) -> Board:
    b = Board(source=source, tree=t)
    names = {n[1]: n[2] for n in _kids(t, "net") if len(n) > 2}
    gen = _kid(t, "general")
    if gen is not None and _kid(gen, "thickness"):
        b.thickness_mm = _num(_kid(gen, "thickness"))
    for kind in ("segment", "arc"):
        for s in _kids(t, kind):
            a = (_num(_kid(s, "start")), _num(_kid(s, "start"), 2))
            e = (_num(_kid(s, "end")), _num(_kid(s, "end"), 2))
            m = _kid(s, "mid")
            mid = (_num(m), _num(m, 2)) if m else None
            length = _arc_length(a, mid, e) if mid else math.dist(a, e)
            b.segs.append(Seg(_net_of(s, names), _kid(s, "layer")[1], a, e,
                              _num(_kid(s, "width")), length, mid))
    for v in _kids(t, "via"):
        b.vias.append(Via(_net_of(v, names), _num(_kid(v, "at")), _num(_kid(v, "at"), 2),
                          _num(_kid(v, "drill"), 1, 0.3), _num(_kid(v, "size"), 1, 0.6)))
    for f in _kids(t, "footprint"):
        at = _kid(f, "at")
        fx, fy, fa = _num(at), _num(at, 2), _num(at, 3)
        props = {p[1]: p[2] for p in _kids(f, "property") if len(p) > 2}
        ref = props.get("Reference", "?")
        lay = _kid(f, "layer")[1] if _kid(f, "layer") else "F.Cu"
        b.parts[ref] = Part(ref, props.get("Value", ""), f[1] if len(f) > 1 else "",
                            fx, fy, lay)
        for pd in _kids(f, "pad"):
            pat = _kid(pd, "at")
            dx, dy = _rot(_num(pat), _num(pat, 2), fa)
            size = _kid(pd, "size")
            lays = _kid(pd, "layers")
            fn, pt = _kid(pd, "pinfunction"), _kid(pd, "pintype")
            b.pads.append(Pad(ref, pd[1], _net_of(pd, names), round(fx + dx, 4),
                              round(fy + dy, 4),
                              (_num(size, 1, 1.0), _num(size, 2, 1.0)) if size else (1.0, 1.0),
                              tuple(lays[1:]) if lays else ("F.Cu",),
                              fn[1] if fn else "", pt[1] if pt else ""))
    for z in _kids(t, "zone"):
        lays = _kid(z, "layers") or _kid(z, "layer")
        b.zones.append({"net": _net_of(z, names) or (_kid(z, "net_name") or ["", ""])[1],
                        "layers": list(lays[1:]) if lays else []})
    xs, ys = [], []
    for kind in ("gr_line", "gr_rect", "gr_arc", "gr_poly", "gr_circle"):
        for g in _kids(t, kind):
            lay = _kid(g, "layer")
            if not lay or lay[1] != "Edge.Cuts":
                continue
            pts = _edge_points(g)
            b.edges += list(zip(pts, pts[1:]))
            xs += [q[0] for q in pts]
            ys += [q[1] for q in pts]
    # Algunos conectores dibujan su trozo de contorno dentro de la huella.
    for f in _kids(t, "footprint"):
        at = _kid(f, "at")
        for kind in ("fp_line", "fp_rect", "fp_arc", "fp_poly", "fp_circle"):
            for g in _kids(f, kind):
                if (_kid(g, "layer") or ["", ""])[1] != "Edge.Cuts":
                    continue
                pts = [_rot(x, y, _num(at, 3)) for x, y in _edge_points(["gr" + kind[2:], *g[1:]])]
                pts = [(_num(at) + x, _num(at, 2) + y) for x, y in pts]
                b.edges += list(zip(pts, pts[1:]))
                xs += [q[0] for q in pts]
                ys += [q[1] for q in pts]
    if xs:
        b.outline = (min(xs), max(xs), min(ys), max(ys))
    stack = []
    setup = _kid(t, "setup")
    st = _kid(setup, "stackup") if setup else None
    for lay in _kids(st, "layer") if st else []:
        typ = _kid(lay, "type")
        typ = typ[1] if typ else ""
        entry = {"name": lay[1], "thickness_mm": _num(_kid(lay, "thickness"), 1, 0.0),
                 "type": "copper" if typ == "copper" else
                 ("dielectric" if typ in ("core", "prepreg") or "dielectric" in lay[1]
                  else typ)}
        er = _kid(lay, "epsilon_r")
        if er:
            entry["er"] = _num(er)
        stack.append(entry)
    if not any(l["type"] == "copper" for l in stack):
        stack = [{"name": "F.Cu", "type": "copper", "thickness_mm": 0.035},
                 {"name": "core", "type": "dielectric", "thickness_mm": b.thickness_mm - 0.07,
                  "er": 4.5},
                 {"name": "B.Cu", "type": "copper", "thickness_mm": 0.035}]
    b.layers = _layers_from_stack(stack, b.thickness_mm, b.zones)
    _ensure_layers(b)
    return b


# ---------------------------------------------------------------------------
# Parásitos por tramo

def line_params(width_mm: float, layer: CopperLayer) -> dict[str, float]:
    """Impedancia, retardo, L, C y R por mm de una pista sobre su plano.

    Capa externa: microcinta (Hammerstad-Jensen). Capa interna: línea entre
    dos planos (Cohn). Sin plano de referencia se usa el grosor de la placa
    como distancia y el resultado lleva `no_plane`.
    """
    t = layer.copper_mm
    w = max(width_mm, 0.01)
    er = layer.er
    if layer.inner and layer.b_mm > 0:
        b = layer.b_mm
        we = w + (t / math.pi) * (1 + math.log(4 * math.pi * w / t)) if t > 0 else w
        z0 = 30 * math.pi / math.sqrt(er) * b / (we + 0.441 * b)
        eeff = er
    else:
        h = max(layer.h_mm, 0.02)
        u = w / h
        eeff = (er + 1) / 2 + (er - 1) / 2 * (1 + 12 / u) ** -0.5
        if u < 1:
            eeff += (er - 1) / 2 * 0.04 * (1 - u) ** 2
            z0 = 60 / math.sqrt(eeff) * math.log(8 / u + u / 4)
        else:
            z0 = 120 * math.pi / (math.sqrt(eeff) * (u + 1.393 + 0.667 * math.log(u + 1.444)))
    tpd_ps = math.sqrt(eeff) / C_MM_PER_PS
    r_mohm = RHO_CU / (w * 1e-3 * t * 1e-3) * 1e-3 * 1e3   # mΩ por mm
    return {"z0_ohm": z0, "tpd_ps_per_mm": tpd_ps, "l_nh_per_mm": z0 * tpd_ps / 1000,
            "c_pf_per_mm": tpd_ps / z0, "r_mohm_per_mm": r_mohm, "eeff": eeff,
            "no_plane": not layer.reference}


def via_inductance_nh(length_mm: float, drill_mm: float) -> float:
    """Inductancia de una vía pasante (fórmula de Goldfarb y Pucel)."""
    h, d = max(length_mm, 0.1), max(drill_mm, 0.1)
    return 0.2 * h * (math.log(4 * h / d) + 1)


def ipc2152_amps(width_mm: float, copper_mm: float, inner: bool, rise_c: float = 10.0
                 ) -> float:
    """Corriente que admite una pista para subir `rise_c` grados (IPC-2152,
    ajuste clásico de IPC-2221 que la norma nueva conserva como punto de partida)."""
    area_mil2 = (width_mm / 0.0254) * (copper_mm / 0.0254)
    k = 0.024 if inner else 0.048
    return k * rise_c ** 0.44 * area_mil2 ** 0.725


def width_for_amps(amps: float, copper_mm: float, inner: bool, rise_c: float = 10.0
                   ) -> float:
    k = 0.024 if inner else 0.048
    area_mil2 = (amps / (k * rise_c ** 0.44)) ** (1 / 0.725)
    return area_mil2 / (copper_mm / 0.0254) * 0.0254


def net_parasitics(board: Board, net: str) -> dict:
    """Cada tramo del net con su R, L, C, Z0 y retardo, y los totales."""
    rows, tot = [], defaultdict(float)
    for s in board.segs:
        if s.net != net:
            continue
        lay = board.layers[s.layer]
        p = line_params(s.width_mm, lay)
        row = {"layer": s.layer, "a": s.a, "b": s.b, "width_mm": s.width_mm,
               "length_mm": round(s.length_mm, 3),
               "r_mohm": round(p["r_mohm_per_mm"] * s.length_mm, 3),
               "l_nh": round(p["l_nh_per_mm"] * s.length_mm, 3),
               "c_pf": round(p["c_pf_per_mm"] * s.length_mm, 4),
               "z0_ohm": round(p["z0_ohm"], 1),
               "delay_ps": round(p["tpd_ps_per_mm"] * s.length_mm, 2),
               "no_plane": p["no_plane"]}
        fr = _fab_range(s.width_mm, lay, board.fab) if board.fab else None
        if fr:
            row["fab"] = {"z0_ohm": [fr["z0_min"], fr["z0_max"]],
                          "delay_ps": [round(fr["tpd_min"] * s.length_mm, 2),
                                       round(fr["tpd_max"] * s.length_mm, 2)]}
            tot["delay_min_ps"] += row["fab"]["delay_ps"][0]
            tot["delay_max_ps"] += row["fab"]["delay_ps"][1]
        rows.append(row)
        for k in ("length_mm", "r_mohm", "l_nh", "c_pf", "delay_ps"):
            tot[k] += row[k]
    vias = [v for v in board.vias if v.net == net]
    via_l = sum(via_inductance_nh(board.thickness_mm, v.drill_mm) for v in vias)
    pad_c = 0.0
    return {"net": net, "segments": rows, "vias": len(vias),
            "totals": {**{k: round(v, 3) for k, v in tot.items()},
                       "via_l_nh": round(via_l, 3), "pad_c_pf": pad_c,
                       "c_total_pf": round(tot["c_pf"] + pad_c, 3)},
            "plane": board.has_plane(net),
            "fab": board.fab.get("name") if board.fab else None,
            "note": ("Capacidad a plano de referencia de cada tramo. Sin plano debajo "
                     "(no_plane) los valores son una cota: la pista ve la capa opuesta.")}


def apply_fab_rules(board: Board, rules: dict) -> Board:
    """Usa el stackup y las tolerancias del fabricante (por ejemplo, las que
    da la tarea de fabricación para JLCPCB) en lugar de los del archivo:

        {"name": "JLCPCB JLC04161H-7628",
         "layers": {"F.Cu": {"copper_mm": 0.035, "h_mm": 0.2104, "er": 4.4}, ...},
         "thickness_mm": 1.6,
         "width_tol_pct": 20, "dielectric_tol_pct": 10, "er_tol": 0.2}

    Con las tolerancias, cada tramo de net_parasitics trae también su
    impedancia y retardo en el peor caso dentro del margen de la fábrica. No
    hay sorteo de valores: son los límites que la fábrica garantiza."""
    for name, vals in (rules.get("layers") or {}).items():
        lay = board.layers.get(name)
        if lay is None:
            continue
        for key in ("copper_mm", "h_mm", "er", "b_mm"):
            if key in vals:
                setattr(lay, key, float(vals[key]))
    if rules.get("thickness_mm"):
        board.thickness_mm = float(rules["thickness_mm"])
    board.fab = dict(rules)
    return board


def _fab_range(width_mm: float, lay: CopperLayer, fab: dict) -> dict | None:
    wt = fab.get("width_tol_pct", 0) / 100
    ht = fab.get("dielectric_tol_pct", 0) / 100
    et = fab.get("er_tol", 0.0)
    if not (wt or ht or et):
        return None
    corners = []
    for w in (width_mm * (1 - wt), width_mm * (1 + wt)):
        for h in (lay.h_mm * (1 - ht), lay.h_mm * (1 + ht)):
            for er in (lay.er - et, lay.er + et):
                q = CopperLayer(lay.name, lay.copper_mm, h, er, lay.inner,
                                lay.b_mm * (h / lay.h_mm) if lay.h_mm else lay.b_mm,
                                lay.reference, lay.z_mm)
                corners.append(line_params(w, q))
    z = [c["z0_ohm"] for c in corners]
    d = [c["tpd_ps_per_mm"] for c in corners]
    return {"z0_min": round(min(z), 1), "z0_max": round(max(z), 1),
            "tpd_min": min(d), "tpd_max": max(d)}


# ---------------------------------------------------------------------------
# Grafo de un net: tramos, vías, pads y planos

Node = Any


@dataclass
class NetGraph:
    """El cobre de un net como grafo. Cada nodo está en una capa: los
    extremos de pista, los pads y cada capa que atraviesa una vía son nodos
    distintos, así que entre la cara de arriba y la de abajo de una vía hay
    una arista con la inductancia del barril (lo que mide un osciloscopio
    puesto entre capas)."""

    net: str
    adj: dict = field(default_factory=lambda: defaultdict(list))   # nodo -> [(nodo, arista)]
    edges: list[dict] = field(default_factory=list)
    pad_nodes: dict[tuple[str, str], Node] = field(default_factory=dict)
    xy: dict = field(default_factory=dict)
    layer: dict = field(default_factory=dict)      # nodo -> capa de cobre (None = plano/varias)
    # (ref, pad) -> {capa: nodo}: un pad pasante tiene un nodo por capa
    pad_layers: dict = field(default_factory=dict)
    via_layers: dict = field(default_factory=dict)  # (x, y) -> {capa: nodo}

    def add(self, a, b, **edge) -> None:
        edge.update(a=a, b=b, i=len(self.edges))
        self.edges.append(edge)
        self.adj[a].append((b, edge))
        self.adj[b].append((a, edge))

    def node(self, n, xy, layer) -> Node:
        self.xy[n] = xy
        self.layer[n] = layer
        self.adj.setdefault(n, [])
        return n

    def shortest(self, src: Node, cost: str = "length_mm") -> tuple[dict, dict]:
        dist, prev = {src: 0.0}, {}
        heap = [(0.0, 0, src)]
        n = 0
        while heap:
            d, _, u = heapq.heappop(heap)
            if d > dist.get(u, math.inf):
                continue
            for w, e in self.adj[u]:
                nd = d + e[cost]
                if nd < dist.get(w, math.inf) - 1e-12:
                    dist[w], prev[w] = nd, (u, e)
                    n += 1
                    heapq.heappush(heap, (nd, n, w))
        return dist, prev

    def path(self, prev: dict, dst: Node) -> list[dict]:
        out = []
        while dst in prev:
            u, e = prev[dst]
            out.append(e)
            dst = u
        return list(reversed(out))

    def polyline(self, edges: list[dict], start_xy) -> list[tuple[float, float]]:
        pts = [start_xy]
        for e in edges:
            for k in ("pa", "pb"):
                p = e.get(k)
                if p and (not pts or math.dist(pts[-1], p) > 1e-6):
                    pts.append(p)
        return pts

    def nearest(self, x: float, y: float, layer: str | None = None,
                kinds: tuple[str, ...] = ("t", "pad", "via")) -> tuple[Node, float] | None:
        best = None
        for n, xy in self.xy.items():
            if xy is None or n[0] not in kinds:
                continue
            if layer and self.layer.get(n) != layer:
                continue
            d = math.dist(xy, (x, y))
            if best is None or d < best[1]:
                best = (n, d)
        return best


def _key(p) -> tuple[float, float]:
    return (round(p[0], 2), round(p[1], 2))


def copper_layers_of(board: Board, layers: Iterable[str]) -> list[str]:
    """Capas de cobre de un pad o una vía, de arriba abajo."""
    names = set(layers)
    if "*.Cu" in names or "F&B.Cu" in names:
        out = list(board.layers)
    else:
        out = [l for l in board.layers if l in names]
    return sorted(out, key=lambda l: board.layers[l].z_mm)


def _split(seg: Seg, step_mm: float | None) -> list[tuple[tuple, tuple, float]]:
    """Trozos (inicio, fin, longitud) de una pista; un arco se aproxima por
    su cuerda pasando por el punto medio."""
    pts = [seg.a, seg.mid, seg.b] if seg.mid else [seg.a, seg.b]
    if not step_mm or seg.length_mm <= step_mm:
        if seg.mid:
            half = seg.length_mm / 2
            return [(seg.a, seg.mid, half), (seg.mid, seg.b, half)]
        return [(seg.a, seg.b, seg.length_mm)]
    n = max(1, math.ceil(seg.length_mm / step_mm))
    chords = [(pts[i], pts[i + 1], math.dist(pts[i], pts[i + 1])) for i in range(len(pts) - 1)]
    total = sum(c[2] for c in chords) or 1.0

    def at(f):
        d = f * total
        for p, q, ln in chords:
            if d <= ln or (p, q, ln) == chords[-1]:
                t = 0 if ln == 0 else min(1.0, d / ln)
                return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
            d -= ln
        return pts[-1]

    marks = [at(k / n) for k in range(n + 1)]
    marks[0], marks[-1] = seg.a, seg.b
    return [(marks[k], marks[k + 1], seg.length_mm / n) for k in range(n)]


def _cuts(board: Board, net: str) -> dict[int, list[Seg]]:
    """Las pistas rectas de la red, partidas donde les cae encima un pad, una vía o la punta
    de otra pista. KiCad une tramos alineados, así que una pista puede pasar por un
    condensador sin tener ahí ninguna punta."""
    segs = [s for s in board.segs if s.net == net]
    marks = []          # (punto, alcance, capas, es la punta de una pista)
    for pd in board.pads:
        if pd.net == net:
            marks.append(((pd.x, pd.y), min(pd.size) / 2, copper_layers_of(board, pd.layers), False))
    for v in board.vias:
        if v.net == net:
            marks.append(((v.x, v.y), v.size_mm / 2, copper_layers_of(board, ["*.Cu"]), False))
    for s in segs:
        marks += [(q, s.width_mm / 2, [s.layer], True) for q in (s.a, s.b)]
    out = {}
    for s in segs:
        (ax, ay), (bx, by) = s.a, s.b
        dx, dy = bx - ax, by - ay
        ln2 = dx * dx + dy * dy
        found = {}
        for (x, y), reach, layers, tip in marks if not s.mid and ln2 else ():
            f = ((x - ax) * dx + (y - ay) * dy) / ln2
            if not 0 < f < 1 or s.layer not in layers:
                continue
            on = (ax + f * dx, ay + f * dy)
            if math.dist(on, (x, y)) <= reach:
                q = (x, y) if tip else on
                if _key(q) not in (_key(s.a), _key(s.b)):
                    found.setdefault(_key(q), (f, q))
        pts = [s.a, *(q for _, q in sorted(found.values())), s.b]
        out[id(s)] = ([replace(s, a=p, b=q, length_mm=math.dist(p, q))
                       for p, q in zip(pts, pts[1:])] if found else [s])
    return out


def build_graph(board: Board, net: str, split_mm: float | None = None) -> NetGraph:
    """Grafo del cobre de `net`. Con split_mm las pistas se parten en trozos
    de esa longitud: hace falta para simular la línea repartida y para poner
    una punta en medio de una pista."""
    g = NetGraph(net)
    by_layer: dict[str, set] = defaultdict(set)
    cuts = _cuts(board, net)
    for s in (piece for whole in board.segs if whole.net == net for piece in cuts[id(whole)]):
        lay = board.layers[s.layer]
        p = line_params(s.width_mm, lay)
        for a_xy, b_xy, ln in _split(s, split_mm):
            a = g.node(("t", s.layer) + _key(a_xy), a_xy, s.layer)
            b = g.node(("t", s.layer) + _key(b_xy), b_xy, s.layer)
            by_layer[s.layer] |= {a, b}
            g.add(a, b, kind="track", seg=s, length_mm=ln,
                  r_ohm=p["r_mohm_per_mm"] * ln / 1000,
                  l_nh=p["l_nh_per_mm"] * ln, c_pf=p["c_pf_per_mm"] * ln,
                  width_mm=s.width_mm, layer=s.layer, pa=a_xy, pb=b_xy)

    def touch(node, xy, layer, reach, kind="join"):
        for q in by_layer.get(layer, ()):
            if math.dist(g.xy[q], xy) <= reach:
                g.add(node, q, kind=kind, length_mm=0.0, r_ohm=1e-4, l_nh=0.0, c_pf=0.0,
                      pa=xy, pb=g.xy[q])

    zlayers = {l for z in board.zones if z["net"] == net for l in z["layers"]}

    def barrel(stack: dict, drill: float, xy, kind: str):
        order = sorted(stack, key=lambda l: board.layers[l].z_mm)
        for up, dn in zip(order, order[1:]):
            dz = abs(board.layers[dn].z_mm - board.layers[up].z_mm)
            g.add(stack[up], stack[dn], kind=kind, length_mm=0.0, r_ohm=1e-3 * dz / 1.6,
                  l_nh=via_inductance_nh(dz, drill), c_pf=0.0, pa=xy, pb=xy,
                  layers=(up, dn), dz_mm=dz)

    for v in board.vias:
        if v.net != net:
            continue
        xy = (v.x, v.y)
        stack = {}
        for lay in copper_layers_of(board, ["*.Cu"]):
            stack[lay] = g.node(("via",) + _key(xy) + (lay,), xy, lay)
            touch(stack[lay], xy, lay, v.size_mm / 2 + 0.01)
        g.via_layers[_key(xy)] = stack
        barrel(stack, v.drill_mm, xy, "via")
    for pd in board.pads:
        if pd.net != net:
            continue
        xy = (pd.x, pd.y)
        stack = {}
        lays = copper_layers_of(board, pd.layers) or ["F.Cu"]
        for lay in lays:
            stack[lay] = g.node(("pad", pd.ref, pd.pad, pd.x, pd.y, lay), xy, lay)
            touch(stack[lay], xy, lay, max(pd.size) / 2 + 0.05, "pad")
        if len(stack) > 1:
            barrel(stack, max(0.3, min(pd.size) * 0.6), xy, "via")
        main = stack[lays[0]]
        key = (pd.ref, pd.pad)
        first = g.pad_nodes.setdefault(key, main)
        g.pad_layers.setdefault(key, dict(stack))
        # pads con el mismo número en la misma pieza (USB-C A6/B6) van juntos
        if first != main:
            g.add(first, main, kind="pad", length_mm=0.0, r_ohm=1e-4, l_nh=0.0, c_pf=0.0,
                  pa=g.xy[first], pb=xy)
    # Un relleno une por plano lo que toca su capa; se modela como un nodo de
    # plano por capa con poca inductancia a cada pad y vía de esa capa.
    for lay in sorted(zlayers, key=lambda l: board.layers[l].z_mm if l in board.layers else 0):
        if lay not in board.layers:
            continue
        plane = g.node(("plane", net, lay), None, lay)
        for n, nl in list(g.layer.items()):
            if nl == lay and n[0] in ("pad", "via"):
                g.add(n, plane, kind="plane", length_mm=0.0, r_ohm=2e-3, l_nh=0.3,
                      c_pf=0.0, pa=None, pb=None)
    return g


# ---------------------------------------------------------------------------
# Recomendaciones

@dataclass
class Recommendation:
    """Una marca sobre la placa. Es un dato: nadie la coloca por sí sola."""

    id: str
    check: str                       # desacoplo, corriente, esd, ferrita, longitud
    kind: str                        # capacitor, bobina, ferrita, tvs, resistencia, pista
    severity: str                    # rojo, amarillo, info
    net: str
    x_mm: float
    y_mm: float
    layer: str
    message: str                     # lo que se lee sobre la placa
    reason: str                      # por qué, en una o dos frases
    part: dict = field(default_factory=dict)       # {type, value, place, library}
    near: dict = field(default_factory=dict)       # {ref, pad}
    evidence: dict = field(default_factory=dict)   # {source, ...números}

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    def to_live(self) -> dict:
        """La misma marca en el formato que acepta el copiloto en vivo
        (POST /api/live/recommend y live_recommend). Sigue siendo un dato:
        el copiloto solo coloca la pieza si el usuario lo pide."""
        kind = _LIVE_KINDS.get(self.kind, "other")
        ev_source = str(self.evidence.get("source", ""))
        source = "simulator" if "simula" in ev_source.lower() else "rules"
        evidence = []
        for key, value in self.evidence.items():
            if key == "source" or isinstance(value, (dict, list)):
                continue
            num = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
            evidence.append({"quantity": key, "value": num, "source": source,
                             "detail": ev_source if num is not None else f"{ev_source}: {value}"})
        part = dict(self.part)
        criteria = "; ".join(f"{k}: {v}" for k, v in part.items()
                             if k not in ("type", "value", "library") and v)
        out = {
            "kind": kind,
            "title": self.message,
            "reason": self.reason,
            "severity": _LIVE_SEVERITY.get(self.severity, "info"),
            "anchor": {"x_mm": self.x_mm, "y_mm": self.y_mm, "layer": self.layer,
                       "net": self.net or None, "near_ref": self.near.get("ref"),
                       "near_pad": self.near.get("pad"),
                       "to_net": part.get("to_net")},
            "evidence": evidence,
        }
        if self.kind == "mover":
            out["target_ref"] = part.get("value")     # la pieza ya está: se mueve esa
        elif part:
            out["part"] = {"value": str(part.get("value", "")), "criteria": criteria,
                           "symbol_lib_id": part.get("library")}
        return out


_LIVE_KINDS = {"capacitor": "capacitor", "bobina": "inductor", "ferrita": "ferrite",
               "tvs": "tvs", "resistencia": "resistor", "pista": "track_width",
               "mover": "move"}
_LIVE_SEVERITY = {"rojo": "critical", "amarillo": "warning", "info": "info"}


SEVERITY_ORDER = {"rojo": 0, "amarillo": 1, "info": 2}


def parse_value(text: str) -> float | None:
    """'100nF' -> 1e-7, '4.7k' -> 4700, '33R' -> 33, '2u2' -> 2.2e-6."""
    s = (text or "").strip().replace("µ", "u").replace("μ", "u").replace("Ω", "").replace(",", ".")
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([pnumkKMR]?)(\d*)", s)
    if not m:
        return None
    mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6,
            "R": 1.0, "": 1.0}[m.group(2)]
    num = m.group(1) + (("." + m.group(3)) if m.group(3) and "." not in m.group(1) else "")
    return float(num) * mult


def leaf(net: str) -> str:
    """El nombre de la red sin la ruta de su hoja: el de la hoja no dice nada de la señal."""
    return net.rstrip("/").rsplit("/", 1)[-1]


def rail_voltage(net: str) -> float | None:
    n = leaf(net).upper().replace("+", "")
    m = re.match(r"^(\d+)V(\d*)", n) or re.match(r"^(\d+)\.(\d+)V", n)
    if m:
        return float(m.group(1) + ("." + m.group(2) if m.group(2) else ""))
    if "VBUS" in n:
        return 5.0
    return None


def _is_cap(ref: str) -> bool:
    return re.match(r"^C\d", ref) is not None


def _is_res(ref: str) -> bool:
    return re.match(r"^R\d", ref) is not None


def _part_text(part: Part | None) -> str:
    return f"{part.value} {part.footprint}" if part else ""


def is_connector(board: Board, ref: str) -> bool:
    """Un conector por su referencia (J, P, CN, USB) o por su valor o huella,
    porque algunos diseños numeran el USB-C como U4."""
    if re.match(r"^(J|P|CN|USB|X)\d", ref, re.I):
        return True
    part = board.parts.get(ref)
    return bool(part and IC_RE.match(ref) and CONNECTOR_TEXT_RE.search(_part_text(part)))


def is_ic(board: Board, ref: str) -> bool:
    return bool(IC_RE.match(ref)) and not is_connector(board, ref)


def is_protector(board: Board, ref: str) -> bool:
    """Un protector numerado como U (USBLC6, TPD4E): ni consume corriente ni es la víctima."""
    return bool(TVS_RE.search(_part_text(board.parts.get(ref))))


def _has_copper(board: Board, net: str) -> bool:
    if any(sg.net == net for sg in board.segs):
        return True
    return any(z.get("net") == net for z in getattr(board, "zones", []) or [])


def _fmt_a(x: float) -> str:
    return f"{x:.2f} A" if x >= 0.1 else f"{x * 1000:.0f} mA"


def _fmt_mv(x: float) -> str:
    return f"{x * 1000:.0f} mV"


# ---- desacoplo ---------------------------------------------------------------

MODULE_RE = re.compile(r"WROOM|WROVER|ESP32-\w+-MINI|RF_Module:", re.I)
DEFAULT_LOADS = [  # (patrón del valor de la pieza, pico de corriente A, subida ns)
    # Un módulo lleva dentro los condensadores que cubren los flancos rápidos: a su
    # patilla solo llega la parte lenta del pico. Los 50 ns son una estimación.
    (MODULE_RE, 0.35, 50.0),
    (re.compile(r"ESP32|ESP8266", re.I), 0.35, 5.0),
    (re.compile(r"STM32|RP2040|ATSAM|NRF5", re.I), 0.1, 2.0),
    (re.compile(r"MPU|ICM|BMI|BME|PCA9|ADS1|SSD13|OLED", re.I), 0.02, 2.0),
]


def _load_for(part: Part | None, loads: dict | None) -> tuple[float, float, str]:
    if part and loads and part.ref in loads:
        spec = loads[part.ref]
        return float(spec.get("i_a", 0.1)), float(spec.get("rise_ns", 2.0)), "indicado por ti"
    for pat, i, rise in DEFAULT_LOADS:
        if part and pat.search(_part_text(part)):
            return i, rise, "valor típico de esta familia"
    return 0.05, 2.0, "valor típico de un integrado digital"


def _own_caps(board: Board, g: NetGraph, ref: str, caps: list[Pad]) -> set[str]:
    """Los condensadores de la red que son de `ref`: los que no tienen otro integrado más cerca."""
    owners = [(p.ref, g.pad_nodes[(p.ref, p.pad)]) for p in board.pads_of(g.net)
              if is_ic(board, p.ref) and not is_protector(board, p.ref) and p.is_supply_pin]
    out = set()
    for cp in caps:
        dist, _ = g.shortest(g.pad_nodes[(cp.ref, cp.pad)], cost="l_nh")
        near = min(((dist[n], r != ref) for r, n in owners if n in dist), default=None)
        if near and not near[1]:
            out.add(cp.ref)
    return out


def _droop_deck(v: float, l_supply_nh: float, l_path_nh: float, r_path: float,
                cap_f: float | None, cap_esl_nh: float, i_a: float, rise_ns: float) -> str:
    lines = ["* caída en el pin de alimentación",
             f"VSUP sup 0 {v:g}",
             f"LSUP sup bulk {max(l_supply_nh, 0.01):g}n",
             "RSUP bulk bulkr 0.05",
             "CBULK bulkr 0 10u"]
    if cap_f:
        lines += [f"RPATH bulkr cap 0.01", f"LCAPL cap capm {max(cap_esl_nh, 0.01):g}n",
                  f"CDEC capm 0 {cap_f:g}", "RESR capm 0 1e9",
                  f"LPATH cap pinl {max(l_path_nh, 0.01):g}n",
                  f"RPATH2 pinl pin {max(r_path, 1e-4):g}"]
    else:
        lines += [f"LPATH bulkr pinl {max(l_path_nh, 0.01):g}n",
                  f"RPATH2 pinl pin {max(r_path, 1e-4):g}"]
    t_on = 20e-9
    lines += ["CDIE pin 0 200p",
              f"ILOAD pin 0 PULSE(0 {i_a:g} {t_on:g} {rise_ns * 1e-9:g} {rise_ns * 1e-9:g} "
              f"{4 * rise_ns * 1e-9 + 20e-9:g} 1)",
              ".ic v(pin)={0} v(cap)={0} v(capm)={0} v(bulkr)={0}".format(v),
              f".tran 0.05n {t_on + 8 * rise_ns * 1e-9 + 60e-9:g} UIC", ".end"]
    return "\n".join(lines) + "\n"


def _droop(v, l_supply, l_path, r_path, cap_f, esl, i_a, rise, prefer) -> float:
    res = simulate(_droop_deck(v, l_supply, l_path, r_path, cap_f, esl, i_a, rise),
                   prefer=prefer)
    vp = res.get("v(pin)")
    # se ignora el primer tramo, mientras arranca la simulación
    start = next((k for k, t in enumerate(res.time) if t > 10e-9), 0)
    return v - min(vp[start:])


def check_decoupling(board: Board, loads: dict | None = None, limit_pct: float = 5.0,
                     prefer: str = "auto") -> list[Recommendation]:
    out: list[Recommendation] = []
    graphs: dict[str, NetGraph] = {}
    by_ic: dict[tuple[str, str], list[Pad]] = defaultdict(list)
    for pd in board.pads:
        # una salida de alimentación (la de un regulador) entrega corriente, no la pide
        if (is_ic(board, pd.ref) and not is_protector(board, pd.ref) and pd.net and pd.is_supply_pin and not GND_RE.match(pd.net)
                and pd.pintype != "power_out" and not pd.net.startswith("unconnected")):
            by_ic[(pd.ref, pd.net)].append(pd)
    for (ref, net), pads in sorted(by_ic.items()):
        v = rail_voltage(net) or 3.3
        g = graphs.setdefault(net, build_graph(board, net))
        caps = [p for p in board.pads_of(net) if _is_cap(p.ref)]
        part = board.parts.get(ref)
        i_a, rise, load_src = _load_for(part, loads)
        if not _has_copper(board, net):
            continue                 # sin cobre todavía: no hay nada que medir
        # el pico se reparte entre los pines de alimentación del integrado en este net
        n_pins = len({p.pad for p in pads})
        i_pin = i_a / n_pins
        unreachable = []
        worst = None
        for pd in pads:
            node = g.pad_nodes.get((pd.ref, pd.pad))
            dist, prev = g.shortest(node, cost="l_nh")
            best = None
            for cp in caps:
                cn = g.pad_nodes.get((cp.ref, cp.pad))
                if cn in dist:
                    edges = g.path(prev, cn)
                    l = dist[cn]
                    length = sum(e["length_mm"] for e in edges)
                    r = sum(e["r_ohm"] for e in edges)
                    vias = sum(1 for e in edges if e["kind"] == "via")
                    if best is None or l < best[0]:
                        best = (l, length, r, vias, cp)
            if best is None and caps:
                unreachable.append(pd)
                continue
            if best is None:
                # sin ningún condensador fuera, ni un módulo se libra del flanco rápido
                droop = _droop(v, 20.0, 5.0, 0.01, None, 0, i_pin, min(rise, 5.0), prefer)
                info = {"cap": None, "path_nh": None, "path_mm": None}
            else:
                l, length, r, vias, cp = best
                cval = parse_value(board.parts[cp.ref].value if cp.ref in board.parts else "")
                cval = cval if cval and cval < 1e-3 else 100e-9
                droop = _droop(v, 20.0, l, r, cval, 0.6 + 0.4 * vias, i_pin, rise, prefer)
                info = {"cap": cp.ref, "cap_value": board.parts.get(cp.ref, Part("", "", "", 0, 0)).value,
                        "path_nh": round(l, 2), "path_mm": round(length, 2), "vias": vias}
            if worst is None or droop > worst[0]:
                worst = (droop, pd, info)
        if worst is None:
            # hay condensadores en el net, pero el cobre aún no los une al pin
            pd = unreachable[0]
            out.append(Recommendation(
                id=f"dec-{ref}-{net.strip('/')}", check="desacoplo", kind="pista",
                severity="info", net=net, x_mm=pd.x, y_mm=pd.y, layer=pd.layers[0],
                message=f"Falta cobre entre {ref} y sus condensadores de {net}",
                reason=(f"El esquema pone condensadores en {net}, pero en la placa todavía no "
                        f"hay pista ni plano que los una al pin {pd.pad} de {ref}. El desacoplo "
                        f"se puede medir cuando esté rutado."),
                part={"type": "pista", "value": "ruta pendiente"},
                near={"ref": ref, "pad": pd.pad},
                evidence={"source": "revisión del cobre", "caps_in_net":
                          sorted({c.ref for c in caps})}))
            continue
        droop, pd, info = worst
        collapsed = droop >= v
        droop = min(droop, v)
        pct = droop / v * 100
        if pct <= limit_pct * 0.6:
            continue
        fixed = _droop(v, 20.0, 0.5, 0.002, 100e-9, 0.5, i_pin, rise, prefer)
        if not info["cap"]:
            rise = min(rise, 5.0)
        numbers = {"source": "simulación ngspice (transitorio)", "rail_v": v,
                   "load_a": i_a, "load_per_pin_a": round(i_pin, 4), "supply_pins": n_pins,
                   "rise_ns": rise, "load_source": load_src, "collapsed": collapsed,
                   "droop_mv": round(droop * 1000, 1), "droop_pct": round(pct, 1),
                   "droop_with_fix_mv": round(fixed * 1000, 1), **info}
        if info["cap"] in _own_caps(board, g, ref, caps):
            # la pieza ya está y es suya: lo que falla es el sitio
            out.append(Recommendation(
                id=f"dec-{ref}-{net.strip('/')}", check="desacoplo", kind="mover",
                severity="amarillo", net=net, x_mm=pd.x, y_mm=pd.y, layer=pd.layers[0],
                message=(f"Acerca {info['cap']} a {ref}: está a {info['path_mm']} mm de pista "
                         f"del pin {pd.pad}"),
                reason=(f"Si la corriente de {ref} sube a {_fmt_a(i_a)} en {rise:g} ns, los "
                        f"{info['path_nh']} nH de esa pista hacen caer {leaf(net)} "
                        f"{_fmt_mv(droop)} ({pct:.0f} %). Pegado al pin quedaría en "
                        f"{_fmt_mv(fixed)}. No hace falta otra pieza."),
                part={"type": "mover", "value": info["cap"],
                      "place": f"a menos de 2 mm del pin {pd.pad} de {ref}, vía a tierra junto al pad"},
                near={"ref": ref, "pad": pd.pad}, evidence=numbers))
            continue
        sev = "rojo" if pct > limit_pct else "amarillo"
        where = (f"el condensador más cercano ({info['cap']}) está a {info['path_mm']} mm de "
                 f"pista, {info['path_nh']} nH" if info["cap"] else "no hay condensador en este net")
        out.append(Recommendation(
            id=f"dec-{ref}-{net.strip('/')}", check="desacoplo", kind="capacitor",
            severity=sev, net=net, x_mm=pd.x, y_mm=pd.y, layer=pd.layers[0],
            message=(f"Capacitor de 100 nF aquí: cuando {ref} pide {_fmt_a(i_a)} la tensión "
                     + (f"de {net} se cae por completo en el pin {pd.pad}" if collapsed else
                        f"cae {_fmt_mv(droop)} ({pct:.0f} %)")),
            reason=(f"La corriente de {ref} sube a {_fmt_a(i_a)} en {rise:g} ns"
                    + (f" ({_fmt_a(i_pin)} por cada uno de sus {n_pins} pines de {net})"
                       if n_pins > 1 else "")
                    + f" y {where}; esa inductancia hace caer {net} "
                    + ("más de lo que da la fuente, así que el integrado se reiniciaría"
                       if collapsed else _fmt_mv(droop))
                    + f". Con 100 nF pegado al pin {pd.pad} la caída queda en {_fmt_mv(fixed)}."),
            part={"type": "capacitor", "value": "100 nF", "dielectric": "X7R",
                  "place": f"a menos de 2 mm del pin {pd.pad} de {ref}, vía a tierra junto al pad",
                  "library": "un condensador 0402 o 0603 de tus bibliotecas"},
            near={"ref": ref, "pad": pd.pad},
            evidence=numbers))
    return out


# ---- corriente en las pistas -------------------------------------------------

def net_dc(board: Board, net: str, source: tuple[str, str], sinks: dict[tuple[str, str], float],
           volts: float, prefer: str = "auto") -> dict:
    """Reparte las corrientes por el cobre real del net (punto de operación).

    source: (ref, pad) que alimenta; sinks: {(ref, pad): amperios}.
    Devuelve la tensión de cada nodo y la corriente de cada tramo.
    """
    g = build_graph(board, net)
    ids = {n: f"n{i}" for i, n in enumerate(g.adj)}
    lines = [f"* reparto de corriente en {net}"]
    src = g.pad_nodes.get(source)
    if src is None:
        raise ValueError(f"{source[0]}.{source[1]} no está en {net}")
    lines.append(f"VSRC {ids[src]} 0 {volts:g}")
    for e in g.edges:
        lines.append(f"R{e['i']} {ids[e['a']]} {ids[e['b']]} {max(e['r_ohm'], 1e-5):g}")
    for (ref, pad), amps in sinks.items():
        node = g.pad_nodes.get((ref, pad))
        if node is None:
            raise ValueError(f"{ref}.{pad} no está en {net}")
        lines.append(f"I{ref}_{pad} {ids[node]} 0 {amps:g}".replace("-", "_"))
    # cada nodo suelto necesita un camino a tierra para que ngspice no se queje
    for n, name in ids.items():
        lines.append(f"RL{name} {name} 0 1e9")
    lines += [".op", ".end"]
    res = simulate("\n".join(lines) + "\n", prefer=prefer)
    volt = {n: res.get(f"v({ids[n]})")[0] for n in ids}
    seg_out = []
    for e in g.edges:
        if e["kind"] != "track":
            continue
        cur = (volt[e["a"]] - volt[e["b"]]) / max(e["r_ohm"], 1e-5)
        lay = board.layers[e["layer"]]
        seg_out.append({"a": e["pa"], "b": e["pb"], "layer": e["layer"],
                        "width_mm": e["width_mm"], "current_a": abs(cur),
                        "v_a": volt[e["a"]], "v_b": volt[e["b"]],
                        "limit_a": ipc2152_amps(e["width_mm"], lay.copper_mm, lay.inner),
                        "inner": lay.inner, "copper_mm": lay.copper_mm})
    pads_v = {f"{r}.{p}": volt[n] for (r, p), n in g.pad_nodes.items()}
    return {"net": net, "volts": volts, "segments": seg_out, "pads_v": pads_v}


def check_currents(board: Board, supplies: dict, rise_c: float = 10.0,
                   drop_pct: float = 3.0, prefer: str = "auto") -> tuple[list[Recommendation], list[dict]]:
    """supplies: {net: {"source": "U3.2", "volts": 3.3, "loads": {"U8.2": 0.4}}}"""
    out: list[Recommendation] = []
    maps: list[dict] = []
    for net, spec in supplies.items():
        sref, spad = spec["source"].split(".", 1)
        sinks = {tuple(k.split(".", 1)): float(a) for k, a in spec["loads"].items()}
        volts = float(spec.get("volts") or rail_voltage(net) or 3.3)
        dc = net_dc(board, net, (sref, spad), sinks, volts, prefer)
        maps.append(dc)
        hot = [s for s in dc["segments"] if s["current_a"] > s["limit_a"]]
        if hot:
            s = max(hot, key=lambda s: s["current_a"] / s["limit_a"])
            need = width_for_amps(s["current_a"], s["copper_mm"], s["inner"], rise_c)
            mid = ((s["a"][0] + s["b"][0]) / 2, (s["a"][1] + s["b"][1]) / 2)
            out.append(Recommendation(
                id=f"cur-{net.strip('/')}", check="corriente", kind="pista", severity="rojo",
                net=net, x_mm=mid[0], y_mm=mid[1], layer=s["layer"],
                message=(f"Pista más ancha aquí: pasan {_fmt_a(s['current_a'])} y con "
                         f"{s['width_mm']:g} mm se calienta más de {rise_c:g} °C"),
                reason=(f"Por este tramo pasan {_fmt_a(s['current_a'])}; con {s['width_mm']:g} mm "
                        f"de ancho admite {_fmt_a(s['limit_a'])} para subir {rise_c:g} °C. "
                        f"Hace falta al menos {need:.2f} mm, o un relleno de cobre."),
                part={"type": "pista", "value": f"{need:.2f} mm de ancho mínimo",
                      "place": "todo el camino desde la fuente hasta la carga"},
                evidence={"source": "simulación ngspice (punto de operación) e IPC-2152",
                          "current_a": round(s["current_a"], 4), "limit_a": round(s["limit_a"], 4),
                          "width_mm": s["width_mm"], "segments_over": len(hot)}))
        for key, amps in sinks.items():
            vload = dc["pads_v"].get(f"{key[0]}.{key[1]}", volts)
            drop = volts - vload
            if drop / volts * 100 > drop_pct:
                pad = next(p for p in board.pads if (p.ref, p.pad) == key)
                out.append(Recommendation(
                    id=f"drop-{net.strip('/')}-{key[0]}", check="corriente", kind="pista",
                    severity="amarillo", net=net, x_mm=pad.x, y_mm=pad.y, layer=pad.layers[0],
                    message=f"Llegan {vload:.2f} V a {key[0]}: la pista pierde {_fmt_mv(drop)}",
                    reason=(f"Con {_fmt_a(amps)} la resistencia del cobre hace caer "
                            f"{_fmt_mv(drop)} ({drop / volts * 100:.1f} %) entre la fuente y "
                            f"{key[0]}.{key[1]}. Una pista más ancha o un relleno lo reduce."),
                    part={"type": "pista", "value": "más ancha o relleno de cobre"},
                    near={"ref": key[0], "pad": key[1]},
                    evidence={"source": "simulación ngspice (punto de operación)",
                              "v_load": round(vload, 4), "drop_mv": round(drop * 1000, 1)}))
    return out, maps


# ---- descargas electrostáticas -----------------------------------------------

def _exposed_pads(board: Board, edge_mm: float) -> list[Pad]:
    out = []
    for p in board.pads:
        if (not p.net or GND_RE.match(p.net) or EARTH_RE.match(p.net)
                or p.net.startswith("unconnected")):
            continue
        if not (EXPOSED_RE.match(p.ref) or is_connector(board, p.ref)):
            continue
        d = board.edge_distance(p.x, p.y)
        if (d is not None and d > edge_mm and not p.ref.upper().startswith(("J", "USB"))
                and not is_connector(board, p.ref)):
            continue
        out.append(p)
    return out


def _victims(board: Board, g: NetGraph, start) -> list[tuple[Pad, float, list[dict]]]:
    dist, prev = g.shortest(start)
    out = []
    for (ref, pad), node in g.pad_nodes.items():
        if is_ic(board, ref) and node in dist and not is_protector(board, ref):
            pd = next(p for p in board.pads if (p.ref, p.pad) == (ref, pad))
            out.append((pd, dist[node], g.path(prev, node)))
    return out


def check_esd(board: Board, kv: float = 8.0, edge_mm: float = 10.0, hbm_v: float = 2000,
              prefer: str = "auto", segments: int = 8) -> list[Recommendation]:
    out: list[Recommendation] = []
    done: set = set()
    for entry in _exposed_pads(board, edge_mm):
        if (entry.ref, entry.net) in done or POWER_RE.match(entry.net):
            continue
        done.add((entry.ref, entry.net))
        g = build_graph(board, entry.net)
        start = g.pad_nodes[(entry.ref, entry.pad)]
        series_ohm, series_at, victim_net, path_edges = 0.0, None, entry.net, None
        victims = _victims(board, g, start)
        tvs_here = [p for p in board.pads_of(entry.net)
                    if TVS_RE.search(_part_text(board.parts.get(p.ref)))]
        trace = None
        if victims:
            vpad, trace, path_edges = min(victims, key=lambda v: v[1])
        else:
            # una resistencia en serie entre el conector y el integrado (USB 33 Ω)
            dist, prev = g.shortest(start)
            for rp in board.pads_of(entry.net):
                if not _is_res(rp.ref) or g.pad_nodes.get((rp.ref, rp.pad)) not in dist:
                    continue
                other = [p for p in board.pads if p.ref == rp.ref and p.pad != rp.pad]
                rval = parse_value(board.parts[rp.ref].value) if rp.ref in board.parts else None
                if not other or not rval or rval > 1000:
                    continue
                g2 = build_graph(board, other[0].net)
                v2 = _victims(board, g2, g2.pad_nodes[(other[0].ref, other[0].pad)])
                if not v2:
                    continue
                vpad, l2, e2 = min(v2, key=lambda v: v[1])
                l1 = dist[g.pad_nodes[(rp.ref, rp.pad)]]
                series_ohm, series_at, trace = rval, l1, l1 + l2
                victim_net = other[0].net
                path_edges = g.path(prev, g.pad_nodes[(rp.ref, rp.pad)]) + e2
                tvs_here += [p for p in board.pads_of(victim_net)
                             if TVS_RE.search(_part_text(board.parts.get(p.ref)))]
                break
        if trace is None:
            continue
        # condensador junto al pin del integrado (filtro de botón)
        gv = build_graph(board, victim_net)
        dv, _ = gv.shortest(gv.pad_nodes[(vpad.ref, vpad.pad)])
        cap_nf = 0.0
        for cp in board.pads_of(victim_net):
            node = gv.pad_nodes.get((cp.ref, cp.pad))
            if _is_cap(cp.ref) and node in dv and dv[node] <= 8.0:
                val = parse_value(board.parts[cp.ref].value) if cp.ref in board.parts else None
                if val and val < 1e-5:
                    cap_nf = max(cap_nf, val * 1e9)
        poly = g.polyline(path_edges or [], (entry.x, entry.y))
        widest = max((sg.width_mm for sg in board.segs if sg.net == entry.net), default=0.0)
        # el ancho de la pista no basta: un encoder o un cristal también van anchos
        power_line = bool((POWER_LINE_RE.search(leaf(entry.net))
                           and not SIGNAL_NET_RE.search(leaf(entry.net)))
                          or "power" in vpad.pintype)
        vdd = 3.3
        if power_line:
            # la tensión de trabajo de una salida de potencia es la del integrado que la maneja
            rails = [rail_voltage(p.net) for p in board.pads
                     if p.ref == vpad.ref and p.net and p.is_supply_pin]
            vdd = max([r for r in rails if r] or [12.0])
        path = EsdPath(entry.ref, entry.net, vpad.ref, trace, victim_vdd=vdd, victim_hbm_v=hbm_v,
                       series_ohm=series_ohm, series_at_mm=series_at, pin_cap_nf=cap_nf,
                       max_series_ohm=0 if (series_ohm or power_line) else 220,
                       polyline_mm=poly)
        fast = bool(re.search(r"USB|D[PMN+-]$|_D[PN]$|con_d", leaf(entry.net), re.I))
        if power_line:
            tvs = Tvs(name="TVS", vrwm_v=vdd, vbr_v=round(vdd * 1.11, 2), cj_pf=500.0)
        else:
            tvs = Tvs(name="TVS", vrwm_v=5.0 if fast else vdd, vbr_v=6.0 if fast else 5.0,
                      cj_pf=0.5 if fast else 5.0)
        res = analyze_path(path, kv, tvs, segments=segments, prefer=prefer)
        rec = res["recommendation"]
        existing = None
        if tvs_here:
            tp = tvs_here[0]
            dist_e, _ = g.shortest(start)
            tn = g.pad_nodes.get((tp.ref, tp.pad))
            if tn in dist_e:
                pos = dist_e[tn]
            elif series_at is not None:
                gv2 = build_graph(board, victim_net)
                dd, _ = gv2.shortest(gv2.pad_nodes[(vpad.ref, vpad.pad)])
                tn2 = gv2.pad_nodes.get((tp.ref, tp.pad))
                pos = trace - dd.get(tn2, 0.0)
            else:
                pos = None
            if pos is not None:
                near = min(res["sweep"], key=lambda s: abs(s["position_mm"] - pos))
                existing = {"ref": tp.ref, "position_mm": round(pos, 2),
                            "pin_peak_a": round(near["pin_peak_a"], 3), "ok": near["ok"]}
        base = res["without_tvs"]
        evidence = {"source": "simulación ngspice (IEC 61000-4-2, contacto)", "kv": kv,
                    "trace_mm": round(trace, 2), "victim": f"{vpad.ref}.{vpad.pad}",
                    "pin_limit_a": res["victim_limit_a"],
                    "without_tvs_a": round(base["pin_peak_a"], 2),
                    "with_tvs_a": round(rec["pin_peak_a"], 3),
                    "series_ohm_on_board": series_ohm or None, "power_line": power_line,
                    "widest_track_mm": round(widest, 2),
                    "pin_cap_nf_on_board": cap_nf or None, "existing_tvs": existing,
                    "assumed_hbm_v": hbm_v}
        xy = rec["xy_mm"] or (entry.x, entry.y)
        if existing and existing["ok"]:
            continue
        if existing and not existing["ok"]:
            better = rec["pin_peak_a"] < existing["pin_peak_a"] * 0.7
            out.append(Recommendation(
                id=f"esd-{entry.ref}-{entry.net.strip('/')}", check="esd", kind="mover",
                severity="rojo" if better else "amarillo", net=entry.net, x_mm=xy[0], y_mm=xy[1],
                layer=entry.layers[0],
                message=(f"Mover {existing['ref']} aquí: a {kv:g} kV llegan "
                         f"{existing['pin_peak_a']:.1f} A a {vpad.ref}; aquí llegarían "
                         f"{rec['pin_peak_a']:.1f} A"),
                reason=(f"{existing['ref']} está a {existing['position_mm']} mm de {entry.ref}"
                        + (f", después de la resistencia de {series_ohm:g} Ω" if series_at is not None
                           and existing["position_mm"] > series_at else "")
                        + f". Puesto a {rec['position_mm_from_entry']} mm del conector "
                        f"desvía la descarga antes de que entre a la pista. El límite estimado "
                        f"del pin es {res['victim_limit_a']} A."),
                part={"type": "mover", "value": existing["ref"],
                      "place": "entre el pad del conector y la resistencia, con su vía a tierra "
                      "pegada"},
                near={"ref": entry.ref, "pad": entry.pad}, evidence=evidence))
            continue
        if base["ok"]:
            continue
        sev = "rojo" if base["pin_peak_a"] > 2 * res["victim_limit_a"] else "amarillo"
        extra = (f" y {rec['series_resistor_ohm']:g} Ω en serie junto a {vpad.ref}"
                 if rec["series_resistor_ohm"] else "")
        out.append(Recommendation(
            id=f"esd-{entry.ref}-{entry.net.strip('/')}", check="esd", kind="tvs", severity=sev,
            net=entry.net, x_mm=xy[0], y_mm=xy[1], layer=entry.layers[0],
            message=(f"Diodo TVS aquí{extra}: una descarga de {kv:g} kV en {entry.ref} lleva "
                     f"{base['pin_peak_a']:.1f} A al pin de {vpad.ref}"),
            reason=(f"Sin protección llegan {base['pin_peak_a']:.1f} A a {vpad.ref}.{vpad.pad} "
                    f"por {trace:.0f} mm de pista"
                    + (f" (ya cuenta el condensador de {cap_nf:g} nF junto al pin)" if cap_nf else "")
                    + f"; el límite estimado es {res['victim_limit_a']} A. Con el TVS a "
                    f"{rec['position_mm_from_entry']} mm del pad quedan {rec['pin_peak_a']:.2f} A."
                    + (f" Es una salida de potencia, así que no lleva resistencia en serie y el "
                       f"TVS es de {vdd:g} V de trabajo, como su alimentación." if power_line else "")),
            part={"type": "tvs", "value": rec["part"], "place": rec["layout"],
                  "series_resistor_ohm": rec["series_resistor_ohm"],
                  "library": "un TVS de tus bibliotecas"},
            near={"ref": entry.ref, "pad": entry.pad}, evidence=evidence))
    return out


def check_shells(board: Board) -> list[Recommendation]:
    """Carcasas metálicas de piezas que se tocan (conectores, joysticks) sin
    conexión: la descarga salta por dentro de la pieza a la pista más cercana."""
    out, seen = [], set()
    for p in board.pads:
        if p.ref in seen or not EXPOSED_RE.match(p.ref):
            continue
        shell = "shell" in (p.function or "").lower() or "shield" in (p.function or "").lower()
        if shell and (not p.net or p.net.startswith("unconnected")):
            seen.add(p.ref)
            out.append(Recommendation(
                id=f"shell-{p.ref}", check="esd", kind="resistencia", severity="amarillo",
                net="(sin conectar)", x_mm=p.x, y_mm=p.y, layer=p.layers[0],
                message=f"Carcasa de {p.ref} sin conectar: llévala a tierra",
                reason=(f"La carcasa metálica de {p.ref} es lo primero que toca la mano y no "
                        "está conectada a nada; la descarga salta por dentro de la pieza a sus "
                        "pines. Conectada a tierra (directo, o con 1 MΩ en paralelo con 4,7 nF "
                        "si quieres separar la tierra del chasis) la descarga se va por ahí."),
                part={"type": "resistencia", "value": "1 MΩ en paralelo con 4,7 nF, o directo a GND",
                      "place": f"del pad de carcasa de {p.ref} a GND, con pista corta y ancha",
                      "library": "resistencia y condensador de tus bibliotecas"},
                near={"ref": p.ref, "pad": p.pad},
                evidence={"source": "regla de diseño (no simulada)",
                          "pad_function": p.function}))
    return out


# ---- ferrita en módulos de radio (regla) -------------------------------------

def check_rf_supply(board: Board) -> list[Recommendation]:
    out = []
    for ref, part in board.parts.items():
        if not RF_RE.search(_part_text(part)):
            continue
        for pd in board.pads:
            if pd.ref != ref or not pd.net or not POWER_RE.match(pd.net):
                continue
            filt = [p for p in board.pads_of(pd.net)
                    if re.match(r"^(FB|L)\d", p.ref) and p.ref != ref]
            if filt:
                continue
            out.append(Recommendation(
                id=f"rf-{ref}-{pd.net.strip('/')}", check="ferrita", kind="ferrita",
                severity="amarillo", net=pd.net, x_mm=pd.x, y_mm=pd.y, layer=pd.layers[0],
                message=f"Ferrita y 10 µF aquí: {ref} es un módulo de radio y comparte {pd.net}",
                reason=(f"{ref} transmite a pulsos y mete ruido en {pd.net}; el resto del "
                        "circuito lo recibe por la misma pista. Una ferrita en serie y un "
                        "condensador de 10 µF junto al módulo lo separan."),
                part={"type": "ferrita", "value": "600 Ω a 100 MHz, más 10 µF a tierra",
                      "place": f"en serie en {pd.net}, justo antes del pin {pd.pad} de {ref}",
                      "library": "una ferrita 0603 de tus bibliotecas"},
                near={"ref": ref, "pad": pd.pad},
                evidence={"source": "regla de diseño (no simulada)"}))
            break
    return out


# ---- pares de señales --------------------------------------------------------

PAIR_RE = re.compile(r"^(.*?)(_?)(DP|DM|DN|D\+|D-|P|N|\+|-)$", re.I)
PAIR_OF = {"DP": ("DM", "DN"), "D+": ("D-",), "P": ("N",), "+": ("-",)}


def check_pairs(board: Board, tol_mm: float = 0.5) -> list[Recommendation]:
    lengths = defaultdict(float)
    for s in board.segs:
        lengths[s.net] += s.length_mm
    out, seen = [], set()
    for net in lengths:
        m = PAIR_RE.match(net)
        if not m or m.group(3).upper() not in PAIR_OF:
            continue
        for other_suffix in PAIR_OF[m.group(3).upper()]:
            for cand in (m.group(1) + m.group(2) + other_suffix,
                         m.group(1) + m.group(2) + other_suffix.lower()):
                if cand in lengths and (cand, net) not in seen:
                    seen.add((net, cand))
                    diff = lengths[net] - lengths[cand]
                    if abs(diff) < tol_mm:
                        continue
                    seg = next(s for s in board.segs if s.net == (cand if diff > 0 else net))
                    lay = board.layers[seg.layer]
                    ps = abs(diff) * line_params(seg.width_mm, lay)["tpd_ps_per_mm"]
                    out.append(Recommendation(
                        id=f"pair-{net.strip('/')}", check="longitud", kind="pista",
                        severity="info", net=f"{net} / {cand}", x_mm=seg.a[0], y_mm=seg.a[1],
                        layer=seg.layer,
                        message=f"Par desigualado {abs(diff):.2f} mm ({ps:.0f} ps)",
                        reason=(f"{net} mide {lengths[net]:.2f} mm y {cand} {lengths[cand]:.2f} mm. "
                                f"Son {ps:.0f} ps de diferencia: no importa en USB de 12 Mbit/s, "
                                "sí en USB de 480 Mbit/s o en relojes rápidos."),
                        part={"type": "pista", "value": f"alargar la más corta {abs(diff):.2f} mm"},
                        evidence={"source": "geometría y retardo por mm del stackup",
                                  "a_mm": round(lengths[net], 2), "b_mm": round(lengths[cand], 2),
                                  "skew_ps": round(ps, 1)}))
    return out


# ---------------------------------------------------------------------------

CHECKS = ("desacoplo", "corriente", "esd", "ferrita", "longitud")


def review(board: Board, checks: Iterable[str] = CHECKS, loads: dict | None = None,
           supplies: dict | None = None, kv: float = 8.0, hbm_v: float = 2000,
           prefer: str = "auto", progress: Callable[[str], None] | None = None) -> dict:
    """Revisa la placa y devuelve las recomendaciones ordenadas por gravedad."""
    recs: list[Recommendation] = []
    maps: list[dict] = []
    checks = list(checks)
    if "desacoplo" in checks:
        progress and progress("desacoplo")
        recs += check_decoupling(board, loads, prefer=prefer)
    if "corriente" in checks and supplies:
        progress and progress("corriente")
        r, maps = check_currents(board, supplies, prefer=prefer)
        recs += r
    if "esd" in checks:
        progress and progress("esd")
        recs += check_esd(board, kv=kv, hbm_v=hbm_v, prefer=prefer)
        recs += check_shells(board)
    if "ferrita" in checks:
        recs += check_rf_supply(board)
    if "longitud" in checks:
        recs += check_pairs(board)
    recs.sort(key=lambda r: (SEVERITY_ORDER[r.severity], r.check, r.id))
    state = []
    if not board.parts:
        state.append("La placa no tiene huellas todavía, así que no hay nada que revisar.")
    elif not board.segs:
        state.append("La placa aún no tiene pistas. Las nets sin cobre no se revisan; "
                     "las cuentas de caída y de ESD salen cuando estén ruteadas.")
    return {"source": board.source, "board_state": state,
            "recommendations": [r.to_dict() for r in recs],
            "current_maps": maps,
            "counts": {s: sum(1 for r in recs if r.severity == s) for s in SEVERITY_ORDER},
            "assumptions": {
                "esd_kv": kv, "pin_hbm_v": hbm_v,
                "loads": "pico de corriente típico por familia salvo que indiques otro",
                "note": ("Las marcas son recomendaciones. No se coloca ninguna pieza hasta "
                         "que tú, o el copiloto cuando se lo pidas, lo haga.")}}


# ---------------------------------------------------------------------------
# Caminos de programación del microcontrolador (para la tarea del firmware)

# Número de GPIO de cada señal de programación por familia de ESP32.
ESP32_PROGRAMMING = {
    "ESP32":    {"uart_tx": 1, "uart_rx": 3, "boot": 0,
                 "jtag_tdi": 12, "jtag_tck": 13, "jtag_tms": 14, "jtag_tdo": 15},
    "ESP32-S2": {"usb_dm": 19, "usb_dp": 20, "uart_tx": 43, "uart_rx": 44, "boot": 0,
                 "jtag_tck": 39, "jtag_tdo": 40, "jtag_tdi": 41, "jtag_tms": 42},
    "ESP32-S3": {"usb_dm": 19, "usb_dp": 20, "uart_tx": 43, "uart_rx": 44, "boot": 0,
                 "jtag_tck": 39, "jtag_tdo": 40, "jtag_tdi": 41, "jtag_tms": 42},
    "ESP32-C3": {"usb_dm": 18, "usb_dp": 19, "uart_tx": 21, "uart_rx": 20, "boot": 9,
                 "jtag_tms": 4, "jtag_tdi": 5, "jtag_tck": 6, "jtag_tdo": 7},
    "ESP32-C6": {"usb_dm": 12, "usb_dp": 13, "uart_tx": 16, "uart_rx": 17, "boot": 9,
                 "jtag_tms": 4, "jtag_tdi": 5, "jtag_tck": 6, "jtag_tdo": 7},
    # JTAG del H2 sin confirmar en su hoja de datos: se deja fuera
    "ESP32-H2": {"usb_dm": 26, "usb_dp": 27, "uart_tx": 24, "uart_rx": 23, "boot": 9},
}
# Nombres de pin que ya dicen la función, por si el símbolo no usa GPIOn.
_NAMED = [
    ("usb_dm", re.compile(r"^(USB_?)?D[-M]$|^USB_?DN$", re.I)),
    ("usb_dp", re.compile(r"^(USB_?)?D[+P]$|^USB_?DP$", re.I)),
    ("uart_tx", re.compile(r"^U0_?TXD?$|^TXD?0$", re.I)),
    ("uart_rx", re.compile(r"^U0_?RXD?$|^RXD?0$", re.I)),
    ("en", re.compile(r"^(EN|CHIP_?PU|CHIP_?EN)$", re.I)),
    ("jtag_tdi", re.compile(r"^MTDI$", re.I)), ("jtag_tdo", re.compile(r"^MTDO$", re.I)),
    ("jtag_tck", re.compile(r"^MTCK$", re.I)), ("jtag_tms", re.compile(r"^MTMS$", re.I)),
]
_FAMILY_RE = re.compile(r"ESP32[-_]?(S2|S3|C2|C3|C5|C6|C61|H2|P4)?", re.I)
PROGRAM_CONNECTOR_RE = re.compile(r"^(J|P|CN|USB|TP|H)\d", re.I)
METHODS = {
    "usb": ("usb_dm", "usb_dp"),
    "uart": ("uart_tx", "uart_rx"),
    "jtag": ("jtag_tdi", "jtag_tdo", "jtag_tck", "jtag_tms"),
}


def esp32_family(text: str) -> str | None:
    m = _FAMILY_RE.search(text or "")
    if not m:
        return None
    fam = "ESP32" + (f"-{m.group(1).upper()}" if m.group(1) else "")
    return fam if fam in ESP32_PROGRAMMING else None


def _signals_of(pad: Pad, table: dict[str, int]) -> list[str]:
    out = []
    gpio_to_sig = {}
    for sig, num in table.items():
        gpio_to_sig.setdefault(num, []).append(sig)
    for token in re.split(r"[/,| ]+", pad.function or ""):
        m = re.match(r"^(?:GPIO|IO)(\d+)$", token, re.I)
        if m:
            out += gpio_to_sig.get(int(m.group(1)), [])
        for sig, rx in _NAMED:
            if rx.match(token):
                out.append(sig)
    return sorted(set(out))


def _route_mm(board: Board, net: str, a: tuple[str, str], b: tuple[str, str]) -> float | None:
    g = build_graph(board, net)
    src, dst = g.pad_nodes.get(a), g.pad_nodes.get(b)
    if src is None or dst is None:
        return None
    dist, _ = g.shortest(src)
    return round(dist[dst], 2) if dst in dist else None


def _reach(board: Board, pad: Pad) -> list[dict]:
    """Conectores (o botones, para arranque y EN) a los que llega un pin:
    por la misma net o pasando por una resistencia en serie."""
    out = []

    def collect(net, start, through, extra_mm):
        for q in board.pads_of(net):
            if q.ref == through or (q.ref, q.pad) == start:
                continue
            kind = ("conector" if is_connector(board, q.ref)
                    or PROGRAM_CONNECTOR_RE.match(q.ref) and not q.ref.upper().startswith("H") else
                    "botón" if re.match(r"^(SW|BTN|S)\d", q.ref, re.I) else None)
            if kind is None:
                continue
            length = _route_mm(board, net, start, (q.ref, q.pad))
            out.append({"ref": q.ref, "pad": q.pad, "kind": kind, "net": net,
                        "function": q.function, "through": through,
                        "length_mm": None if length is None else round(length + extra_mm, 2),
                        "routed": length is not None})

    collect(pad.net, (pad.ref, pad.pad), None, 0.0)
    for r in board.pads_of(pad.net):
        if not _is_res(r.ref) or r.ref == pad.ref:
            continue
        value = parse_value(board.parts[r.ref].value) if r.ref in board.parts else None
        if value is not None and value > 1000:
            continue                 # una resistencia de polarización no es un camino
        first = _route_mm(board, pad.net, (pad.ref, pad.pad), (r.ref, r.pad)) or 0.0
        for other in board.pads:
            if other.ref == r.ref and other.pad != r.pad and other.net and other.net != pad.net:
                collect(other.net, (other.ref, other.pad), r.ref, first)
    return out


# STM32: el cargador de fábrica y la depuración van en pines fijos en casi
# toda la línea (AN2606 da el detalle de cada familia).
STM32_PINS = {"PA13": "swdio", "PA14": "swclk", "PA9": "uart_tx", "PA10": "uart_rx",
              "PA11": "usb_dm", "PA12": "usb_dp", "NRST": "nrst", "BOOT0": "boot0"}
_STM32_NET = [
    ("swdio", re.compile(r"SWDIO|SWD_?IO", re.I)), ("swclk", re.compile(r"SWCLK|SWD_?CLK", re.I)),
    ("nrst", re.compile(r"^/?N_?RST$|^/?NRESET$|^/?RESET_?N$", re.I)),
    ("boot0", re.compile(r"BOOT0", re.I)),
]
_STM32_RE = re.compile(r"STM32([A-Z]{1,2}\d)", re.I)
STM32_METHODS = {
    "swd": ("swdio", "swclk"),
    "uart": ("uart_tx", "uart_rx"),
    "usb": ("usb_dm", "usb_dp"),
}


def stm32_family(text: str) -> str | None:
    m = _STM32_RE.search(text or "")
    return f"STM32{m.group(1).upper()}" if m else None


def _stm32_signals(pad: Pad) -> list[str]:
    """Por la función del pin (PA13, PG10-NRST, PB8-BOOT0) y, si el símbolo
    no la da, por el nombre de la net (SWDIO, NRST, BOOT0)."""
    out = []
    for token in re.split(r"[-/,| ]+", pad.function or ""):
        sig = STM32_PINS.get(token.upper())
        if sig:
            out.append(sig)
    if not out:
        for sig, rx in _STM32_NET:
            if rx.search(pad.net):
                out.append(sig)
    return sorted(set(out))


def _methods(pins: dict, table: dict[str, tuple[str, ...]]) -> dict:
    methods = {}
    for method, sigs in table.items():
        have = [s for s in sigs if pins.get(s)]
        if not have:
            continue
        wired = all(any(r["kind"] == "conector" for p in pins[s] for r in p["reaches"])
                    for s in sigs if s in pins)
        methods[method] = {"signals": {s: pins.get(s, []) for s in sigs},
                           "missing_signals": [s for s in sigs if not pins.get(s)],
                           "to_connector": wired and len(have) == len(sigs)}
    return methods


def programming_paths(board: Board) -> list[dict]:
    """Por cada ESP32 de la placa: qué pines de programación tiene (USB, UART
    con arranque y EN, JTAG), a qué net van y si llegan a un conector, con la
    longitud de cobre. Es lo que la tarea del firmware necesita para decidir
    si se puede subir el código por la placa terminada; aquí no se decide."""
    out = []
    for ref, part in sorted(board.parts.items()):
        fam = esp32_family(f"{part.value} {part.footprint}")
        if not fam:
            st = stm32_family(f"{part.value} {part.footprint}")
            if st:
                out.append(_stm32_paths(board, ref, part, st))
            continue
        table = ESP32_PROGRAMMING[fam]
        module = bool(re.search(r"WROOM|WROVER|MINI|MODULE|MOD", f"{part.value} {part.footprint}", re.I))
        pins: dict[str, list[dict]] = defaultdict(list)
        for pad in board.pads:
            if pad.ref != ref or not pad.net:
                continue
            for sig in _signals_of(pad, table):
                pins[sig].append({"pin": f"{ref}.{pad.pad}", "function": pad.function,
                                  "net": pad.net, "reaches": _reach(board, pad)})
        methods = _methods(pins, METHODS)
        if "uart" in methods:
            methods["uart"]["boot"] = pins.get("boot", [])
            methods["uart"]["en"] = pins.get("en", [])
        out.append({"ref": ref, "value": part.value, "family": fam, "module": module,
                    "methods": methods,
                    "note": ("Datos de cableado de la placa. Si el firmware se puede subir "
                             "lo decide la tarea del firmware con estas nets.")})
    return out


def _stm32_paths(board: Board, ref: str, part, fam: str) -> dict:
    pins: dict[str, list[dict]] = defaultdict(list)
    for pad in board.pads:
        if pad.ref != ref or not pad.net:
            continue
        for sig in _stm32_signals(pad):
            pins[sig].append({"pin": f"{ref}.{pad.pad}", "function": pad.function,
                              "net": pad.net, "reaches": _reach(board, pad)})
    methods = _methods(pins, STM32_METHODS)
    for method in methods:
        methods[method]["nrst"] = pins.get("nrst", [])
        if method in ("uart", "usb"):
            methods[method]["boot0"] = pins.get("boot0", [])
    for method in ("uart", "usb"):
        if method in methods and not pins.get("boot0"):
            methods[method]["missing_signals"].append("boot0")
            methods[method]["to_connector"] = False
    return {"ref": ref, "value": part.value, "family": fam, "module": False,
            "methods": methods,
            "note": ("Datos de cableado de la placa. El cargador por UART (PA9/PA10) y por "
                     "USB (PA11/PA12) necesita BOOT0 en alto al arrancar, y no todas las "
                     "familias de STM32 lo tienen en esos pines: lo confirma la nota AN2606. "
                     "Si un pin del cargador se usa para otra cosa en la placa, sale aquí con "
                     "su net. Si el firmware se puede subir lo decide la tarea del firmware.")}
