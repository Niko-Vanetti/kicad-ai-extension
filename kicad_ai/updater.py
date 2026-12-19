"""Descargas de KiCad AI para distribuciones identificadas por CI."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import sys
import time
import tempfile
from urllib.request import Request, urlopen

REPO = "Niko-Vanetti/kicad-ai-extension"
API = f"https://api.github.com/repos/{REPO}/releases/"
BUILD = Path(__file__).with_name("release.txt")
ASSETS = {"win32": "KiCad-AI-Windows-x64.zip", "linux": "KiCad-AI-Linux-x64.tar.gz"}


def version(tag):
    match = re.fullmatch(r"kicad-ai-(\d+)\.(\d+)\.(\d+)-[0-9a-f]{12}", tag, re.ASCII)
    if not match:
        raise ValueError("Etiqueta no válida")
    return tuple(map(int, match.groups()))


def fetch(url):
    return urlopen(Request(url, headers={"User-Agent": "KiCad-AI-updater"}), timeout=30)


def release(endpoint):
    with fetch(API + endpoint) as response:
        return json.loads(response.read(2**20))


def download(asset, target, url):
    size = asset["size"]
    digest = asset["digest"]
    if not (0 < size <= 2**31 and re.fullmatch("sha256:[0-9a-f]{64}", digest)):
        raise ValueError("Faltan datos de verificación")
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as tmp:
        partial = Path(tmp.name)
    try:
        with fetch(url) as source, partial.open("wb") as out:
            sha = hashlib.sha256()
            while chunk := source.read(1024**2):
                if out.tell() + len(chunk) > size:
                    raise ValueError("Tamaño excesivo")
                out.write(chunk)
                sha.update(chunk)
            if out.tell() != size or "sha256:" + sha.hexdigest() != digest:
                raise ValueError("Descarga incompleta o dañada")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def check(settings):
    name = ASSETS.get(sys.platform)
    if not name or platform.machine().lower() not in ("amd64", "x86_64"):
        return
    if not BUILD.is_file() or os.getenv("KICAD_AI_NO_UPDATES"):
        return
    config = json.loads((settings / "kicad.json").read_text(encoding="utf-8-sig"))
    if config["system"]["check_for_kicad_updates"] is not True:
        return
    current = BUILD.read_text(encoding="utf-8-sig").strip()
    installed = version(current)
    folder = settings / "ai-updates"
    folder.mkdir(exist_ok=True)
    # Los dos editores pueden arrancar a la vez. Un cierre abrupto solo
    # pospone el siguiente intento hasta el día siguiente.
    day = int(time.time() // 86400)
    stamp = folder / f"{current}.{day}"
    (folder / f"{current}.{day - 1}").unlink(missing_ok=True)
    try:
        stamp.touch(exist_ok=False)
    except FileExistsError:
        return
    latest = release("latest")
    tag = latest["tag_name"]
    if latest["draft"] or latest["prerelease"] or tag == current or version(tag) < installed:
        return
    if version(tag) == installed and latest["published_at"] <= release("tags/" + current)["published_at"]:
        return
    target = folder / (tag + "-" + name)
    if target.exists():
        return
    asset = next(a for a in latest["assets"] if a["name"] == name)
    download(asset, target, f"https://github.com/{REPO}/releases/download/{tag}/{name}")
    return target
