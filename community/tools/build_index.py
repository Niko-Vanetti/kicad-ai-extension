"""Genera index.json, el índice que la extensión descarga para buscar piezas.

    python tools/build_index.py           escribe index.json
    python tools/build_index.py --check   falla si index.json no está al día

En el repositorio lo regenera la acción index.yml en cada cambio de main.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from kicad_ai.components.library import index_entry
from kicad_ai.components.record import ComponentRecord

ROOT = Path(__file__).resolve().parent.parent


def build() -> dict:
    parts = []
    for f in sorted((ROOT / "parts").rglob("*.json")):
        rec = ComponentRecord.from_dict(json.loads(f.read_text(encoding="utf-8")))
        parts.append(index_entry(rec))
    return {"schema": 1, "parts": parts}


def render() -> str:
    return json.dumps(build(), indent=1, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    target = ROOT / "index.json"
    text = render()
    if "--check" in sys.argv[1:]:
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if current != text:
            print("index.json no está al día: python tools/build_index.py")
            sys.exit(1)
        print("index.json al día")
    else:
        target.write_text(text, encoding="utf-8")
