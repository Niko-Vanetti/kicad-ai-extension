"""Biblioteca local de modelos y búsqueda de equivalentes.

Guarda un JSON por componente en la carpeta del usuario (no dentro de las
bibliotecas de KiCad). La misma búsqueda sirve para el índice comunitario.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Iterable

from .families import get_family
from .record import ComponentRecord, slug


def default_root() -> Path:
    env = os.environ.get("KICAD_AI_HOME")
    base = Path(env) if env else Path.home() / ".kicad-ai"
    return base / "components"


def _norm_mpn(mpn: str) -> str:
    return slug(mpn).replace("-", "")


def spec_distance(family: str, a: dict[str, float], b: dict[str, float]) -> float:
    """Distancia entre dos piezas de la misma familia: media de |ln(a/b)| en
    sus valores clave. 0 = iguales; 0,1 ≈ 10 % de diferencia típica."""
    keys = get_family(family).key_specs
    terms = []
    for k in keys:
        x, y = a.get(k), b.get(k)
        if x is None or y is None:
            continue
        x, y = abs(float(x)), abs(float(y))
        if x == 0 or y == 0:
            terms.append(0.0 if x == y else 2.0)
        else:
            terms.append(abs(math.log(x / y)))
    if not terms:
        return math.inf
    missing = len(keys) - len(terms)
    return sum(terms) / len(terms) + 0.05 * missing


def rank_equivalents(family: str, specs: dict[str, float], entries: Iterable[dict],
                     limit: int = 5, polarity: str | None = None) -> list[dict]:
    """entries: dicts con id, family, mpn, key_specs (como en el índice)."""
    scored = []
    for e in entries:
        if e.get("family") != family:
            continue
        if polarity and e.get("polarity") and e["polarity"] != polarity:
            continue
        d = spec_distance(family, specs, e.get("key_specs", {}))
        if math.isfinite(d):
            scored.append((d, e))
    scored.sort(key=lambda t: t[0])
    return [{**e, "distance": round(d, 3),
             "differences": {k: [specs.get(k), e.get("key_specs", {}).get(k)]
                             for k in get_family(family).key_specs
                             if specs.get(k) is not None
                             and e.get("key_specs", {}).get(k) is not None
                             and abs(float(specs[k]) - float(e["key_specs"][k]))
                             > 1e-9 * max(abs(float(specs[k])), 1e-30)}}
            for d, e in scored[:limit]]


def index_entry(rec: ComponentRecord) -> dict:
    chip = {"function": rec.model.get("function", ""), "pins": rec.model.get("pins", [])} \
        if rec.family == "chip" else {}
    return {**chip, "id": rec.id, "family": rec.family, "mpn": rec.mpn,
            "manufacturer": rec.manufacturer, "aliases": rec.aliases,
            "package": rec.package, "version": rec.version, "status": rec.status,
            "polarity": rec.values.get("polarity"), "key_specs": rec.key_specs(),
            "validated": bool(rec.validation.get("passed"))}


class LocalLibrary:
    def __init__(self, root: str | Path | None = None):
        self.root = Path(root) if root else default_root()

    def path_for(self, rec_id: str) -> Path:
        parts = rec_id.split("/")
        if len(parts) != 3 or any(not p or p in (".", "..") for p in parts):
            raise ValueError(f"id no válido: {rec_id}")
        return self.root.joinpath(*parts).with_suffix(".json")

    def save(self, rec: ComponentRecord) -> Path:
        path = self.path_for(rec.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rec.to_json(), encoding="utf-8")
        return path

    def get(self, rec_id: str) -> ComponentRecord | None:
        path = self.path_for(rec_id)
        if not path.exists():
            return None
        return ComponentRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def all(self) -> list[ComponentRecord]:
        if not self.root.exists():
            return []
        out = []
        for p in sorted(self.root.rglob("*.json")):
            try:
                out.append(ComponentRecord.from_dict(json.loads(p.read_text(encoding="utf-8"))))
            except (ValueError, json.JSONDecodeError):
                continue  # un archivo dañado no rompe la búsqueda
        return out

    def entries(self) -> list[dict]:
        return [index_entry(r) for r in self.all()]

    def find_mpn(self, mpn: str) -> list[dict]:
        want = _norm_mpn(mpn)
        return [e for e in self.entries()
                if _norm_mpn(e["mpn"]) == want
                or any(_norm_mpn(a) == want for a in e.get("aliases", []))]
