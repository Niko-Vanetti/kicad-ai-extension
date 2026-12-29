"""Consigue y ejecuta fastroute (https://github.com/parisxmas/fastroute, GPL-3.0).

Se descarga una vez de su página de GitHub, en una versión fija y comprobando su
huella SHA-256, y se guarda en ~/.kicad-ai/tools. Después rutea sin internet: la
placa no sale de la computadora.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from functools import lru_cache
from pathlib import Path

from ..downloads import ensure_zip, tools_home
from ..fab.gerbers import find_kicad_cli

VERSION = "0.2.0"
URL = (f"https://github.com/parisxmas/fastroute/releases/download/v{VERSION}/"
       f"fastroute-kicad-{VERSION}.zip")
SHA256 = "2244ac8277b5d0f1090e0f81b8559ec28778676cd5f025ea8e949b8dfc765a31"
PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def tool_dir() -> Path:
    return tools_home() / "fastroute" / VERSION


def ensure_router(opener=urllib.request.urlopen) -> Path:
    """Ruta de route_cli.py; descarga el enrutador la primera vez."""
    return ensure_zip("el enrutador fastroute", tool_dir(), "plugins/route_cli.py", URL, SHA256,
                      opener)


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
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, cwd=PACKAGE_ROOT, env={**os.environ, "PYTHONUTF8": "1"}, **flags) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt":         # el enrutador es hijo del guion: sin él seguiría gastando procesador
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, **flags)
            proc.kill()
            raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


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
