# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Encontrar y bajar la hoja de datos de una pieza sin molestar a la persona.

Se prueba, por orden: el fabricante y el enlace que trae la pieza en las bibliotecas de KiCad (o el PDF
enlazado dentro de esas páginas), el PDF que guarda el catálogo de LCSC y, por último, la copia de ese archivo
en Internet Archive. Un PDF buscado por nombre solo vale si nombra la pieza. Los archivos se quedan un
día, por si hay que volver a leerlos, y luego se borran: lo que perdura es la ficha, no el PDF."""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Iterable

LIMIT = 60_000_000
KEEP_S = 86400
AGENT = "kicad-ai-extension"
WAIT_S = 8          # un sitio que no contesta no frena a los demás
CDX = "https://web.archive.org/cdx/search/cdx?"
SHOP = "https://jlcsearch.tscircuit.com/api/search?"
DETAIL = "https://wmsc.lcsc.com/ftps/wm/product/detail?productCode=C"
HELPERS = ("https://web.archive.org/", "https://jlcsearch.tscircuit.com/")
# Dónde pone cada fabricante sus hojas: {x} es la pieza en mayúsculas y {l} en minúsculas.
PLACES = ("https://www.ti.com/lit/gpn/{l}", "https://assets.nexperia.com/documents/data-sheet/{x}.pdf",
          "https://www.nxp.com/docs/en/data-sheet/{x}.pdf", "https://www.st.com/resource/en/datasheet/{l}.pdf",
          "https://www.onsemi.com/pdf/datasheet/{l}-d.pdf", "https://www.diodes.com/assets/Datasheets/{x}.pdf",
          "https://www.analog.com/media/en/technical-documentation/data-sheets/{x}.pdf")
Get = Callable[[str], "tuple[str, bytes]"]


def folder() -> Path:
    from . import _home
    return _home() / "datasheets"


def _web(url: str) -> tuple[str, bytes]:
    """(dirección final, contenido)."""
    from . import FichaError, known
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(request, timeout=20 if url.startswith(HELPERS) else WAIT_S) as response:  # noqa: S310 (sitios de la lista)
        if not (known(response.geturl()) or response.geturl().startswith(HELPERS)):
            raise FichaError("El enlace lleva a un sitio desconocido")
        return response.geturl(), response.read(LIMIT + 1)


def _is_pdf(data: bytes) -> bool:
    return data.startswith(b"%PDF") and len(data) <= LIMIT


def _links(page: str, data: bytes) -> list[str]:
    """Los PDF que enlaza una página, los que se llaman «datasheet» primero."""
    from . import known
    text = html.unescape(data[:3_000_000].decode("utf-8", "replace"))
    found = dict.fromkeys(urllib.parse.urljoin(page, u) for u in re.findall(r"""["'(]([^"'()\s<>]+\.pdf(?:\?[^"'()\s<>]*)?)["')]""", text, re.I))
    return sorted((u for u in found if known(u)), key=lambda u: not re.search(r"data.?sheet|spec|_ps_", u, re.I))[:5]


def _archived(url: str, get: Get) -> bytes | None:
    """La última copia buena de ese archivo en Internet Archive, por su interfaz pública."""
    query = urllib.parse.urlencode([("url", url), ("filter", "statuscode:200"), ("filter", "mimetype:application/pdf"),
                                    ("output", "json"), ("limit", "-1")])
    rows = json.loads(get(CDX + query)[1] or b"[]")
    if len(rows) < 2:
        return None
    data = get(f"https://web.archive.org/web/{rows[-1][1]}id_/{rows[-1][2]}")[1]
    return data if _is_pdf(data) else None


def names_part(data: bytes, part: str) -> bool:
    """Si las primeras páginas del PDF nombran la pieza (sin su sufijo de encapsulado)."""
    from io import BytesIO

    from pypdf import PdfReader

    from . import plain
    want = plain(re.split(r"[,/ ]", part)[0].replace("+", ""))
    try:
        text = plain("".join(p.extract_text() or "" for p in PdfReader(BytesIO(data)).pages[:3]))
    except Exception:  # noqa: BLE001  (un PDF roto no es la hoja buscada)
        return False
    return want in text or (len(want) > 7 and want[:-2] in text)


def _library_links(part: str) -> list[str]:
    """Los enlaces de esa pieza en las bibliotecas de símbolos."""
    from ..components.panel import search

    from . import known, plain
    want, out = plain(part.replace("+", "")), []
    for hit in search(part.replace("+", ""), limit=12)["hits"]:
        name = plain(hit["name"])
        if (name.startswith(want) or want.startswith(name)) and known(hit["datasheet"]):
            out.append(hit["datasheet"])
    return out


def _shop(part: str, get: Get) -> list[tuple[str, str]]:
    """[(PDF, fabricante)] de esa pieza en el catálogo de LCSC, los fabricantes conocidos primero."""
    from . import MAKERS, known, plain
    base = re.split(r"[,/ ]", part.strip())[0]
    want = plain(base)
    hits = json.loads(get(SHOP + urllib.parse.urlencode({"q": base.rstrip("+"), "limit": 12}))[1]).get("components", [])
    hits = [h for h in hits if plain(h["mfr"]).startswith(want)]
    # Nordic escribe «+» en el nombre y «P» en el código: nRF24L01+ es NRF24L01P, no NRF24L01.
    plus = [h for h in hits if base.endswith("+") and plain(h["mfr"]).startswith(want + "P")]

    def detail(hit: dict) -> tuple[str, str] | None:
        try:
            data = json.loads(get(f"{DETAIL}{int(hit['lcsc'])}")[1]).get("result") or {}
        except (OSError, ValueError):
            return None
        return (data["pdfUrl"], data.get("brandNameEn") or "") if known(data.get("pdfUrl") or "") else None

    with ThreadPoolExecutor(4) as pool:
        found = [d for d in pool.map(detail, (plus or hits)[:4]) if d]
    ours = lambda brand: any(h.startswith(brand.lower().split(" ")[0]) for h in MAKERS) if brand else False   # noqa: E731
    return sorted(found, key=lambda d: not ours(d[1]))


def places(part: str, library: Callable[[str], Iterable[str]] = _library_links) -> list[str]:
    base = re.split(r"[,/ ]", part.strip())[0].rstrip("+")
    if not re.fullmatch(r"[\w.-]{3,40}", base):
        return []
    try:
        ours = list(library(part))
    except Exception:  # noqa: BLE001  (sin bibliotecas se sigue con lo demás)
        ours = []
    return list(dict.fromkeys([*ours, *(p.format(x=base.upper(), l=base.lower()) for p in PLACES)]))


def _first(how: Callable, todo: list) -> object:
    """El primer resultado bueno, sin esperar a los sitios lentos."""
    pool = ThreadPoolExecutor(8)
    try:
        return next((job.result() for job in as_completed([pool.submit(how, u) for u in todo]) if job.result()), None)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def obtain(part: str = "", url: str = "", get: Get = _web, library: Callable[[str], Iterable[str]] = _library_links) -> dict:
    """{path, url, note}: el PDF en este equipo, de dónde es y qué conviene saber de él."""
    from . import FichaError, known
    if url and not known(url) and not part:
        raise FichaError("No conozco ese sitio. Dime la pieza en «part» y la busco yo")
    given = [url] if url and known(url) else []

    def where(u: str) -> Path:
        return folder() / (hashlib.sha256(u.encode()).hexdigest()[:20] + ".pdf")

    todo = [u for u in (places(part, library) if part else []) if u not in given]
    for u in [*given, *todo]:
        if where(u).is_file():
            where(u).touch()
            return {"path": where(u), "url": u, "note": ""}
    tried: list[str] = []

    def good(u: str, data: bytes) -> bool:
        # El enlace que da quien pregunta vale tal cual; lo buscado por nombre tiene que nombrar la pieza.
        return _is_pdf(data) and (not part or u == url or names_part(data, part))

    def direct(u: str) -> tuple[str, bytes, str] | None:
        tried.append(u)
        try:
            page, data = get(u)
            if good(u, data):
                return u, data, ""
            for link in [] if data.startswith(b"%PDF") else _links(page, data):
                try:
                    inside = get(link)[1]
                except (OSError, ValueError):
                    continue
                if _is_pdf(inside) and (not part or names_part(inside, part)):
                    return link, inside, ""
        except (OSError, ValueError):
            pass
        return None

    def sold(_: str) -> tuple[str, bytes, str] | None:
        tried.append(DETAIL)
        try:
            for link, brand in _shop(part, get):
                try:
                    data = get(link)[1]
                except (OSError, ValueError):
                    continue
                if good(link, data):
                    return link, data, f"Es el PDF de {brand or 'un fabricante sin nombre'} que guarda LCSC: comprueba que sea el fabricante de tu pieza"
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def copied(u: str) -> tuple[str, bytes, str] | None:
        try:
            data = _archived(u, get)
            return (u, data, "Es la copia archivada del PDF oficial") if data and good(u, data) else None
        except (OSError, ValueError, IndexError):
            return None

    found = (_first(direct, given) or _first(direct, todo) or (_first(sold, [part]) if part else None)
             or _first(copied, [*given, *todo]))
    if found:
        source, data, note = found
        path = where(source)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"path": path, "url": source, "note": note}
    raise FichaError("No la encontré en " + (", ".join(sorted({urllib.parse.urlsplit(u).hostname or u for u in tried})) or "ningún sitio conocido")
                     + ". Busca tú en internet otro enlace (fabricante, SparkFun, Adafruit, Mouser, DigiKey, LCSC, Farnell) "
                     "y vuelve a llamarme con «part» y «url». No le pidas a la persona que lo descargue")


def prune(now: float | None = None) -> int:
    """Borra las hojas que nadie abre desde hace un día. Si hacen falta otra vez, se bajan solas."""
    gone = 0
    for path in folder().glob("*.pdf"):
        try:
            if re.fullmatch(r"[0-9a-f]{20}", path.stem) and (now or time.time()) - path.stat().st_mtime > KEEP_S:
                path.unlink()
                gone += 1
        except OSError:
            continue        # abierta en otra ventana
    return gone
