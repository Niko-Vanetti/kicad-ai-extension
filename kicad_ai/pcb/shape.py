# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Placas con la forma que haga falta: el contorno sale de una imagen, de un plano DXF, de un corte de un 3D o de unos puntos."""

from __future__ import annotations

import base64
import io
import math
import re
import struct
import subprocess
import tempfile
from pathlib import Path

XY = tuple[float, float]
IMAGES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
SOLIDS = (".stl", ".step", ".stp")
UNITS = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}        # $INSUNITS de un DXF
FINE = 0.05             # mm que se puede apartar el trazo de la curva


def area(loop: list[XY]) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(loop, loop[1:] + loop[:1])) / 2


def span(loop: list[XY]) -> tuple[float, float]:
    return max(p[0] for p in loop) - min(p[0] for p in loop), max(p[1] for p in loop) - min(p[1] for p in loop)


def simplify(loop: list[XY], slack: float) -> list[XY]:
    """Douglas-Peucker sobre un trazo cerrado."""
    if len(loop) < 5:
        return loop
    far = max(range(len(loop)), key=lambda i: math.dist(loop[0], loop[i]))

    def run(points: list[XY]) -> list[XY]:
        keep, stack = {0, len(points) - 1}, [(0, len(points) - 1)]
        while stack:
            i, j = stack.pop()
            a, b = points[i], points[j]
            size = math.dist(a, b) or 1e-9
            worst, at = 0.0, 0
            for k in range(i + 1, j):
                p = points[k]
                off = abs((b[0] - a[0]) * (a[1] - p[1]) - (a[0] - p[0]) * (b[1] - a[1])) / size if a != b else math.dist(a, p)
                if off > worst:
                    worst, at = off, k
            if worst > slack:
                keep.add(at)
                stack += [(i, at), (at, j)]
        return [points[k] for k in sorted(keep)]
    out = run(loop[:far + 1])[:-1] + run(loop[far:] + loop[:1])[:-1]
    if len(out) > 3 and len(run([out[-1], out[0], out[1]])) == 2:       # el punto donde empezó el trazo, en medio de un lado
        out = out[1:]
    return out


def crosses(loop: list[XY]) -> bool:
    """¿Se corta a sí mismo?"""
    side = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    edges = list(zip(loop, loop[1:] + loop[:1]))
    for i, (a, b) in enumerate(edges):
        for j in range(i + 2, len(edges)):
            if i == 0 and j == len(edges) - 1:
                continue
            c, d = edges[j]
            if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                return True
    return False


def inset(loop: list[XY], gap: float) -> list[XY]:
    """El mismo contorno, gap mm más pequeño por todo el borde (el juego para que entre en su hueco)."""
    if not gap:
        return loop
    turn = 1 if area(loop) > 0 else -1
    lines = []
    for a, b in zip(loop, loop[1:] + loop[:1]):
        size = math.dist(a, b)
        if size > 1e-6:
            nx, ny = -(b[1] - a[1]) / size * turn * gap, (b[0] - a[0]) / size * turn * gap
            lines.append(((a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny)))
    out = []
    for (a, b), (c, d) in zip(lines[-1:] + lines[:-1], lines):
        ux, uy, vx, vy = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
        cross = ux * vy - uy * vx
        if abs(cross) < 1e-6 * math.hypot(ux, uy) * math.hypot(vx, vy):
            out.append(c)
        else:
            t = ((c[0] - a[0]) * vy - (c[1] - a[1]) * vx) / cross
            out.append((a[0] + ux * t, a[1] + uy * t))
    if area(out) * turn <= 0 or abs(area(out)) >= abs(area(loop)) or crosses(out):
        raise ValueError("Con ese juego el contorno se cruza consigo mismo: usa uno menor.")
    return out


# ---- de una imagen ----

def from_image(path: Path, width: float | None = None, height: float | None = None) -> list[XY]:
    """La silueta más grande de la imagen, a la medida dada. El fondo es el color de las esquinas, o lo transparente."""
    if not (width or height):
        raise ValueError("Una imagen no dice cuánto mide: hace falta width o height en mm.")
    try:
        import numpy as np
        from PIL import Image, ImageDraw, ImageFilter
    except ImportError as err:
        raise ValueError("En este equipo faltan las piezas para leer imágenes (Pillow y numpy). Da el contorno en DXF o por puntos.") from err
    with Image.open(path) as raw:
        if raw.width * raw.height > 60_000_000:
            raise ValueError("La imagen es enorme: pásala con menos resolución.")
        picture = raw.convert("RGBA")
    picture.thumbnail((1400, 1400))
    if picture.getchannel("A").getextrema()[0] < 128:
        solid = picture.getchannel("A").point(lambda v: 255 if v >= 128 else 0)
    else:
        pixels = np.asarray(picture.convert("RGB"), dtype=np.int32)
        rim = np.concatenate([pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]])
        apart = np.abs(pixels - np.median(rim, axis=0)).max(axis=2)
        solid = Image.fromarray(((apart > max(28, int(apart.max()) // 4)) * 255).astype("uint8"))
    solid = solid.filter(ImageFilter.MedianFilter(3))
    board = Image.new("L", (solid.width + 4, solid.height + 4), 0)
    board.paste(solid, (2, 2))
    ImageDraw.floodfill(board, (0, 0), 128)             # fuera; lo que queda en negro son huecos de dentro
    mask = np.asarray(board) != 128
    loops = _borders(mask)
    if not loops or abs(area(loops[0])) < 400:
        raise ValueError("No distingo la forma del fondo: usa una imagen con la silueta sobre un fondo liso.")
    loop = _smooth(loops[0])
    wide, tall = span(loop)
    scale = width / wide if width else height / tall
    if width and height and abs(tall * scale - height) > 0.02 * height:
        raise ValueError(f"La silueta es de proporción {wide / tall:.3f}: con {width:g} mm de ancho mide {tall * scale:.1f} de alto. Da solo una de las dos.")
    return simplify([(x * scale, y * scale) for x, y in loop], max(FINE, 0.6 * scale))


def _borders(mask) -> list[list[XY]]:
    """Los bordes de las manchas, por las aristas de los píxeles, de mayor a menor."""
    import numpy as np
    after: dict[tuple[int, int], list[tuple[int, int]]] = {}
    grown = np.pad(mask, 1)
    inner = grown[1:-1, 1:-1]
    for hollow, a, b in ((~grown[:-2, 1:-1], (0, 0), (1, 0)), (~grown[1:-1, 2:], (1, 0), (1, 1)),
                         (~grown[2:, 1:-1], (1, 1), (0, 1)), (~grown[1:-1, :-2], (0, 1), (0, 0))):
        for y, x in np.argwhere(inner & hollow).tolist():
            after.setdefault((x + a[0], y + a[1]), []).append((x + b[0], y + b[1]))
    loops = []
    while after:
        start = at = next(iter(after))
        loop = []
        while at in after:
            loop.append((float(at[0]), float(at[1])))
            ways = after[at]
            now = ways.pop()
            if not ways:
                del after[at]
            at = now
            if at == start:
                break
        loops.append(loop)
    return sorted(loops, key=lambda one: -abs(area(one)))


def _smooth(loop: list[XY], reach: int = 3) -> list[XY]:
    """Quita la escalera de los píxeles, menos en las esquinas de verdad."""
    n, out = len(loop), []
    for i in range(n):
        near = [loop[(i + k) % n] for k in range(-reach, reach + 1)]
        mean = (sum(p[0] for p in near) / len(near), sum(p[1] for p in near) / len(near))
        out.append(mean if math.dist(mean, loop[i]) < 1.0 else loop[i])
    return out


# ---- de un plano ----

def _arc(center: XY, r: float, start: float, sweep: float) -> list[XY]:
    n = max(2, math.ceil(abs(sweep) / (2 * math.acos(max(0.0, 1 - min(FINE / max(r, 1e-6), 1)))))) if r > FINE else 2
    return [(center[0] + r * math.cos(start + sweep * k / n), center[1] + r * math.sin(start + sweep * k / n)) for k in range(n + 1)]


def _bulge(a: XY, b: XY, bulge: float) -> list[XY]:
    if abs(bulge) < 1e-9 or a == b:
        return [a, b]
    sweep, chord = 4 * math.atan(bulge), math.dist(a, b)
    r = chord / (2 * math.sin(abs(sweep) / 2))
    lift = r * math.cos(abs(sweep) / 2) * (1 if bulge > 0 else -1)
    c = ((a[0] + b[0]) / 2 - (b[1] - a[1]) / chord * lift, (a[1] + b[1]) / 2 + (b[0] - a[0]) / chord * lift)
    return _arc(c, r, math.atan2(a[1] - c[1], a[0] - c[0]), sweep)


def from_dxf(path: Path) -> list[list[XY]]:
    """Los trazos cerrados de un DXF en mm, de mayor a menor."""
    rows = path.read_text(encoding="utf-8", errors="replace").splitlines()
    pairs = []
    for code, value in zip(rows[::2], rows[1::2]):
        try:
            pairs.append((int(code), value.strip()))
        except ValueError as err:
            raise ValueError("No es un DXF de texto que se pueda leer.") from err
    unit = next((UNITS.get(int(pairs[i + 1][1]), 1.0) for i, p in enumerate(pairs[:-1]) if p == (9, "$INSUNITS")), 1.0)
    begin = next((i for i, p in enumerate(pairs) if p == (2, "ENTITIES")), None)
    if begin is None:
        raise ValueError("El DXF no trae dibujo.")
    things: list[list] = []
    for code, value in pairs[begin + 1:]:
        if code == 0:
            if value in ("ENDSEC", "EOF"):
                break
            things.append([value])
        elif things:
            things[-1].append((code, value))
    closed, open_ = [], []
    poly: list | None = None
    for kind, *data in things:
        one = {}
        for c, v in data:
            one.setdefault(c, v)
        num = lambda c, d=0.0: float(one.get(c, d))
        if kind == "LINE":
            open_.append([(num(10), num(20)), (num(11), num(21))])
        elif kind == "CIRCLE":
            closed.append(_arc((num(10), num(20)), num(40), 0, 2 * math.pi)[:-1])
        elif kind == "ARC":
            a, b = math.radians(num(50)), math.radians(num(51))
            open_.append(_arc((num(10), num(20)), num(40), a, (b - a) % (2 * math.pi) or 2 * math.pi))
        elif kind == "LWPOLYLINE":
            corners: list[list[float]] = []
            for c, v in data:
                if c == 10:
                    corners.append([float(v), 0.0, 0.0])
                elif c == 20 and corners:
                    corners[-1][1] = float(v)
                elif c == 42 and corners:
                    corners[-1][2] = float(v)
            _poly(corners, int(num(70)) & 1, closed, open_)
        elif kind == "POLYLINE":
            poly = [int(num(70)) & 1]
        elif kind == "VERTEX" and poly is not None:
            poly.append([num(10), num(20), num(42)])
        elif kind == "SEQEND" and poly is not None:
            _poly(poly[1:], poly[0], closed, open_)
            poly = None
        elif kind in ("SPLINE", "ELLIPSE", "INSERT"):
            raise ValueError(f"El DXF usa {kind}, que no se lee: expórtalo con las curvas como polilíneas y sin bloques.")
    loops = [*closed, *_chain(open_)]
    if not loops:
        raise ValueError("En el DXF no hay ningún trazo cerrado.")
    # En un DXF la Y crece hacia arriba; en KiCad, hacia abajo.
    return sorted(([(x * unit, -y * unit) for x, y in one] for one in loops), key=lambda one: -abs(area(one)))


def _poly(corners: list, shut: int, closed: list, open_: list) -> None:
    if len(corners) < 2:
        return
    line: list[XY] = [(corners[0][0], corners[0][1])]
    for a, b in zip(corners, corners[1:] + corners[:1] if shut else corners[1:]):
        line += _bulge((a[0], a[1]), (b[0], b[1]), a[2])[1:]
    if shut or math.dist(line[0], line[-1]) < 0.01:
        closed.append(line[:-1])
    else:
        open_.append(line)


def _chain(pieces: list[list[XY]], near: float = 0.02) -> list[list[XY]]:
    """Une tramos sueltos por sus puntas; lo que no cierra se queda fuera."""
    ends: dict[tuple[int, int], list[int]] = {}
    spot = lambda p: (round(p[0] / near), round(p[1] / near))
    for i, one in enumerate(pieces):
        for p in (one[0], one[-1]):
            ends.setdefault(spot(p), []).append(i)
    left, loops = set(range(len(pieces))), []

    def following(p: XY) -> int | None:
        x, y = spot(p)
        return next((i for dx in (0, 1, -1) for dy in (0, 1, -1) for i in ends.get((x + dx, y + dy), ()) if i in left), None)
    while left:
        loop = list(pieces[left.pop()])
        while math.dist(loop[0], loop[-1]) > near * 1.5 and (i := following(loop[-1])) is not None:
            left.discard(i)
            more = pieces[i]
            loop += (more if math.dist(more[0], loop[-1]) <= math.dist(more[-1], loop[-1]) else more[::-1])[1:]
        if len(loop) > 3 and math.dist(loop[0], loop[-1]) <= near * 1.5:
            loops.append(loop[:-1])
    return loops


# ---- de un 3D ----

def triangles(path: Path) -> list[tuple]:
    """Los triángulos del 3D, con la altura contada desde el fondo de la pieza (KiCad mueve los STEP al convertirlos)."""
    mesh = _triangles(path)
    low = min(p[2] for t in mesh for p in t)
    return [tuple((x, y, z - low) for x, y, z in t) for t in mesh]


def _triangles(path: Path) -> list[tuple]:
    if path.suffix.lower() != ".stl":
        with tempfile.TemporaryDirectory(prefix="kicad-ai-3d-") as folder:
            return _triangles(_as_stl(path, Path(folder)))
    raw = path.read_bytes()
    count = struct.unpack_from("<I", raw, 80)[0] if len(raw) >= 84 else 0
    if count and len(raw) == 84 + 50 * count:
        return [(v[3:6], v[6:9], v[9:12]) for v in (struct.unpack_from("<12f", raw, 84 + 50 * i) for i in range(count))]
    points = [tuple(map(float, m)) for m in re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", raw.decode("ascii", errors="ignore"))]
    if not points:
        raise ValueError(f"{path.name} no es un STL que se pueda leer.")
    return list(zip(points[::3], points[1::3], points[2::3]))


def _as_stl(path: Path, folder: Path) -> Path:
    """Un STEP pasa a triángulos con el propio KiCad: va como modelo 3D de una pieza en una placa vacía."""
    from ..sim.panel import find_kicad_cli
    cli = find_kicad_cli(None)
    if not cli:
        raise ValueError("Para leer un STEP hace falta kicad-cli. Da el 3D en STL.")
    board, out = folder / "a.kicad_pcb", folder / "a.stl"
    edge = '(gr_rect (start 0 0) (end 1 1) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts") (uuid "00000000-0000-0000-0000-000000000001"))'
    board.write_text('(kicad_pcb (version 20241229) (generator "kicad_ai") (general (thickness 0.01)) (paper "A4") (layers (0 "F.Cu" signal) (2 "B.Cu" signal) '
                     f'(25 "Edge.Cuts" user)) (net 0 "") {edge} (footprint "a:a" (layer "F.Cu") (uuid "00000000-0000-0000-0000-000000000002") (at 0 0) '
                     f'(attr smd) (model "{path.as_posix()}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))))', encoding="utf-8")
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}
    try:
        done = subprocess.run([cli, "pcb", "export", "stl", "--no-board-body", "--force", "--user-origin", "0x0mm", "-o", str(out), str(board)],
                              capture_output=True, timeout=180, **flags)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise RuntimeError("KiCad no pudo convertir ese STEP. Da el 3D en STL.") from err
    if not out.is_file() or out.stat().st_size < 100:
        raise RuntimeError("KiCad no pudo convertir ese STEP: " + (done.stderr or done.stdout).decode("utf-8", errors="replace")[-200:])
    return out


def section(mesh: list[tuple], z: float) -> list[list[XY]]:
    """Los contornos cerrados que salen al cortar el 3D a esa altura, de mayor a menor, vistos desde arriba."""
    z += 1e-5                   # una altura justo en una cara no tiene corte claro
    cuts = []
    for t in mesh:
        found = []
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            if (a[2] > z) != (b[2] > z):
                k = (z - a[2]) / (b[2] - a[2])
                found.append((a[0] + (b[0] - a[0]) * k, -(a[1] + (b[1] - a[1]) * k)))
        if len(found) == 2 and math.dist(*found) > 1e-6:
            cuts.append(found)
    return sorted((simplify(one, 0.02) for one in _chain(cuts, 0.01)), key=lambda one: -abs(area(one)))


# ---- el plano que se enseña ----

def drawing(loop: list[XY], holes: list[list[XY]] = (), others: list[list[XY]] = (), title: str = ""):
    """El contorno acotado, como imagen de Pillow. others: los demás contornos del corte, numerados."""
    from PIL import Image, ImageDraw, ImageFont
    every = [p for one in (loop, *others) for p in one]
    x0, y0 = min(p[0] for p in every), min(p[1] for p in every)
    wide, tall = span(every)
    scale = min(1000 / wide, 1000 / tall)
    image = Image.new("RGB", (int(wide * scale) + 300, int(tall * scale) + 300), "white")
    pen = ImageDraw.Draw(image)
    try:
        font, small = ImageFont.load_default(30), ImageFont.load_default(22)
    except TypeError:                                   # Pillow de antes de la 10.1
        font = small = ImageFont.load_default()
    at = lambda p: (190 + (p[0] - x0) * scale, 150 + (p[1] - y0) * scale)
    for n, one in enumerate(others):
        pen.line([at(p) for p in [*one, one[0]]], fill="#9AA3AD", width=2)
        pen.text(at(one[0]), str(n), fill="#5B6570", font=small, anchor="lb")
    pen.polygon([at(p) for p in loop], fill="#E3F1E6", outline="#1F7A3D")
    pen.line([at(p) for p in [*loop, loop[0]]], fill="#1F7A3D", width=4)
    for one in holes:
        pen.polygon([at(p) for p in one], fill="white", outline="#1F7A3D")
    a, b = (min(p[0] for p in loop), min(p[1] for p in loop)), (max(p[0] for p in loop), max(p[1] for p in loop))
    (ax, ay), (bx, by) = at(a), at(b)
    pen.line([(ax, 100), (bx, 100)], fill="black", width=2)
    pen.line([(140, ay), (140, by)], fill="black", width=2)
    for x in (ax, bx):
        pen.line([(x, 88), (x, ay if x == ax else 140)], fill="black", width=1)
        pen.line([(x - 8, 108), (x + 8, 92)], fill="black", width=2)
    for y in (ay, by):
        pen.line([(128, y), (180, y)], fill="black", width=1)
        pen.line([(132, y + 8), (148, y - 8)], fill="black", width=2)
    pen.text(((ax + bx) / 2, 90), f"{b[0] - a[0]:.1f} mm", fill="black", font=font, anchor="mb")
    side = Image.new("RGB", (240, 40), "white")
    ImageDraw.Draw(side).text((120, 20), f"{b[1] - a[1]:.1f} mm", fill="black", font=font, anchor="mm")
    image.paste(side.rotate(90, expand=True), (85, int((ay + by) / 2) - 120))
    pen.text((190, 25), title, fill="#5B6570", font=small)
    step = next((s for s in (1, 2, 5, 10, 20, 50, 100) if wide / s <= 8), 200)
    foot = image.height - 60
    pen.line([(190, foot), (190 + step * scale, foot)], fill="black", width=5)
    pen.text((200 + step * scale, foot), f"{step} mm", fill="black", font=small, anchor="lm")
    return image


def as_png(image) -> dict:
    out = io.BytesIO()
    image.save(out, "PNG")
    return {"media_type": "image/png", "data": base64.b64encode(out.getvalue()).decode()}


__all__ = ["IMAGES", "SOLIDS", "area", "as_png", "crosses", "drawing", "from_dxf", "from_image", "inset", "section", "simplify", "span", "triangles"]
