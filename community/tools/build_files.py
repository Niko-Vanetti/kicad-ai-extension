"""Genera la carpeta kicad/: símbolos, huellas y 3D de las piezas que KiCad no trae, para
quien los quiera usar sin la extensión.

Una huella que solo dice su número de LCSC no se publica aquí: ese dibujo es de EasyEDA y la
extensión lo baja en cada equipo. De esas piezas se genera el símbolo y el cuerpo 3D.

    python tools/build_files.py
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "kicad"


def build() -> list[str]:
    from kicad_ai.components.kicad_link import sim_fields, spice_of
    from kicad_ai.components.record import ComponentRecord
    from kicad_ai.modules.kicad_libs import LibIndex
    from kicad_ai.parts import shelf
    from kicad_ai.parts.body import body_wrl
    from kicad_ai.parts.symbol import symbol_text
    shutil.rmtree(OUT, ignore_errors=True)
    models, done = [], []
    for path in sorted((ROOT / "parts").rglob("*.json")):
        rec = ComponentRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
        fields = sim_fields(rec)
        if "Sim.Library" in fields:
            models.append(f"* {rec.manufacturer} {rec.mpn} ({rec.id} v{rec.version})\n" + spice_of(rec))
        if not rec.cad:
            continue
        name, url = shelf.safe_name(rec.mpn), rec.datasheet.get("url", "")
        if rec.cad["footprint"].get("pads"):
            made = shelf.make(rec.mpn, rec.cad, LibIndex(use_global=False), url, fields)
            if not made["ok"]:
                raise SystemExit(f"{rec.id}: {made['errors']}")
        else:
            shelf.save_symbol(name, symbol_text(name, rec.cad["pins"], rec.cad.get("prefix") or "U",
                                                rec.cad["footprint"].get("kicad", ""), url,
                                                rec.cad.get("description", ""), fields))
            if rec.cad["body"].get("h") and rec.cad["body"].get("w"):
                shelf.models_dir().mkdir(parents=True, exist_ok=True)
                (shelf.models_dir() / f"{name}.wrl").write_text(body_wrl([], rec.cad["body"]),
                                                                encoding="utf-8", newline="\n")
        done.append(rec.id)
    if done or models:
        OUT.mkdir()
    if done:
        base = shelf.models_dir().as_posix()
        for part in (shelf.symbols_file(), shelf.footprints_dir(), shelf.models_dir()):
            if part.is_dir():
                shutil.copytree(part, OUT / part.name)
            elif part.is_file():
                shutil.copy(part, OUT / part.name)
        for f in OUT.rglob("*.kicad_mod"):      # en vez de la carpeta de este equipo, una variable
            f.write_text(f.read_text(encoding="utf-8").replace(base, "${KICAD_AI_3D}"), encoding="utf-8",
                         newline="\n")
    if models:
        (OUT / "kicad-ai-models.lib").write_text("\n".join(models), encoding="utf-8", newline="\n")
    return done


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["KICAD_AI_HOME"] = tmp
        print("\n".join(build()) or "Ninguna pieza necesita archivos propios")
