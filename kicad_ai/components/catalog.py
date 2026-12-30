"""Catálogo de búsqueda de las bibliotecas de símbolos que ya tiene el usuario.

La pestaña Componentes busca piezas por nombre, descripción y palabras clave
en las bibliotecas de KiCad 10 (oficiales, de extensiones, del usuario y del
proyecto), sin abrir el editor de símbolos y sin crear nada. Leer veinte mil
archivos con el parser completo tardaría demasiado, así que el catálogo saca
solo las propiedades que hacen falta con expresiones regulares y guarda el
resultado en caché por biblioteca: la siguiente búsqueda es inmediata y una
biblioteca se vuelve a leer solo si cambió.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from .. import bibliotecas
from ..modules.kicad_libs import LibIndex, config_dir

CACHE_VERSION = 3

# Propiedades que se guardan de cada símbolo.
_WANTED = {
    "Value": "value",
    "Description": "description",
    "ki_keywords": "keywords",
    "Footprint": "footprint",
    "Datasheet": "datasheet",
    "ki_fp_filters": "fp_filters",
    "Sim.Device": "sim_device",
    "Sim.Library": "sim_library",
    "Sim.Name": "sim_name",
    "Sim.Type": "sim_type",
}

_TOP_SYMBOL = re.compile(r'^(?:\t| {2})\(symbol "((?:[^"\\]|\\.)*)"', re.M)
_PROPERTY = re.compile(r'\(property\s+"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"')
_EXTENDS = re.compile(r'\(extends\s+"((?:[^"\\]|\\.)*)"\)')
_POWER = re.compile(r'^\s*\(power(?:\s+\w+)?\)', re.M)


def _unescape(text: str) -> str:
    return text.replace('\\"', '"').replace("\\\\", "\\").replace("\\n", " ")


# Las bibliotecas de KiCad están en inglés; la búsqueda acepta también las
# palabras en español más comunes. Cada palabra encuentra cualquiera de sus
# equivalentes.
SPANISH = {
    "diodo": ("diode",),
    "resistencia": ("resistor",),
    "resistor": ("resistor",),
    "condensador": ("capacitor",),
    "capacitor": ("capacitor",),
    "bobina": ("inductor",),
    "inductor": ("inductor",),
    "conector": ("connector",),
    "regulador": ("regulator",),
    "cristal": ("crystal",),
    "oscilador": ("oscillator",),
    "interruptor": ("switch",),
    "pulsador": ("switch", "button"),
    "boton": ("button", "switch"),
    "fusible": ("fuse",),
    "rele": ("relay",),
    "transformador": ("transformer",),
    "amplificador": ("amplifier",),
    "operacional": ("opamp", "operational"),
    "microcontrolador": ("microcontroller", "mcu"),
    "memoria": ("memory", "eeprom", "flash"),
    "proteccion": ("protection",),
    "puente": ("bridge",),
    "rectificador": ("rectifier",),
    "zumbador": ("buzzer",),
    "altavoz": ("speaker",),
    "pila": ("battery",),
    "bateria": ("battery",),
    "pantalla": ("display", "lcd", "oled"),
    "antena": ("antenna",),
    "ferrita": ("ferrite",),
    "convertidor": ("converter",),
    "sensor": ("sensor",),
    "temperatura": ("temperature",),
    "corriente": ("current",),
    "tension": ("voltage",),
    "voltaje": ("voltage",),
    "ldo": ("ldo", "low dropout", "low-dropout"),
    "tvs": ("tvs", "transient voltage"),
}


def fold(text: str) -> str:
    """Minúsculas y sin acentos, para que «diodo» encuentre «Díodo»."""
    if text.isascii():
        return text.lower()
    norm = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in norm if not unicodedata.combining(c))


@dataclass
class SymbolEntry:
    lib: str
    name: str
    value: str = ""
    description: str = ""
    keywords: str = ""
    footprint: str = ""
    datasheet: str = ""
    fp_filters: str = ""
    sim_device: str = ""
    sim_library: str = ""
    sim_name: str = ""
    sim_type: str = ""
    extends: str = ""
    power: bool = False

    @property
    def lib_id(self) -> str:
        return f"{self.lib}:{self.name}"

    def search_text(self) -> str:
        return fold(" ".join((self.name, self.value, self.description, self.keywords, self.lib)))


def parse_symbols(text: str) -> list[dict]:
    """Símbolos de primer nivel de un archivo .kicad_sym, con sus propiedades."""
    starts = [(m.start(), _unescape(m.group(1))) for m in _TOP_SYMBOL.finditer(text)]
    out = []
    for i, (pos, name) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        chunk = text[pos:end]
        entry: dict = {"name": name}
        # Las propiedades del símbolo van antes de sus unidades («(symbol "X_0_1"»).
        head_end = chunk.find("(symbol ", chunk.find("(symbol ") + 1)
        head = chunk if head_end < 0 else chunk[:head_end]
        for key, value in _PROPERTY.findall(head):
            if key in _WANTED and value:
                entry[_WANTED[key]] = _unescape(value)
        ext = _EXTENDS.search(head)
        if ext:
            entry["extends"] = _unescape(ext.group(1))
        if _POWER.search(head):
            entry["power"] = True
        out.append(entry)
    return out


def _read_lib(path: Path) -> list[dict]:
    files = sorted(path.glob("*.kicad_sym")) if path.is_dir() else [path]
    found: list[dict] = []
    for f in files:
        try:
            found.extend(parse_symbols(f.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    # Los derivados heredan lo que no cambian (descripción, footprint...).
    by_name = {e["name"]: e for e in found}
    for e in found:
        seen = set()
        parent = by_name.get(e.get("extends", ""))
        while parent and parent["name"] not in seen:
            seen.add(parent["name"])
            for k, v in parent.items():
                if k not in ("name", "extends") and k not in e:
                    e[k] = v
            parent = by_name.get(parent.get("extends", ""))
    return found


def _stamp(path: Path) -> str:
    """Huella barata de una biblioteca: fecha y tamaño de la carpeta o del
    archivo y, en carpetas, cuántos archivos tiene y la fecha más nueva."""
    try:
        if path.is_dir():
            newest, count = path.stat().st_mtime, 0
            with os.scandir(path) as it:
                for d in it:
                    if d.name.endswith(".kicad_sym"):
                        count += 1
                        newest = max(newest, d.stat().st_mtime)
            return f"d{count}:{newest:.0f}"
        st = path.stat()
        return f"f{st.st_size}:{st.st_mtime:.0f}"
    except OSError:
        return "missing"


def default_cache_dir() -> Path:
    return Path(os.environ.get("KICAD_AI_HOME", Path.home() / ".kicad-ai")) / "cache"


# Índices ya leídos por este proceso, para no repetirlos al cambiar de proyecto.
_memory: dict[Path, dict] = {}
_memory_lock = threading.Lock()


def folder_cache(cache_dir: Path, folder: Path) -> Path:
    """Archivo del índice de una carpeta de bibliotecas."""
    return cache_dir / f"simbolos-{hashlib.sha256(str(folder).encode('utf-8')).hexdigest()[:16]}.json"


@dataclass
class SearchHit:
    entry: SymbolEntry
    source: str
    score: float

    def to_dict(self) -> dict:
        d = asdict(self.entry)
        d["lib_id"] = self.entry.lib_id
        d["source"] = self.source
        return d


@dataclass
class SymbolCatalog:
    """Catálogo de las bibliotecas visibles para un proyecto."""

    project_dir: Path | None = None
    cache_dir: Path = field(default_factory=default_cache_dir)
    index: LibIndex | None = None
    entries: list[SymbolEntry] = field(default_factory=list)
    sources: dict[str, str] = field(default_factory=dict)
    _texts: list[str] = field(default_factory=list, repr=False)

    def load(self) -> "SymbolCatalog":
        if self.index is None:
            self.index = LibIndex(self.project_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.entries, self.sources = [], {}
        by_folder: dict[Path, list[tuple[str, Path]]] = {}
        for nick, path in sorted(self.index.sym.items()):
            by_folder.setdefault(path.parent, []).append((nick, path))
        found: dict[str, list[dict]] = {}
        for folder, items in by_folder.items():
            if bibliotecas.active() and folder == bibliotecas.folder("symbols"):
                # Lo dice el índice: ni se leen ni se descargan.
                official = bibliotecas.libraries("symbols")
                found.update({nick: bibliotecas.symbols(path.stem) if path.stem in official else []
                              for nick, path in items})
                continue
            found.update(self._load_folder(folder, items))
        for nick, path in sorted(self.index.sym.items()):
            self.sources[nick] = self._source_of(nick, path)
            for sym in found[nick]:
                self.entries.append(SymbolEntry(lib=nick, **sym))
        # Versiones anteriores juntaban aquí las bibliotecas de todas las
        # instalaciones y nunca borraban ninguna.
        (self.cache_dir / "simbolos.json").unlink(missing_ok=True)
        self._texts = [e.search_text() for e in self.entries]
        return self

    def _load_folder(self, folder: Path, items: list[tuple[str, Path]]) -> dict[str, list[dict]]:
        """Símbolos de las bibliotecas de una carpeta. Cada carpeta tiene su
        propio índice en disco: solo se lee el que hace falta."""
        cache_path = folder_cache(self.cache_dir, folder)
        with _memory_lock:
            libs = _memory.get(cache_path)
            if libs is None:
                try:
                    cache = json.loads(cache_path.read_text(encoding="utf-8"))
                    libs = cache["libs"] if cache.get("version") == CACHE_VERSION else {}
                except (OSError, ValueError, KeyError, AttributeError):
                    libs = {}
                _memory[cache_path] = libs
            stamps = {path: _stamp(path) for _nick, path in items}
            stale = [path for path, stamp in stamps.items()
                     if (libs.get(path.name) or {}).get("stamp") != stamp]
            # Sin repartir entre procesos: en Windows los hijos se cuelgan con la
            # entrada estándar que el motor usa para hablar con el panel.
            for path in stale:
                libs[path.name] = {"stamp": stamps[path],
                                   "symbols": [] if stamps[path] == "missing" else _read_lib(path)}
            if stale:
                tmp = cache_path.with_suffix(f".{os.getpid()}.tmp")
                try:
                    tmp.write_text(json.dumps({"version": CACHE_VERSION, "folder": str(folder),
                                               "libs": libs}), encoding="utf-8")
                    tmp.replace(cache_path)
                except OSError:  # otro editor lo está leyendo: se guardará la próxima vez
                    tmp.unlink(missing_ok=True)
            return {nick: libs[path.name]["symbols"] for nick, path in items}

    def _source_of(self, nick: str, path: Path) -> str:
        assert self.index is not None
        variables = self.index.vars
        p = str(path)
        if self.project_dir and _inside(p, str(self.project_dir)):
            return "proyecto"
        third = variables.get("KICAD10_3RD_PARTY") or str(_default_third_party())
        if third and _inside(p, third):
            return "extensión"
        stock = variables.get("KICAD10_SYMBOL_DIR")
        if stock and _inside(p, stock):
            return "kicad"
        return "tuya"

    def search(self, query: str, limit: int | None = 60,
               include_power: bool = False) -> list[SearchHit]:
        exact = self.get(query.strip())         # «Device:R», el nombre completo del símbolo
        if exact and (include_power or not exact.entry.power):
            return [exact]
        terms = [(t, *SPANISH.get(t, ())) for t in fold(query).split() if t]
        if not terms:
            return []
        hits: list[SearchHit] = []
        for entry, text in zip(self.entries, self._texts):
            if entry.power and not include_power:
                continue
            if not all(any(alt in text for alt in alts) for alts in terms):
                continue
            hits.append(SearchHit(entry, self.sources.get(entry.lib, "tuya"),
                                  _score(entry, terms)))
        hits.sort(key=lambda h: (-h.score, len(h.entry.name), h.entry.lib_id.lower()))
        return hits if limit is None else hits[:limit]

    def get(self, lib_id: str) -> SearchHit | None:
        for entry in self.entries:
            if entry.lib_id == lib_id:
                return SearchHit(entry, self.sources.get(entry.lib, "tuya"), 0)
        return None


def _default_third_party() -> Path:
    return config_dir().parent / "10.0" / "3rdparty"


def _inside(path: str, root: str) -> bool:
    try:
        return Path(path).resolve().is_relative_to(Path(root).resolve())
    except (OSError, ValueError):
        return False


def _score(entry: SymbolEntry, terms: Iterable[tuple[str, ...]]) -> float:
    name = fold(entry.name)
    value = fold(entry.value)
    keywords = fold(entry.keywords)
    words = keywords.split()

    def one(t: str) -> float:
        if name == t or value == t:
            return 10
        if name.startswith(t):
            return 6
        if t in name:
            return 4
        if t in words:
            return 3
        if t in keywords:
            return 2
        return 1

    score = sum(max(one(t) for t in alts) for alts in terms)
    if entry.sim_device or entry.sim_library:
        score += 0.5
    return score

