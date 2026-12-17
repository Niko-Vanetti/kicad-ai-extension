"""Cuerpo 3D sencillo del módulo para el visor 3D de KiCad.

Si el fabricante da un modelo 3D (STEP o WRL), se usa ese. Si no, se crea
un prisma con el contorno real del módulo: la placa del módulo con su grosor
y, encima, un bloque con la altura de sus componentes, ambos sacados del
datasheet. Se guarda dentro del proyecto (kicad-ai/3d/) y se cuelga del
footprint del conector principal, así se mueve con él.

VRML 2.0: 1 unidad = 2,54 mm, y hacia arriba en pantalla, z hacia arriba de
la placa.
"""

from __future__ import annotations

from pathlib import Path

from .geometry import Point, rotate

UNIT = 2.54
PCB_COLOR = (0.08, 0.35, 0.16)
PARTS_COLOR = (0.25, 0.25, 0.28)


def to_footprint_frame(pts: list[Point], fp_x: float, fp_y: float, orientation: float,
                       back: bool = False) -> list[Point]:
    """Puntos de la placa al marco del footprint (sin giro ni posición)."""
    out = []
    for x, y in pts:
        lx, ly = rotate((x - fp_x, y - fp_y), -orientation)
        if back:
            ly = -ly
        out.append((round(lx, 4), round(ly, 4)))
    return out


def _prism(poly: list[Point], z0: float, z1: float, color) -> str:
    n = len(poly)
    pts = []
    for z in (z0, z1):
        for x, y in poly:
            pts.append(f"{x / UNIT:.5f} {-y / UNIT:.5f} {z / UNIT:.5f}")
    faces = []
    # tapa de abajo y de arriba en abanico (el contorno de un módulo es convexo
    # casi siempre; si no lo es, KiCad lo dibuja igual, con algún triángulo de más)
    for i in range(1, n - 1):
        faces.append(f"0, {i + 1}, {i}, -1")
        faces.append(f"{n}, {n + i}, {n + i + 1}, -1")
    for i in range(n):
        j = (i + 1) % n
        faces.append(f"{i}, {j}, {n + j}, {n + i}, -1")
    r, g, b = color
    return ("Shape {\n appearance Appearance { material Material { diffuseColor "
            f"{r} {g} {b} }} }}\n geometry IndexedFaceSet {{ solid FALSE\n"
            f"  coord Coordinate {{ point [ {', '.join(pts)} ] }}\n"
            f"  coordIndex [ {', '.join(faces)} ] }}\n}}\n")


def module_body_wrl(outline_fp: list[Point], standoff: float, thickness: float,
                    height_top: float | None) -> str:
    body = ["#VRML V2.0 utf8\n# Cuerpo del módulo generado por KiCad AI a partir de su datasheet\n"]
    if _area(outline_fp) < 0:
        outline_fp = list(reversed(outline_fp))
    body.append(_prism(outline_fp, standoff, standoff + thickness, PCB_COLOR))
    if height_top:
        inset = _shrink(outline_fp, 0.5)
        body.append(_prism(inset, standoff + thickness, standoff + thickness + height_top,
                           PARTS_COLOR))
    return "".join(body)


def _area(poly: list[Point]) -> float:
    return sum(poly[i][0] * poly[(i + 1) % len(poly)][1] -
               poly[(i + 1) % len(poly)][0] * poly[i][1] for i in range(len(poly))) / 2


def _shrink(poly: list[Point], d: float) -> list[Point]:
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    out = []
    for x, y in poly:
        dx, dy = x - cx, y - cy
        ln = (dx * dx + dy * dy) ** 0.5 or 1
        out.append((x - dx / ln * d, y - dy / ln * d))
    return out


def write_body(project_dir: Path, name: str, wrl: str) -> tuple[Path, str]:
    """Guarda el modelo en el proyecto y devuelve la ruta que entiende KiCad."""
    d = project_dir / "kicad-ai" / "3d"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{name}.wrl"
    path.write_text(wrl, encoding="utf-8")
    return path, f"${{KIPRJMOD}}/kicad-ai/3d/{name}.wrl"
