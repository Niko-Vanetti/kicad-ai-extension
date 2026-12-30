"""Lectura de las huellas de un .kicad_pcb guardado por KiCad 10.

No hace falta KiCad abierto: el archivo es texto (expresiones S). Desde
KiCad 7 la huella guarda todos los campos del símbolo (por ejemplo "LCSC"),
y los atributos de fabricación (SMD, agujero pasante, excluir de BOM, excluir
de archivos de posición, no montar).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..modules.sexpr import without_fill

_TOKEN = re.compile(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()"]+')


_ESC = {"n": "\n", "t": "\t"}


def _unescape(s: str) -> str:
    if "\\" not in s:
        return s
    return re.sub(r"\\(.)", lambda m: _ESC.get(m.group(1), m.group(1)), s)


def parse_sexpr(text: str):
    stack: list[list] = [[]]
    for tok in _TOKEN.findall(text):
        if tok == "(":
            stack.append([])
        elif tok == ")":
            if len(stack) == 1:
                raise ValueError("Paréntesis de más en el archivo")
            node = stack.pop()
            stack[-1].append(node)
        elif tok.startswith('"'):
            stack[-1].append(_unescape(tok[1:-1]))
        else:
            stack[-1].append(tok)
    if len(stack) != 1:
        raise ValueError("Faltan paréntesis de cierre en el archivo")
    return stack[0][0] if stack[0] else []


def _children(node, name):
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == name]


def _child(node, name):
    found = _children(node, name)
    return found[0] if found else None


@dataclass
class Pad:
    """Una patilla en el dibujo de la biblioteca: sin girar, vista desde arriba y con Y hacia arriba (mm)."""
    num: str
    name: str                  # nombre de la patilla en el símbolo («K», «GND»); "" si no lo tiene
    x: float
    y: float
    w: float
    h: float
    drill: bool = False


@dataclass
class Footprint:
    ref: str
    value: str
    lib_id: str
    layer: str                 # "F.Cu" o "B.Cu"
    x: float                   # mm, coordenadas de KiCad (Y hacia abajo)
    y: float
    rotation: float            # grados, antihorario, como en el archivo
    smd: bool = False
    through_hole: bool = False
    exclude_from_bom: bool = False
    exclude_from_pos: bool = False
    dnp: bool = False
    board_only: bool = False
    fields: dict[str, str] = field(default_factory=dict)
    pads: list[Pad] = field(default_factory=list)

    @property
    def package(self) -> str:
        return self.lib_id.split(":", 1)[-1]

    @property
    def bottom(self) -> bool:
        return self.layer.startswith("B.")


@dataclass
class Board:
    path: str
    footprints: list[Footprint]
    copper_layers: int
    aux_origin: tuple[float, float] | None
    thickness: float | None


def read_board(path: str | Path) -> Board:
    text = Path(path).read_text(encoding="utf-8")
    return parse_board(text, str(path))


def parse_board(text: str, path: str = "<texto>") -> Board:
    root = parse_sexpr(without_fill(text))
    if not root or root[0] != "kicad_pcb":
        raise ValueError("No es un archivo .kicad_pcb")
    layers = _child(root, "layers")
    copper = 0
    if layers:
        for lay in layers[1:]:
            if isinstance(lay, list) and len(lay) > 1 and str(lay[1]).endswith(".Cu"):
                copper += 1
    setup = _child(root, "setup") or []
    aux = _child(setup, "aux_axis_origin") if setup else None
    general = _child(root, "general") or []
    thick = _child(general, "thickness") if general else None
    fps = [_footprint(n) for n in _children(root, "footprint")]
    return Board(path=path, footprints=[f for f in fps if f is not None], copper_layers=copper,
                 aux_origin=(float(aux[1]), float(aux[2])) if aux else None,
                 thickness=float(thick[1]) if thick else None)


def _footprint(node) -> Footprint | None:
    lib_id = node[1] if len(node) > 1 and isinstance(node[1], str) else ""
    layer = (_child(node, "layer") or [None, "F.Cu"])[1]
    at = _child(node, "at") or ["at", "0", "0"]
    x, y = float(at[1]), float(at[2])
    rot = float(at[3]) if len(at) > 3 and _is_num(at[3]) else 0.0
    fields: dict[str, str] = {}
    for prop in _children(node, "property"):
        if len(prop) >= 3 and isinstance(prop[1], str) and isinstance(prop[2], str):
            fields[prop[1]] = prop[2]
    # KiCad 5/6 guardaban la referencia en fp_text; KiCad 10 usa property.
    for txt in _children(node, "fp_text"):
        if len(txt) >= 3 and txt[1] in ("reference", "value"):
            fields.setdefault("Reference" if txt[1] == "reference" else "Value", txt[2])
    attr = _child(node, "attr") or []
    flags = set(a for a in attr[1:] if isinstance(a, str))
    for a in attr[1:]:
        if isinstance(a, list) and a:
            flags.add(a[0])
    flags |= {c[0] for c in node[1:] if isinstance(c, list) and c and c[0] in ("dnp",)
              and (len(c) == 1 or c[1] in ("yes", "true"))}
    ref = fields.get("Reference", "")
    if not ref:
        return None
    return Footprint(ref=ref, value=fields.get("Value", ""), lib_id=lib_id, layer=layer,
                     x=x, y=y, rotation=rot, smd="smd" in flags,
                     through_hole="through_hole" in flags,
                     exclude_from_bom="exclude_from_bom" in flags,
                     exclude_from_pos="exclude_from_pos_files" in flags,
                     dnp="dnp" in flags, board_only="board_only" in flags, fields=fields,
                     pads=_pads(node, rot, str(layer).startswith("B.")))


def _pads(node, rot: float, bottom: bool) -> list[Pad]:
    """Las patillas con número. KiCad guarda la cara de abajo reflejada (Y) y el giro ya sumado: se deshace."""
    out = []
    for pad in _children(node, "pad"):
        at, size = _child(pad, "at"), _child(pad, "size")
        if not at or not size or not pad[1]:
            continue
        w, h = float(size[1]), float(size[2])
        turn = (float(at[3]) if len(at) > 3 and _is_num(at[3]) else 0.0) - rot
        if abs(turn % 180 - 90) < 45:
            w, h = h, w
        x, y = float(at[1]), float(at[2])
        name = (_child(pad, "pinfunction") or ["", ""])[1]
        out.append(Pad(str(pad[1]), str(name), x, y if bottom else -y, w, h, _child(pad, "drill") is not None))
    return out


def _is_num(s) -> bool:
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False
