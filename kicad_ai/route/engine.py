"""Consigue y ejecuta fastroute (https://github.com/parisxmas/fastroute, GPL-3.0).

Se descarga una vez de su página de GitHub, en una versión fija y comprobando su
huella SHA-256, y se guarda en ~/.kicad-ai/tools. Después rutea sin internet: la
placa no sale de la computadora.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from functools import lru_cache
from pathlib import Path

from ..fab.gerbers import find_kicad_cli

VERSION = "0.2.0"
URL = (f"https://github.com/parisxmas/fastroute/releases/download/v{VERSION}/"
       f"fastroute-kicad-{VERSION}.zip")
SHA256 = "2244ac8277b5d0f1090e0f81b8559ec28778676cd5f025ea8e949b8dfc765a31"
PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def tool_dir() -> Path:
    base = Path(os.environ.get("KICAD_AI_HOME") or Path.home() / ".kicad-ai")
    return base / "tools" / "fastroute" / VERSION


def ensure_router(opener=urllib.request.urlopen) -> Path:
    """Ruta de route_cli.py; descarga el enrutador la primera vez."""
    dest = tool_dir()
    script = dest / "plugins" / "route_cli.py"
    if script.is_file():
        return script
    try:
        with opener(URL, timeout=60) as r:
            data = r.read()
    except OSError as exc:
        raise RuntimeError(f"No pude descargar el enrutador fastroute: {exc}. Hace falta "
                           "internet solo la primera vez.") from exc
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise RuntimeError("La descarga de fastroute no coincide con su huella conocida; "
                           "no la instalo.")
    tmp = dest.with_name(f"{VERSION}.tmp{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(tmp)
    for exe in tmp.glob("plugins/bin/*/fastroute"):
        exe.chmod(0o755)
    try:
        tmp.rename(dest)
    except OSError:                       # otro proceso lo instaló a la vez
        shutil.rmtree(tmp, ignore_errors=True)
        if not script.is_file():
            raise
    return script


@lru_cache(maxsize=4)
def find_pcb_python(cli: str | None = None) -> str:
    """El Python que trae pcbnew: el de KiCad."""
    cli = cli or find_kicad_cli()
    options = []
    if cli:
        here = Path(cli).resolve().parent
        options += [here / "python.exe", here / "python3",
                    here.parent / "Frameworks/Python.framework/Versions/Current/bin/python3"]
    options += [Path(sys.executable), Path("/usr/bin/python3")]
    for p in options:
        if not p.is_file():
            continue
        try:
            if run([str(p), "-c", "import pcbnew"], 60).returncode == 0:
                return str(p)
        except (OSError, subprocess.TimeoutExpired):
            continue
    raise RuntimeError("No encontré el Python de KiCad (con el módulo pcbnew), que hace falta "
                       "para rutear.")


def run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                          cwd=PACKAGE_ROOT, env={**os.environ, "PYTHONUTF8": "1"}, **flags)


def strip(python: str, board: Path, nets: set[str]) -> None:
    listing = board.with_name("redes.json")
    listing.write_text(json.dumps(sorted(nets)), encoding="utf-8")
    res = run([python, str(Path(__file__).with_name("_strip.py")), str(board), str(listing)], 120)
    if res.returncode:
        raise RuntimeError("KiCad no pudo preparar la placa: " + res.stderr.strip()[-400:])


def route(python: str, script: Path, board: Path, seconds: int, threads: int,
          ignore: list[str], exact: list[str]) -> str:
    """Rutea lo que está abierto en board; lo que ya existe queda fijo."""
    cmd = [python, str(script), str(board), "--keep-existing", "--threads", str(threads),
           "--max-time", str(seconds), "--", f"--router.autorouter.max_threads={threads}",
           "--multi-start=1"]
    if ignore:
        cmd.append("--router.autorouter.ignore_net_classes=" + ",".join(ignore))
    if exact:
        cmd.append("--no-neckdown-classes=" + ",".join(exact))
    res = run(cmd, seconds + 120)
    if res.returncode not in (0, 1):
        raise RuntimeError("El enrutador falló: " + res.stderr.strip()[-400:])
    return res.stderr


def measure(board: Path) -> dict:
    out = board.with_suffix(".avisos.json")
    res = run([sys.executable, "-m", "kicad_ai.route.measure", str(board), str(out)], 300)
    if res.returncode:
        raise RuntimeError("No pude revisar la placa: " + res.stderr.strip()[-400:])
    return json.loads(out.read_text(encoding="utf-8"))
