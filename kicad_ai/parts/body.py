"""Cuerpo 3D sencillo de un encapsulado, para el visor 3D de KiCad: el bloque de plástico con
sus medidas del datasheet, la marca del pin 1 y las patas que llegan a cada pad."""

from __future__ import annotations

from .footprint import Point, outline

UNIT = 2.54                       # VRML: 1 unidad = 2,54 mm
PLASTIC, METAL, MARK = (0.12, 0.12, 0.13), (0.78, 0.78, 0.76), (0.75, 0.75, 0.75)


def _solid(poly: list[Point], z0: float, z1: float, color) -> str:
    """Prisma recto; las tapas las parte el visor, así que valen polígonos con entrantes."""
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1])) > 0:
        poly = poly[::-1]                       # y crece hacia abajo en la huella
    n = len(poly)
    pts = ", ".join(f"{x / UNIT:.5f} {-y / UNIT:.5f} {z / UNIT:.5f}" for z in (z0, z1) for x, y in poly)
    faces = [" ".join(f"{i}," for i in reversed(range(n))) + " -1",
             " ".join(f"{n + i}," for i in range(n)) + " -1"]
    faces += [f"{i}, {(i + 1) % n}, {n + (i + 1) % n}, {n + i}, -1" for i in range(n)]
    r, g, b = color
    return ("Shape {\n appearance Appearance { material Material { diffuseColor "
            f"{r} {g} {b} specularColor 0.2 0.2 0.2 shininess 0.3 }} }}\n"
            " geometry IndexedFaceSet { solid FALSE convex FALSE\n"
            f"  coord Coordinate {{ point [ {pts} ] }}\n  coordIndex [ {', '.join(faces)} ] }}\n}}\n")


def _box(x0, y0, x1, y1) -> list[Point]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def body_wrl(pads: list[dict], body: dict) -> str:
    """body: {w, l, h, standoff, lead}: medidas en mm; lead es el grosor de la pata."""
    a, b = float(body["w"]) / 2, float(body["l"]) / 2
    height, lead = float(body["h"]), float(body.get("lead") or 0.2)
    low = float(body.get("standoff") or 0.02)
    if not (0.2 <= height <= 60 and low < height):
        raise ValueError("La altura del cuerpo (h) no es razonable")
    parts = ["#VRML V2.0 utf8\n# Cuerpo generado por KiCad AI con las medidas del datasheet\n",
             _solid(_box(-a, -b, a, b), low, height, PLASTIC)]
    for p in pads:
        shape = outline(p)
        xs, ys = [q[0] for q in shape], [q[1] for q in shape]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        if p.get("drill"):
            r = p["drill"] * 0.4
            parts.append(_solid(_box(p["x"] - r, p["y"] - r, p["x"] + r, p["y"] + r), -2.5, height / 2, METAL))
            continue
        gull = low >= 0.04 and (x1 > a + 0.4 or x0 < -a - 0.4 or y1 > b + 0.4 or y0 < -b - 0.4)
        if not gull:                            # pad bajo el cuerpo: solo asoma su metal
            clipped = [(min(max(x, -a - 0.005), a + 0.005), min(max(y, -b - 0.005), b + 0.005))
                       for x, y in shape]
            parts.append(_solid(clipped, 0, max(lead, low + 0.005), METAL))
            continue
        flat = x1 > a + 0.4 or x0 < -a - 0.4    # la pata sale en x o en y
        out = 1 if (p["x"] if flat else p["y"]) > 0 else -1
        edge = (a if flat else b)
        far = max(abs(x0), abs(x1)) if flat else max(abs(y0), abs(y1))
        side = (y0, y1) if flat else (x0, x1)
        mid, half = sum(side) / 2, (side[1] - side[0]) * 0.4
        foot = max(far - 0.25, edge + 0.3)
        knee = edge + (foot - edge) * 0.45

        def bar(u0, u1, z0, z1):
            u0, u1 = sorted((u0 * out, u1 * out))
            box = _box(u0, mid - half, u1, mid + half) if flat else _box(mid - half, u0, mid + half, u1)
            parts.append(_solid(box, z0, z1, METAL))
        top = (low + height) / 2
        bar(edge - 0.05, knee + lead / 2, top - lead / 2, top + lead / 2)
        bar(knee - lead / 2, knee + lead / 2, 0, top)
        bar(knee, foot, 0, lead)
    first = next((p for p in pads if p["num"] in ("1", "A1", "K")), pads[0] if pads else {"x": -a, "y": -b})
    size = min(a, b) * 0.16
    mx = max(-a + 2 * size, min(a - 2 * size, first["x"]))
    my = max(-b + 2 * size, min(b - 2 * size, first["y"]))
    parts.append(_solid(outline({"shape": "circle", "x": mx, "y": my, "w": 2 * size, "h": 2 * size,
                                 "rot": 0}), height, height + 0.01, MARK))
    return "".join(parts)
