# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Recortes de una página de un datasheet: sus figuras, sus tablas, las líneas con cifras y las
citas de las que la IA saca un dato. La persona los ve salir de la página mientras la IA la lee."""

from __future__ import annotations

import re
from pathlib import Path

MOST = 4                # por página
PAD, TIGHT = 0.008, 0.003        # alrededor de una figura y de un renglón
SHARP_PX = 900          # el lado largo de un recorte
_FIGURE = re.compile(r"\d\s?(?:[µumkMGnp]?(?:V|A|Hz|W|F|H|Ω|s)|°C|mm|dBm|bps|kB|MB|%)(?![A-Za-z])")
_PATH, _IMAGE, _FORM = 2, 3, 5     # tipos de objeto de PDFium


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _join(boxes: list[tuple], gap: float) -> list[tuple]:
    """Une los rectángulos que se tocan o casi, hasta que no quede ninguno por unir."""
    out: list[tuple] = []
    for box in boxes:
        while True:
            hit = next((b for b in out if box[0] <= b[2] + gap and b[0] <= box[2] + gap
                        and box[1] <= b[3] + gap and b[1] <= box[3] + gap), None)
            if hit is None:
                break
            out.remove(hit)
            box = (min(box[0], hit[0]), min(box[1], hit[1]), max(box[2], hit[2]), max(box[3], hit[3]))
        out.append(box)
    return out


def _lines(sheet, w: float, h: float) -> list[tuple[tuple, str]]:
    """Los renglones de la página: su caja en fracciones y lo que dicen."""
    text = sheet.get_textpage()
    try:
        rows: list[list] = []
        for i in range(min(text.count_rects(), 1500)):
            x0, y0, x1, y1 = text.get_rect(i)
            box = (x0 / w, 1 - y1 / h, x1 / w, 1 - y0 / h)
            words = text.get_text_bounded(x0, y0, x1, y1).strip()
            if not words:
                continue
            mid = (box[1] + box[3]) / 2
            row = next((r for r in reversed(rows[-12:]) if r[0][1] <= mid <= r[0][3] and box[0] - r[0][2] < 0.12
                        and box[0] >= r[0][0]), None)
            if row:
                b = row[0]
                row[0] = (min(b[0], box[0]), min(b[1], box[1]), max(b[2], box[2]), max(b[3], box[3]))
                row[1] += " " + words
            else:
                rows.append([box, words])
        return [(tuple(box), words) for box, words in rows]
    finally:
        text.close()


def _halves(box: tuple, rows: list[tuple], drawn: list[tuple]) -> list[tuple]:
    """Parte una caja alta cerca de la mitad sin cortar una gráfica ni, si no se puede, un renglón."""
    middle = (box[1] + box[3]) / 2
    spots = sorted({b[3] + 0.002 for b in rows + drawn if abs(b[3] - middle) < 0.3 * (box[3] - box[1])}, key=lambda y: abs(y - middle))
    for crossed in (rows + drawn, rows):
        if y := next((y for y in spots if not any(b[1] < y - 0.002 and b[3] > y + 0.002 for b in crossed)), None):
            middle = y
            break
    return [(box[0], box[1], box[2], middle), (box[0], middle, box[2], box[3])]


def _choose(sheet, w: float, h: float, quotes: list[tuple[str, str]]) -> list[tuple[tuple, str]]:
    """Las cajas que merece la pena recortar y, en las citas, el dato que sale de cada una."""
    lines = _lines(sheet, w, h)
    if quotes:
        found = []
        for quote, says in quotes:
            want = _plain(quote)
            mine = [box for box, words in lines if len(p := _plain(words)) > 3 and (p in want or want in p)]
            mine = [b for b in mine if abs(b[1] - mine[0][1]) < 0.12]       # lo mismo dicho en otra parte, no
            if mine:
                found.append(((min(b[0] for b in mine), min(b[1] for b in mine), max(b[2] for b in mine), max(b[3] for b in mine)), says))
        return found[:2 * MOST]

    drawn = []
    for item in sheet.get_objects(filter=(_PATH, _IMAGE, _FORM), max_depth=1):
        x0, y0, x1, y1 = item.get_bounds()
        box = (max(0, x0 / w), max(0, 1 - y1 / h), min(1, x1 / w), min(1, 1 - y0 / h))
        if box[2] - box[0] > 0.9 and (box[3] - box[1] > 0.6 or box[3] - box[1] < 0.01):
            continue                    # el fondo de la página o la raya de la cabecera
        if box[2] > box[0] or box[3] > box[1]:
            drawn.append(box)
        if len(drawn) > 4000:
            break
    big = []
    for box in _join(drawn, 0.012):
        # Los rótulos que caen dentro o justo al borde son de la figura.
        around = [b for b, _ in lines if b[0] < box[2] + 0.02 and b[2] > box[0] - 0.02 and b[1] < box[3] + 0.006
                  and b[3] > box[1] - 0.006 and b[2] - b[0] < 0.5]
        box = (min([box[0], *(b[0] for b in around)]), min([box[1], *(b[1] for b in around)]),
               max([box[2], *(b[2] for b in around)]), max([box[3], *(b[3] for b in around)]))
        if box[2] - box[0] > 0.12 and box[3] - box[1] > 0.05 and box[3] > 0.13 and box[1] < 0.88:
            big.append(box)
    big = sorted(_join(big, 0), key=lambda b: (b[0] - b[2]) * (b[3] - b[1]))[:MOST - 1]
    # Una tabla que llena la página no se leería: sale en dos trozos.
    whole = big
    big = [part for b in big for part in ([b] if b[3] - b[1] < 0.45 else _halves(b, [box for box, _ in lines], drawn))][:MOST]

    figures = [(len(_FIGURE.findall(words)), box) for box, words in lines
               if 12 < len(words) < 160 and 0.2 < box[2] - box[0] and 0.06 < box[1] and box[3] < 0.95
               and not any(b[1] - 0.01 < box[1] and box[3] < b[3] + 0.01 for b in whole)]
    best = [box for n, box in sorted(figures, key=lambda f: -f[0]) if n][:MOST - len(big)]
    return [(box, "") for box in sorted(big + best, key=lambda b: b[1])]


def cut(path: str | Path, page: int, folder: Path, name: str, quotes: list[tuple[str, str]] | None = None,
        region: list[float] | None = None) -> list[dict]:
    """Los recortes de esa página como PNG en `folder`: [{"box": [x0, y0, x1, y1], "image": ruta}], con la caja en
    fracciones de la página. Con `quotes`, (cita, dato), donde lo dice y con su "note"; con `region`, ese trozo."""
    from .components import pdf_image
    pdfium = pdf_image._pdfium()
    out = []
    with pdf_image._lock:
        doc = pdfium.PdfDocument(str(path))
        try:
            if not 1 <= page <= len(doc):
                return []
            sheet = doc[page - 1]
            if sheet.get_rotation():
                return []
            w, h = sheet.get_size()
            boxes = [(tuple(float(v) for v in region), "")] if region else _choose(sheet, w, h, quotes or [])
            for box, says in boxes:
                up = TIGHT if box[3] - box[1] < 0.05 else PAD
                x0, y0, x1, y1 = max(0.0, box[0] - PAD), max(0.0, box[1] - up), min(1.0, box[2] + PAD), min(1.0, box[3] + up)
                if x1 - x0 < 0.02 or y1 - y0 < 0.005:
                    continue
                file = folder / f"{name}-r{'_'.join(str(round(v * 1000)) for v in (x0, y0, x1, y1))}.png"
                if not file.is_file():
                    scale = min(4.0, SHARP_PX / max(w * (x1 - x0), h * (y1 - y0)))
                    bitmap = sheet.render(scale=scale, rev_byteorder=True, crop=(w * x0, h * (1 - y1), w * (1 - x1), h * y0))
                    if bitmap.n_channels != 3:
                        continue
                    file.write_bytes(pdf_image._png(bitmap.width, bitmap.height, bitmap.stride, bytes(bitmap.buffer)))
                out.append({"box": [round(v, 4) for v in (x0, y0, x1, y1)], "image": str(file), **({"note": says} if says else {})})
        finally:
            doc.close()
    return out


_MEANS = {"max": "máximo absoluto", "min": "mínimo", "typ": "típico", "top": "máximo de trabajo"}


def _says(source: dict, key: str, owner: dict) -> str:
    """El dato que sale de esa cita, en pocas palabras: el que la IA escribe o el campo al que respalda."""
    if key.endswith("_source"):                 # {"pins": ["VDD"], "max_v": 3.6, "max_source": {…}}
        short = key[:-len("_source")]
        value = next((v for k, v in owner.items() if k.startswith(short + "_") and isinstance(v, (int, float))), None)
        unit = next((k[len(short) + 1:].upper() for k in owner if k.startswith(short + "_") and k != key), "")
        pins = owner.get("pins")
        return "" if value is None else f"{', '.join(map(str, pins)) + ': ' if isinstance(pins, list) and pins else ''}" \
                                        f"{_MEANS.get(short, short)} {value:g} {unit}".strip()
    for one in (source, owner):
        if text := next((one[k] for k in ("says", "text") if isinstance(one.get(k), str)), ""):
            return " ".join(text.split())[:180]
        name = next((str(one[k]) for k in ("symbol", "name", "param") if isinstance(one.get(k), str)), "")
        if name and isinstance(one.get("value"), (int, float, str)):
            return f"{name} = {one['value']} {one.get('unit') or ''}".strip()[:180]
    return ""


def quotes_in(value) -> dict[int, list[tuple[str, str]]]:
    """Las citas de un encargo de la IA, por página, con el dato que sale de cada una: donde haya «quote» con su «page»."""
    out: dict[int, list[tuple[str, str]]] = {}

    def walk(v, key: str = "", owner: dict | None = None) -> None:
        if isinstance(v, dict):
            if isinstance(v.get("quote"), str) and v["quote"].strip() and str(v.get("page") or "").isdigit():
                out.setdefault(int(v["page"]), []).append((v["quote"], _says(v, key, owner or {})))
            for k, x in v.items():
                walk(x, str(k), v)
        elif isinstance(v, list):
            for x in v:
                walk(x, key, owner)
    walk(value)
    return out


_PART = re.compile(r"(?<![A-Za-z0-9])(?=[A-Z0-9-]*[A-Z])(?=[A-Z0-9-]*\d)[A-Z][A-Z0-9]{2,}(?:-[A-Z0-9]+)*(?![a-z])")


def part_in(path: str | Path) -> str:
    """El número de pieza que encabeza un datasheet: el que más se repite en lo alto de su primera página."""
    from .components import pdf_image
    try:
        with pdf_image._lock:
            doc = pdf_image._pdfium().PdfDocument(str(path))
            try:
                w, h = doc[0].get_size()
                rows = _lines(doc[0], w, h)
            finally:
                doc.close()
    except Exception:  # noqa: BLE001  (un PDF roto no tiene nombre, y ya está)
        return ""
    score: dict[str, float] = {}
    for box, words in rows:
        for one in _PART.findall(words):
            if len(one) >= 5 and not one.startswith(("AEC", "JED", "JESD", "MIL", "IEC", "ISO", "IPC", "UL94")):
                # Cuenta lo alto que está y lo grande que es la letra, además de cuántas veces sale.
                score[one] = score.get(one, 0) + 1 + (6 if box[1] < 0.2 else 0) + 100 * (box[3] - box[1])
    return max(score, key=score.get) if score else ""
