"""Descarga única de una herramienta externa, en versión fija y con su huella SHA-256.

KiCad no vuelve a instalar requirements.txt en un entorno que ya existe. Lo que se añade
después se baja la primera vez que hace falta y queda en ~/.kicad-ai/tools.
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


def ensure_zip(name: str, dest: Path, probe: str, url: str, sha256: str,
               opener=urllib.request.urlopen) -> Path:
    """Ruta de dest/probe; si falta, baja el zip, comprueba su huella y lo descomprime."""
    wanted = dest / probe
    if wanted.is_file():
        return wanted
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
