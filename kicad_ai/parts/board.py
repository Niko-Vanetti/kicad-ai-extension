"""Lo que una pieza exige alrededor: condensadores, resistencias, vías térmicas, cobre y anchos.

Sale de su datasheet, se guarda con la pieza (`cad["board"]`) y viaja con ella a la base
compartida. Al ponerla en un esquema se comprueba que estén sus piezas externas, y en la placa
esas mismas exigencias se vuelven reglas de layout sin que nadie las escriba.

    board = {"external": [{"part": "C", "value": 1e-7, "pins": ["4", "7"], "max_mm": 2,
                           "covers": ["desacoplo"], "quote": "...", "page": 54}],
             "rules": [{"kind": "copper", "pins": ["7"], "value": 100, "layers": ["F.Cu"],
                        "covers": ["cobre"], "quote": "...", "page": 54}],
             "notes": [{"covers": ["pasta"], "text": "...", "quote": "...", "page": 62}],
             "skip": [{"topic": "aislamiento", "skip": "mencion", "quote": "..."}]}
"""

from __future__ import annotations

import math
import re

from ..components import coverage
from . import shelf

PARTS = {"C": r"C\d", "R": r"R\d", "L": r"(L|FB)\d", "D": r"D\d", "Y": r"(Y|X)\d"}
WORDS = {"C": "un condensador", "R": "una resistencia", "L": "un inductor", "D": "un diodo", "Y": "un cristal"}
KINDS = {"thermal_vias": "vías mínimas entre todos los pads de pins", "min_width": "mm mínimos de pista", "copper": "mm² mínimos de cobre",
         "clearance": "mm mínimos hasta otras redes", "max_length": "mm máximos de pista", "edge": "mm máximos al borde"}
NOTES_OK = {"pasta", "aislamiento", "antena", "cristal", "anchos"}


def _same(value: float, want: float, low: float = 0.8, high: float = 1.25) -> bool:
    return want * low <= value <= want * high


def clean(spec: dict | None, numbers: list[str], path=None) -> dict:
    """Revisa la lista y la devuelve limpia; con el PDF comprueba cada cita."""
    out = {"external": [], "rules": [], "notes": [], "skip": []}
    spec = spec or {}
    if extra := set(spec) - set(out):
        raise ValueError("board no conoce: " + ", ".join(sorted(extra)))
    for key in ("external", "rules", "notes"):
        for item in spec.get(key) or []:
            row = dict(item)
            row["covers"] = [str(c) for c in row.get("covers") or []]
            if bad := set(row["covers"]) - coverage.BOARD_TOPICS:
                raise ValueError(f"covers no conoce {', '.join(sorted(bad))}; vale "
                                 + ", ".join(sorted(coverage.BOARD_TOPICS)))
            row["pins"] = [str(p) for p in row.get("pins") or []]
            if lost := [p for p in row["pins"] if p not in numbers]:
                raise ValueError(f"pins lleva números de pad; no existen: {', '.join(lost)}")
            label = f"{key}: «{str(row.get('quote', ''))[:60]}»"
            if len(coverage.squash(row.get("quote", ""))) < 6 or not row.get("page"):
                raise ValueError(f"{label} necesita quote (la frase o el rótulo literal) y page")
            row["page"] = int(row["page"])
            if path and not _cited(path, row["quote"], row["page"]):
                raise ValueError(f"{label} no está en la página {row['page']}. Vuelve a leerla")
            if key == "external":
                if row.get("part") not in PARTS or not 1 <= len(row["pins"]) <= 2:
                    raise ValueError(f"{label}: part es {', '.join(PARTS)} y pins, uno o dos pads")
                for k in ("value", "max_mm", "rating_v"):
                    if row.get(k) is not None:
                        row[k] = float(row[k])
                if row["part"] in "CRL" and not row.get("value") and not row.get("depends"):
                    raise ValueError(f"{label}: falta value en F, Ω o H; si lo decide el diseño, di en depends "
                                     "cómo se calcula")
            elif key == "rules":
                if row.get("kind") not in KINDS or not row["pins"] or row.get("value") is None:
                    raise ValueError(f"{label}: kind es {', '.join(KINDS)}, con pins y value")
                row["value"] = float(row["value"])
            elif bad := set(row["covers"]) - NOTES_OK:
                raise ValueError(f"{', '.join(sorted(bad))} no se resuelve con una nota: ponlo en external, en rules "
                                 "o en la huella")
            out[key].append(row)
    out["skip"] = [dict(s) for s in spec.get("skip") or []]
    return {k: v for k, v in out.items() if v}


def _cited(path, quote: str, page: int) -> bool:
    want = coverage.squash(quote)
    return any(want in coverage.squash(t) for n, t in coverage.pages(path) if n == page)


def gaps(path, cad: dict, pads: list[dict], official: bool) -> list[str]:
    """Lo que el datasheet pide para la placa y la pieza todavía no tiene."""
    board = cad.get("board") or {}
    covered = {c for key in ("external", "rules", "notes") for r in board.get(key, []) for c in r["covers"]}
    skips = {s.get("topic"): s for s in board.get("skip", [])}
    drilled = [p for p in pads if p.get("via") or (p.get("drill") and sum(q["num"] == p["num"] for q in pads) > 1)]
    ruled = any(r["kind"] == "thermal_vias" for r in board.get("rules", []))
    out = []
    for t in coverage.topics(path) if path else []:
        if t["kind"] != "board":
            continue
        tid = t["id"]
        if tid in skips:
            if why := coverage.skipped(path, t, skips[tid]):
                out.append(f"{tid}: {why}")
            continue
        done = tid in covered
        if tid == "vias":
            done = bool(drilled) or ruled
        elif tid == "pasta":
            done = done or official or any(p.get("paste") for p in pads)
        elif tid == "mascara":
            done = official or any(p.get("mask") for p in pads)
        elif tid == "cobre":
            done = any(r["kind"] in ("copper", "thermal_vias") and tid in r["covers"] for r in board.get("rules", []))
        if not done:
            out.append(f"{tid} ({t['title']}, p. {', '.join(map(str, t['pages'][:4]))}: «{t['quote'][:110]}»): sin hacer")
    return out


# ------------------------------------------------------------------ en el esquema y en la placa

def spec_for(value: str, lib: str = "") -> dict | None:
    """Lo que exige la pieza puesta con ese símbolo, esa huella o ese valor."""
    for name in (lib.rsplit(":", 1)[-1] if lib.startswith(shelf.NICK + ":") else "", value):
        if name and re.search(r"\w", name):
            cad = shelf.load_cad(name)
            if cad and cad.get("board"):
                return cad["board"]
    return None


def _want(row: dict) -> str:
    text = WORDS[row["part"]]
    if row.get("value"):
        text += f" de {eng(row['value'], {'C': 'F', 'R': 'Ω', 'L': 'H'}.get(row['part'], ''))}"
    if row.get("rating_v"):
        text += f" y {row['rating_v']:g} V"
    return text


def eng(value: float, unit: str) -> str:
    power = min(max(math.floor(math.log10(abs(value)) / 3 + 1e-9), -4), 2) if value else 0
    return f"{value / 1000 ** power:.4g}".replace(".", ",") + " " + {-4: "p", -3: "n", -2: "µ", -1: "m", 0: "", 1: "k",
                                                                    2: "M"}[power] + unit


def match(row: dict, nets: dict[str, str], parts: list[tuple[str, str, list[str]]], taken: set[str]) -> list[str]:
    """Las piezas del circuito que cumplen una exigencia, la de valor más parecido primero.

    nets: pad -> red. parts: (referencia, valor, redes de sus patas)."""
    from ..sim.board import parse_value
    ends = [nets.get(p, "") for p in row["pins"]]
    if not all(ends):
        return []
    good = []
    for ref, value, legs in parts:
        if ref in taken or not re.match(PARTS[row["part"]], ref) or not all(e in legs for e in ends) \
                or len(set(legs)) < 2:
            continue
        real = parse_value(value) if value else None
        if row.get("value") and real and row["part"] in "CRL":
            # Un condensador más grande sirve de reserva; el resto va por su valor.
            fits = real >= row["value"] * 0.8 if "reserva" in row["covers"] else _same(real, row["value"])
            if not fits:
                continue
        good.append((abs(math.log(real / row["value"])) if real and row.get("value") else 0, ref))
    return [ref for _, ref in sorted(good)]


def missing(components: dict) -> list[dict]:
    """Piezas externas que pide un datasheet y no están en el esquema."""
    parts = [(c.ref, c.value, [p.net for p in c.pins.values()]) for c in components.values()]
    out = []
    for c in components.values():
        spec = spec_for(c.value, f"{c.lib}:{c.part}")
        if not spec:
            continue
        nets, taken = {n: p.net for n, p in c.pins.items()}, set()
        names = {n: getattr(p, "function", "") or getattr(p, "name", "") or n for n, p in c.pins.items()}
        for row in spec.get("external", []):
            found = match(row, nets, parts, taken)
            if found:
                taken.add(found[0])
            elif not row.get("optional"):
                where = " y ".join(names.get(p, p) for p in row["pins"])
                out.append({"ref": c.ref, "text": f"{c.ref} ({c.value}) pide {_want(row)} en {where}",
                            "quote": row["quote"], "page": row["page"]})
    return out


def rules_for(board) -> list[dict]:
    """Las reglas de layout que traen las piezas de la placa, ya con sus referencias y redes."""
    pads: dict[str, dict[str, object]] = {}
    legs: dict[str, list[str]] = {}
    for p in board.pads:
        pads.setdefault(p.ref, {}).setdefault(p.pad, p)
        legs.setdefault(p.ref, []).append(p.net)
    parts = [(ref, part.value, legs.get(ref, [])) for ref, part in board.parts.items()]
    out = []
    for ref, part in board.parts.items():
        spec = spec_for(part.value, part.footprint)
        if not spec:
            continue
        nets, taken = {n: p.net for n, p in pads.get(ref, {}).items()}, set()

        def source(row):
            return {"document": f"Datasheet de {part.value or part.footprint}", "page": row["page"], "quote": row["quote"]}
        for row in spec.get("external", []):
            found = match(row, nets, parts, taken)
            if found:
                taken.add(found[0])
                rule = {"ref": found[0], "kind": "near", "to": ref, "to_pad": row["pins"][0], "verified": True,
                        "source": source(row)}
                if row.get("max_mm") is not None:
                    rule["value"] = row["max_mm"]
                out.append(rule)
            elif not row.get("optional") and all(nets.get(p) for p in row["pins"]):
                out.append({"ref": ref, "kind": "external", "need": _want(row), "pad": "+".join(row["pins"]),
                            "nets": [nets[p] for p in row["pins"]], "verified": True, "source": source(row)})
        for row in spec.get("rules", []):
            base = {"ref": ref, "kind": row["kind"], "value": row["value"], "verified": True, "source": source(row)}
            if row["kind"] == "thermal_vias":
                out.append({**base, "pad": ",".join(row["pins"])})
            elif row["kind"] == "edge":
                out.append(base)
            elif live := sorted({nets[p] for p in row["pins"] if nets.get(p)}):
                out.append({**base, "nets": live, "pad": row["pins"][0], "layers": row.get("layers") or []})
        out += [{"ref": ref, "kind": "note", "text": f"{ref}: {row.get('text') or row['quote']}", "verified": True,
                 "pad": str(k), "source": source(row)} for k, row in enumerate(spec.get("notes", []))]
    return out
