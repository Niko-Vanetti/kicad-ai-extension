"""Las bibliotecas de Arduino que pide un sketch, para compilarlo en el simulador propio.

Se buscan, por orden, en el proyecto (`libraries/`), en la carpeta de Arduino de la persona y entre las que baja KiCad AI.
Si falta una que se usa mucho y su versión está comprobada, se descarga sola a `~/.kicad-ai/tools/arduino`."""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import ksim

INCLUDE_RE = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]', re.M)
CODE = (".c", ".cpp", ".cc")
SKIP = {"examples", "example", "extras", "extra", "test", "tests", "docs", "examples_linux", "examples_pico", "pyRF24", "cmake"}
# encabezado: (nombre, carpeta dentro del zip, dirección, huella)
KNOWN = {
    "RF24.h": ("RF24 1.5.0", "RF24-1.5.0", "https://github.com/nRF24/RF24/archive/refs/tags/v1.5.0.zip",
               "e0a6fc725c7f46064f7e4aa71a46c1b8751116b74aff359d3efd9837e3a0caf4"),
}


def folders(project: Path) -> list[Path]:
    home = Path.home()
    own = [project / "libraries", project.parent / "libraries"]
    sketchbook = os.environ.get("ARDUINO_DIRECTORIES_USER")
    return own + ([Path(sketchbook) / "libraries"] if sketchbook else []) + [
        home / "Documents" / "Arduino" / "libraries", home / "OneDrive" / "Documents" / "Arduino" / "libraries",
        home / "Arduino" / "libraries"]


def _root(library: Path) -> Path:
    """Donde están sus encabezados: `src/` en las nuevas y la propia carpeta en las antiguas."""
    return library / "src" if (library / "src").is_dir() else library


def _find(header: str, places: list[Path]) -> Path | None:
    for place in places:
        if not place.is_dir():
            continue
        named = place / Path(header).stem
        rest = [p for p in sorted(place.iterdir()) if p.is_dir() and p != named]
        for library in ([named] if named.is_dir() else []) + rest:
            if (_root(library) / header).is_file():
                return library
    return None


def _download(header: str) -> Path | None:
    if header not in KNOWN:
        return None
    from kicad_ai.downloads import ensure_zip, tools_home
    name, inside, url, sha = KNOWN[header]
    dest = tools_home() / "arduino" / inside
    dest.parent.mkdir(parents=True, exist_ok=True)
    return ensure_zip(name, dest, f"{inside}/{header}", url, sha).parent


def _sources(root: Path, library: Path) -> list[Path]:
    if root == library:                             # formato antiguo: la carpeta y su utility/, sin subcarpetas
        found = [p for d in (root, root / "utility") if d.is_dir() for p in d.iterdir()]
    else:
        found = [p for p in root.rglob("*") if not SKIP & set(p.relative_to(root).parts)]
    return sorted(p for p in found if p.is_file() and p.suffix in CODE)


def resolve(project: Path, files: list[Path]) -> tuple[list[Path], list[Path]]:
    """(carpetas de encabezados, fuentes) de las bibliotecas que usan esos archivos, y de las que usan ellas."""
    places, seen, dirs, code = folders(project), set(), [], []
    pending = list(files) + sorted(project.glob("*.h")) + sorted(project.glob("*.hpp"))
    while pending:
        text = pending.pop().read_text(encoding="utf-8", errors="replace")
        for header in INCLUDE_RE.findall(text):
            if header in seen:
                continue
            seen.add(header)
            if (ksim.INCLUDE_DIR / header).is_file() or (project / header).is_file() or any((d / header).is_file() for d in dirs):
                continue
            library = _find(header, places) or _download(header)
            if library is None:
                continue                            # lo dirá el compilador si de verdad hacía falta
            root = _root(library)
            dirs.append(root)
            own = _sources(root, library)
            code += own
            pending += own + sorted(root.glob("*.h"))
    return dirs, code
