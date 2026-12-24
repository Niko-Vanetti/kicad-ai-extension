"""Reglas de layout por pieza: de dónde salen, cómo se guardan y cómo se comprueban.

Hay dos orígenes:

- **La huella y la guía del fabricante.** Muchas huellas de KiCad traen dibujada, desde el
  plano del fabricante, la línea «PCB Edge» de un conector o la zona libre de una antena.
- **El datasheet.** La IA lo lee y guarda cada requisito con su cita y su página en
  <placa>.layout.json. Si hay PDF, se comprueba que la cita esté de verdad en esa página.

Cada regla es de colocación (borde, cerca, lejos, misma cara) o de ruteo (ancho, largo,
vías, capa, vías térmicas). Lo que el datasheet no cuantifica se dice; no se inventa.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..sim.board import Board, _kid, _kids, _net_of, _num, _rot

PLACEMENT = {"near", "far", "same_side", "edge"}
ROUTING = {"min_width", "clearance", "max_length", "max_vias", "layer", "thermal_vias"}
NUMBER = {"near": "max_mm", "far": "min_mm", "min_width": "min_mm", "clearance": "min_mm",
          "max_length": "max_mm", "max_vias": "max", "thermal_vias": "min"}
EDGE_TOL_MM = 0.5     # criterio propio: tolerancia al comparar con el borde dibujado
ANTENNA_TOL_MM = 1.0  # criterio propio: Espressif pide «lo más cerca posible», sin número

AIM_MM = 0.5          # criterio propio: descentrado mínimo para saber hacia dónde mira la boca
BLOCKED_MM = 2.0      # criterio propio: a partir de aquí la placa estorba al enchufe

ESPRESSIF = ("Espressif, ESP32-S3 Hardware Design Guidelines, PCB Layout Design: «the module "
             "should not be placed in the center of the board»; la antena va fuera de la placa "
             "o con su punto de alimentación lo más cerca posible del borde")
ESPRESSIF_EPAD = ("Espressif, ESP32-S3 Hardware Design Guidelines, Four-Layer PCB Design: "
                  "«at least nine ground vias»")
USB_RE = re.compile(r"USB[_-]?(C|A|B|Micro|Mini|3)|TYPE-?C", re.I)


@dataclass
class Finding:
    id: str
    ref: str
    stage: str              # colocacion | ruteo
    ok: bool | None         # None = no se pudo comprobar
    title: str
    measured: str
    limit: str
    source: str
    verified: bool = True   # la cita se encontró en el PDF, o viene de la huella
    severity: str = "senal"
    x: float = 0.0
    y: float = 0.0
    layer: str = "F.Cu"
    nets: list[str] = field(default_factory=list)
    suggestion: dict | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------ guardar y leer

def rules_path(board_path: str | Path) -> Path:
    return Path(board_path).with_suffix(".layout.json")


def load_rules(board_path: str | Path | None) -> list[dict]:
    if not board_path or not rules_path(board_path).is_file():
        return []
    return json.loads(rules_path(board_path).read_text(encoding="utf-8")).get("rules", [])


def rules_of(board: Board, board_path: str | Path | None = None) -> list[dict]:
    """Las guardadas para esta placa y las que traen sus piezas; si coinciden, manda la guardada."""
    from ..parts.board import rules_for
    saved = load_rules(board_path or board.source)
    known = {(r["ref"], r["kind"], r.get("to", "")) for r in saved}
    return saved + [r for r in rules_for(board) if (r["ref"], r["kind"], r.get("to", "")) not in known]


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9µμωΩ±.]+", "", text.lower()).replace("μ", "µ")


def quote_in_pdf(pdf: str, page: int, quote: str) -> bool:
    from ..components.datasheet import read_pdf_text
    pages = read_pdf_text(pdf, page, page)["pages"]
    return bool(pages) and _squash(quote) in _squash(pages[0]["text"])


def check_rule(rule: dict) -> dict:
    """Valida una regla y comprueba su cita. Lanza ValueError si le falta algo."""
    kind = rule.get("kind")
    if kind not in PLACEMENT | ROUTING:
        raise ValueError(f"Tipo de regla desconocido: {kind}")
    if not rule.get("ref"):
        raise ValueError("Falta «ref»: a qué pieza pertenece la regla.")
    if kind in ("near", "far", "same_side") and not rule.get("to"):
        raise ValueError(f"«{kind}» necesita «to»: la otra pieza.")
    if kind in ROUTING - {"thermal_vias"} and not rule.get("nets"):
        raise ValueError(f"«{kind}» necesita «nets».")
    if kind == "layer" and not rule.get("layers"):
        raise ValueError("«layer» necesita «layers».")
    if kind == "thermal_vias" and not rule.get("pad"):
        raise ValueError("«thermal_vias» necesita «pad».")
    out = {k: v for k, v in rule.items() if k != "verified"}
    if kind in NUMBER:
        value = rule.get("value")
        if value is None and kind == "near":   # «as close as possible»: se mide, no se juzga
            out.pop("value", None)
        elif value is None:
            raise ValueError(f"«{kind}» necesita «value». Si el datasheet no da un número, no "
                             "guardes la regla: díselo a la persona como recomendación.")
        else:
            out["value"] = float(value)
            if out["value"] < 0:
                raise ValueError("«value» no puede ser negativo.")
    src = rule.get("source") or {}
    if not src.get("document") or not src.get("quote"):
        raise ValueError("Cada regla necesita su fuente: «document» y la cita literal «quote».")
    out["verified"] = False
    if src.get("pdf") and src.get("page"):
        if not quote_in_pdf(src["pdf"], int(src["page"]), src["quote"]):
            raise ValueError(f"La cita no está en la página {src['page']} de {src['document']}: "
                             f"«{src['quote'][:80]}». Vuelve a leerla; no la guardo.")
        out["verified"] = True
    return out


def _key(rule: dict) -> tuple:
    return (rule["ref"], rule["kind"], rule.get("to", ""), str(rule.get("to_pad", "")),
            str(rule.get("pad", "")), tuple(rule.get("nets") or ()))


def save_rules(board_path: str | Path, rules: list[dict], remove: list[dict] | None = None) -> dict:
    checked = [check_rule(r) for r in rules]
    kept = {_key(r): r for r in load_rules(board_path)}
    for r in remove or []:
        kept.pop(_key(r), None)
    kept.update((_key(r), r) for r in checked)
    path = rules_path(board_path)
    path.write_text(json.dumps({"version": 1, "rules": list(kept.values())}, ensure_ascii=False,
                               indent=2) + "\n", encoding="utf-8")
    return {"path": str(path), "saved": len(checked), "total": len(kept),
            "without_pdf_check": [f"{r['ref']} {r['kind']}" for r in checked if not r["verified"]]}


# ------------------------------------------------------------------ geometría

class Shape:
    """Una huella colocada: pads, cuerpo, borde de placa y zona de antena, en mm de placa."""

    def __init__(self, node, ref: str, lib: str, pads: list[dict]):
        at = _kid(node, "at")
        self.ref, self.lib, self.pads = ref, lib, pads
        self.x, self.y, self.angle = _num(at), _num(at, 2), _num(at, 3)
        self.layer = (_kid(node, "layer") or ["", "F.Cu"])[1]
        self.body = self._outline(node)
        self.courtyard = self._drawn(node, (".CrtYd", ".Courtyard")) or self.body
        self.edge = self._edge_line(node)
        self.keepout = self._keepout(node)

    def place(self, x: float, y: float) -> tuple[float, float]:
        dx, dy = _rot(x, y, self.angle)
        return self.x + dx, self.y + dy

    def _outline(self, node) -> list[tuple[float, float]]:
        """Contorno del cuerpo. Las huellas de EasyEDA traen en Fab solo la marca del pin 1 y
        otras no traen nada: ahí vale la serigrafía junto con los pads."""
        at_pads = [(p["x"], p["y"]) for p in self.pads]
        fab = self._drawn(node, (".Fab",))
        if fab and not (at_pads and max(_size(fab)) < max(_size(at_pads)) / 2):
            return fab
        return self._drawn(node, (".SilkS",)) + at_pads or [(self.x, self.y)]

    def _drawn(self, node, suffixes) -> list[tuple[float, float]]:
        pts = []
        for kind in ("fp_line", "fp_rect", "fp_poly", "fp_arc", "fp_circle"):
            for g in _kids(node, kind):
                if not str((_kid(g, "layer") or ["", ""])[1]).endswith(suffixes):
                    continue
                if kind == "fp_circle":
                    c, e = _kid(g, "center"), _kid(g, "end")
                    r = math.hypot(_num(e) - _num(c), _num(e, 2) - _num(c, 2))
                    local = [(_num(c) + sx * r, _num(c, 2) + sy * r)
                             for sx, sy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
                elif kind == "fp_poly":
                    local = [(_num(q), _num(q, 2)) for q in _kids(_kid(g, "pts") or [""], "xy")]
                else:
                    s, e = _kid(g, "start"), _kid(g, "end")
                    local = [(_num(s), _num(s, 2)), (_num(e), _num(e, 2))]
                    if kind == "fp_rect":
                        local += [(_num(s), _num(e, 2)), (_num(e), _num(s, 2))]
                pts += [self.place(*p) for p in local]
        return pts

    def _edge_line(self, node):
        """La línea «PCB Edge» que el fabricante dibuja en su plano recomendado."""
        text = next((t for t in _kids(node, "fp_text")
                     if len(t) > 2 and re.search(r"PCB\s*edge", str(t[2]), re.I)), None)
        if text is None:
            return None
        layer, at = (_kid(text, "layer") or ["", ""])[1], _kid(text, "at")
        tx, ty = _num(at), _num(at, 2)
        best = None
        for g in _kids(node, "fp_line"):
            if (_kid(g, "layer") or ["", ""])[1] != layer:
                continue
            s, e = _kid(g, "start"), _kid(g, "end")
            a, b = (_num(s), _num(s, 2)), (_num(e), _num(e, 2))
            size = math.hypot(b[0] - a[0], b[1] - a[1])
            if size < 1:
                continue
            off = abs((b[0] - a[0]) * (a[1] - ty) - (a[0] - tx) * (b[1] - a[1])) / size
            if off < 3 and (best is None or (off, -size) < best[0]):
                best = ((off, -size), a, b)
        return (self.place(*best[1]), self.place(*best[2])) if best else None

    def _keepout(self, node):
        """Zona sin cobre de la antena. KiCad guarda las zonas en coordenadas de placa."""
        for z in _kids(node, "zone"):
            keep = _kid(z, "keepout")
            pour = keep and _kid(keep, "copperpour")
            if pour and pour[1] == "not_allowed":
                poly = _kid(_kid(z, "polygon") or [""], "pts")
                pts = [(_num(q), _num(q, 2)) for q in _kids(poly or [""], "xy")]
                if len(pts) > 2:
                    return pts
        return None

    def axis_to(self, target: tuple[float, float]) -> tuple[float, float]:
        """Eje de la huella (de los cuatro) que más apunta de los pads hacia target."""
        cx, cy = _centre([(p["x"], p["y"]) for p in self.pads] or [(self.x, self.y)])
        axes = [_rot(ax, ay, self.angle) for ax, ay in ((1, 0), (-1, 0), (0, 1), (0, -1))]
        return max(axes, key=lambda u: u[0] * (target[0] - cx) + u[1] * (target[1] - cy))

    def front(self, u) -> tuple[float, float]:
        """Centro de la cara del cuerpo que mira hacia u."""
        far = max(p[0] * u[0] + p[1] * u[1] for p in self.body)
        side = [-p[0] * u[1] + p[1] * u[0] for p in self.body]
        mid = (min(side) + max(side)) / 2
        return u[0] * far - u[1] * mid, u[1] * far + u[0] * mid


def _box(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _size(pts):
    x0, y0, x1, y1 = _box(pts)
    return x1 - x0, y1 - y0


def _centre(pts):
    x0, y0, x1, y1 = _box(pts)
    return (x0 + x1) / 2, (y0 + y1) / 2


def _hits(board: Board, p, u) -> list[float]:
    """Distancias desde p hasta el contorno de la placa en la dirección u."""
    out = []
    for a, b in board.edges:
        ex, ey = b[0] - a[0], b[1] - a[1]
        den = u[0] * ey - u[1] * ex
        if abs(den) < 1e-9:
            continue
        ax, ay = a[0] - p[0], a[1] - p[1]
        # Un extremo sobre el rayo cuenta siempre del mismo lado. Así un vértice se cuenta una
        # vez aunque los dos tramos que se unen en él estén dibujados en sentidos opuestos.
        side_a = ax * u[1] - ay * u[0]
        side_b = (b[0] - p[0]) * u[1] - (b[1] - p[1]) * u[0]
        if (side_a > 1e-9) != (side_b > 1e-9):
            out.append((ax * ey - ay * ex) / den)
    return sorted(out)


def edge_offset(board: Board, p, u) -> tuple[float | None, bool]:
    """(cuánto le falta a p para llegar al borde yendo hacia u, hay un hueco delante).

    Negativo = p sobresale. None = no se ve el contorno en esa dirección."""
    hits = _hits(board, p, u)
    ahead = [t for t in hits if t > 1e-6]
    behind = [-t for t in hits if t <= 1e-6]
    if len(ahead) % 2:                        # dentro de la placa
        return ahead[0], len(ahead) > 1
    if ahead:                                 # en un hueco interior
        return ahead[-1], True
    return (-behind[-1] if len(behind) else None), False


def shapes(board: Board) -> dict[str, Shape]:
    from ..audit import _Raw
    if board.tree is None:
        return {}
    raw = _Raw(board)
    pads = raw.by_ref()
    return {ref: Shape(node, ref, raw.footprints[ref].lib_id, pads.get(ref, []))
            for ref, node in raw.nodes.items()}


def _suggest_edge(board: Board, all_shapes: dict[str, Shape], s: Shape, p, u) -> dict | None:
    """Sitio libre más cercano en un borde recto, con el frente p mirando hacia afuera."""
    others = [_box(o.courtyard) for r, o in all_shapes.items()
              if r != s.ref and o.courtyard and o.layer == s.layer]
    if not board.outline:
        return None
    x0, x1, y0, y1 = board.outline
    best = None
    for (nx, ny), (ax, ay), size in (((0, -1), (x0, y0), x1 - x0), ((0, 1), (x0, y1), x1 - x0),
                                     ((-1, 0), (x0, y0), y1 - y0), ((1, 0), (x1, y0), y1 - y0)):
        turn = math.degrees(math.atan2(u[0] * ny - u[1] * nx, u[0] * nx + u[1] * ny))
        turn = round(turn / 90) * 90          # la placa tiene Y hacia abajo
        c, sn = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        spin = lambda q: (s.x + (q[0] - s.x) * c - (q[1] - s.y) * sn,
                          s.y + (q[0] - s.x) * sn + (q[1] - s.y) * c)
        fx, fy = spin(p)
        yard = _box([spin(q) for q in s.courtyard])
        for k in range(int(size) + 1):
            tx, ty = (ax + k, ay) if ny else (ax, ay + k)
            dx, dy = tx - fx, ty - fy
            box = (yard[0] + dx, yard[1] + dy, yard[2] + dx, yard[3] + dy)
            along = (box[0] >= x0 and box[2] <= x1) if ny else (box[1] >= y0 and box[3] <= y1)
            if not along or any(box[0] < o[2] and o[0] < box[2] and box[1] < o[3]
                                and o[1] < box[3] for o in others):
                continue
            # el contorno real puede no ser un rectángulo
            off, _ = edge_offset(board, (tx - nx * 0.05, ty - ny * 0.05), (nx, ny))
            if off is None or abs(off - 0.05) > 0.02:
                continue
            cost = math.hypot(dx, dy) + (5 if turn else 0)
            if best is None or cost < best[0]:
                best = (cost, {"x_mm": round(s.x + dx, 2), "y_mm": round(s.y + dy, 2),
                               "rotation_deg": round((s.angle - turn) % 360, 1),
                               "turns": bool(turn)})
    return best[1] if best else None


# ------------------------------------------------------------------ reglas de la huella

def _from_footprints(board: Board, found: dict[str, Shape]) -> list[Finding]:
    out = []
    for ref, s in found.items():
        value = board.parts[ref].value if ref in board.parts else ""
        name = f"{s.lib} {value}"
        if s.edge or (USB_RE.search(s.lib) and "vertical" not in s.lib.lower() and s.pads
                      and re.search(r"connector|usb", s.lib, re.I) and re.match(r"J|P|CN|USB|X", ref)):
            aimed = True
            if s.edge:
                p = ((s.edge[0][0] + s.edge[1][0]) / 2, (s.edge[0][1] + s.edge[1][1]) / 2)
                u = s.axis_to(p)
                source = f"Línea «PCB Edge» de la huella {s.lib}, del plano del fabricante"
                limit = "la línea «PCB Edge» coincide con el borde"
            else:
                named = [q for q in s.pads if q["pad"] != ""] or s.pads
                small = min(q["w"] * q["h"] for q in named)
                contacts = [q for q in named if q["w"] * q["h"] <= 2 * small]
                cx, cy = _centre([(q["x"], q["y"]) for q in contacts])
                bx, by = _centre(s.body)
                axes = [_rot(ax, ay, s.angle) for ax, ay in ((1, 0), (-1, 0), (0, 1), (0, -1))]
                u = max(axes, key=lambda a: a[0] * (bx - cx) + a[1] * (by - cy))
                # Contactos centrados: enchufe vertical, o huella que no dice dónde está la boca.
                aimed = u[0] * (bx - cx) + u[1] * (by - cy) >= AIM_MM
                p = s.front(u)
                source = ("El enchufe tiene que poder entrar. La huella no marca el borde: "
                          "confírmalo con el plano del conector")
                limit = "la boca llega al borde de la placa"
            off, hollow = edge_offset(board, p, u)
            if s.edge:
                # Los conectores embutidos llevan un recorte en el centro de esa línea: ahí el
                # borde de la placa se ve en los extremos.
                seen = [(off, hollow), *(edge_offset(board, q, u) for q in s.edge)]
                off, hollow = min((o for o in seen if o[0] is not None),
                                  key=lambda o: (o[1], abs(o[0])), default=(None, False))
            if not aimed:
                ok, measured = None, "la huella no deja claro hacia dónde mira la boca"
            elif off is None:
                ok, measured = None, "no se ve el contorno de la placa"
            else:
                ok = not hollow and (abs(off) <= EDGE_TOL_MM if s.edge else off <= EDGE_TOL_MM)
                measured = ("la boca da a un hueco interior" if hollow else
                            f"a {off:.1f} mm del borde, hacia adentro" if off > EDGE_TOL_MM else
                            f"sobresale {-off:.1f} mm" if off < -EDGE_TOL_MM else "en el borde")
            out.append(Finding(
                f"ds-borde-{ref}", ref, "colocacion", ok, "Conector fuera del borde de la placa",
                f"{ref}: {measured}", limit, source,
                severity="error" if hollow or (off or 0) > BLOCKED_MM else "senal", x=s.x, y=s.y, layer=s.layer,
                suggestion=_suggest_edge(board, found, s, p, u) if ok is False else None))
        if s.keepout and re.search(r"ESP32|ESP8266|ESP-\d", name, re.I) and s.pads:
            u = s.axis_to(_centre(s.keepout))
            p = s.front(u)
            off, hollow = edge_offset(board, p, u)
            ok = None if off is None else off <= ANTENNA_TOL_MM and not hollow
            measured = ("no se ve el contorno de la placa" if off is None else
                        "la antena está sobre un hueco dentro de la placa" if hollow else
                        f"el extremo de la antena queda a {off:.1f} mm del borde"
                        if off > 0.05 else f"la antena sobresale {-off:.1f} mm" if off < -0.05
                        else "la antena está en el borde")
            out.append(Finding(
                f"ds-antena-{ref}", ref, "colocacion", ok, "Antena del módulo lejos del borde",
                f"{ref}: {measured}", "antena en el borde o fuera de la placa", ESPRESSIF,
                x=p[0], y=p[1], layer=s.layer,
                suggestion=_suggest_edge(board, found, s, p, u) if ok is False else None))
        elif re.search(r"ESP32|ESP8266|ESP-\d", name, re.I) and s.pads and not re.search(
                r"QFN|LGA|\dU(E)?\b", s.lib, re.I) and re.match(r"U|MOD|M|A", ref):
            out.append(Finding(
                f"ds-antena-{ref}", ref, "colocacion", None, "Antena sin comprobar",
                f"{ref}: la huella no marca dónde está la antena; compruébalo a mano",
                "antena en el borde o fuera de la placa", ESPRESSIF, x=s.x, y=s.y, layer=s.layer))
        if re.search(r"ESP32-?S3", name, re.I) and re.search(r"QFN", s.lib, re.I) and s.pads:
            big = max(s.pads, key=lambda q: q["w"] * q["h"])
            out.append(_thermal(board, s, big["pad"], 9, f"ds-epad-{ref}", ESPRESSIF_EPAD, True))
    return out


# ------------------------------------------------------------------ reglas guardadas

def _thermal(board: Board, s: Shape, pad: str, need: float, fid: str, source: str,
             verified: bool) -> Finding:
    wanted = str(pad).split(",")                # varios pads de la misma red cuentan juntos
    same = [q for q in s.pads if str(q["pad"]) in wanted]
    if not same:
        return Finding(fid, s.ref, "ruteo", None, "Vías térmicas", f"{s.ref} no tiene el pad {pad}",
                       f"≥ {need:g} vías", source, verified, x=s.x, y=s.y, layer=s.layer)
    big = max(same, key=lambda q: q["w"] * q["h"])

    faces = [max((q for q in same if str(q["pad"]) == n), key=lambda q: q["w"] * q["h"])
             for n in dict.fromkeys(str(q["pad"]) for q in same)]

    def inside(x, y):
        # El giro propio del pad no se guarda aparte: valen las dos orientaciones.
        return any(abs(dx) <= w / 2 and abs(dy) <= h / 2 for f in faces
                   for dx, dy in [_rot(x - f["x"], y - f["y"], -s.angle)]
                   for w, h in ((f["w"], f["h"]), (f["h"], f["w"])))
    n = sum(1 for v in board.vias if v.net == big["net"] and inside(v.x, v.y))
    n += sum(1 for q in s.pads if q["drill"] and q["net"] == big["net"] and inside(q["x"], q["y"]))
    return Finding(fid, s.ref, "ruteo", n >= need, "Faltan vías térmicas",
                   f"{s.ref}.{pad}: {n} vías", f"≥ {need:g} vías", source, verified,
                   x=big["x"], y=big["y"], layer=s.layer, nets=[big["net"]])


def _copper(board: Board, nets: set[str], layers: list[str]) -> tuple[float | None, list[str]]:
    """Área de zona rellena de esas redes. None si hay zona pero está sin rellenar."""
    total, seen, outlined = 0.0, [], False
    names = {n[1]: n[2] for n in _kids(board.tree or [], "net") if len(n) > 2}
    for zone in _kids(board.tree or [], "zone"):
        if (_net_of(zone, names) or (_kid(zone, "net_name") or ["", ""])[1]) not in nets:
            continue
        outlined = True
        for fill in _kids(zone, "filled_polygon"):
            layer = (_kid(fill, "layer") or ["", ""])[1]
            if layers and layer not in layers:
                continue
            pts = [(_num(q), _num(q, 2)) for q in _kids(_kid(fill, "pts") or [""], "xy")]
            total += abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2
            seen.append(layer)
    return (None if outlined and not seen else total), sorted(set(seen))


def _saved(board: Board, found: dict[str, Shape], rule: dict, i: int) -> Finding:
    kind, ref, s = rule["kind"], rule["ref"], found.get(rule["ref"])
    src = rule["source"]
    source = src["document"] + (f", pág. {src['page']}" if src.get("page") else "") + \
        f": «{src['quote']}»" + (" (valor contado en la figura)" if src.get("figure") else "")
    stage = "colocacion" if kind in PLACEMENT else "ruteo"
    value = rule.get("value", 0.0)
    fid = "ds-" + re.sub(r"[^\w+-]+", "_", "-".join(
        [kind, ref, str(rule.get("to", "")), str(rule.get("to_pad", "")), str(rule.get("pad", "")),
         *map(str, rule.get("nets") or [])])).strip("-")

    def result(ok, title, measured, limit, x=None, y=None, nets=(), suggestion=None):
        return Finding(fid, ref, stage, ok, title, measured, limit, source,
                       bool(rule.get("verified")), x=s.x if x is None and s else x or 0.0,
                       y=s.y if y is None and s else y or 0.0, layer=s.layer if s else "F.Cu",
                       nets=list(nets), suggestion=suggestion)

    if s is None:
        return result(None, "Pieza que no está en la placa", f"No encuentro {ref}", "")
    if kind == "note":
        return result(None, "Lo pide el datasheet y se mira a mano", rule["text"], "")
    if kind == "external":
        return result(False, "Falta una pieza que pide el datasheet", f"{ref}: no hay {rule['need']} entre "
                      + " y ".join(rule["nets"]), rule["need"], nets=rule["nets"])
    if kind == "copper":
        area, layers = _copper(board, set(rule["nets"]), rule.get("layers") or [])
        if area is None:
            return result(None, "Cobre sin rellenar", f"{', '.join(rule['nets'])}: rellena las zonas (B) para medirlo",
                          f"≥ {value:g} mm²", nets=rule["nets"])
        return result(area >= value, "Poco cobre para el calor", f"{', '.join(rule['nets'])}: {area:.0f} mm² en "
                      + (", ".join(layers) or "ninguna capa"), f"≥ {value:g} mm²", nets=rule["nets"])
    if kind == "thermal_vias":
        return _thermal(board, s, str(rule["pad"]), value, fid, source, bool(rule.get("verified")))
    if kind == "edge":
        def gap(a):
            off = edge_offset(board, s.front(a), a)[0]
            return 1e9 if off is None else off
        u = min(((1, 0), (-1, 0), (0, 1), (0, -1)), key=gap)
        p = s.front(u)
        off, hollow = edge_offset(board, p, u)
        limit = float(rule.get("value", EDGE_TOL_MM))
        ok = None if off is None else off <= limit and not hollow
        return result(ok, "Pieza lejos del borde",
                      f"{ref}: a {off:.1f} mm del borde" if off is not None else "sin contorno",
                      f"≤ {limit:g} mm", suggestion=_suggest_edge(board, found, s, p, u)
                      if ok is False else None)
    if kind in ("near", "far", "same_side"):
        o = found.get(rule["to"])
        if o is None:
            return result(None, "Pieza que no está en la placa", f"No encuentro {rule['to']}", "")
        if kind == "same_side":
            return result(s.layer == o.layer, "Pieza en la otra cara",
                          f"{ref} en {s.layer}, {o.ref} en {o.layer}", f"misma cara que {o.ref}")
        targets = [q for q in o.pads if not rule.get("to_pad") or str(q["pad"]) == str(rule["to_pad"])]
        if not targets or not s.pads:
            return result(None, "Pin que no existe", f"{o.ref} no tiene el pad {rule.get('to_pad')}", "")
        pairs = [(a, b) for a in s.pads for b in targets]
        shared = [(a, b) for a, b in pairs if a["net"] and a["net"] == b["net"]]
        d, a, b = min(((math.hypot(a["x"] - b["x"], a["y"] - b["y"]), a, b)
                       for a, b in (shared if kind == "near" and shared else pairs)),
                      key=lambda t: t[0])
        where = f"{o.ref}.{b['pad']}"
        if kind == "near" and "value" not in rule:
            return result(None, "Pieza que va lo más cerca posible", f"{ref} a {d:.1f} mm de {where}",
                          "lo más cerca posible; el datasheet no da un número",
                          nets=[b["net"]] if b["net"] else ())
        if kind == "near":
            return result(d <= value, "Pieza lejos de su pin", f"{ref} a {d:.1f} mm de {where}",
                          f"≤ {value:g} mm entre centros de pad", nets=[b["net"]] if b["net"] else (),
                          suggestion=None if d <= value else
                          {"x_mm": round(b["x"], 2), "y_mm": round(b["y"], 2), "near_ref": o.ref,
                           "near_pad": str(b["pad"])})
        return result(d >= value, "Pieza demasiado cerca", f"{ref} a {d:.1f} mm de {where}",
                      f"≥ {value:g} mm entre centros de pad")

    nets = set(rule["nets"])
    unknown = nets - set(board.nets())
    if unknown:
        return result(None, "Red que no existe", "No encuentro " + ", ".join(sorted(unknown)), "")
    segs = [q for q in board.segs if q.net in nets]
    if kind != "max_vias" and not segs:
        return result(None, "Red sin rutear", ", ".join(sorted(nets)) + " no tiene pistas", "")
    if kind == "min_width":
        bad = min(segs, key=lambda q: q.width_mm)
        return result(bad.width_mm >= value - 1e-6, "Pista más estrecha que lo pedido",
                      f"{bad.net}: {bad.width_mm:g} mm en su punto más estrecho", f"≥ {value:g} mm",
                      *bad.a, nets=nets)
    if kind == "max_length":
        total: dict[str, float] = defaultdict(float)
        for q in segs:
            total[q.net] += q.length_mm
        worst = max(total, key=lambda n: total[n])
        return result(total[worst] <= value, "Pista más larga que lo pedido",
                      f"{worst}: {total[worst]:.1f} mm", f"≤ {value:g} mm", *segs[0].a, nets=nets)
    if kind == "max_vias":
        count = {n: sum(1 for v in board.vias if v.net == n) for n in nets}
        worst = max(count, key=lambda n: count[n])
        return result(count[worst] <= value, "Más vías que las permitidas",
                      f"{worst}: {count[worst]} vías", f"≤ {value:g} vías", nets=nets)
    if kind == "layer":
        bad = [q for q in segs if q.layer not in rule["layers"]]
        return result(not bad, "Pista en otra capa",
                      f"{bad[0].net} pasa por {bad[0].layer}" if bad else "en su capa",
                      "solo " + ", ".join(rule["layers"]), *(bad or segs)[0].a, nets=nets)
    # clearance: lo mide el DRC con la clase que recibe el enrutador
    return result(None, "Separación pedida por el datasheet", "la comprueba el DRC",
                  f"≥ {value:g} mm", nets=nets)


def evaluate(board: Board, rules: list[dict] | None = None) -> list[Finding]:
    found = shapes(board)
    out = _from_footprints(board, found)
    out += [_saved(board, found, r, i) for i, r in enumerate(rules or [])]
    return out
