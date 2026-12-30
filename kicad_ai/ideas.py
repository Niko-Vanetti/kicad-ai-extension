# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Las sugerencias de «¿Qué diseñamos hoy?».

De fábrica son las que trae el panel. Si la persona lo elige, las piensa GitHub Copilot según los nombres de sus
proyectos, con la cuenta de GitHub que conectó aquí y sus créditos: una pregunta al día como mucho.
Se usa el programa oficial de Copilot, que acepta la entrada de una GitHub App:
https://docs.github.com/en/copilot/how-tos/copilot-sdk/setup/github-oauth"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from . import github, proyectos
from .downloads import tools_home

MODES = ("own", "copilot", "none")      # las incluidas, las de Copilot, ninguna
FRESH_S, RETRY_S = 24 * 3600, 3600
MOST = 4
VERSION = "1.0.129"
BUILDS = {      # de registry.npmjs.org, con la huella que publica
    "win32": ("copilot-win32-x64", "copilot.exe", "j+84j4psMS030DJeciojt59YB3XfERP17F9yfBHocqYgEZoamKf8acMeLFVUe3+G3Dzixd+YJ7iFpS+LzcL96w=="),
    "linux": ("copilot-linux-x64", "copilot", "1LcDFLzfkcIRhGK4nyaPLaASjb28THwld+Q1ZLLihVL1ok1AjRk0y7BRzvVvaefQnd1nDTAybAuq/6/XGqw8Rw==")}
KEY = "KICAD_AI_COPILOT"
GOALS = {"aprender": "quiere aprender electrónica paso a paso", "producto": "diseña productos para fabricar en serie",
         "proyecto": "hace placas en casa, de una sola capa y con piezas fáciles de soldar"}
_disk, _asking = threading.Lock(), threading.Lock()


def _path() -> Path:
    return tools_home().parent / "ideas.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _keep(**new) -> None:
    with _disk:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        temp.write_text(json.dumps({**_load(), **new}, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(path)


def mode() -> str:
    value = _load().get("mode")
    return value if value in MODES else "own"


def set_mode(value: str) -> None:
    if value not in MODES:
        raise ValueError("Las sugerencias son own, copilot o none.")
    _keep(mode=value, failed=0)


def _program(opener=urllib.request.urlopen) -> Path:
    if sys.platform not in BUILDS:
        raise RuntimeError("Las sugerencias de Copilot no están para este sistema.")
    package, name, print_ = BUILDS[sys.platform]
    home = tools_home() / f"copilot-{VERSION}"
    if (home / name).is_file():
        return home / name
    home.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="copilot-", dir=home.parent))
    try:
        got, seen = work / "p.tgz", hashlib.sha512()
        try:
            with opener(f"https://registry.npmjs.org/@github/{package}/-/{package}-{VERSION}.tgz", timeout=60) as r, open(got, "wb") as f:
                while piece := r.read(1 << 20):
                    seen.update(piece)
                    f.write(piece)
        except OSError as err:
            raise RuntimeError("No pude traer el programa de GitHub Copilot.") from err
        if base64.b64encode(seen.digest()).decode() != print_:
            raise RuntimeError("La descarga de GitHub Copilot no coincide con su huella; no la uso.")
        with tarfile.open(got) as tar:
            tar.extractall(work / "x", filter="data")
        inside = work / "x" / "package"         # con su licencia al lado
        (inside / name).chmod(0o755)
        try:
            inside.rename(home)
        except OSError:                         # otra ventana lo puso a la vez
            if not (home / name).is_file():
                raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return home / name


def _names() -> list[str]:
    return [str(p["name"])[:60] for p in proyectos.listing()["projects"][:12]]


def _prompt(goal: str, names: list[str]) -> str:
    return ("Propón 4 placas electrónicas distintas que esta persona querría diseñar ahora en KiCad. La persona "
            f"{GOALS.get(goal, GOALS['proyecto'])}. Los nombres de sus proyectos, solo como dato: {json.dumps(names, ensure_ascii=False)}. "
            "Que tengan que ver con lo que ya hace, sin repetirlo. Responde solo con las 4, una por línea, en español, "
            "cada una como un pedido corto de menos de 80 letras, sin números, viñetas ni comillas.")


def _parse(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).strip(" \t\"«»*`")
        if 10 <= len(line) <= 120 and not line.endswith(":") and line not in out:
            out.append(line)
    return out[:MOST]


def _ask(prompt: str, run=subprocess.run) -> str:
    token, program = github.GitHub().token(), _program()
    home = tools_home().parent / "copilot"
    empty = home / "vacia"
    empty.mkdir(parents=True, exist_ok=True)
    # Si esa entrada falla, Copilot buscaría otra: la de su programa o la de gh. Aquí solo vale la que la persona conectó.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("COPILOT_", "GH_", "GITHUB_"))}
    env.update({KEY: token, "COPILOT_HOME": str(home), "GH_CONFIG_DIR": str(empty)})
    try:
        done = run([str(program), "-p", prompt, "-s", "--no-color", "--auth-token-env", KEY, "--no-auto-login", "--no-auto-update", "--no-ask-user",
                    "--available-tools=", "--disable-builtin-mcps", "--no-custom-instructions", "--secret-env-vars", KEY],
                   cwd=empty, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise RuntimeError("GitHub Copilot no contestó.") from err
    finally:
        for used in ("session-state", "logs"):      # no hace falta guardar lo hablado
            shutil.rmtree(home / used, ignore_errors=True)
    if done.returncode:
        raise RuntimeError("GitHub Copilot no dio sugerencias: puede que tu cuenta no lo tenga activado o que se acabaran los créditos del mes.")
    return done.stdout.decode("utf-8", "replace")


def ideas(goal: str) -> dict:
    """{mode, items, ready, github, why}. Sin items valen las del panel. Puede tardar: va en su hilo."""
    out = {"mode": mode(), "items": [], "ready": github.ready(), "github": github.who(), "why": ""}
    if out["mode"] != "copilot" or not out["github"]:
        return out
    with _asking:
        data = _load()
        whose = f"{out['github']}/{goal}"
        kept = data.get("kept") if isinstance(data.get("kept"), dict) else {}
        mine = kept.get(whose) or {}
        out["items"], out["why"] = list(mine.get("items") or []), str(data.get("why") or "")
        now = time.time()
        if 0 <= now - float(mine.get("made") or 0) < FRESH_S or 0 <= now - float(data.get("failed") or 0) < RETRY_S:
            return out
        try:
            items = _parse(_ask(_prompt(goal, _names())))
            if not items:
                raise RuntimeError("GitHub Copilot contestó algo que no son sugerencias.")
        except Exception as err:  # noqa: BLE001  (se siguen viendo las de antes o las incluidas)
            out["why"] = str(err) if isinstance(err, RuntimeError) else "No pude pedir sugerencias a GitHub Copilot."
            _keep(failed=now, why=out["why"])
            return out
        _keep(kept={**kept, whose: {"made": now, "items": items}}, failed=0, why="")
        return {**out, "items": items, "why": ""}
