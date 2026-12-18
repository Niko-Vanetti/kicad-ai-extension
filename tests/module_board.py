"""Placa de prueba con los footprints de un módulo, como queda tras pasar el
esquema a la PCB (F8): campos KAI.Module y KAI.Part, nets en los pads.

Con placement, además deja cada pieza encajada bajo el módulo y el grupo que
crea la colocación, como si se hubiera colocado y guardado la placa.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from kicad_ai.modules import sexpr
from kicad_ai.modules.geometry import Pad, fit_footprint, placement_for_center
from kicad_ai.modules.schematic import FIELD_MODULE, FIELD_PART
from kicad_ai.modules.spec import parse_spec

HEADER = """(kicad_pcb (version 20250926) (generator "pcbnew") (generator_version "10.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user "F.Silkscreen")
    (7 "B.SilkS" user "B.Silkscreen") (1 "F.Mask" user) (3 "B.Mask" user)
    (25 "Edge.Cuts" user) (35 "F.Fab" user) (33 "B.Fab" user))
  (setup (pad_to_mask_clearance 0))
"""


def _prop(name: str, value: str, hide: bool = True) -> list:
    node = ["property", name, value, ["at", 0, 0, 0], ["layer", "F.Fab"]]
    if hide:
        node.append(["hide", "yes"])
    return node


def footprint_node(index, lib_id: str, ref: str, instance: str, key: str,
                   x: float, y: float, angle: float, pad_signal: dict[str, str]) -> tuple[list, str]:
    info = index.footprint(lib_id)
    tree = info.node
    uid = str(uuid.uuid4())
    node: list = ["footprint", lib_id, ["layer", "F.Cu"], ["uuid", uid], ["at", x, y, angle],
                  _prop("Reference", ref, hide=False), _prop("Value", ref),
                  _prop(FIELD_MODULE, instance), _prop(FIELD_PART, key)]
    for pad in sexpr.children(tree, "pad"):
        pad = [p for p in pad if not (isinstance(p, list) and p and p[0] in ("net", "uuid"))]
        net = pad_signal.get(str(pad[1]))
        if net:
            pad.append(["net", net])
        node.append(pad)
    return node, uid


def module_board(path: Path, record: dict, index, outline=(0.0, 0.0, 80.0, 60.0),
                 placement: dict | None = None,
                 shift: dict[str, tuple[float, float]] | None = None) -> Path:
    spec, _, _ = parse_spec(record["spec"])
    instance = record["sheet"]["instance"]
    nodes, uids = [], []
    plc = None
    if placement:
        plc = placement_for_center(spec, placement["x"], placement["y"],
                                   placement.get("rotation", 0.0), placement.get("side", "top"))
    for i, part in enumerate(record["plan"]["parts"]):
        ref = record["sheet"]["refs"].get(part["key"], part["key"])
        x, y, a = 100.0 + 8 * i, 100.0, 0.0
        if plc is not None and part["aligned"]:
            if part["kind"] == "hole":
                h = next(h for h in spec.holes if h.id == part["key"])
                x, y = plc.to_board((h.x, h.y))
            else:
                c = next(c for c in spec.connectors if c.id == part["key"])
                info = index.footprint(part["footprint"])
                pads = [Pad(p["number"], p["x"], p["y"], p["drill"]) for p in info.pads
                        if p["number"] and p["number"] != "MP"]
                targets = {p.number: plc.to_board((p.x, p.y)) for p in c.pins}
                f = fit_footprint(pads, targets, plc.rotation, False,
                                  require_mapping=part["pad_pin"])
                x, y, a = f.x, f.y, f.orientation
        dx, dy = (shift or {}).get(part["key"], (0.0, 0.0))
        x, y = x + dx, y + dy
        node, uid = footprint_node(index, part["footprint"], ref, instance, part["key"],
                                   round(x, 4), round(y, 4), a, part["pad_signal"])
        nodes.append(node)
        uids.append(uid)
    x1, y1, x2, y2 = outline
    text = HEADER
    text += (f'  (gr_rect (start {x1} {y1}) (end {x2} {y2}) (stroke (width 0.1) (type solid))'
             f' (fill no) (layer "Edge.Cuts") (uuid "{uuid.uuid4()}"))\n')
    for n in nodes:
        text += "  " + sexpr.dumps(n, 1).strip() + "\n"
    if placement:
        members = " ".join(f'"{u}"' for u in uids)
        text += (f'  (group "Módulo {spec.name} (KiCad AI)" (uuid "{uuid.uuid4()}")'
                 f' (members {members}))\n')
    text += ")\n"
    path.write_text(text, encoding="utf-8")
    return path
