"""Genera familias/README.md a partir de las familias de la extensión.

    python tools/families_doc.py
"""

from __future__ import annotations

from pathlib import Path

from kicad_ai.components import FAMILIES
from kicad_ai.components.chip import GUIDE

ROOT = Path(__file__).resolve().parent.parent


def render() -> str:
    lines = ["# Familias de modelos", "",
             "Cada pieza de la base usa el modelo general de su familia. La IA lee el datasheet,",
             "rellena estos valores, ajusta los parámetros SPICE y comprueba en ngspice que el",
             "modelo cuadre con el datasheet.", "",
             "Este archivo se genera con `python tools/families_doc.py`; no lo edites a mano.", ""]
    for fid, fam in FAMILIES.items():
        head = (f"Modelo: `{fam.spice_type}` · KiCad: `Sim.Device={fam.sim_device}`"
                + (f" `Sim.Type={fam.sim_type}`" if fam.sim_type else "")
                + (f" · pines del modelo: {', '.join(fam.pins)}" if fam.pins else ""))
        if fid == "chip":
            lines += [f"## {fid}: {fam.title}", "", head, "",
                      "Aquí no hay una fórmula hecha: el registro lleva el comportamiento (`model.body`) y",
                      "las pruebas (`model.tests`) que lo comparan con el datasheet.", ""]
            lines += [f"- {text}" for text in GUIDE["how"]] + [""]
            continue
        lines += [f"## {fid}: {fam.title}", "", head, "",
                  "| Valor | Unidad | Obligatorio | Qué es |", "|---|---|---|---|"]
        for f in fam.schema()["fields"]:
            lines.append(f"| `{f['name']}` | {f['unit']} | {'sí' if f['required'] else 'no'} "
                         f"| {f['description']} |")
        if fam.notes:
            lines += ["", " ".join(fam.notes)]
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    (ROOT / "familias" / "README.md").write_text(render(), encoding="utf-8")
