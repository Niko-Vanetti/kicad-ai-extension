"""BOM y CPL (pick and place) con el formato que pide la fábrica.

BOM: Comment, Designator, Footprint, JLCPCB Part # (una fila por pieza igual).
CPL: Designator, Mid X, Mid Y, Layer, Rotation (mm, grados antihorarios).

La fábrica coloca el centro de su huella en Mid X/Y y la gira según el dibujo de su
biblioteca: si la pieza se comprobó (review.py) se usan ese centro y ese giro; si no, el
centro de las patillas y la tabla comunitaria.

Las coordenadas usan el mismo origen que los gerbers: absoluto, o el origen
de taladros/auxiliar si se pide. El eje Y se invierte porque KiCad dibuja con
Y hacia abajo y los gerbers usan Y hacia arriba.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field

from .orient import Fit, middle
from .pcbfile import Board, Footprint
from .profile import FabProfile


def short_refs(refs: list[str]) -> str:
    return ", ".join(refs[:8]) + (f" y {len(refs) - 8} más" if len(refs) > 8 else "")


def natural_key(ref: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", ref)]


def part_number(fp: Footprint, fab: FabProfile) -> str:
    for name in fab.assembly["part_fields"]:
        for key, val in fp.fields.items():
            if key.strip().lower() == name.lower() and val.strip():
                return val.strip()
    return ""


_LCSC = re.compile(r"^C\d{1,9}$")


def valid_part_number(pn: str) -> bool:
    return bool(_LCSC.match(pn or ""))


def _field_float(fp: Footprint, names: list[str]) -> float | None:
    for name in names:
        for key, val in fp.fields.items():
            if key.strip().lower() == name.lower() and val.strip():
                try:
                    return float(val.strip())
                except ValueError:
                    return None
    return None


def _field_xy(fp: Footprint, names: list[str]) -> tuple[float, float] | None:
    for name in names:
        for key, val in fp.fields.items():
            if key.strip().lower() == name.lower() and val.strip():
                parts = re.split(r"[;,]", val)
                try:
                    return float(parts[0]), float(parts[1])
                except (ValueError, IndexError):
                    return None
    return None


def rotation_correction(package: str, fab: FabProfile) -> float:
    table = fab.assembly.get("rotation_corrections", {}).get("first_match", [])
    for entry in table:
        if re.search(entry["pattern"], package):
            return float(entry["degrees"])
    return 0.0


def _norm(angle: float) -> float:
    a = round(angle % 360, 3)
    return 0.0 if a == 360 else a


@dataclass
class PlacementRow:
    designator: str
    mid_x: float
    mid_y: float
    layer: str
    rotation: float
    notes: list[str] = field(default_factory=list)


@dataclass
class BomRow:
    comment: str
    designators: list[str]
    footprint: str
    part: str
    through_hole: bool = False

    @property
    def quantity(self) -> int:
        return len(self.designators)


def build_cpl(board: Board, fab: FabProfile, use_aux_origin: bool = False,
              apply_corrections: bool = True, fits: dict[str, Fit] | None = None) -> tuple[list[PlacementRow], list[str]]:
    asm = fab.assembly
    ox, oy = (board.aux_origin if (use_aux_origin and board.aux_origin) else (0.0, 0.0))
    rows: list[PlacementRow] = []
    warnings: list[str] = []
    if use_aux_origin and not board.aux_origin:
        warnings.append("La placa no tiene origen de taladros; se usó el origen absoluto.")
    for fp in board.footprints:
        if fp.exclude_from_pos or fp.dnp or fp.board_only:
            continue
        notes = []
        exact = (fits or {}).get(fp.ref)
        if exact is not None and exact.state != "ok":
            exact = None
        field_rot = _field_float(fp, asm["rotation_fields"])
        if field_rot is not None:
            corr = field_rot
            notes.append(f"corrección de rotación del campo: {field_rot:g}°")
            if exact and (exact.turn - corr) % 360:
                notes.append(f"la biblioteca de la fábrica pide {exact.turn:g}°")
        elif exact:
            corr = exact.turn
            notes.append(f"comprobada con la biblioteca de la fábrica: {corr:g}°")
        elif apply_corrections:
            corr = rotation_correction(fp.package, fab)
            if corr:
                notes.append(f"corrección de rotación por paquete: {corr:g}°")
        else:
            corr = 0.0
        if fp.bottom and asm.get("bottom_rotation") == "mirror":
            rot = _norm(180 - fp.rotation + corr)         # abajo se mide mirando esa cara de frente
        else:
            rot = _norm(fp.rotation + corr)
        # En el marco de la huella sin girar (Y hacia arriba); abajo está reflejada.
        dx, dy = (exact.dx, exact.dy) if exact else middle(fp.pads)
        if off := _field_xy(fp, asm["position_fields"]):
            dx, dy = dx + off[0], dy + off[1]
            notes.append(f"desplazamiento del campo: {off[0]:g}, {off[1]:g} mm")
        a, side = math.radians(fp.rotation), -1 if fp.bottom else 1
        x = fp.x - ox + dx * math.cos(a) - side * dy * math.sin(a)
        y = -(fp.y - oy) + dx * math.sin(a) + side * dy * math.cos(a)
        rows.append(PlacementRow(fp.ref, round(x, 4), round(y, 4),
                                 asm["layer_names"]["bottom" if fp.bottom else "top"],
                                 rot, notes))
    rows.sort(key=lambda r: natural_key(r.designator))
    if any(r.layer == asm["layer_names"]["bottom"] for r in rows):
        warnings.append(asm.get("bottom_rotation_note", ""))
    return rows, [w for w in warnings if w]


def build_bom(board: Board, fab: FabProfile, overrides: dict[str, str] | None = None
              ) -> tuple[list[BomRow], dict]:
    overrides = overrides or {}
    groups: dict[tuple, BomRow] = {}
    missing, bad, excluded = [], [], []
    for fp in board.footprints:
        if fp.exclude_from_bom or fp.dnp or fp.board_only:
            excluded.append(fp.ref)
            continue
        pn = overrides.get(fp.ref) or part_number(fp, fab)
        if not pn:
            missing.append(fp.ref)
        elif not valid_part_number(pn):
            bad.append({"ref": fp.ref, "value": pn})
        key = (fp.value, fp.package, pn)
        row = groups.get(key)
        if row is None:
            row = groups[key] = BomRow(fp.value, [], fp.package, pn, fp.through_hole)
        row.designators.append(fp.ref)
    rows = sorted(groups.values(), key=lambda r: natural_key(sorted(r.designators, key=natural_key)[0]))
    for r in rows:
        r.designators.sort(key=natural_key)
    report = {"lines": len(rows), "parts": sum(r.quantity for r in rows),
              "missing_part_number": sorted(missing, key=natural_key),
              "invalid_part_number": bad,
              "excluded": sorted(excluded, key=natural_key),
              "through_hole": sorted((d for r in rows if r.through_hole for d in r.designators),
                                     key=natural_key),
              "overrides_used": {k: v for k, v in overrides.items()
                                 if any(k in r.designators for r in rows)}}
    return rows, report


def bom_csv(rows: list[BomRow], fab: FabProfile) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(fab.assembly["bom_headers"])
    for r in rows:
        w.writerow([r.comment, ",".join(r.designators), r.footprint, r.part])
    return out.getvalue()


def cpl_csv(rows: list[PlacementRow], fab: FabProfile) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(fab.assembly["cpl_headers"])
    for r in rows:
        w.writerow([r.designator, f"{r.mid_x:.4f}", f"{r.mid_y:.4f}", r.layer, f"{r.rotation:g}"])
    return out.getvalue()
