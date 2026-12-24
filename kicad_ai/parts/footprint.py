"""Huella a partir de los pads del datasheet, su comprobación y una imagen para mirarla.

Coordenadas como en KiCad: milímetros, x hacia la derecha, y hacia abajo, vista de arriba.
"""

from __future__ import annotations

import base64
import math
import re
from pathlib import Path

from ..modules import sexpr
from ..modules.sexpr import quote

ZONES = {"solid": 2, "relief": 1}
SHAPES = ("rect", "roundrect", "circle", "oval", "polygon")
Point = tuple[float, float]


def clean_pads(pads: list[dict]) -> list[dict]:
    """Desarrolla las filas y revisa cada pad.

    pad: {num, x, y, w, h, shape, rot, drill, points, zone, paste}. points (polygon) son
    coordenadas de la huella. zone: solid (unido entero al cobre, para calor y corriente) o relief
    (con alivio térmico). paste: ventanas de pasta [[x, y, w, h], ...] o {grid: [nx, ny], cover: 0.7}.
    mask: lo mismo para la máscara de soldadura, si el plano la abre más pequeña que el cobre.
    Una fila: {row: {first, count, step, x, y, dx, dy}, w, h, shape}.
    """
    out = []
    for pad in pads or []:
        row = pad.get("row")
        if row:
            for k in range(int(row["count"])):
                out.append(_pad({**pad, "num": int(row["first"]) + k * int(row.get("step", 1)),
                                 "x": float(row["x"]) + k * float(row.get("dx", 0)),
                                 "y": float(row["y"]) + k * float(row.get("dy", 0))}))
        else:
            out.append(_pad(pad))
    if not out:
        raise ValueError("Faltan los pads")
    if len(out) > 1500:
        raise ValueError("Demasiados pads")
    return out


def _pad(pad: dict) -> dict:
    shape = pad.get("shape") or "roundrect"
    if shape not in SHAPES:
        raise ValueError(f"Forma de pad desconocida: {shape}. Valen: {', '.join(SHAPES)}")
    num = str(pad.get("num", "")).strip()
    if shape == "polygon":
        points = [(float(x), float(y)) for x, y in pad.get("points") or []]
        if len(points) < 3:
            raise ValueError(f"El pad {num} necesita al menos tres puntos")
        x0, x1 = min(p[0] for p in points), max(p[0] for p in points)
        y0, y1 = min(p[1] for p in points), max(p[1] for p in points)
        out = {"num": num, "shape": shape, "x": (x0 + x1) / 2, "y": (y0 + y1) / 2,
               "w": x1 - x0, "h": y1 - y0, "rot": 0.0, "points": points}
    else:
        out = {"num": num, "shape": shape, "x": float(pad["x"]), "y": float(pad["y"]),
               "w": float(pad["w"]), "h": float(pad.get("h") or pad["w"]),
               "rot": float(pad.get("rot") or 0)}
    if not (0.05 <= out["w"] <= 100 and 0.05 <= out["h"] <= 100):
        raise ValueError(f"Medidas del pad {num} fuera de lo razonable")
    if pad.get("drill"):
        out["drill"] = float(pad["drill"])
    if pad.get("zone"):
        if pad["zone"] not in ZONES:
            raise ValueError(f"zone del pad {num} es solid o relief")
        out["zone"] = pad["zone"]
    for kind in ("paste", "mask"):
        if pad.get(kind):
            out[kind] = _windows(out, pad[kind], "pasta" if kind == "paste" else "máscara")
    return {k: ([[round(n, 4) for n in row] for row in v] if k in ("points", "paste", "mask") else
                round(v, 4) if isinstance(v, float) else v) for k, v in out.items()}


def _windows(pad: dict, paste, what: str) -> list[list[float]]:
    """Las ventanas de pasta (con toda la pasta, un pad grande levanta la pieza y deja huecos) o de
    máscara (cuando el cobre es mayor que la parte que se suelda)."""
    if isinstance(paste, dict) and paste.get("windows"):
        paste = paste["windows"]
    if isinstance(paste, dict):
        nx, ny = (int(n) for n in paste.get("grid") or (0, 0))
        cover = float(paste.get("cover", 0.7))
        if not (1 <= nx <= 12 and 1 <= ny <= 12 and 0.3 <= cover <= 1):
            raise ValueError("paste lleva grid [nx, ny] y cover entre 0.3 y 1")
        k = math.sqrt(cover)
        sx, sy = pad["w"] / nx, pad["h"] / ny
        paste = [[pad["x"] - pad["w"] / 2 + sx * (i + 0.5), pad["y"] - pad["h"] / 2 + sy * (j + 0.5), sx * k, sy * k]
                 for i in range(nx) for j in range(ny)]
    out = [[float(n) for n in row] for row in paste]
    shape = outline(pad)
    for x, y, w, h in out:
        if min(w, h) < 0.15:
            raise ValueError(f"la ventana de {what} [{x:g}, {y:g}, {w:g}, {h:g}] del pad {pad['num']} mide menos de 0,15 mm")
        # Los planos redondean: se admite que la ventana asome 0,05 mm.
        over = max((0.0 if _inside(c, shape) else min(_to_edge(c, *e) for e in zip(shape, shape[1:] + shape[:1])))
                   for c in ((x + sx * w / 2, y + sy * h / 2) for sx in (-1, 1) for sy in (-1, 1)))
        if over > 0.051:
            raise ValueError(f"la ventana de {what} [{x:g}, {y:g}, {w:g}, {h:g}] (centro y tamaño) se sale {over:.2f} mm "
                             f"del pad {pad['num']}, que va de x {min(p[0] for p in shape):g} a {max(p[0] for p in shape):g} "
                             f"e y {min(p[1] for p in shape):g} a {max(p[1] for p in shape):g}")
    return out


def add_vias(pads: list[dict], vias: list[dict] | None) -> list[dict]:
    """Vías térmicas o de potencia dentro de la huella, con el número de su pad.

    {pad, drill, size, points: [[x, y], ...]} copiadas del plano, o pitch para llenar el pad."""
    out = list(pads)
    for v in vias or []:
        homes = [p for p in pads if p["num"] == str(v.get("pad"))]
        drill = float(v.get("drill") or 0)
        size = float(v.get("size") or drill + 0.25)
        if not homes or not 0.1 <= drill <= 1 or size < drill + 0.2:
            raise ValueError("cada vía necesita su pad, drill entre 0.1 y 1 mm y size al menos 0.2 mm mayor")
        points = [(float(x), float(y)) for x, y in v.get("points") or []]
        if not points:
            pitch = float(v.get("pitch") or 0)
            if pitch < size + 0.1:
                raise ValueError("faltan points (los sitios del plano) o pitch, la separación entre vías")
            for home in homes:
                nx, ny = (max(1, int((home[k] - size) / pitch + 1e-6) + 1) for k in ("w", "h"))
                points += [(home["x"] + (i - (nx - 1) / 2) * pitch, home["y"] + (j - (ny - 1) / 2) * pitch)
                           for i in range(nx) for j in range(ny)]
        shapes = [outline(p) for p in homes]
        points = [q for q in points if v.get("points") or any(_inside(q, s) for s in shapes)]
        if len(points) > 200 or not points:
            raise ValueError("entre 1 y 200 vías por pad")
        for x, y in points:
            if not any(_inside((x, y), s) for s in shapes):
                raise ValueError(f"la vía en ({x:g}, {y:g}) cae fuera del pad {v['pad']}")
        for i, a in enumerate(points):
            if any(math.dist(a, b) < drill + 0.2 for b in points[i + 1:]):
                raise ValueError(f"hay vías del pad {v['pad']} a menos de 0,2 mm entre taladros")
        out += [{"num": str(v["pad"]), "shape": "circle", "x": round(x, 4), "y": round(y, 4), "w": size, "h": size,
                 "rot": 0.0, "drill": drill, "via": True} for x, y in points]
    return out


def outline(pad: dict) -> list[Point]:
    """El contorno del pad como polígono."""
    if pad["shape"] == "polygon":
        return [tuple(p) for p in pad["points"]]
    a, b = pad["w"] / 2, pad["h"] / 2
    if pad["shape"] in ("circle", "oval"):
        r = min(a, b)
        pts = [((a - r) * (1 if math.cos(t) >= 0 else -1) + r * math.cos(t),
                (b - r) * (1 if math.sin(t) >= 0 else -1) + r * math.sin(t))
               for t in (math.radians(15 * k) for k in range(24))]
    else:
        pts = [(-a, -b), (a, -b), (a, b), (-a, b)]
    c, s = math.cos(math.radians(pad["rot"])), math.sin(math.radians(pad["rot"]))
    return [(pad["x"] + x * c + y * s, pad["y"] - x * s + y * c) for x, y in pts]


def _inside(p: Point, poly: list[Point]) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > p[1]) != (y2 > p[1]) and p[0] < (x2 - x1) * (p[1] - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def _to_edge(p: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    size = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / size)) if size else 0.0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def gap(one: list[Point], two: list[Point]) -> float:
    """Cobre a cobre entre dos pads; 0 si se tocan."""
    def crosses(a, b, c, d):
        def turn(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return turn(a, b, c) * turn(a, b, d) < 0 and turn(c, d, a) * turn(c, d, b) < 0
    ea, eb = list(zip(one, one[1:] + one[:1])), list(zip(two, two[1:] + two[:1]))
    if _inside(one[0], two) or _inside(two[0], one) \
            or any(crosses(*a, *b) for a in ea for b in eb):
        return 0.0
    return min(min(_to_edge(p, *e) for p in one for e in eb),
               min(_to_edge(p, *e) for p in two for e in ea))


def check(pads: list[dict], pins: list[str], measures: list[dict] | None = None) -> dict:
    """Pines contra pads, separación entre pads y medidas del datasheet.

    measures: {pads: [a, b], dx, dy, source} (distancia entre centros) o {pad, w, h, source}."""
    errors, done = [], []
    have = {p["num"] for p in pads if p["num"]}
    if left := [n for n in pins if n not in have]:
        errors.append(f"pines del símbolo sin pad en la huella: {', '.join(left)}")
    if left := sorted(have - set(pins)):
        errors.append(f"pads sin pin en el símbolo: {', '.join(left)}")
    shapes = [(p["num"], outline(p)) for p in pads]
    closest = math.inf
    for i, (a, one) in enumerate(shapes):
        for b, two in shapes[i + 1:]:
            if a == b:
                continue
            space = gap(one, two)
            closest = min(closest, space)
            if space < 0.09:
                errors.append(f"los pads {a} y {b} quedan a {space:.2f} mm")
    by_num: dict[str, dict] = {}
    for p in pads:
        by_num.setdefault(p["num"], p)
    for m in measures or []:
        names = [str(n) for n in m.get("pads") or [m.get("pad")]]
        if any(n not in by_num for n in names):
            errors.append(f"la medida nombra un pad que no existe: {', '.join(names)}")
            continue
        if not m.get("source"):
            errors.append(f"la medida de {', '.join(names)} no dice de qué página sale")
            continue
        first = by_num[names[0]]
        real = {"w": first["w"], "h": first["h"]} if len(names) == 1 else {
            "dx": abs(by_num[names[1]]["x"] - first["x"]),
            "dy": abs(by_num[names[1]]["y"] - first["y"])}
        if len(names) == 1 and round(first["rot"]) % 180 == 90:
            real = {"w": first["h"], "h": first["w"]}
        for key, got in real.items():
            if m.get(key) is None:
                continue
            want = abs(float(m[key]))
            if abs(got - want) > 0.06:
                errors.append(f"{key} de {' a '.join(names)}: la huella da {got:.3f} mm y el "
                              f"datasheet {want:.3f} mm ({m['source']})")
            else:
                done.append(f"{key} {' a '.join(names)} = {want:g} mm, {m['source']}")
    return {"errors": list(dict.fromkeys(errors)), "measured": done,
            "min_gap_mm": None if closest == math.inf else round(closest, 3)}


def footprint_text(name: str, pads: list[dict], body: dict, description: str = "",
                   model: str = "", offset: tuple = (0, 0, 0), turn: tuple = (0, 0, 0)) -> str:
    """El archivo .kicad_mod. body: {w, l} del cuerpo en mm (w en x, l en y)."""
    a, b = float(body["w"]) / 2, float(body["l"]) / 2
    shapes = [outline(p) for p in pads]
    left = min([-a] + [x for s in shapes for x, _ in s]) - 0.25
    right = max([a] + [x for s in shapes for x, _ in s]) + 0.25
    top = min([-b] + [y for s in shapes for _, y in s]) - 0.25
    bottom = max([b] + [y for s in shapes for _, y in s]) + 0.25
    first = min((p for p in pads if p["num"]), key=lambda p: _order(p["num"]))

    def line(x1, y1, x2, y2, layer, width):
        return (f"\t(fp_line (start {x1:.3f} {y1:.3f}) (end {x2:.3f} {y2:.3f}) "
                f"(stroke (width {width}) (type solid)) (layer {quote(layer)}))\n")

    out = [f"(footprint {quote(name)}\n\t(version 20260206)\n\t(generator \"kicad_ai\")\n"
           "\t(layer \"F.Cu\")\n" + (f"\t(descr {quote(description)})\n" if description else "")
           + f"\t(property \"Reference\" \"REF**\" (at 0 {top - 0.9:.3f} 0) (layer \"F.SilkS\")\n"
             "\t\t(effects (font (size 0.8 0.8) (thickness 0.12)))\n\t)\n"
           + f"\t(property \"Value\" {quote(name)} (at 0 {bottom + 0.9:.3f} 0) (layer \"F.Fab\")\n"
             "\t\t(effects (font (size 0.8 0.8) (thickness 0.12)))\n\t)\n"
           + f"\t(attr {'through_hole' if any(p.get('drill') for p in pads if not p.get('via')) else 'smd'})\n"]
    # Serigrafía: el contorno del cuerpo, cortado donde hay pads, y una marca en el pin 1.
    s = 0.11
    for x1, y1, x2, y2 in ((-a - s, -b - s, a + s, -b - s), (a + s, -b - s, a + s, b + s),
                           (a + s, b + s, -a - s, b + s), (-a - s, b + s, -a - s, -b - s)):
        out += [line(*seg, "F.SilkS", 0.12) for seg in _clear((x1, y1, x2, y2), shapes)]
    px, py = first["x"], first["y"]
    dot = (left - 0.25, py) if abs(px) * b >= abs(py) * a and px <= 0 else \
        (right + 0.25, py) if abs(px) * b >= abs(py) * a else \
        (px, top - 0.25) if py < 0 else (px, bottom + 0.25)
    out.append(f"\t(fp_circle (center {dot[0]:.3f} {dot[1]:.3f}) (end {dot[0] + 0.1:.3f} "
               f"{dot[1]:.3f}) (stroke (width 0.2) (type solid)) (fill yes) (layer \"F.SilkS\"))\n")
    out += [line(*seg, "F.Fab", 0.1) for seg in ((-a, -b, a, -b), (a, -b, a, b), (a, b, -a, b),
                                                 (-a, b, -a, -b))]
    out += [line(*seg, "F.CrtYd", 0.05) for seg in (
        (left, top, right, top), (right, top, right, bottom), (right, bottom, left, bottom),
        (left, bottom, left, top))]
    out.append("\t(fp_text user \"${REFERENCE}\" (at 0 0 0) (layer \"F.Fab\")\n"
               "\t\t(effects (font (size 0.8 0.8) (thickness 0.12)))\n\t)\n")
    out += [_pad_text(p) for p in pads]
    if model:
        out.append(f"\t(model {quote(model)}\n\t\t(offset (xyz {offset[0]:g} {offset[1]:g} "
                   f"{offset[2]:g}))\n\t\t(scale (xyz 1 1 1))\n\t\t(rotate (xyz {turn[0]:g} "
                   f"{turn[1]:g} {turn[2]:g}))\n\t)\n")
    return "".join(out) + ")\n"


def _order(num: str):
    digits = re.sub(r"\D", "", num)
    return (int(digits) if digits else 10**6, num)


def _clear(seg, shapes, margin: float = 0.2):
    """Los trozos de un lado del cuerpo que no pasan por encima de un pad."""
    x1, y1, x2, y2 = seg
    flat = y1 == y2
    lo, hi = sorted((x1, x2) if flat else (y1, y2))
    at = y1 if flat else x1
    cuts = []
    for s in shapes:
        along, across = [p[0 if flat else 1] for p in s], [p[1 if flat else 0] for p in s]
        if min(across) - margin < at < max(across) + margin:
            cuts.append((min(along) - margin, max(along) + margin))
    out, here = [], lo
    for a, b in sorted(cuts) + [(hi, hi)]:
        if a - here > 0.15:
            out.append((here, at, min(a, hi), at) if flat else (at, here, at, min(a, hi)))
        here = max(here, b)
    return out


def _pad_text(p: dict) -> str:
    hole = p.get("drill")
    if p.get("via"):                            # sin abrir la máscara: queda tapada
        return (f"\t(pad {quote(p['num'])} thru_hole circle (at {p['x']:.4f} {p['y']:.4f}) (size {p['w']:g} {p['h']:g}) "
                f"(drill {hole:g}) (property pad_prop_heatsink) (layers \"*.Cu\") (zone_connect 2))\n")
    zone = f"\t\t(zone_connect {ZONES[p['zone']]})\n" if p.get("zone") else ""
    windows = {"F.Paste": p.get("paste") or p.get("mask") or [], "F.Mask": p.get("mask") or []}
    if any(windows.values()):
        out = _pad_text({k: v for k, v in p.items() if k not in ("paste", "mask")})
        for layer, rows in windows.items():
            if rows:
                out = out.replace(f' "{layer}"', "", 1)
        return out + "".join(f"\t(pad \"\" smd roundrect (at {x:.4f} {y:.4f}) (size {w:.4f} {h:.4f}) (layers {quote(layer)}) "
                             f"(roundrect_rratio {min(0.25, 0.05 / min(w, h)):.4f}))\n"
                             for layer, rows in windows.items() for x, y, w, h in rows)
    layers = '"*.Cu" "*.Mask"' if hole else '"F.Cu" "F.Mask" "F.Paste"'
    head = f"\t(pad {quote(p['num'])} {'thru_hole' if hole else 'smd'} "
    if p["shape"] == "polygon":
        # El ancla va sobre un vértice metido hacia dentro: el centro puede caer fuera del cobre.
        ax, ay = _anchor([tuple(q) for q in p["points"]])
        pts = " ".join(f"(xy {x - ax:.4f} {y - ay:.4f})" for x, y in p["points"])
        return (head + f"custom (at {ax:.4f} {ay:.4f}) (size 0.1 0.1) (layers {layers})\n"
                "\t\t(options (clearance outline) (anchor circle))\n\t\t(primitives\n"
                f"\t\t\t(gr_poly (pts {pts}) (width 0) (fill yes))\n\t\t)\n{zone}\t)\n")
    turn = f" {p['rot']:g}" if p["rot"] else ""
    extra = f" (drill {hole:g})" if hole else ""
    extra += f" (layers {layers})"
    if p["shape"] == "roundrect":
        extra += f" (roundrect_rratio {min(0.25, 0.05 / min(p['w'], p['h'])):.4f})"
    return head + (f"{p['shape']} (at {p['x']:.4f} {p['y']:.4f}{turn}) "
                   f"(size {p['w']:.4f} {p['h']:.4f}){extra}{zone.strip() and ' ' + zone.strip()})\n")


def _anchor(poly: list[Point]) -> Point:
    """Un punto con cobre alrededor: el más metido de una rejilla sobre el polígono."""
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    edges = list(zip(poly, poly[1:] + poly[:1]))
    best, depth = poly[0], -1.0
    for i in range(1, 24):
        for j in range(1, 24):
            q = (min(xs) + (max(xs) - min(xs)) * i / 24, min(ys) + (max(ys) - min(ys)) * j / 24)
            if _inside(q, poly) and (d := min(_to_edge(q, *e) for e in edges)) > depth:
                best, depth = q, d
    return best


def pads_of(path: Path) -> list[dict]:
    """Los pads de una huella que ya existe, en el mismo formato."""
    tree = sexpr.parse(path.read_text(encoding="utf-8"))
    out = []
    for pad in sexpr.children(tree, "pad"):
        at, size = sexpr.child(pad, "at"), sexpr.child(pad, "size")
        layers = sexpr.child(pad, "layers") or []
        if str(pad[2]) == "np_thru_hole" or not any("Cu" in str(v) for v in layers[1:]):
            continue                            # taladro mecánico o ventana de pasta
        shape = str(pad[3])
        item = {"num": str(pad[1]), "x": float(at[1]), "y": float(at[2]),
                "rot": float(at[3]) if len(at) > 3 else 0.0, "w": float(size[1]),
                "h": float(size[2]), "shape": shape if shape in SHAPES else "rect"}
        drill = sexpr.child(pad, "drill")
        nums = [v for v in (drill or [])[1:] if not isinstance(v, list) and str(v) != "oval"]
        if nums:
            item["drill"] = float(nums[0])
        poly = next((n for n in sexpr.walk(pad) if n and n[0] == "gr_poly"), None)
        if shape == "custom" and poly:
            c, s = math.cos(math.radians(item["rot"])), math.sin(math.radians(item["rot"]))
            pts = [(float(q[1]), float(q[2])) for q in sexpr.children(sexpr.child(poly, "pts"), "xy")]
            item.update(shape="polygon", points=[
                (item["x"] + x * c + y * s, item["y"] - x * s + y * c) for x, y in pts])
        out.append(_pad(item))
    return out


_FONT = {"0": (7, 5, 5, 5, 7), "1": (2, 6, 2, 2, 7), "2": (7, 1, 7, 4, 7), "3": (7, 1, 7, 1, 7),
         "4": (5, 5, 7, 1, 1), "5": (7, 4, 7, 1, 7), "6": (7, 4, 7, 5, 7), "7": (7, 1, 2, 2, 2),
         "8": (7, 5, 7, 5, 7), "9": (7, 5, 7, 1, 7), "A": (2, 5, 7, 5, 5), "E": (7, 4, 6, 4, 7),
         "P": (6, 5, 6, 4, 4), "B": (6, 5, 6, 5, 6), "K": (5, 5, 6, 5, 5)}


def picture(pads: list[dict], body: dict, side: int = 900) -> dict:
    """La huella vista desde arriba, con sus números, para compararla con el plano. El contorno verde
    es la abertura de la máscara, el gris la pasta y los círculos blancos las vías."""
    from ..components.pdf_image import _png
    shapes = [outline(p) for p in pads]
    a, b = float(body["w"]) / 2, float(body["l"]) / 2
    xs = [x for s in shapes for x, _ in s] + [-a, a]
    ys = [y for s in shapes for _, y in s] + [-b, b]
    x0, y0 = min(xs) - 0.4, min(ys) - 0.4
    scale = side / max(max(xs) + 0.4 - x0, max(ys) + 0.4 - y0)
    w, h = int((max(xs) + 0.4 - x0) * scale), int((max(ys) + 0.4 - y0) * scale)
    rgb = bytearray(b"\xff" * (w * h * 3))

    def dot(px, py, color):
        if 0 <= px < w and 0 <= py < h:
            rgb[(py * w + px) * 3:(py * w + px) * 3 + 3] = bytes(color)

    def box(x, y, bw, bh, color):
        for k in (0, 1):
            left, right = int((x - bw / 2 - x0) * scale) + k, int((x + bw / 2 - x0) * scale) - k
            up, down = int((y - bh / 2 - y0) * scale) + k, int((y + bh / 2 - y0) * scale) - k
            for px in range(left, right + 1):
                dot(px, up, color), dot(px, down, color)
            for py in range(up, down + 1):
                dot(left, py, color), dot(right, py, color)

    for s in (outline(p) for p in pads if not p.get("via")):
        pts = [((x - x0) * scale, (y - y0) * scale) for x, y in s]
        for py in range(max(0, int(min(q[1] for q in pts))), min(h, int(max(q[1] for q in pts)) + 1)):
            cut = sorted(p[0] + (py + 0.5 - p[1]) * (q[0] - p[0]) / (q[1] - p[1])
                         for p, q in zip(pts, pts[1:] + pts[:1])
                         if (p[1] > py + 0.5) != (q[1] > py + 0.5))
            for left, right in zip(cut[::2], cut[1::2]):
                n = max(0, min(w, int(right))) - max(0, int(left))
                if n > 0:
                    start = (py * w + max(0, int(left))) * 3
                    rgb[start:start + 3 * n] = bytes((214, 120, 60)) * n
    for x in range(int((-a - x0) * scale), int((a - x0) * scale)):
        for y in (-b, b):
            dot(x, int((y - y0) * scale), (40, 40, 200))
    for y in range(int((-b - y0) * scale), int((b - y0) * scale)):
        for x in (-a, a):
            dot(int((x - x0) * scale), y, (40, 40, 200))
    for p in pads:
        for x, y, ww, wh in p.get("paste") or []:
            box(x, y, ww, wh, (90, 90, 90))
        for x, y, ww, wh in p.get("mask") or []:
            box(x, y, ww, wh, (0, 150, 60))
        if p.get("via"):
            r = p["drill"] / 2 * scale
            for i in range(-int(r) - 1, int(r) + 2):
                for j in range(-int(r) - 1, int(r) + 2):
                    if i * i + j * j <= r * r:
                        dot(int((p["x"] - x0) * scale) + i, int((p["y"] - y0) * scale) + j,
                            (255, 255, 255) if i * i + j * j < (r - 2) ** 2 else (0, 0, 0))
            continue
        cx, cy = _anchor(outline(p)) if p["shape"] == "polygon" else (p["x"], p["y"])
        text = [c for c in p["num"].upper() if c in _FONT][:4]
        k = max(2, min(6, int(min(p["w"], p["h"]) * scale / 8)))
        px, py = int((cx - x0) * scale) - 2 * k * len(text), int((cy - y0) * scale) - 5 * k // 2
        for i, c in enumerate(text):
            for r, bits in enumerate(_FONT[c]):
                for col in range(3):
                    if bits >> (2 - col) & 1:
                        for u in range(k * k):
                            dot(px + (4 * i + col) * k + u % k, py + r * k + u // k, (0, 0, 0))
    return {"media_type": "image/png", "data": base64.b64encode(_png(w, h, 3 * w, bytes(rgb))).decode()}
