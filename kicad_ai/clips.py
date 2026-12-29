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


def _choose(sheet, w: float, h: float, quotes: list[str]) -> list[tuple]:
    lines = _lines(sheet, w, h)
    if quotes:
        found = []
        for quote in quotes:
            want = _plain(quote)
            mine = [box for box, words in lines if len(p := _plain(words)) > 3 and (p in want or want in p)]
            mine = [b for b in mine if abs(b[1] - mine[0][1]) < 0.12]       # lo mismo dicho en otra parte, no
            if mine:
                found.append((min(b[0] for b in mine), min(b[1] for b in mine), max(b[2] for b in mine), max(b[3] for b in mine)))
        return found[:MOST]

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
    big = [part for b in big for part in ([b] if b[3] - b[1] < 0.45 else
           [(b[0], b[1], b[2], (b[1] + b[3]) / 2), (b[0], (b[1] + b[3]) / 2, b[2], b[3])])][:MOST]

    figures = [(len(_FIGURE.findall(words)), box) for box, words in lines
               if 12 < len(words) < 160 and 0.2 < box[2] - box[0] and 0.06 < box[1] and box[3] < 0.95
               and not any(b[1] - 0.01 < box[1] and box[3] < b[3] + 0.01 for b in whole)]
    best = [box for n, box in sorted(figures, key=lambda f: -f[0]) if n][:MOST - len(big)]
    return sorted(big + best, key=lambda b: b[1])


def cut(path: str | Path, page: int, folder: Path, name: str, quotes: list[str] | None = None,
        region: list[float] | None = None) -> list[dict]:
    """Los recortes de esa página como PNG en `folder`: [{"box": [x0, y0, x1, y1], "image": ruta}], con la caja en
    fracciones de la página. Con `quotes`, donde lo dice; con `region`, ese trozo."""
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
            boxes = [tuple(float(v) for v in region)] if region else _choose(sheet, w, h, quotes or [])
            for box in boxes:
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
                out.append({"box": [round(v, 4) for v in (x0, y0, x1, y1)], "image": str(file)})
        finally:
            doc.close()
    return out


def quotes_in(value) -> dict[int, list[str]]:
    """Las citas de un encargo de la IA, por página: donde haya «quote» con su «page», ahí salió un dato."""
    out: dict[int, list[str]] = {}

    def walk(v) -> None:
        if isinstance(v, dict):
            if isinstance(v.get("quote"), str) and v["quote"].strip() and str(v.get("page") or "").isdigit():
                out.setdefault(int(v["page"]), []).append(v["quote"])
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(value)
    return out
