"""Genera index.json, el índice que la extensión descarga para buscar piezas.

    python tools/build_index.py > index.json
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from kicad_ai.components.library import index_entry
from kicad_ai.components.record import ComponentRecord

ROOT = Path(__file__).resolve().parent.parent


def build() -> dict:
    parts = []
    for f in sorted((ROOT / "parts").rglob("*.json")):
        rec = ComponentRecord.from_dict(json.loads(f.read_text(encoding="utf-8")))
        parts.append(index_entry(rec))
    return {"schema": 1, "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "parts": parts}


if __name__ == "__main__":
    json.dump(build(), sys.stdout, indent=1, ensure_ascii=False)
    sys.stdout.write("\n")
