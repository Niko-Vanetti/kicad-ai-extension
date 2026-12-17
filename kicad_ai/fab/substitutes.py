"""Sustitutos equivalentes cuando una pieza no tiene stock.

Pasivos (resistencias, condensadores, bobinas): la comparación se hace con
los datos de la descripción del catálogo: mismo valor y encapsulado, y
tolerancia, tensión, potencia, dieléctrico o corriente iguales o mejores.
Semiconductores y circuitos integrados: solo se proponen candidatos del mismo
encapsulado, siempre marcados para revisar contra el datasheet (pines,
tensiones, corrientes, tiempos). Nada se aplica sin la aprobación de la persona.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .stock import PartInfo, StockSource

_PREFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0,
           "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}


def _num(value: str, prefix: str) -> float:
    return float(value) * _PREFIX.get(prefix, 1.0)


def parse_specs(text: str) -> dict:
    t = text or ""
    specs: dict = {}
    if m := re.search(r"(?<![\w./])(\d+(?:\.\d+)?)\s*([pnuµμmkKMG]?)\s*(?:Ω|ohms?\b)", t):
        specs["resistance"] = _num(m.group(1), m.group(2))
    if m := re.search(r"(?<![\w./])(\d+(?:\.\d+)?)\s*([pnuµμ])F\b", t):
        specs["capacitance"] = _num(m.group(1), m.group(2))
    if m := re.search(r"(?<![\w./])(\d+(?:\.\d+)?)\s*([pnuµμm]?)H\b", t):
        specs["inductance"] = _num(m.group(1), m.group(2))
    if m := re.search(r"±\s*(\d+(?:\.\d+)?)\s*%", t):
        specs["tolerance_pct"] = float(m.group(1))
    if m := re.search(r"(?<![\w./])(\d+(?:\.\d+)?)\s*(k?)V\b", t):
        specs["voltage"] = _num(m.group(1), m.group(2))
    if m := re.search(r"(?<![\w./])(\d+)/(\d+)\s*W\b", t):
        specs["power"] = int(m.group(1)) / int(m.group(2))
    elif m := re.search(r"(?<![\w./])(\d+(?:\.\d+)?)\s*(m?)W\b", t):
        specs["power"] = _num(m.group(1), m.group(2))
    if m := re.search(r"(?<![\w./])(\d+(?:\.\d+)?)\s*(m?)A\b", t):
        specs["current"] = _num(m.group(1), m.group(2))
    if m := re.search(r"\b(C0G|NP0|X7R|X7S|X5R|X6S|X8R|Y5V|Z5U)\b", t, re.I):
        specs["dielectric"] = m.group(1).upper().replace("NP0", "C0G")
    return specs


# Mejor a peor estabilidad
_DIELECTRIC_RANK = {"C0G": 0, "X8R": 1, "X7R": 2, "X7S": 3, "X6S": 4, "X5R": 5, "Y5V": 9, "Z5U": 9}


def kind_of(part: PartInfo) -> str:
    cat = f"{part.category} {part.subcategory}".lower()
    if "resistor" in cat and "array" not in cat:
        return "resistor"
    if "capacitor" in cat:
        return "capacitor"
    if "inductor" in cat or "ferrite" in cat:
        return "inductor"
    return "other"


def _same(a: float | None, b: float | None, rel: float = 1e-6) -> bool:
    return a is not None and b is not None and abs(a - b) <= rel * max(abs(a), abs(b), 1e-30)


@dataclass
class Comparison:
    equivalent: bool
    needs_datasheet_review: bool
    checks: list[dict] = field(default_factory=list)

    def add(self, name: str, ok: bool | None, original, candidate, note: str = "") -> None:
        self.checks.append({"check": name, "ok": ok, "original": original,
                            "candidate": candidate, "note": note})


def compare(original: PartInfo, candidate: PartInfo) -> Comparison:
    kind = kind_of(original)
    a, b = parse_specs(original.description), parse_specs(candidate.description)
    cmp = Comparison(equivalent=True, needs_datasheet_review=False)
    same_pkg = original.package.strip().lower() == candidate.package.strip().lower()
    cmp.add("encapsulado", same_pkg, original.package, candidate.package)
    if kind_of(candidate) != kind:
        cmp.add("tipo de pieza", False, original.subcategory, candidate.subcategory)

    def must_equal(key, label):
        ok = _same(a.get(key), b.get(key))
        cmp.add(label, ok, a.get(key), b.get(key))

    def at_least(key, label):
        if key not in a:
            return
        ok = key in b and b[key] >= a[key] * (1 - 1e-9)
        cmp.add(label, ok, a.get(key), b.get(key), "igual o mayor")

    def at_most(key, label):
        if key not in a:
            return
        ok = key in b and b[key] <= a[key] * (1 + 1e-9)
        cmp.add(label, ok, a.get(key), b.get(key), "igual o menor")

    if kind == "resistor":
        must_equal("resistance", "resistencia")
        at_most("tolerance_pct", "tolerancia")
        at_least("power", "potencia")
        at_least("voltage", "tensión máxima")
    elif kind == "capacitor":
        must_equal("capacitance", "capacidad")
        at_least("voltage", "tensión")
        at_most("tolerance_pct", "tolerancia")
        if "dielectric" in a:
            ra, rb = _DIELECTRIC_RANK.get(a["dielectric"], 9), _DIELECTRIC_RANK.get(b.get("dielectric", ""), 99)
            cmp.add("dieléctrico", rb <= ra, a["dielectric"], b.get("dielectric"),
                    "igual o más estable")
    elif kind == "inductor":
        must_equal("inductance", "inductancia")
        at_least("current", "corriente")
        at_most("tolerance_pct", "tolerancia")
        cmp.needs_datasheet_review = True   # resistencia DC y saturación no vienen siempre
    else:
        cmp.needs_datasheet_review = True
        cmp.add("datasheet", None, original.mfr, candidate.mfr,
                "Hay que comparar pines, tensiones, corrientes y tiempos en los datasheets.")
    cmp.equivalent = all(c["ok"] is not False for c in cmp.checks)
    return cmp


def search_query(original: PartInfo) -> str:
    specs = parse_specs(original.description)
    kind = kind_of(original)
    if kind == "resistor" and "resistance" in specs:
        return f"{_fmt(specs['resistance'], 'Ω')} resistor"
    if kind == "capacitor" and "capacitance" in specs:
        return f"{_fmt(specs['capacitance'], 'F')} capacitor"
    if kind == "inductor" and "inductance" in specs:
        return f"{_fmt(specs['inductance'], 'H')} inductor"
    words = re.findall(r"[A-Za-z0-9]+", original.mfr)
    return words[0][:8] if words else original.subcategory


def _fmt(value: float, unit: str) -> str:
    for p, f in (("G", 1e9), ("M", 1e6), ("k", 1e3), ("", 1), ("m", 1e-3), ("u", 1e-6),
                 ("n", 1e-9), ("p", 1e-12)):
        if abs(value) >= f * 0.999:
            num = value / f
            s = f"{num:.3g}"
            return f"{s}{p}{unit}"
    return f"{value:g}{unit}"


def find_substitutes(original: PartInfo, source: StockSource, needed: int,
                     limit: int = 5) -> list[dict]:
    found = source.search(search_query(original), package=original.package, limit=100)
    out = []
    for cand in found:
        if cand.lcsc == original.lcsc:
            continue
        if cand.stock is not None and cand.stock < needed:
            continue
        cmp = compare(original, cand)
        if kind_of(original) != "other" and not cmp.equivalent:
            continue
        out.append({"part": cand.to_dict(), "equivalent": cmp.equivalent,
                    "needs_datasheet_review": cmp.needs_datasheet_review,
                    "checks": cmp.checks})
    type_rank = {"basic": 0, "preferred": 1, "extended": 2}
    out.sort(key=lambda c: (not c["equivalent"], c["needs_datasheet_review"],
                            type_rank[c["part"]["library_type"]],
                            -(c["part"]["stock"] or 0),
                            (c["part"]["prices"][0][1] if c["part"]["prices"] else 1e9)))
    return out[:limit]
