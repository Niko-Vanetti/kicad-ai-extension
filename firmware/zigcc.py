"""Compilador de C y C++ para el simulador propio cuando la PC no trae ninguno.

En Windows casi nunca hay gcc ni clang. Zig trae clang con las bibliotecas de
MinGW-w64 (pthreads incluido) en un solo paquete, y PyPI lo publica como la
rueda `ziglang` para cada sistema. La primera vez que hace falta se descarga
la rueda del sistema, se comprueba su sha256 fijo y se desempaqueta en
`~/.kicad-ai/tools/ziglang-<versión>/`. Después se usa `zig cc` y `zig c++`.

Zig se distribuye con licencia MIT (compatible con GPL-3.0-or-later). Las
sumas sha256 son las que publica PyPI para ziglang 0.17.1.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

ZIG_VERSION = "0.17.1"
_BASE = "https://files.pythonhosted.org/packages/"

# (sistema, máquina) -> (ruta en PyPI, sha256)
WHEELS: dict[tuple[str, str], tuple[str, str]] = {
    ("win32", "amd64"): (
        "c8/6c/2013114fa780f0cf490cdc98bdd5bf7dce706a5dbd86e50ec4132cf7d4b1/"
        "ziglang-0.17.1-py3-none-win_amd64.whl",
        "69c3dfc3aff6a297ec4017aa904782c0e450eb988982d7f675d83edce27526fb"),
    ("win32", "arm64"): (
        "70/34/a1d775ceaf325b08c3aca909865e057919d0fe1355e2b59081500ef230a1/"
        "ziglang-0.17.1-py3-none-win_arm64.whl",
        "27a8da5f8eaa0e76ebbc7c2594130ed4646c1101ada2ce0aa86fe580c74154b9"),
    ("linux", "x86_64"): (
        "59/e3/2a34676370a11c36b7cd04ffb2439c1089c0530cf4b01408c77cf7f8d9c3/"
        "ziglang-0.17.1-py3-none-manylinux_2_12_x86_64.manylinux2010_x86_64."
        "musllinux_1_1_x86_64.whl",
        "ea6cc5d87b033cf0aedfbc8f9549a908cae6c50ac31f1698188fa48a74524b54"),
    ("linux", "aarch64"): (
        "91/72/bb7c4f098ba3e535fa2ebefd9f26327ba63fb0672562959255cb5dd37aff/"
        "ziglang-0.17.1-py3-none-manylinux_2_17_aarch64.manylinux2014_aarch64."
        "musllinux_1_1_aarch64.whl",
        "b7c5f02fccd40f89b999ee16a1f5ddced56e6182370f8affe494bcf8a28cf07e"),
    ("darwin", "arm64"): (
        "ea/e1/4a9a97324fcf2d292c14a2e0121ea0df86c01d0c307ea24fa35aebaccd15/"
        "ziglang-0.17.1-py3-none-macosx_13_0_arm64.whl",
        "09953b6af7f64168b915180a42774f520f92d86ef6331b28e33915c7e1f0bb23"),
    ("darwin", "x86_64"): (
        "17/f6/f4dfc8cf0e510980fda251a8edf99823b9446f5d7a2a6a24801e55e09c28/"
        "ziglang-0.17.1-py3-none-macosx_13_0_x86_64.whl",
        "4e0b4b9c02b8d0d220e9948010f860b62ff11d96abb39762eca5fa2ef3f7bc97"),
}


class ZigError(RuntimeError):
    pass


def tools_dir() -> Path:
    return Path(os.environ.get("KICAD_AI_TOOLS", Path.home() / ".kicad-ai" / "tools"))


def _platform_key() -> tuple[str, str]:
    system = "win32" if sys.platform == "win32" else sys.platform
    if system.startswith("linux"):
        system = "linux"
    machine = platform.machine().lower()
    machine = {"x64": "amd64", "arm64": "arm64", "aarch64": "aarch64"}.get(machine, machine)
    if system == "win32" and machine == "x86_64":
        machine = "amd64"
    if system == "linux" and machine == "arm64":
        machine = "aarch64"
    if system == "darwin" and machine == "aarch64":
        machine = "arm64"
    return system, machine


def zig_path(root: Path | None = None) -> Path:
    exe = "zig.exe" if os.name == "nt" else "zig"
    return (root or tools_dir()) / f"ziglang-{ZIG_VERSION}" / "ziglang" / exe


def installed_zig(root: Path | None = None) -> Path | None:
    path = zig_path(root)
    if path.is_file():
        return path
    if root is None:                      # el que viene dentro de KiCad AI
        try:
            from kicad_ai.downloads import included
        except ImportError:
            return None
        inside = included()
        if inside is not None and zig_path(inside).is_file():
            return zig_path(inside)
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def install_zig(root: Path | None = None, key: tuple[str, str] | None = None,
                fetch: Callable[[str, Path], None] | None = None,
                on_line: Callable[[str], None] | None = None) -> Path:
    """Descarga y desempaqueta Zig si falta. Devuelve la ruta del ejecutable."""
    found = installed_zig(root)
    root = root or tools_dir()
    if found:
        return found
    key = key or _platform_key()
    if key not in WHEELS:
        raise ZigError(f"No hay Zig {ZIG_VERSION} preparado para {key[0]} {key[1]}: instala gcc "
                       "o clang para usar el simulador propio.")
    rel, sha = WHEELS[key]
    fetch = fetch or _download
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        wheel = Path(tmp) / rel.rsplit("/", 1)[-1]
        if on_line:
            on_line(f"Descargando el compilador Zig {ZIG_VERSION} (unos 100 MB, una sola vez)…")
        fetch(_BASE + rel, wheel)
        got = _sha256(wheel)
        if got != sha:
            raise ZigError(f"La descarga de Zig no coincide con la suma esperada ({got[:12]}… en "
                           f"vez de {sha[:12]}…). No se instaló nada.")
        unpack = Path(tmp) / "unpack"
        with zipfile.ZipFile(wheel) as zf:
            for member in zf.namelist():
                target = (unpack / member).resolve()
                if not str(target).startswith(str(unpack.resolve())):
                    raise ZigError("La rueda de Zig trae rutas fuera de su carpeta.")
            zf.extractall(unpack)
        dest = root / f"ziglang-{ZIG_VERSION}"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(unpack), dest)
    exe = zig_path(root)
    if not exe.is_file():
        raise ZigError("La rueda de Zig no traía el ejecutable esperado.")
    if os.name != "nt":
        exe.chmod(exe.stat().st_mode | 0o111)
    return exe


def _download(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as resp, dest.open("wb") as out:
        shutil.copyfileobj(resp, out, 1 << 20)


def is_zig(path: str | None) -> bool:
    return bool(path) and Path(path).name.lower() in ("zig", "zig.exe")


def compiler_commands(cc: str, cxx: str) -> tuple[list[str], list[str]]:
    """Las órdenes de C y C++: con Zig, `zig cc` y `zig c++`."""
    c = [cc, "cc"] if is_zig(cc) else [cc]
    cpp = [cxx, "c++"] if is_zig(cxx) else [cxx]
    return c, cpp
