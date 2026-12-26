"""Registro de un componente simulado: el archivo JSON que se guarda en la
biblioteca local y que se comparte con la base comunitaria.

Un registro guarda el modelo de simulación, cómo se vincula con su símbolo y,
si KiCad no trae la pieza, los datos con los que se crean símbolo, huella y 3D
(cad).
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any

SCHEMA_VERSION = 1
STATUSES = ("auto", "revisado", "medido")
# fabricante: pieza que se vende con número de parte y datasheet público; se
# comparte con la base comunitaria. propio: diseño del usuario (un
# semiconductor nuevo, una pieza interna); nunca sale de su equipo.
ORIGINS = ("fabricante", "propio")
DATA_LICENSE = "CC-BY-NC-SA-4.0"


def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    if not text:
        raise ValueError("El nombre no puede quedar vacío")
    return text


def part_id(family: str, manufacturer: str, mpn: str) -> str:
    """Identificador estable: familia/fabricante/mpn, en minúsculas y con guiones."""
    return f"{family}/{slug(manufacturer)}/{slug(mpn)}"


def make_model_name(mpn: str) -> str:
    """Nombre SPICE: KAI_ + número de parte, solo letras, números y _."""
    clean = re.sub(r"[^A-Za-z0-9]+", "_", mpn).strip("_").upper()
    return f"KAI_{clean}"[:60]


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class ComponentRecord:
    family: str
    mpn: str
    manufacturer: str
    values: dict[str, Any]                       # leídos del datasheet
    model: dict[str, Any]                        # nombre, tipo, parámetros, estimaciones
    kicad: dict[str, Any]                        # vínculo con símbolo/footprint existentes
    sources: dict[str, str] = field(default_factory=dict)
    datasheet: dict[str, str] = field(default_factory=dict)  # url, sha256, revisión
    package: str = ""
    aliases: list[str] = field(default_factory=list)
    derived_from: dict[str, Any] | None = None
    validation: dict[str, Any] = field(default_factory=dict)
    version: str = "1.0.0"
    status: str = "auto"
    license: str = DATA_LICENSE                  # licencia de los datos de la base
    origin: str = "fabricante"
    schema: int = SCHEMA_VERSION
    # Con qué se crean su símbolo, su huella y su 3D si KiCad no los trae (kicad_ai/parts).
    cad: dict[str, Any] | None = None

    @property
    def id(self) -> str:
        return part_id(self.family, self.manufacturer, self.mpn)

    def to_dict(self) -> dict:
        d = asdict(self)
        if not self.cad:
            d.pop("cad")
        return {"id": self.id, **d}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2, sort_keys=False) + "\n"

    @classmethod
    def from_dict(cls, d: dict) -> "ComponentRecord":
        errors = validate_record_dict(d)
        if errors:
            raise ValueError("Registro no válido: " + "; ".join(errors))
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})

    def key_specs(self) -> dict[str, float]:
        from .families import get_family
        if self.family == "chip":
            return {k: float(v) for k, v in self.values.items()
                    if isinstance(v, (int, float)) and not isinstance(v, bool)}
        fam = get_family(self.family)
        out = {}
        for name in fam.key_specs:
            val = self.values.get(name)
            if val is None and self.values.get(name + "_min") is not None:
                val = (float(self.values[name + "_min"]) + float(self.values[name + "_max"])) / 2
            if isinstance(val, (int, float)):
                out[name] = float(val)
        return out


_ALLOWED_TOP = {"id", "schema", "family", "mpn", "manufacturer", "values", "model", "kicad",
                "sources", "datasheet", "package", "aliases", "derived_from", "validation",
                "version", "status", "license", "origin", "cad"}
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
_MODEL_NAME = re.compile(r"^KAI_[A-Z0-9_]{1,56}$")


def _cad_problems(cad: dict, pin_map: dict) -> list[str]:
    """Símbolo y huella: que se puedan crear y que hablen de los mismos pines."""
    from ..parts.footprint import add_vias, check, clean_pads
    from ..parts.symbol import clean_pins
    try:
        numbers = [n for p in clean_pins(cad.get("pins")) for n in p["num"]]
        extra = set(cad) - {"description", "prefix", "package", "pins", "measures", "body",
                            "footprint", "model3d", "board"}
        if extra:
            return ["cad con campos desconocidos: " + ", ".join(sorted(extra))]
        if missing := sorted(set(pin_map) - set(numbers)):
            return [f"el símbolo no tiene los pines {', '.join(missing)}"]
        from ..parts.board import clean
        clean(cad.get("board"), numbers)
        source = cad.get("footprint") or {}
        if source.get("pads"):
            report = check(add_vias(clean_pads(source["pads"]), source.get("vias")), numbers, cad.get("measures"))
            if len(report["measured"]) < 3:
                report["errors"].append("faltan medidas del datasheet que cuadren con la huella")
            return ["huella: " + e for e in report["errors"]]
        return [] if source.get("kicad") or source.get("lcsc") else ["cad no dice qué huella usa"]
    except (ValueError, TypeError, KeyError, AttributeError) as err:
        return [f"cad: {err}"]


def version_key(version: str) -> tuple[int, int, int]:
    """«1.0.10» es posterior a «1.0.9»."""
    major, minor, patch = (int(v) for v in str(version).split("."))
    return major, minor, patch


def validate_record_dict(d: dict) -> list[str]:
    """Reglas que también aplica la revisión automática de la base comunitaria."""
    from .families import FAMILIES
    errors: list[str] = []
    unknown = set(d) - _ALLOWED_TOP
    if unknown:
        errors.append("campos desconocidos: " + ", ".join(sorted(unknown)))
    for key in ("family", "mpn", "manufacturer", "values", "model", "kicad"):
        if not d.get(key):
            errors.append(f"falta {key}")
    if errors:
        return errors
    if d["family"] not in FAMILIES:
        errors.append(f"familia desconocida: {d['family']}")
        return errors
    expected = part_id(d["family"], d["manufacturer"], d["mpn"])
    if d.get("id") and d["id"] != expected:
        errors.append(f"id debe ser {expected}")
    if not _SEMVER.match(str(d.get("version", "1.0.0"))):
        errors.append("version debe ser X.Y.Z")
    if d.get("origin", "fabricante") not in ORIGINS:
        errors.append("origin debe ser " + ", ".join(ORIGINS))
    if d.get("status", "auto") not in STATUSES:
        errors.append("status debe ser " + ", ".join(STATUSES))
    name = d["model"].get("name", "")
    if not _MODEL_NAME.match(name):
        errors.append("model.name debe ser KAI_ seguido de mayúsculas, números o _")
    params = d["model"].get("params")
    if not isinstance(params, dict) or (not params and d["family"] != "chip"):
        errors.append("model.params vacío")
    else:
        for k, v in params.items():
            if not re.match(r"^[a-z][a-z0-9_]*$", k):
                errors.append(f"parámetro con nombre no válido: {k}")
            if not isinstance(v, (int, float, bool)):
                errors.append(f"parámetro {k} debe ser numérico")
    for k in d["values"]:
        if k not in d.get("sources", {}) and not d.get("derived_from"):
            errors.append(f"el valor {k} no dice de qué página del datasheet sale")
    pin_map = d["kicad"].get("pin_map", {})
    if not isinstance(pin_map, dict) or not pin_map:
        errors.append("kicad.pin_map vacío: falta el orden de pines del encapsulado")
    elif d["family"] == "chip":
        from .chip import problems
        errors += problems(d["model"], d["values"], pin_map)
    else:
        fam_pins = set(FAMILIES[d["family"]].pins)
        bad = [p for p in pin_map.values() if p not in fam_pins]
        if bad:
            errors.append(f"pin_map usa pines que el modelo no tiene: {bad}")
    if d.get("cad"):
        errors += _cad_problems(d["cad"], pin_map)
    text_blob = json.dumps(d, ensure_ascii=False)
    if re.search(r"(?i)(\.include|\.lib\s|\.control|shell\b|system\s*\()", text_blob):
        errors.append("el registro no puede llevar comandos SPICE (.include, .control...)")
    return errors
