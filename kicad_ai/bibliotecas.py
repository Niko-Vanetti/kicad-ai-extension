# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Las bibliotecas oficiales, que no se instalan: se bajan cuando se usan.

El programa trae un índice de lo que hay en cada una (kicad/indice_bibliotecas.py). La primera vez
que se usa algo se baja su biblioteca del repositorio oficial de KiCad, en la versión del índice; los
modelos 3D, de uno en uno. Lo que no se usa en un tiempo se borra, salvo lo que se descargó a propósito.

El editor hace lo mismo por su cuenta (common/libraries/online_libraries.cpp) en la misma carpeta:

    <caché>/bibliotecas/conservar.txt                         días sin uso; 0 = nunca se borra
    <caché>/bibliotecas/<versión>/symbols/X.kicad_sym         la biblioteca
                                         /X.kicad_sym.usada   su fecha es el último día que se usó
                                         /X.kicad_sym.fija    se descargó a propósito
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .install import own_share

AGENT = "KiCad-AI"
SITE = "https://gitlab.com/kicad/libraries"
AT_ONCE = 5
KEEP_DAYS = 30
KEEP = (15, 30, 0)


@dataclass(frozen=True)
class Kind:
    id: str
    folder: str
    index: str
    ending: str
    repository: str
    remote: str         # la carpeta de la biblioteca en el repositorio
    one: str
    many: str


KINDS = {k.id: k for k in (
    Kind("symbols", "symbols", "simbolos.txt", ".kicad_sym", "kicad-symbols", ".kicad_symdir", "símbolo", "símbolos"),
    Kind("footprints", "footprints", "huellas.txt", ".pretty", "kicad-footprints", ".pretty", "huella", "huellas"),
    Kind("models", "3dmodels", "modelos.txt", ".3dshapes", "kicad-packages3D", ".3dshapes", "modelo 3D", "modelos 3D"))}


@dataclass(frozen=True)
class Library:
    kind: str
    name: str
    count: int
    size: int
    about: str
    rows: tuple[str, ...]


# ----------------------------------------------------------------- dónde --

def index_dir() -> Path | None:
    if os.environ.get("KICAD_AI_INDICE"):
        return Path(os.environ["KICAD_AI_INDICE"])
    share = own_share()
    return share / "bibliotecas" if share else None


def version() -> str:
    folder = index_dir()
    try:
        return (folder / "version").read_text(encoding="utf-8").strip() if folder else ""
    except OSError:
        return ""


def active() -> bool:
    """Si esta instalación trae el índice en vez de las bibliotecas."""
    return bool(version())


def home() -> Path:
    if os.environ.get("KICAD_CACHE_HOME"):
        base = Path(os.environ["KICAD_CACHE_HOME"])
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / ("KiCad" if sys.platform.startswith("win") else "kicad") / "10.0" / "bibliotecas"


def folder(kind: str) -> Path:
    return home() / version() / KINDS[kind].folder


def path_of(kind: str, name: str) -> Path:
    return folder(kind) / f"{name}{KINDS[kind].ending}"


@lru_cache(maxsize=8)
def _read(file: Path, kind: str) -> dict[str, Library]:
    try:
        text = file.read_text(encoding="utf-8")
    except OSError:
        return {}
    out = {}
    for block in text.removeprefix("@").rstrip("\n").split("\n@"):
        head, *rows = block.split("\n")
        name, count, size, about = head.split("\t")
        out[name] = Library(kind, name, int(count), int(size), about, tuple(rows))
    return out


def libraries(kind: str) -> dict[str, Library]:
    where = index_dir()
    return _read(where / KINDS[kind].index, kind) if where and active() else {}


def locate(path: Path | str) -> tuple[Library, str] | None:
    """(biblioteca, archivo del modelo 3D) de una ruta de la carpeta, aunque no esté descargada."""
    if not active():
        return None
    path = Path(path)
    for kind, about in KINDS.items():
        root = folder(kind)
        if not path.is_relative_to(root) or path == root:
            continue
        library, *rest = path.relative_to(root).parts
        found = libraries(kind).get(library.removesuffix(about.ending))
        if found is None:
            return None
        if kind != "models":
            return found, ""
        known = rest and any(row.split("\t")[0] == rest[0] for row in found.rows)
        return (found, rest[0]) if known else None
    return None


def names(kind: str, name: str) -> list[str]:
    found = libraries(kind).get(name)
    return [row.split("\t")[0].removesuffix(".step") for row in found.rows] if found else []


_FIELDS = ("name", "description", "keywords", "footprint", "pins", "flags", "units", "value", "datasheet",
           "fp_filters", "extends", "sim_device", "sim_library", "sim_name", "sim_type")


def symbols(name: str) -> list[dict]:
    """Como los da components.catalog, sin descargar la biblioteca."""
    out = []
    for row in libraries("symbols")[name].rows:
        cells = dict(zip(_FIELDS, row.split("\t")))
        flags = cells.pop("flags")
        del cells["pins"], cells["units"]
        cells["value"] = cells["value"] or cells["name"]
        out.append({k: v for k, v in cells.items() if v} | ({"power": True} if "p" in flags else {}))
    return out


# --------------------------------------------------------------- traerlas --

class Unavailable(RuntimeError):
    pass


def _get(url: str) -> bytes:
    trouble: Exception | None = None
    for attempt in range(3):
        if attempt:
            time.sleep(0.7 * attempt)
        try:
            request = urllib.request.Request(url, headers={"User-Agent": AGENT})
            with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310 (https fijo)
                return answer.read()
        except urllib.error.HTTPError as err:
            trouble = err
            if 400 <= err.code < 500 and err.code != 429:
                break
        except OSError as err:
            trouble = err
    raise Unavailable("No se pudo descargar la biblioteca. Revisa tu conexión a internet.") from trouble


def _site() -> str:
    return os.environ.get("KICAD_AI_BIBLIOTECAS_URL", SITE).rstrip("/")


def _files(data: bytes, ending: str) -> dict[str, bytes]:
    out = {}
    with zipfile.ZipFile(io.BytesIO(data)) as pack:
        for item in pack.infolist():
            name = item.filename.rsplit("/", 1)[-1]
            if not item.is_dir() and name.endswith(ending) and "\\" not in name:
                out[name] = pack.read(item)
    if not out:
        raise Unavailable("La biblioteca llegó vacía")
    return out


def join_symbols(files: dict[str, bytes]) -> bytes:
    """El repositorio tiene un archivo por símbolo; el programa lee uno por biblioteca."""
    head, parts = "", {}
    for _, data in sorted(files.items()):
        text = data.decode("utf-8").replace("\r\n", "\n")
        first, last = text.find("(symbol "), text.rfind(")")
        if first < 0 or last < first:
            continue
        start = text.rfind("\n", 0, first) + 1
        head = head or text[:start]
        body = text[start:last].rstrip("\n") + "\n"
        name = re.match(r'\s*\(symbol "((?:[^"\\]|\\.)*)"', body)
        base = re.search(r'\(extends "((?:[^"\\]|\\.)*)"\)', body[:body.find("(property ")])
        if name:
            parts[name[1]] = (body, base[1] if base else "")
    out, done = [head], set()
    while len(done) < len(parts):               # cada uno, después del que toma como base
        turn = [n for n, (_, base) in parts.items() if n not in done and (base in done or base not in parts)]
        if not turn:
            break
        out += [parts[n][0] for n in turn]
        done.update(turn)
    return ("".join(out) + ")\n").encode("utf-8")


def _note(path: Path, ending: str) -> Path:
    return path.with_name(path.name + ending)


def _keep(temp: Path, path: Path) -> None:
    try:
        for attempt in range(26):
            try:
                temp.rename(path)
                return
            except PermissionError:             # el antivirus sujeta un momento lo recién escrito
                if attempt == 25 or path.exists():
                    raise
                time.sleep(0.12)
    except OSError:
        if temp.is_dir():
            shutil.rmtree(temp, ignore_errors=True)
        else:
            temp.unlink(missing_ok=True)
        if not path.exists():
            raise


def _bring(library: Library, file: str = "") -> int:
    """Baja una biblioteca, o un solo modelo 3D, y la deja en su sitio. Devuelve los bytes que llegaron."""
    kind = KINDS[library.kind]
    path = path_of(library.kind, library.name)
    base = f"{_site()}/{kind.repository}/-"
    quoted = urllib.parse.quote(library.name + kind.remote)
    if file:
        data = _get(f"{base}/raw/{version()}/{quoted}/{urllib.parse.quote(file)}")
        if not data.startswith(b"ISO-10303-21"):
            raise Unavailable("El modelo 3D llegó mal")
        path.mkdir(parents=True, exist_ok=True)
        path = path / file
    else:
        data = _get(f"{base}/archive/{version()}/x.zip?path={quoted}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = _note(path, f".{os.getpid()}-{threading.get_ident()}.tmp")
    if file:
        temp.write_bytes(data)
    elif library.kind == "symbols":
        temp.write_bytes(join_symbols(_files(data, ".kicad_sym")))
    elif library.kind == "footprints":
        temp.mkdir()
        for name, one in _files(data, ".kicad_mod").items():
            (temp / name).write_bytes(one)
    else:                                       # todos sus modelos, junto a los que ya hubiera
        path.mkdir(exist_ok=True)
        for name, one in _files(data, ".step").items():
            if not (path / name).is_file():
                temp.write_bytes(one)
                _keep(temp, path / name)
        return len(data)
    _keep(temp, path)
    return len(data)


_busy: dict[Path, threading.Lock] = {}
_busy_lock = threading.Lock()


def use(path: Path | str) -> Path:
    """La misma ruta, con su biblioteca ya descargada si es oficial. Falla solo si hace falta y no hay conexión."""
    path = Path(path)
    if (found := locate(path)) is None:
        return path
    library, file = found
    with _busy_lock:
        lock = _busy.setdefault(path, threading.Lock())
    with lock:
        if not path.exists():
            _bring(library, file)
    _note(path_of(library.kind, library.name), ".usada").touch()
    return path


def use_all(paths: Iterable[Path | str]) -> None:
    """Varias a la vez. La que no llegue ya dará su error al usarla."""
    missing = [p for p in dict.fromkeys(map(Path, paths)) if locate(p) and not p.exists()]

    def one(path: Path) -> None:
        try:
            use(path)
        except (OSError, Unavailable):
            pass

    if missing:
        with ThreadPoolExecutor(AT_ONCE) as pool:
            list(pool.map(one, missing))


# ------------------------------------------------------ paquetes de fábrica --

@dataclass(frozen=True)
class Pack:
    """Las bibliotecas que publica un fabricante, tal como las pide el gestor de extensiones de KiCad."""
    id: str
    name: str
    about: str
    page: str
    tag: str
    raw: str
    url: str
    size: int
    folder: str
    prefix: str


PACKS = {p.id: p for p in (
    Pack("espressif", "Espressif (oficial)", "Módulos y placas ESP32 que publica el propio fabricante",
         "https://github.com/espressif/kicad-libraries", "4.0.0",
         "https://raw.githubusercontent.com/espressif/kicad-libraries/4.0.0",
         "https://github.com/espressif/kicad-libraries/releases/download/4.0.0/espressif-kicad-addon.zip",
         68601782, "com_github_espressif_kicad-libraries", "Espressif"),)}


def third_party() -> Path:
    from .modules.kicad_libs import default_vars
    set_by = default_vars().get("KICAD10_3RD_PARTY")
    return Path(set_by) if set_by else home().parent / "3rdparty"


def _pack_folder(pack: Pack, kind: str) -> Path:
    return third_party() / KINDS[kind].folder / pack.folder


def _pack_here(pack: Pack) -> bool:
    return _pack_folder(pack, "symbols").is_dir()


@lru_cache(maxsize=4)
def _pack_rows(pack: Pack) -> tuple[tuple[str, str, str], ...]:
    """(nombre, descripción, tipo) de lo que trae, leído en línea sin descargarlo."""
    from .components.catalog import parse_symbols
    text = _get(f"{pack.raw}/symbols/{pack.prefix}.kicad_sym").decode("utf-8")
    rows = [(s["name"], s.get("description", ""), "symbols") for s in parse_symbols(text)]
    owner = pack.page.removeprefix("https://github.com/")
    tree = json.loads(_get(f"https://api.github.com/repos/{owner}/git/trees/{pack.tag}?recursive=1"))
    for item in tree["tree"]:
        name = item["path"].rsplit("/", 1)[-1]
        stem, _, ending = name.rpartition(".")
        kind = {"kicad_mod": "footprints", "step": "models"}.get(ending.lower())
        if kind:
            rows.append((stem, "", kind))
    return tuple(rows)


def _bring_pack(pack: Pack) -> int:
    data = _get(pack.url)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for item in z.infolist():
            top, _, rest = item.filename.partition("/")
            kind = next((k for k in KINDS if KINDS[k].folder == top), None)
            if item.is_dir() or not kind or not rest or ".." in rest or "\\" in rest or ":" in rest:
                continue
            target = _pack_folder(pack, kind) / rest
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(item))
    return len(data)


def pack_tables(pack: Pack) -> list[dict]:
    """Las filas que necesita en las tablas de KiCad."""
    out = []
    for kind in ("symbols", "footprints"):
        for path in sorted(_pack_folder(pack, kind).glob(f"*{KINDS[kind].ending}")):
            out.append({"kind": kind, "name": f"PCM_{path.stem}", "about": pack.about,
                        "uri": "${KICAD10_3RD_PARTY}/" + path.relative_to(third_party()).as_posix()})
    return out


# ------------------------------------------------- la ventana Bibliotecas --

def fold(text: str) -> str:
    from .components.catalog import fold as plain
    return plain(text)


def _terms(query: str) -> list[tuple[str, ...]]:
    from .components.catalog import SPANISH
    return [(t, *SPANISH.get(t, ())) for t in fold(query).split() if t]


def _has(text: str, terms: list[tuple[str, ...]]) -> bool:
    return all(any(one in text for one in alts) for alts in terms)


@lru_cache(maxsize=4)
def _folded(where: Path, tag: str) -> dict[str, tuple[str, list[str]]]:
    """Por nombre de biblioteca: su propio texto y el de cada cosa que tiene, para buscar."""
    out: dict[str, tuple[str, list[str]]] = {}
    for kind in KINDS:
        for name, lib in libraries(kind).items():
            title, items = out.get(name, (fold(f"{name} {name.replace('_', ' ')}"), []))
            rows = [fold(" ".join(row.split("\t")[:3])) for row in lib.rows] if kind != "models" else []
            out[name] = (f"{title} {fold(lib.about)}", items + rows)
    return out


def _on_disk(kind: str, name: str) -> str:
    """"" si no está, "part" si es una parte de los 3D, "used" si llegó al usarla, "kept" si se descargó a propósito."""
    path = path_of(kind, name)
    if not path.exists():
        return ""
    if _note(path, ".fija").is_file():
        return "kept"
    if kind == "models" and sum(1 for _ in path.glob("*.step")) < libraries(kind)[name].count:
        return "part"
    return "used"


def _row(name: str, hits: int = 0) -> dict:
    libs = [libraries(k)[name] for k in KINDS if name in libraries(k)]
    states = {lib.kind: _on_disk(lib.kind, name) for lib in libs}
    here = set(states.values())
    state = ("kept" if here == {"kept"} else "used" if here & {"used", "part", "kept"} else "online")
    return {"id": name, "name": name, "about": next((lib.about for lib in libs if lib.about), ""), "state": state,
            "size": sum(lib.size for lib in libs), "missing": sum(lib.size for lib in libs if states[lib.kind] != "kept"),
            "counts": {lib.kind: lib.count for lib in libs}, "hits": hits}


def _pack_row(pack: Pack) -> dict:
    return {"id": f"pack:{pack.id}", "name": pack.name, "about": pack.about, "state": "kept" if _pack_here(pack) else "online",
            "size": pack.size, "missing": 0 if _pack_here(pack) else pack.size, "counts": {}, "hits": 0, "page": pack.page}


def _weight(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else 0


def browse(query: str = "", here: bool = False) -> dict:
    """Las bibliotecas, primero las que se llaman como lo buscado y después las que lo contienen."""
    terms = _terms(query)
    rows = [_pack_row(p) for p in PACKS.values() if _has(fold(f"{p.name} {p.about}"), terms)]
    found = []
    for name, (title, items) in sorted(_folded(index_dir() or Path(), version()).items(), key=lambda i: i[0].lower()):
        named = _has(title, terms)
        hits = 0 if not terms or named else sum(1 for item in items if _has(item, terms))
        if named or hits:
            found.append((not named, -hits, _row(name, hits)))
    rows += [row for *_, row in sorted(found, key=lambda f: f[:2])]
    if here:
        rows = [r for r in rows if r["state"] != "online"]
    return {"rows": rows, "active": active(), "version": version(), "keep": keep_days(), "disk": _weight(home()) + sum(_weight(_pack_folder(p, k)) for p in PACKS.values() for k in KINDS),
            "all": sum(lib.size for k in KINDS for lib in libraries(k).values())}


def contents(name: str, query: str = "", limit: int = 400) -> dict:
    """Qué hay en una biblioteca, sin descargarla."""
    terms = _terms(query)
    if name.startswith("pack:"):
        rows = [{"name": n, "about": a, "kind": k} for n, a, k in _pack_rows(PACKS[name[5:]])]
    else:
        rows = []
        for kind in KINDS:
            for row in libraries(kind)[name].rows if name in libraries(kind) else ():
                cells = row.split("\t")
                rows.append({"name": cells[0].removesuffix(".step").replace("{slash}", "/"),
                             "about": cells[1] if kind != "models" else "", "words": cells[2] if kind != "models" else "",
                             "kind": kind})
    if terms:
        some = [r for r in rows if _has(fold(f"{r['name']} {r['about']} {r.get('words', '')}"), terms)]
        rows = some or rows
    # Repartido entre los tipos: con 400 símbolos, las huellas no se verían nunca.
    share = {k: sum(1 for r in rows if r["kind"] == k) for k in KINDS}
    room = {k: max(1, limit * n // max(1, len(rows))) for k, n in share.items()}
    shown, used = [], dict.fromkeys(KINDS, 0)
    for r in rows:
        if used[r["kind"]] < room[r["kind"]]:
            used[r["kind"]] += 1
            shown.append({k: v for k, v in r.items() if k != "words"})
    return {"library": name, "items": shown, "counts": share, "total": len(rows)}


def keep_days() -> int:
    try:
        return int((home() / "conservar.txt").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return KEEP_DAYS


def set_keep(days: int) -> int:
    if days not in KEEP:
        raise ValueError(f"No conozco ese plazo: {days}")
    home().mkdir(parents=True, exist_ok=True)
    (home() / "conservar.txt").write_text(str(days), encoding="utf-8")
    return days


def _delete(kind: str, name: str) -> None:
    path = path_of(kind, name)
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
    for ending in (".usada", ".fija"):
        _note(path, ending).unlink(missing_ok=True)


def remove(ids: Iterable[str]) -> list[str]:
    """Las quita del disco; siguen en línea. Devuelve las filas que sobran en las tablas de KiCad."""
    gone = []
    for name in ids:
        if name.startswith("pack:"):
            pack = PACKS[name[5:]]
            gone += [row["name"] for row in pack_tables(pack)]
            for kind in KINDS:
                shutil.rmtree(_pack_folder(pack, kind), ignore_errors=True)
            continue
        for kind in KINDS:
            if name in libraries(kind):
                _delete(kind, name)
    return gone


def clean(everything: bool = False, now: float | None = None) -> int:
    """Borra lo que no se ha usado en el plazo elegido (o todo lo que no se descargó a propósito)."""
    days, now, gone = keep_days(), now or time.time(), 0
    if not (everything or days):
        return 0
    for note in home().glob("*/*/*.usada"):
        library = note.with_name(note.name.removesuffix(".usada"))
        if _note(library, ".fija").is_file() or not (everything or now - note.stat().st_mtime > days * 86400):
            continue
        if library.is_dir():
            shutil.rmtree(library, ignore_errors=True)
        else:
            library.unlink(missing_ok=True)
        note.unlink(missing_ok=True)
        gone += 1
    return gone


class Downloads:
    """La descarga que pide la ventana: va en su hilo y se le pregunta cómo va."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = False
        self._state: dict = {"running": False}

    def state(self) -> dict:
        with self._lock:
            return dict(self._state)

    def _set(self, **changes) -> None:
        with self._lock:
            self._state.update(changes)

    def cancel(self) -> None:
        self._stop = True

    def start(self, ids: list[str]) -> dict:
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError("Ya hay una descarga en marcha; espera a que termine.")
        jobs: list[tuple[int, str, Callable[[], object]]] = []
        packs = [PACKS[i[5:]] for i in ids if i.startswith("pack:")]
        jobs += [(p.size, p.name, lambda p=p: _bring_pack(p)) for p in packs if not _pack_here(p)]
        for name in ids:
            for kind in KINDS:
                if (lib := libraries(kind).get(name)) and _on_disk(kind, name) != "kept":
                    jobs.append((lib.size, name, lambda lib=lib: self._whole(lib)))
        total = sum(size for size, *_ in jobs) or 1
        self._stop = False
        with self._lock:
            self._state = {"running": bool(jobs), "done": 0, "total": total, "name": jobs[0][1] if jobs else "", "error": "",
                           "tables": []}

        def one(job) -> None:
            size, name, bring = job
            if self._stop:
                return
            self._set(name=name)
            try:
                bring()
            except (OSError, Unavailable, zipfile.BadZipFile) as err:
                self._set(error=str(err))
            with self._lock:
                self._state["done"] += size

        def run() -> None:
            try:
                with ThreadPoolExecutor(AT_ONCE) as pool:
                    list(pool.map(one, jobs))
                self._set(tables=[row for p in packs if _pack_here(p) for row in pack_tables(p)])
            finally:
                self._set(running=False)

        if jobs:
            self._thread = threading.Thread(target=run, name="kicad-ai-bibliotecas", daemon=True)
            self._thread.start()
        return self.state()

    @staticmethod
    def _whole(library: Library) -> None:
        if _on_disk(library.kind, library.name) in ("", "part"):
            _bring(library)
        path = path_of(library.kind, library.name)
        _note(path, ".usada").touch()
        _note(path, ".fija").touch()


downloads = Downloads()


def panel(action: str, request: dict) -> dict:
    """Las órdenes de la ventana Bibliotecas."""
    ids = [str(i) for i in request.get("ids") or []]
    if action == "browse":
        return browse(str(request.get("query", "")), bool(request.get("here")))
    if action == "contents":
        return contents(str(request.get("library", "")), str(request.get("query", "")))
    if action == "download":
        return downloads.start(ids)
    if action == "state":
        return downloads.state()
    if action == "cancel":
        downloads.cancel()
        return downloads.state()
    if action == "remove":
        return {"gone": remove(ids)}
    if action == "keep":
        return {"keep": set_keep(int(request.get("days", KEEP_DAYS)))}
    if action == "clean":
        return {"cleaned": clean(everything=True)}
    raise ValueError(f"No conozco esa orden: {action}")
