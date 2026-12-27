"""Stock y precio de las piezas en fuentes gratuitas.

Fuente por defecto: jlcsearch (https://jlcsearch.tscircuit.com), un índice
abierto y gratuito del catálogo de JLCPCB/LCSC, sin cuenta ni clave. Solo se
envían números de pieza o búsquedas de valores, nunca el diseño.
También se puede usar un catálogo local en JSON (por ejemplo, una copia
descargada) para trabajar sin internet.

El stock cambia a cada hora: el resultado dice de dónde y cuándo se leyó, y
la extensión lo vuelve a revisar antes de exportar.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from .assembly import BomRow, valid_part_number


@dataclass
class PartInfo:
    lcsc: str
    mfr: str = ""
    package: str = ""
    description: str = ""
    stock: int | None = None
    basic: bool = False
    preferred: bool = False
    category: str = ""
    subcategory: str = ""
    prices: list[tuple[int, float]] = field(default_factory=list)  # (desde cantidad, precio USD)
    datasheet: str = ""

    def unit_price(self, qty: int) -> float | None:
        best = None
        for start, price in sorted(self.prices):
            if qty >= start:
                best = price
        return best if best is not None else (self.prices[0][1] if self.prices else None)

    @property
    def library_type(self) -> str:
        if self.basic:
            return "basic"
        if self.preferred:
            return "preferred"
        return "extended"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["library_type"] = self.library_type
        return d


class StockSource(Protocol):
    name: str

    def get(self, lcsc: str) -> PartInfo | None: ...

    def search(self, query: str, package: str | None = None, limit: int = 50) -> list[PartInfo]: ...


def parse_prices(text: str | float | None) -> list[tuple[int, float]]:
    if isinstance(text, (int, float)):      # el buscador general da un solo precio
        return [(1, float(text))]
    out = []
    for chunk in (text or "").split(","):
        if ":" not in chunk:
            continue
        rng, price = chunk.split(":", 1)
        try:
            out.append((int(rng.split("-")[0]), float(price)))
        except ValueError:
            continue
    return out


def _lcsc_str(value) -> str:
    s = str(value or "").strip().upper()
    if s and not s.startswith("C"):
        s = "C" + s
    return s


def part_from_jlcsearch(item: dict) -> PartInfo:
    stock = item.get("stock")
    return PartInfo(
        lcsc=_lcsc_str(item.get("lcsc")), mfr=item.get("mfr") or "",
        package=item.get("package") or "", description=item.get("description") or "",
        stock=int(stock) if isinstance(stock, (int, float)) else None,
        basic=bool(item.get("is_basic")), preferred=bool(item.get("is_preferred")),
        category=item.get("category") or "", subcategory=item.get("subcategory") or "",
        prices=parse_prices(item.get("price", item.get("price1"))), datasheet=item.get("datasheet") or "")


Fetcher = Callable[[str], dict]


def _http_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "kicad-ai-extension",
                                               "Accept": "application/json"})
    for turn in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:       # se cae un momento y vuelve
            if turn == 2 or err.code not in (429, 500, 502, 503, 504):
                raise ConnectionError(f"La tienda no responde ahora (error {err.code}). Vuelve a probar en un rato.") from err
        time.sleep(1.5 * (turn + 1))
    raise AssertionError


class JlcSearchSource:
    name = "jlcsearch (tscircuit), índice abierto del catálogo de JLCPCB"

    def __init__(self, base: str = "https://jlcsearch.tscircuit.com",
                 fetch: Fetcher | None = None, ttl_s: float = 900) -> None:
        self.base = base.rstrip("/")
        self.fetch = fetch or _http_json
        self.ttl_s = ttl_s
        self._cache: dict[str, tuple[float, object]] = {}

    def _get_json(self, path: str, params: dict) -> dict:
        url = f"{self.base}{path}?{urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, '')})}"
        hit = self._cache.get(url)
        if hit and time.time() - hit[0] < self.ttl_s:
            return hit[1]  # type: ignore[return-value]
        data = self.fetch(url)
        self._cache[url] = (time.time(), data)
        return data

    def get(self, lcsc: str) -> PartInfo | None:
        lcsc = _lcsc_str(lcsc)
        data = self._get_json("/components/list.json", {"search": lcsc, "full": "true"})
        for item in data.get("components", []):
            if _lcsc_str(item.get("lcsc")) == lcsc:
                return part_from_jlcsearch(item)
        return None

    def search(self, query: str, package: str | None = None, limit: int = 50) -> list[PartInfo]:
        data = self._get_json("/api/search", {"q": query, "package": package,
                                              "limit": limit, "full": "true"})
        return [part_from_jlcsearch(i) for i in data.get("components", [])]

    def find(self, text: str) -> list[PartInfo]:
        """Como search, con los precios por cantidad y el tipo de pieza."""
        data = self._get_json("/components/list.json", {"search": text, "full": "true"})
        return [part_from_jlcsearch(i) for i in data.get("components", [])]

    def table(self, name: str, **filters) -> list[tuple[dict, PartInfo]]:
        """Las piezas de un tipo (resistors, capacitors, fuses…) con sus datos en columnas."""
        data = self._get_json(f"/{name}/list.json", {**filters, "full": "true"})
        return [(i, part_from_jlcsearch(i)) for i in data.get(name, [])]


class LocalCatalogSource:
    """Catálogo en un archivo JSON: {"components": [ {campos como jlcsearch} ]}."""
    name = "catálogo local"

    def __init__(self, path: str | Path | None = None, items: list[dict] | None = None) -> None:
        if items is None:
            items = json.loads(Path(path).read_text(encoding="utf-8")).get("components", [])
        self.parts = [part_from_jlcsearch(i) for i in items]
        self.name = f"catálogo local ({Path(path).name})" if path else "catálogo local"

    def get(self, lcsc: str) -> PartInfo | None:
        lcsc = _lcsc_str(lcsc)
        return next((p for p in self.parts if p.lcsc == lcsc), None)

    def search(self, query: str, package: str | None = None, limit: int = 50) -> list[PartInfo]:
        words = [w.lower() for w in query.split() if w]
        out = []
        for p in self.parts:
            hay = f"{p.lcsc} {p.mfr} {p.description} {p.package}".lower()
            if all(w in hay for w in words) and (not package or p.package == package):
                out.append(p)
        return out[:limit]


@dataclass
class StockLine:
    designators: list[str]
    part: str
    needed: int
    status: str            # ok, poco, agotado, desconocido, no_encontrado, sin_numero, numero_invalido
    info: PartInfo | None = None
    message: str = ""

    def to_dict(self) -> dict:
        return {"designators": self.designators, "part": self.part, "needed": self.needed,
                "status": self.status, "message": self.message,
                "info": self.info.to_dict() if self.info else None}


def check_stock(rows: list[BomRow], source: StockSource, boards: int = 5,
                margin_pct: float = 10.0, extra_per_line: int = 2) -> dict:
    """Revisa cada línea de la BOM. `needed` incluye un margen por merma."""
    lines: list[StockLine] = []
    for row in rows:
        needed = int(row.quantity * boards * (1 + margin_pct / 100) + extra_per_line + 0.999)
        if not row.part:
            lines.append(StockLine(row.designators, "", needed, "sin_numero",
                                   message="Falta el número de pieza de LCSC."))
            continue
        if not valid_part_number(row.part):
            lines.append(StockLine(row.designators, row.part, needed, "numero_invalido",
                                   message="El número no tiene la forma C12345."))
            continue
        try:
            info = source.get(row.part)
        except Exception as exc:  # red caída, fuente sin servicio
            lines.append(StockLine(row.designators, row.part, needed, "desconocido",
                                   message=f"No pude consultar la fuente: {exc}"))
            continue
        if info is None:
            lines.append(StockLine(row.designators, row.part, needed, "no_encontrado",
                                   message="La pieza no aparece en el catálogo."))
        elif info.stock is None:
            lines.append(StockLine(row.designators, row.part, needed, "desconocido", info,
                                   "La fuente no dio el stock de esta pieza."))
        elif info.stock <= 0:
            lines.append(StockLine(row.designators, row.part, needed, "agotado", info,
                                   "Sin stock."))
        elif info.stock < needed:
            lines.append(StockLine(row.designators, row.part, needed, "poco", info,
                                   f"Hay {info.stock} y hacen falta {needed}."))
        else:
            lines.append(StockLine(row.designators, row.part, needed, "ok", info))
    counts: dict[str, int] = {}
    for line in lines:
        counts[line.status] = counts.get(line.status, 0) + 1
    extended = [l.part for l in lines if l.info and l.info.library_type == "extended"]
    return {"source": getattr(source, "name", "?"), "read_at": time.strftime("%Y-%m-%d %H:%M"),
            "boards": boards, "counts": counts, "extended_parts": extended,
            "lines": [l.to_dict() for l in lines]}
