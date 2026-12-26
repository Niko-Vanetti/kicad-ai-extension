"""Colocación del módulo en la PCB abierta en KiCad 10, por la API (kipy).

Paso previo: la hoja del módulo ya está en el esquema y el usuario pasó los
cambios a la PCB (Herramientas > Actualizar PCB desde el esquema, F8). Así
los footprints existen en la placa con sus nets y los campos KAI.Module y
KAI.Part que los identifican.

Aquí se mueven esos footprints para que cada pad quede debajo del pin del
módulo y cada agujero debajo del suyo, se dibuja el contorno del módulo en
serigrafía y fabricación y se agrupa todo. Va en un solo paso de deshacer.
Después se vuelve a leer la placa desde KiCad y se miden los pads de verdad.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import fab as fabmod
from .geometry import (Pad, Placement, fit_footprint, outside_point_near, rotate)
from .model3d import module_body_wrl, to_footprint_frame, write_body
from .schematic import FIELD_MODULE, FIELD_PART
from .spec import parse_spec, point_in_polygon

NM = 1_000_000


class PcbError(Exception):
    pass


def _kipy():
    from kipy.board_types import (BoardSegment, BoardText, Field, FootprintInstance,
                                  Footprint3DModel, Group, Pad as KPad)
    from kipy.geometry import Angle, Vector2
    from kipy.proto.board import board_types_pb2 as bt
    return {"BoardSegment": BoardSegment, "BoardText": BoardText, "Field": Field,
            "FootprintInstance": FootprintInstance, "Footprint3DModel": Footprint3DModel,
            "Group": Group, "Pad": KPad, "Angle": Angle, "Vector2": Vector2, "bt": bt}


def field_value(fp, name: str) -> str | None:
    k = _kipy()
    for item in fp.definition.items:
        if isinstance(item, k["Field"]) and item.name == name:
            return item.text.value
    return None


def _is_back(fp) -> bool:
    return fp.layer == _kipy()["bt"].BL_B_Cu


def _mm(v) -> tuple[float, float]:
    return (v.x / NM, v.y / NM)


def local_pads(fp) -> list[Pad]:
    """Pads del footprint en su propio marco (como en la biblioteca),
    calculados desde la placa."""
    px, py = _mm(fp.position)
    orient = fp.orientation.degrees
    back = _is_back(fp)
    out = []
    for pad in fp.definition.pads:
        x, y = _mm(pad.position)
        lx, ly = rotate((x - px, y - py), -orient)
        if back:
            ly = -ly
        drill = pad.padstack.drill.diameter.x / NM if pad.padstack.drill.diameter.x else None
        out.append(Pad(pad.number, round(lx, 4), round(ly, 4), drill))
    return out


@dataclass
class PlaceResult:
    moved: dict[str, dict[str, Any]]
    verify: dict[str, dict[str, Any]]
    warnings: list[str] = field(default_factory=list)
    model3d: str | None = None
    group: str | None = None

    @property
    def ok(self) -> bool:
        return all(v.get("ok") for v in self.verify.values())

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "moved": self.moved, "verify": self.verify,
                "warnings": self.warnings, "model3d": self.model3d, "group": self.group}


def find_module_footprints(board, instance: str) -> dict[str, Any]:
    out = {}
    for fp in board.get_footprints():
        if field_value(fp, FIELD_MODULE) == instance:
            key = field_value(fp, FIELD_PART)
            if key:
                out[key] = fp
    return out


def _targets(spec, placement: Placement) -> dict[str, dict[str, tuple[float, float]]]:
    t = {}
    for c in spec.connectors:
        t[c.id] = {p.number: placement.to_board((p.x, p.y)) for p in c.pins}
    for h in spec.holes:
        t[h.id] = {"": placement.to_board((h.x, h.y))}
    return t


def place_module(board, record: dict, x: float, y: float, rotation: float = 0.0,
                 side: str = "top", project_dir: str | Path | None = None,
                 origin: str = "center", fab: fabmod.FabProfile = fabmod.JLCPCB,
                 add_3d: bool = True) -> PlaceResult:
    """Coloca el módulo con su centro (o el origen de su dibujo) en (x, y) mm."""
    k = _kipy()
    Vector2, Angle = k["Vector2"], k["Angle"]
    spec, errors, _ = parse_spec(record["spec"])
    if errors:
        raise PcbError("La descripción guardada del módulo tiene errores: " + "; ".join(errors))
    plan = record["plan"]
    instance = record["sheet"]["instance"]
    fps = find_module_footprints(board, instance)
    parts = {p["key"]: p for p in plan["parts"]}
    missing = [key for key in parts if key not in fps]
    if missing:
        raise PcbError("No encuentro en la placa: " + ", ".join(
            f"{record['sheet']['refs'].get(m, m)}" for m in missing) +
            ". Trae las piezas con pcb_make (stages=[\"piezas\"]) o, sin esa herramienta, con F8 en el editor de placas, "
            "y vuelve a pedirlo.")
    if side not in ("top", "bottom"):
        raise PcbError("side debe ser top o bottom")
    if origin == "center":
        from .geometry import placement_for_center
        placement = placement_for_center(spec, x, y, rotation, side)
    else:
        placement = Placement(x, y, rotation, side)
    targets = _targets(spec, placement)
    want_back = side == "bottom"

    flip = [fp for fp in fps.values() if _is_back(fp) != want_back]
    if flip:
        board.flip_items(flip)
        fps = find_module_footprints(board, instance)

    commit = board.begin_commit()
    moved: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    changed = []
    try:
        for key, part in parts.items():
            fp = fps[key]
            if part["kind"] == "connector" and part["aligned"]:
                pads = local_pads(fp)
                f = fit_footprint(pads, targets[key], rotation, want_back,
                                  require_mapping=part["pad_pin"])
                if f.residual > 0.01:
                    raise PcbError(f"{key}: los pads no encajan con el módulo (diferencia "
                                   f"{f.residual} mm). La placa no se tocó.")
                fp.orientation = Angle.from_degrees(f.orientation)
                fp.position = Vector2.from_xy_mm(f.x, f.y)
                moved[key] = {"ref": fp.reference_field.text.value, "x": f.x, "y": f.y,
                              "orientation": f.orientation}
            elif part["kind"] == "connector":
                c = next(c for c in spec.connectors if c.id == key)
                center = (sum(p.x for p in c.pins) / c.count, sum(p.y for p in c.pins) / c.count)
                tb = placement.to_board(center)
                poly = placement.to_board_many(spec.outline)
                pt, ang = outside_point_near(poly, tb, 4.0)
                fp.orientation = Angle.from_degrees(_snap90(ang - 90))
                fp.position = Vector2.from_xy_mm(*pt)
                moved[key] = {"ref": fp.reference_field.text.value, "x": pt[0], "y": pt[1],
                              "orientation": _snap90(ang - 90), "note": "cable: junto al módulo"}
                warnings.append(f"{fp.reference_field.text.value} va por cable: lo dejé junto al "
                                "borde del módulo; muévelo a donde llegue el cable")
            else:
                hx, hy = targets[key][""]
                fp.position = Vector2.from_xy_mm(hx, hy)
                drill = part["checks"].get("board_drill")
                if drill:
                    _set_hole(fp, drill)
                moved[key] = {"ref": fp.reference_field.text.value, "x": hx, "y": hy,
                              **({"drill": drill} if drill else {})}
            changed.append(fp)
        model_path = None
        if add_3d and project_dir:
            model_path = _attach_body(fps, parts, spec, placement, Path(project_dir), instance,
                                      want_back, warnings, k)
        group_name = f"Módulo {spec.name} (KiCad AI)"
        _remove_group(board, group_name, k)
        board.update_items(changed)
        shapes = _outline_shapes(spec, placement, want_back, k)
        created = board.create_items(shapes)
        board.push_commit(commit, f"KiCad AI: colocar módulo {spec.name}")
    except Exception:
        board.drop_commit(commit)
        raise

    # El grupo va en un paso aparte: dentro del mismo paso KiCad resuelve sus miembros
    # contra los footprints de antes de moverlos y contra un contorno que aún no existe,
    # y al confirmar el grupo queda vacío (KiCad 10.0.9).
    commit = board.begin_commit()
    try:
        g = k["Group"]()
        g._proto.name = group_name
        g.items = list(find_module_footprints(board, instance).values()) + list(created)
        board.create_items([g])
        board.push_commit(commit, f"KiCad AI: agrupar módulo {spec.name}")
    except Exception:
        board.drop_commit(commit)
        warnings.append("no pude agrupar el módulo; el resto quedó colocado")

    verify = verify_module(board, record, placement)
    warnings += _neighbours(board, spec, placement, set(fps_ids(fps)))
    warnings += _edge_warnings(board, spec, placement, fab)
    return PlaceResult(moved, verify, warnings, model_path, group_name)


def fps_ids(fps: dict) -> list[str]:
    return [str(fp.id.value) for fp in fps.values()]


def _snap90(a: float) -> float:
    v = round(a / 90) * 90 % 360
    return v - 360 if v > 180 else v


def _set_hole(fp, drill: float) -> None:
    v = _kipy()["Vector2"].from_xy_mm(drill, drill)
    for pad in fp.definition.pads:
        if pad.padstack.drill.diameter.x:
            pad.padstack.drill.diameter = v
            for layer in pad.padstack.copper_layers:
                if layer.size.x < v.x:
                    layer.size = v


def verify_module(board, record: dict, placement: Placement) -> dict[str, dict[str, Any]]:
    """Vuelve a leer la placa y mide cada pad contra el pin del módulo."""
    spec, _, _ = parse_spec(record["spec"])
    targets = _targets(spec, placement)
    fps = find_module_footprints(board, record["sheet"]["instance"])
    out = {}
    for part in record["plan"]["parts"]:
        key = part["key"]
        fp = fps.get(key)
        if fp is None:
            out[key] = {"ok": False, "why": "no está en la placa"}
            continue
        if part["kind"] == "connector" and not part["aligned"]:
            out[key] = {"ok": True, "why": "va por cable"}
            continue
        worst = 0.0
        if part["kind"] == "hole":
            hx, hy = targets[key][""]
            px, py = _mm(fp.position)
            worst = math.hypot(px - hx, py - hy)
        else:
            pads = {p.number: _mm(p.position) for p in fp.definition.pads}
            for pad, pin in part["pad_pin"].items():
                tx, ty = targets[key][pin]
                px, py = pads[pad]
                worst = max(worst, math.hypot(px - tx, py - ty))
        out[key] = {"ok": worst <= 0.001, "worst_mm": round(worst, 4)}
    return out


def _seg(k, a, b, layer, width):
    s = k["BoardSegment"]()
    s.start = k["Vector2"].from_xy_mm(*a)
    s.end = k["Vector2"].from_xy_mm(*b)
    s.layer = layer
    s.attributes.stroke.width = int(width * NM)
    return s


def _outline_shapes(spec, placement: Placement, back: bool, k) -> list:
    bt = k["bt"]
    silk = bt.BL_B_SilkS if back else bt.BL_F_SilkS
    fabl = bt.BL_B_Fab if back else bt.BL_F_Fab
    poly = placement.to_board_many(spec.outline)
    shapes = []
    for layer, w in ((silk, 0.12), (fabl, 0.1)):
        for i in range(len(poly)):
            shapes.append(_seg(k, poly[i], poly[(i + 1) % len(poly)], layer, w))
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    t = k["BoardText"]()
    t.value = spec.name + (f" (alto {spec.height_top} mm)" if spec.height_top else "")
    t.position = k["Vector2"].from_xy_mm(cx, cy)
    t.layer = fabl
    t.attributes.size = k["Vector2"].from_xy_mm(1.0, 1.0)
    shapes.append(t)
    return shapes


def _remove_group(board, name: str, k) -> None:
    """Quita el grupo anterior del módulo y el contorno que dibujamos con él."""
    try:
        groups = board.get_groups()
    except Exception:
        # kipy falla al leer un grupo que se quedó sin miembros: se busca sin ellos.
        from kipy.proto.common.types import KiCadObjectType
        groups = board.get_items(types=[KiCadObjectType.KOT_PCB_GROUP])
    for g in groups:
        if g.name == name:
            old_shapes = [i for i in g.items if not isinstance(i, k["FootprintInstance"])]
            if old_shapes:
                board.remove_items(old_shapes)
            board.remove_items([g])


def _attach_body(fps, parts, spec, placement, project_dir: Path, instance: str, back: bool,
                 warnings: list[str], k) -> str | None:
    main = next((key for key, p in parts.items() if p["kind"] == "connector" and p["aligned"]),
                None) or next((key for key, p in parts.items() if p["kind"] == "hole"), None)
    if main is None:
        return None
    fp = fps[main]
    if spec.model3d and spec.model3d.get("path"):
        path = spec.model3d["path"]
        warnings.append("uso el modelo 3D del fabricante; revisa en el visor 3D que su "
                        "orientación coincida")
        outline_fp = None
    else:
        stand = (spec.raw.get("mechanical") or {}).get("stack_height")
        if stand is None:
            warnings.append("el datasheet no da la altura de montaje: dibujo el módulo apoyado "
                            "sobre la placa; dime la altura del zócalo o separadores para corregirlo")
            stand = 0.0
        px, py = _mm(fp.position)
        poly = placement.to_board_many(spec.outline)
        outline_fp = to_footprint_frame(poly, px, py, fp.orientation.degrees, back)
        wrl = module_body_wrl(outline_fp, float(stand), spec.thickness, spec.height_top)
        _, path = write_body(project_dir, instance.replace("@", "_"), wrl)
    fp.definition.items = [i for i in fp.definition.items
                           if not (isinstance(i, k["Footprint3DModel"]) and i.filename == path)]
    model = k["Footprint3DModel"]()
    model.filename = path
    model.visible = True
    model.opacity = 1.0
    model.scale.x = model.scale.y = model.scale.z = 1.0
    fp.definition.add_item(model)
    return path


def _neighbours(board, spec, placement: Placement, own: set[str]) -> list[str]:
    poly = placement.to_board_many(spec.outline)
    out = []
    for fp in board.get_footprints():
        if str(fp.id.value) in own:
            continue
        x, y = _mm(fp.position)
        if point_in_polygon(x, y, poly):
            h = spec.height_bottom
            out.append(f"{fp.reference_field.text.value} queda debajo del módulo" +
                       (f"; por debajo el módulo ocupa {h} mm" if h is not None else
                        "; el datasheet no da la altura por debajo del módulo"))
    return out


def _edge_warnings(board, spec, placement: Placement, fab: fabmod.FabProfile) -> list[str]:
    from kipy.board_types import to_concrete_board_shape
    bt = _kipy()["bt"]
    edges = []
    for raw in board.get_shapes():
        s = to_concrete_board_shape(raw)
        if s is None or s.layer != bt.BL_Edge_Cuts:
            continue
        if hasattr(s, "start") and hasattr(s, "end"):
            edges.append((_mm(s.start), _mm(s.end)))
        elif hasattr(s, "top_left") and hasattr(s, "bottom_right"):
            (x1, y1), (x2, y2) = _mm(s.top_left), _mm(s.bottom_right)
            c = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
            edges += [(c[i], c[(i + 1) % 4]) for i in range(4)]
    if not edges:
        return []
    out = []
    for h in spec.holes:
        hx, hy = placement.to_board((h.x, h.y))
        d = min(_dist_seg((hx, hy), a, b) for a, b in edges)
        chk = fabmod.edge_check(d, h.diameter / 2, fab)
        if not chk["ok"]:
            out.append(f"el agujero {h.id} queda a {chk['copper_to_edge_mm']} mm del borde; "
                       f"{fab.name} pide al menos {chk['required_mm']} mm")
    return out


def _dist_seg(p, a, b) -> float:
    (x, y), (x1, y1), (x2, y2) = p, a, b
    dx, dy = x2 - x1, y2 - y1
    if dx == dy == 0:
        return math.hypot(x - x1, y - y1)
    t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
