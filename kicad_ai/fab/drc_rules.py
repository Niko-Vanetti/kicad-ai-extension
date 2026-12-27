"""Reglas de la fábrica como reglas propias de KiCad 10 (archivo .kicad_dru).

KiCad lee el archivo <proyecto>.kicad_dru cada vez que corre el DRC, tanto
desde el editor como con `kicad-cli pcb drc`. Las reglas de la extensión van
entre dos marcas para poder cambiarlas sin tocar las reglas que la persona ya
tenga. En KiCad, si dos reglas aplican al mismo objeto, gana la que está más
abajo; por eso primero van las generales y después las específicas.
"""

from __future__ import annotations

import re
from pathlib import Path

from .profile import FabOptions, FabProfile

BEGIN = "# >>> kicad-ai: reglas de fábrica (no editar este bloque a mano)"
END = "# <<< kicad-ai: fin de reglas de fábrica"


SAME_PART = 0.19       # mm


def _mm(v: float) -> str:
    return f"{v:g}mm"


def render_rules(fab: FabProfile, opts: FabOptions) -> str:
    r = fab.rules(opts)
    tag = f"{fab.name} {opts.layers}c {opts.copper_oz}oz"

    def rule(name: str, constraint: str, condition: str | None = None, layer: str | None = None) -> str:
        parts = [f'(rule "{tag}: {name}"', f"  (constraint {constraint})"]
        if layer:
            parts.append(f"  (layer {layer})")
        if condition:
            parts.append(f'  (condition "{condition}")')
        return "\n".join(parts) + ")"

    rules = [
        rule("separación de cobre", f"clearance (min {_mm(r['clearance'])})"),
        rule("ancho de pista", f"track_width (min {_mm(r['track_width'])})"),
        rule("cobre al borde", f"edge_clearance (min {_mm(r['copper_to_edge'])})"),
        rule("agujero a cobre", f"hole_clearance (min {_mm(r['hole_to_copper'])})"),
        # Dentro de una misma pieza manda su huella: muchos USB-C de la propia tienda se quedan en 0,194 mm.
        rule("agujero a cobre en la misma huella", f"hole_clearance (min {_mm(min(r['hole_to_copper'], SAME_PART))})",
             "A.Type == 'Pad' && B.Type == 'Pad' && A.Parent == B.Parent"),
        rule("agujero a agujero", f"hole_to_hole (min {_mm(r['hole_to_hole'])})"),
        rule("agujero de vía", f"hole_size (min {_mm(r['via_hole'])})", "A.Type == 'Via'"),
        rule("diámetro de vía", f"via_diameter (min {_mm(r['via_diameter'])})", "A.Type == 'Via'"),
        rule("anillo de vía", f"annular_width (min {_mm(r['via_annular'])})", "A.Type == 'Via'"),
        rule("agujero de pad", f"hole_size (min {_mm(r['pth_min_drill'])})", "A.Type == 'Pad'"),
        rule("anillo de pad", f"annular_width (min {_mm(r['annular_ring'])})",
             "A.Type == 'Pad' && A.Pad_Type == 'Through-hole'"),
        rule("agujeros de pads entre sí", f"hole_to_hole (min {_mm(r['hole_to_hole_pad'])})",
             "A.Type == 'Pad' && B.Type == 'Pad'"),
        rule("agujero de pad a pista", f"hole_clearance (min {_mm(r['pth_hole_to_track'])})",
             "A.Type == 'Pad' && A.Pad_Type == 'Through-hole' && B.Type == 'Track'"),
        rule("pads SMD entre sí", f"clearance (min {_mm(r['smd_pad_to_pad'])})",
             "A.Type == 'Pad' && B.Type == 'Pad' && A.Pad_Type == 'SMD' && B.Pad_Type == 'SMD'"),
        rule("grosor de texto en serigrafía", f"text_thickness (min {_mm(r['silk_line_width'])})",
             "A.Layer == '*.Silkscreen'"),
        rule("alto de texto en serigrafía", f"text_height (min {_mm(r['silk_text_height'])})",
             "A.Layer == '*.Silkscreen'"),
        rule("serigrafía", f"silk_clearance (min {_mm(r['silk_to_pad'])})",       # sobre cobre con máscara no estorba
             "(A.Type == 'Pad' || B.Type == 'Pad') && A.Parent != B.Parent"),
    ]
    header = [BEGIN,
              f"# Fábrica: {fab.name}. Datos revisados el {fab.data.get('checked_on', '')}.",
              f"# Placa: {opts.layers} capas, cobre exterior {opts.copper_oz} oz, "
              f"{opts.board_thickness} mm, acabado {opts.surface}."]
    return "\n".join(header + rules + [END]) + "\n"


def merge_into(existing: str, block: str) -> str:
    """Pone el bloque de la extensión en el archivo, conservando todo lo demás."""
    text = existing or ""
    pattern = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", re.S)
    text = pattern.sub("", text)
    if not re.search(r"^\s*\(version\s+\d+\)", text, re.M):
        text = "(version 1)\n" + text.lstrip("\n")
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if re.match(r"^\s*\(version\s+\d+\)", line):
            if not line.endswith("\n"):
                lines[i] = line + "\n"
            lines.insert(i + 1, block)
            break
    return "".join(lines)


def write_rules(project_dir: str | Path, project_name: str, fab: FabProfile,
                opts: FabOptions) -> dict:
    path = Path(project_dir) / f"{project_name}.kicad_dru"
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    new = merge_into(old, render_rules(fab, opts))
    path.write_text(new, encoding="utf-8")
    return {"path": str(path), "kept_user_rules": bool(old.strip()) and old != new,
            "rules": fab.rules(opts),
            "board_setup_hint": {
                "Ancho mínimo de puente de máscara (Board Setup > Máscara)": fab.rules(opts)["mask_dam"],
                "Separación de serigrafía a pads": fab.rules(opts)["silk_to_pad"],
            }}


def check_balanced(text: str) -> bool:
    """Prueba sencilla de que los paréntesis cierran (fuera de comillas)."""
    depth, quoted = 0, False
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for ch in line:
            if ch == '"':
                quoted = not quoted
            elif not quoted and ch == "(":
                depth += 1
            elif not quoted and ch == ")":
                depth -= 1
                if depth < 0:
                    return False
    return depth == 0 and not quoted
