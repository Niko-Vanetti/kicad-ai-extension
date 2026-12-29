"""Gerbers, taladros y DRC con kicad-cli de KiCad 10.

kicad-cli trabaja con el archivo guardado: si hay cambios sin guardar en el
editor, no salen. Los comandos usan el mismo origen que el CPL.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Callable

from ..install import own_cli
from .profile import FabProfile

Runner = Callable[[list[str]], subprocess.CompletedProcess]


def _version_key(name: str) -> tuple[int, ...]:
    """'10.0' va después de '9.0' (como texto iría antes)."""
    return tuple(int(n) for n in re.findall(r"\d+", name)) or (0,)


def find_kicad_cli() -> str | None:
    env = os.environ.get("KICAD_CLI")
    if env and Path(env).is_file():
        return env
    if own := own_cli():
        return own
    found = shutil.which("kicad-cli")
    if found:
        return found
    system = platform.system()
    candidates = []
    if system == "Windows":
        # KiCad se instala para todos (Program Files) o solo para el usuario
        # (AppData\\Local\\Programs).
        bases = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "KiCad"]
        if local := os.environ.get("LOCALAPPDATA"):
            bases.append(Path(local) / "Programs" / "KiCad")
        found_exes = [p for base in bases for p in base.glob("*/bin/kicad-cli.exe")]
        candidates = sorted(found_exes, key=lambda p: _version_key(p.parts[-3]), reverse=True)
    elif system == "Darwin":
        candidates = [Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")]
    for c in candidates:
        if Path(c).is_file():
            return str(c)
    return None


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=300)


def gerber_layers(copper_layers: int, fab: FabProfile) -> list[str]:
    copper = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, max(copper_layers - 1, 0))]
    if copper_layers >= 2:
        copper.append("B.Cu")
    return copper + list(fab.data["gerbers"]["layers_common"])


def gerber_commands(cli: str, board_path: str, out_dir: str, copper_layers: int,
                    fab: FabProfile, use_aux_origin: bool = False) -> list[list[str]]:
    g = fab.data["gerbers"]
    gcmd = [cli, "pcb", "export", "gerbers", "-o", out_dir,
            "-l", ",".join(gerber_layers(copper_layers, fab))]
    if not g.get("protel_extensions", True):
        gcmd.append("--no-protel-ext")
    if g.get("subtract_soldermask"):
        gcmd.append("--subtract-soldermask")
    if not g.get("x2", True):
        gcmd.append("--no-x2")
    if not g.get("netlist", True):
        gcmd.append("--no-netlist")
    if use_aux_origin:
        gcmd.append("--use-drill-file-origin")
    gcmd.append(board_path)
    d = g["drill"]
    dcmd = [cli, "pcb", "export", "drill", "-o", out_dir.rstrip("/\\") + os.sep,
            "--format", d["format"], "--excellon-oval-format", d["oval"],
            "--excellon-units", d["units"], "--excellon-zeros-format", d["zeros"],
            "--drill-origin", "plot" if use_aux_origin else d["origin"]]
    if d.get("separate_th"):
        dcmd.append("--excellon-separate-th")
    if d.get("map"):
        dcmd.append("--generate-map")
    dcmd.append(board_path)
    return [gcmd, dcmd]


def export_gerbers(board_path: str, out_dir: str, copper_layers: int, fab: FabProfile,
                   use_aux_origin: bool = False, runner: Runner | None = None,
                   cli: str | None = None) -> dict:
    cli = cli or find_kicad_cli()
    if not cli:
        raise FileNotFoundError("No encontré kicad-cli. Instala KiCad 10 o pon su ruta en KICAD_CLI.")
    runner = runner or _run
    stem, logs = Path(board_path).stem, []
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    zip_path = Path(out_dir) / f"{stem}-{fab.id}-gerbers.zip"
    # Aparte y de cero: en la carpeta queda solo el zip, sin capas de una vez anterior.
    with tempfile.TemporaryDirectory(prefix="kicad-ai-gerbers-") as tmp:
        for cmd in gerber_commands(cli, board_path, tmp, copper_layers, fab, use_aux_origin):
            res = runner(cmd)
            logs.append({"cmd": cmd[1:4], "code": res.returncode,
                         "stderr": (res.stderr or "")[-2000:]})
            if res.returncode != 0:
                raise RuntimeError(f"kicad-cli falló ({' '.join(cmd[1:4])}): {res.stderr.strip()[-500:]}")
        files = sorted(p for p in Path(tmp).iterdir() if p.is_file())
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in files:
                zf.write(p, p.name)
    return {"zip": str(zip_path), "files": [p.name for p in files], "log": logs}


def run_drc(board_path: str, out_dir: str, runner: Runner | None = None,
            cli: str | None = None) -> dict:
    """DRC de KiCad con las reglas del proyecto (incluido el .kicad_dru)."""
    cli = cli or find_kicad_cli()
    if not cli:
        raise FileNotFoundError("No encontré kicad-cli. Instala KiCad 10 o pon su ruta en KICAD_CLI.")
    runner = runner or _run
    report = Path(out_dir) / "drc.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    cmd = [cli, "pcb", "drc", "--format", "json", "--severity-error", "--severity-warning",
           "--exit-code-violations", "-o", str(report), board_path]
    res = runner(cmd)
    if res.returncode not in (0, 5):
        raise RuntimeError(f"kicad-cli pcb drc falló: {(res.stderr or '').strip()[-500:]}")
    data = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
    violations = data.get("violations", [])
    unconnected = data.get("unconnected_items", [])
    by_type: dict[str, int] = {}
    for v in violations:
        by_type[v.get("type", "?")] = by_type.get(v.get("type", "?"), 0) + 1
    # Los errores primero: entre cientos de avisos de serigrafía no se verían.
    violations.sort(key=lambda v: v.get("severity") != "error")
    return {"report": str(report), "violations": len(violations),
            "errors": sum(v.get("severity") == "error" for v in violations),
            "unconnected": len(unconnected), "by_type": by_type,
            "first": [{"type": v.get("type"), "description": v.get("description"),
                       "severity": v.get("severity")} for v in violations[:20]]}
