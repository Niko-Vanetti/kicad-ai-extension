"""La última revisión antes de pedir: cada pieza contra la biblioteca de la fábrica y los archivos tal como quedaron.

Sin internet, o si una pieza no tiene ficha, no se da por buena: sale como «sin comprobar».
"""

from __future__ import annotations

import csv
import re
import time
import zipfile
from pathlib import Path
from typing import Callable

from ..parts import easyeda
from . import assembly
from .orient import Fit, fit
from .pcbfile import Board, Footprint
from .profile import FabProfile

PINS = "Patillas de la fábrica"      # campo «1=3 3=1»: qué patilla del símbolo es cada pad suyo, si los numeran distinto
PATIENCE = 240.0          # s que se espera, en total, cuando la biblioteca pide ir más despacio
_CHIP = re.compile(r"^(?:R|C|L|FB?|Fuse)_(\d{4})_\d{4}Metric")          # simétricas: solo importa el tamaño
_SIZE = re.compile(r"(?<!\d)(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)")


def placed(board: Board) -> list[Footprint]:
    return [f for f in board.footprints if not (f.exclude_from_pos or f.dnp or f.board_only)]


def check_parts(board: Board, fab: FabProfile, overrides: dict[str, str] | None = None,
                fetch: Callable[[str], dict] | None = None, patience: float = PATIENCE) -> dict:
    """{fits: {ref: Fit}, checked, problems, unsure, unchecked}. Los tres últimos: [{refs, part, text}]."""
    fetch = fetch or easyeda.fetch
    parts: dict[str, dict | str] = {}
    until = time.monotonic() + patience
    fits: dict[str, Fit] = {}
    found: dict[str, dict[tuple[str, str], list[str]]] = {"problems": {}, "unsure": {}, "unchecked": {}}
    checked = 0

    def add(kind: str, ref: str, part: str, text: str) -> None:
        found[kind].setdefault((part, text), []).append(ref)

    for fp in sorted(placed(board), key=lambda f: assembly.natural_key(f.ref)):
        part = (overrides or {}).get(fp.ref) or assembly.part_number(fp, fab)
        if not assembly.valid_part_number(part):
            continue                                    # no se monta: ya lo dice la lista de materiales
        if _CHIP.match(fp.package):
            checked += 1
            continue
        if part not in parts:
            parts[part] = _drawing(part, fetch, until)
        drawing = parts[part]
        if isinstance(drawing, str):
            add("unchecked", fp.ref, part, drawing)
            continue
        got = fits[fp.ref] = fit(fp, _renamed(drawing, fp.fields.get(PINS, "")))
        if got.state == "unknown":
            add("unchecked", fp.ref, part, "; ".join(got.unsure))
            continue
        checked += 1
        for text in got.problems:
            add("problems", fp.ref, part, text)
        for text in got.unsure:
            add("unsure", fp.ref, part, text)
    return {"fits": fits, "checked": checked,
            **{kind: [{"refs": refs, "part": part, "text": text} for (part, text), refs in rows.items()]
               for kind, rows in found.items()}}


def _renamed(drawing: dict, pins: str) -> dict:
    """Su dibujo con nuestros números, cuando al ponerle la huella se dijo cuál es cuál."""
    ours = dict(one.split("=", 1) for one in pins.split() if "=" in one)
    if not ours:
        return drawing
    return {**drawing, **{key: [{**p, "num": ours.get(str(p["num"]), p["num"])} for p in drawing.get(key) or []] for key in ("pads", "pins")}}


def _drawing(part: str, fetch: Callable[[str], dict], until: float) -> dict | str:
    while True:
        try:
            return fetch(part)
        except ValueError as err:
            if "esperar" not in str(err) or time.monotonic() + 15 > until:
                return str(err)
            time.sleep(15)
        except (KeyError, IndexError, TypeError) as err:
            return f"no entendí su ficha ({type(err).__name__})"


def check_sizes(rows: list[assembly.BomRow], stock: dict) -> list[dict]:
    """Una resistencia 0402 pedida para una huella 0603 no se ve en la orientación, pero sí aquí."""
    sold = {line["part"]: (line.get("info") or {}).get("package") or "" for line in stock.get("lines", [])}
    out = []
    for row in rows:
        ours, theirs = _CHIP.match(row.footprint), _SIZE.findall(sold.get(row.part, ""))
        if ours and theirs and ours[1] not in theirs:
            out.append({"refs": row.designators, "part": row.part,
                        "text": f"la huella es {ours[1]} y la pieza es {theirs[0]}"})
    return out


def check_files(zip_path: Path, bom_path: Path, cpl_path: Path, copper_layers: int) -> list[str]:
    """Vuelve a leer lo escrito, como lo hará la fábrica."""
    out = []
    with zipfile.ZipFile(zip_path) as zf:
        names = {n: zf.getinfo(n).file_size for n in zf.namelist()}
        copper = [n for n in names if re.search(r"-(F|B|In\d+)_Cu\.", n) and names[n]]
        if len(copper) != copper_layers:
            out.append(f"El zip de gerbers lleva {len(copper)} capas de cobre y la placa tiene {copper_layers}.")
        if not any(n.lower().endswith(".drl") for n in names):
            out.append("El zip de gerbers no lleva los taladros.")
        edge = next((n for n in names if "-Edge_Cuts." in n), None)
        box = _outline(zf.read(edge).decode("ascii", "replace")) if edge else None
    if not box:
        out.append("Los gerbers no tienen el contorno de la placa (Edge.Cuts).")
    with bom_path.open(encoding="utf-8", newline="") as fh:
        bom = {ref for row in list(csv.reader(fh))[1:] if row[3] for ref in row[1].split(",")}
    with cpl_path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))[1:]
    cpl = [row[0] for row in rows]
    if twice := sorted({r for r in cpl if cpl.count(r) > 1}, key=assembly.natural_key):
        out.append(f"Referencias repetidas en la placa: {assembly.short_refs(twice)}.")
    if lost := sorted(bom - set(cpl), key=assembly.natural_key):
        out.append(f"Están en la lista de materiales pero sin posición, así que no se montarían: {assembly.short_refs(lost)}.")
    if box:
        x0, y0, x1, y1 = box
        away = [r[0] for r in rows if not (x0 - 5 <= float(r[1]) <= x1 + 5 and y0 - 5 <= float(r[2]) <= y1 + 5)]
        if away:
            out.append(f"Quedan fuera del contorno de la placa: {assembly.short_refs(away)}.")
    return out


def _outline(gerber: str) -> tuple[float, float, float, float] | None:
    """El rectángulo del contorno, en mm, leído del propio gerber."""
    digits = re.search(r"%FSLAX\d(\d)Y\d\d\*%", gerber)
    scale = 10.0 ** -int(digits[1]) if digits else 1e-6
    if "%MOIN*%" in gerber:
        scale *= 25.4
    points = [(int(x) * scale, int(y) * scale) for x, y in re.findall(r"X(-?\d+)Y(-?\d+)(?:I-?\d+J-?\d+)?D0[12]\*", gerber)]
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)
