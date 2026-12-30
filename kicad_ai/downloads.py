"""Descarga única de una herramienta externa, en versión fija y con su huella SHA-256.

El KiCad AI instalado ya las trae todas en su carpeta `herramientas` (ver kicad_ai/incluir.py).
Si el motor corre suelto, se bajan solas la primera vez que hacen falta, a ~/.kicad-ai/tools.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import urllib.request
import zipfile
from pathlib import Path


def tools_home() -> Path:
    return Path(os.environ.get("KICAD_AI_HOME") or Path.home() / ".kicad-ai") / "tools"


def included() -> Path | None:
    """Las herramientas que ya vienen dentro de KiCad AI (las pone kicad/empaquetar.ps1)."""
    from .install import own_bin
    folder = own_bin()
    inside = folder.parent / "herramientas" if folder else None
    return inside if inside is not None and inside.is_dir() else None


def ensure_zip(name: str, dest: Path, probe: str, url: str, sha256: str,
               opener=urllib.request.urlopen) -> Path:
    """Ruta de dest/probe; si falta, baja el zip, comprueba su huella y lo descomprime."""
    wanted = dest / probe
    if wanted.is_file():
        return wanted
    inside = included()
    if inside is not None and dest.is_relative_to(tools_home()):
        ready = inside / dest.relative_to(tools_home()) / probe
        if ready.is_file():
            return ready
    try:
        with opener(url, timeout=60) as r:
            data = r.read()
    except OSError as exc:
        raise RuntimeError(f"No pude descargar {name}: {exc}. Hace falta internet solo la "
                           "primera vez.") from exc
    if hashlib.sha256(data).hexdigest() != sha256:
        raise RuntimeError(f"La descarga de {name} no coincide con su huella conocida; "
                           "no la instalo.")
    tmp = dest.with_name(f"{dest.name}.tmp{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(tmp)
    for exe in tmp.glob("plugins/bin/*/fastroute"):
        exe.chmod(0o755)
    try:
        tmp.rename(dest)
    except OSError:                       # otro proceso lo instaló a la vez
        shutil.rmtree(tmp, ignore_errors=True)
        if not wanted.is_file():
            raise
    return wanted
