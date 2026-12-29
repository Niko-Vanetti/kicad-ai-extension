"""El compilador de verdad para una placa ESP32 física. No viene con el programa: se baja la primera vez que alguien graba una.

Es el núcleo oficial de Espressif para Arduino, recortado a lo que pide el chip (unos 400 MB), con la dirección y la huella
de cada archivo fijadas en esp32_index.json. Compila sketches de Arduino y proyectos ESP-IDF con `main/`: por dentro
el núcleo es ESP-IDF, así que solo hace falta llamar a su `app_main` desde el sketch.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import sys
import tarfile
import threading
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from .arduino_libs import folders
from .build import BuildError, BuildResult, parse_flash_size
from .targets import Target
from .toolchain import run_streaming

INDEX = Path(__file__).with_name("esp32_index.json")
CLI_VERSION = "1.6.1"
_CLI = {("win32", "AMD64"): ("Windows_64bit.zip", "af2575009a30a0e7963985322857c8ec2439f8ed026c06f293219ee314f99d87"),
        ("linux", "x86_64"): ("Linux_64bit.tar.gz", "dfc19ec8da960ac5ab8b527a8964ce1ba9252b29bf025971c496efc3294f24c4"),
        ("linux", "aarch64"): ("Linux_ARM64.tar.gz", "99d1399218d0ff6979356c922a90758829537ca69835dc0cd85244cf6bb985c6"),
        ("darwin", "x86_64"): ("macOS_64bit.tar.gz", "b8573ef13a7bac853028d70dcb286df98ca925f5f747c03f3f3adebf012c8271"),
        ("darwin", "arm64"): ("macOS_ARM64.tar.gz", "cd697d98d9ae4453e20d3858cb10526180a6cf1d56bf410894ffaee74a8e1c72")}
_HOSTS = {("win32", "AMD64"): ("x86_64-mingw32", "i686-mingw32"), ("linux", "x86_64"): ("x86_64-pc-linux-gnu",),
          ("linux", "aarch64"): ("aarch64-linux-gnu",), ("darwin", "x86_64"): ("x86_64-apple-darwin",),
          ("darwin", "arm64"): ("arm64-apple-darwin", "x86_64-apple-darwin")}
_BRIDGE = ('extern "C" void kicad_app_main(void);\nvoid setup() { kicad_app_main(); }\nvoid loop() { vTaskDelete(NULL); }\n')
_CODE = {".c", ".cpp", ".cc", ".cxx", ".s"}
_TEXT = _CODE | {".h", ".hpp", ".hh", ".inc", ".ino", ".ipp"}
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_lock = threading.Lock()

Say = Callable[[str, float | None], None]       # (qué se está haciendo, de 0 a 1)


class Cancelled(RuntimeError):
    """La persona lo canceló."""


def home() -> Path:
    # Corta a propósito: por dentro hay rutas de 216 letras y el compilador no pasa de 260 en Windows.
    return Path(os.environ.get("KICAD_AI_HOME") or Path.home() / ".kicad-ai") / "esp"


def _machine() -> tuple[str, str]:
    key = sys.platform, platform.machine()
    if key not in _CLI:
        raise BuildError(f"No hay compilador de ESP32 para este equipo ({key[0]}, {key[1]}).")
    return key


def _index() -> dict:
    return json.loads(INDEX.read_text(encoding="utf-8"))["packages"][0]


def chips() -> set[str]:
    return {t["name"][:-5] for t in _index()["tools"] if t["name"].endswith("-libs")}


def pieces(chip: str) -> list[dict]:
    """[{name, url, sha256, size, dest}] de lo que hace falta para compilar y grabar ese chip."""
    pack, key = _index(), _machine()
    if f"{chip}-libs" not in {t["name"] for t in pack["tools"]}:
        raise BuildError(f"El núcleo de Arduino todavía no cubre {chip}: hace falta ESP-IDF.")
    core = pack["platforms"][0]
    file, sha = _CLI[key]
    out = [{"name": "arduino-cli", "sha256": sha, "size": 22_000_000, "dest": home() / "cli",
            "url": f"https://github.com/arduino/arduino-cli/releases/download/v{CLI_VERSION}/arduino-cli_{CLI_VERSION}_{file}"},
           {"name": "núcleo ESP32", "sha256": core["checksum"].split(":")[1], "size": int(core["size"]), "url": core["url"],
            "dest": home() / "packages/esp32/hardware/esp32" / core["version"]}]
    wanted = {f"{chip}-libs", "esptool_py", "esp-x32" if chip in ("esp32", "esp32s2", "esp32s3") else "esp-rv32"}
    for tool in pack["tools"]:
        if tool["name"] in wanted:
            one = next((s for host in _HOSTS[key] for s in tool["systems"] if s["host"] == host), tool["systems"][0])
            out.append({"name": tool["name"], "sha256": one["checksum"].split(":")[1], "size": int(one["size"]), "url": one["url"],
                        "dest": home() / "packages/esp32/tools" / tool["name"] / tool["version"]})
    return out


def missing(chip: str) -> list[dict]:
    return [p for p in pieces(chip) if not (p["dest"] / ".listo").is_file()]


def _long(path: Path) -> str:
    """Al descomprimir hay rutas de más de 260 letras, que Windows solo acepta escritas así."""
    return "\\\\?\\" + str(path.resolve()) if os.name == "nt" else str(path)


def _fetch(piece: dict, part: Path, tick: Callable[[int], None], opener) -> None:
    digest = hashlib.sha256()
    try:
        with opener(piece["url"], timeout=60) as src, part.open("wb") as out:
            while block := src.read(1 << 20):
                out.write(block)
                digest.update(block)
                tick(len(block))
    except OSError as exc:
        raise BuildError(f"No pude descargar {piece['name']}: {exc}. Hace falta internet solo la primera vez.") from exc
    if digest.hexdigest() != piece["sha256"]:
        raise BuildError(f"La descarga de {piece['name']} no coincide con su huella conocida; no la instalo.")


def _unpack(archive: Path, dest: Path, check: Callable[[], None]) -> None:
    """Sin la carpeta que lo envuelve todo, si la hay."""
    fresh = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(_long(fresh), ignore_errors=True)
    fresh.mkdir(parents=True)
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                check()
                bits = Path(info.filename).parts
                if ".." in bits or Path(info.filename).is_absolute() or ":" in info.filename:
                    raise BuildError("El archivo descargado trae rutas que no debería.")
                target = _long(fresh) + os.sep + os.sep.join(bits)
                if info.is_dir():
                    os.makedirs(target, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                if os.name != "nt" and (mode := info.external_attr >> 16 & 0o777):
                    os.chmod(target, mode)
    else:
        with tarfile.open(archive) as t:
            t.extractall(fresh, filter="tar")
    inside = [p for p in fresh.iterdir()]
    root = inside[0] if len(inside) == 1 and inside[0].is_dir() else fresh
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(_long(dest), ignore_errors=True)
    os.replace(_long(root), _long(dest))
    shutil.rmtree(_long(fresh), ignore_errors=True)
    (dest / ".listo").touch()


def install(chip: str, say: Say = lambda text, part: None, cancel: threading.Event | None = None, opener=urllib.request.urlopen) -> None:
    def check() -> None:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Cancelado.")

    with _lock:
        todo = missing(chip)
        total, done = sum(p["size"] for p in todo) or 1, 0
        for piece in todo:
            def tick(size: int) -> None:
                nonlocal done
                check()
                done += size
                say(f"Descargando el compilador, solo esta vez ({done // 1_000_000} de {total // 1_000_000} MB)", min(done / total, 1.0))

            part = home() / f"{piece['name'].replace(' ', '-')}.part"
            part.parent.mkdir(parents=True, exist_ok=True)
            try:
                _fetch(piece, part, tick, opener)
                say(f"Instalando {piece['name']}", None)
                _unpack(part, piece["dest"], check)
            finally:
                part.unlink(missing_ok=True)
        _configure(say)


def _configure(say: Say) -> None:
    """El índice recortado y el archivo de ajustes: arduino-cli no mira ni toca los de la persona."""
    base = home()
    index = base / INDEX.name.replace("esp32", "package_esp32")
    index.write_bytes(INDEX.read_bytes())
    url = "file:///" + urllib.parse.quote(index.as_posix().lstrip("/"), safe="/:")
    text = (f'board_manager:\n  additional_urls: ["{url}"]\ndirectories:\n  data: "{base.as_posix()}"\n'
            f'  downloads: "{(base / "dl").as_posix()}"\n  user: "{(base / "user").as_posix()}"\nupdater:\n  enable_notification: false\n')
    file = base / "cli.yaml"
    if not file.is_file() or file.read_text(encoding="utf-8") != text or not (base / "package_index.json").is_file():
        file.write_text(text, encoding="utf-8")
        say("Preparando el compilador", None)
        code, lines = cli("core", "update-index")
        if code:
            raise BuildError("No pude preparar el compilador:\n" + "\n".join(lines[-8:]))


def cli(*args: str, on_line=None, timeout_s: float = 600) -> tuple[int, list[str]]:
    code, lines = run_streaming(command(*args), on_line=on_line, timeout_s=timeout_s)
    return code, [_ANSI.sub("", line) for line in lines]


def command(*args: str) -> list[str]:
    exe = home() / "cli" / ("arduino-cli.exe" if os.name == "nt" else "arduino-cli")
    return [str(exe), "--config-file", str(home() / "cli.yaml"), "--no-color", *args]


def esptool() -> str:
    tool = next(t for t in _index()["tools"] if t["name"] == "esptool_py")
    return str(home() / "packages/esp32/tools/esptool_py" / tool["version"] / ("esptool.exe" if os.name == "nt" else "esptool"))


# ---- el código --------------------------------------------------------------

def _put(path: Path, text: str) -> None:
    """Solo si cambió: así se compila otra vez lo justo."""
    data = text.encode("utf-8")
    if not path.is_file() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def sketch_of(project: Path) -> tuple[Path, list[Path]]:
    """(el sketch listo para compilar, sus carpetas de encabezados). Se arma aparte: en la carpeta de la persona no se escribe nada."""
    project = project.resolve()
    room = home() / "w" / hashlib.sha1(str(project).lower().encode()).hexdigest()[:8]
    inos = sorted(project.glob("*.ino"))
    main = next((p for p in inos if p.stem == project.name), inos[0] if inos else None)
    name = main.stem if main else "s"           # la carpeta y el .ino se tienen que llamar igual
    sketch = room / name
    written: set[Path] = set()

    def put(rel: str, text: str) -> None:
        _put(sketch / rel, text)
        written.add(sketch / rel)

    includes: list[Path] = []
    if main:
        for file in [*inos, *_sources(project, "libraries")]:
            put(file.relative_to(project).as_posix(), file.read_text(encoding="utf-8", errors="replace"))
    else:
        if not (project / "main").is_dir():
            raise BuildError(f"En {project.name} no hay un sketch (.ino) ni un proyecto con su carpeta main.")
        _refuse(project)
        for part in [project / "main", *sorted(p for p in (project / "components").glob("*") if p.is_dir())]:
            place = Path("src") / part.name
            includes += [sketch / place] + ([sketch / place / "include"] if (part / "include").is_dir() else [])
            for file in _sources(part):
                mark = f'#define app_main kicad_app_main\n#line 1 "{file.name}"\n' if file.suffix.lower() in _CODE - {".s"} else ""
                put((place / file.relative_to(part)).as_posix(), mark + file.read_text(encoding="utf-8", errors="replace"))
        put(f"{name}.ino", _BRIDGE)
    for old in sketch.rglob("*"):
        if old.is_file() and old not in written:
            old.unlink()
    return sketch, includes


def _sources(root: Path, *skip: str) -> list[Path]:
    out = []
    for p in sorted(root.rglob("*")):
        above = p.relative_to(root).parts[:-1]
        if p.is_file() and p.suffix.lower() in _TEXT - {".ino"} and not any(d in skip or d == "build" or d.startswith(".") for d in above):
            out.append(p)
    return out


def _refuse(project: Path) -> None:
    """Lo que solo sabe hacer el compilador de ESP-IDF. Mejor decirlo que grabar algo a medias."""
    for file in [*project.glob("main/CMakeLists.txt"), *project.glob("components/*/CMakeLists.txt")]:
        if re.search(r"EMBED_(TXT)?FILES", file.read_text(encoding="utf-8", errors="replace")):
            raise BuildError(f"{file.relative_to(project).as_posix()} mete archivos dentro del programa (EMBED_FILES) y eso solo lo compila ESP-IDF. "
                             "Pásalos a un arreglo de C, o instala ESP-IDF.")
    if any(project.glob("**/idf_component.yml")):
        raise BuildError("El proyecto usa componentes del registro de Espressif (idf_component.yml) y eso solo lo compila ESP-IDF. "
                         "Usa una biblioteca de Arduino equivalente, o instala ESP-IDF.")


def options(target: Target, usb_console: bool = False, flash_mb: int = 0, psram: str = "") -> str:
    """El nombre completo de la placa. psram: «», «quad» u «octal», como lo dice el propio chip."""
    boards = (home() / "packages/esp32/hardware/esp32" / _index()["platforms"][0]["version"] / "boards.txt").read_text(encoding="utf-8")
    has = lambda menu: f"\n{target.id}.menu.{menu}=" in boards
    out = []
    if usb_console and has("CDCOnBoot.cdc"):
        out.append("CDCOnBoot=cdc")
    if flash_mb and has(f"FlashSize.{flash_mb}M"):
        out.append(f"FlashSize={flash_mb}M")
    if psram:
        kind = "opi" if psram == "octal" and has("PSRAM.opi") else "enabled"
        if has(f"PSRAM.{kind}"):
            out.append(f"PSRAM={kind}")
    return ":".join([str(target.arduino_fqbn), *([",".join(out)] if out else [])])


def _library_for(header: str) -> str | None:
    """La biblioteca publicada que trae ese encabezado. Con varias, solo si una se llama igual."""
    code, lines = cli("lib", "search", f"provides:{header}", "--json", "--omit-releases-details")
    try:
        found = [x["name"] for x in json.loads("\n".join(lines)).get("libraries") or []] if not code else []
    except (ValueError, KeyError, AttributeError):
        return None
    plain = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
    same = [n for n in found if plain(n) == plain(Path(header).stem)]
    return same[0] if same else found[0] if len(found) == 1 else None


def compile(project: Path, target: Target, fqbn: str, say: Say = lambda text, part: None,
            cancel: threading.Event | None = None) -> BuildResult:
    sketch, includes = sketch_of(Path(project))
    out = sketch.parent / "b"
    args = ["compile", "--fqbn", fqbn, "--build-path", str(out), "--jobs", str(max(1, (os.cpu_count() or 2) // 2))]
    flags = " ".join(f'"-I{p.as_posix()}"' for p in includes)
    if flags:
        args += ["--build-property", f"compiler.c.extra_flags={flags}", "--build-property", f"compiler.cpp.extra_flags={flags}"]
    from kicad_ai.downloads import tools_home
    for place in [*folders(Path(project)), tools_home() / "arduino"]:
        if place.is_dir():
            args += ["--libraries", str(place)]
    asked: set[str] = set()
    while True:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Cancelado.")
        say("Compilando el código", None)
        code, lines = cli(*args, str(sketch), timeout_s=1800)
        if not code:
            break
        lost = next((m[1] for line in lines if (m := re.search(r"fatal error: ([\w./+-]+\.h(?:pp)?): No such file", line))), "")
        name = _library_for(lost) if lost and lost not in asked and len(asked) < 12 else None
        if name is None:
            wrong = [line for line in lines if re.search(r"\b(error|undefined reference|multiple definition)\b", line)]
            raise BuildError("El código no compila:\n" + "\n".join((wrong or lines)[:12]))
        asked.add(lost)
        say(f"Descargando la biblioteca {name}", None)
        cli("lib", "install", name)
    flash = (out / "flash_args").read_text(encoding="utf-8").split()
    size = parse_flash_size(flash[flash.index("--flash-size") + 1])
    files = {int(a, 16): out / b for a, b in zip(flash, flash[1:]) if re.fullmatch(r"0x[0-9a-fA-F]+", a)}
    if 0x10000 not in files or not all(p.is_file() for p in files.values()):
        raise BuildError("El compilador no dejó todas las piezas del programa.")
    return BuildResult(target.id, out, files, size, next(iter(out.glob("*.elf")), None), next(iter(out.glob("*.merged.bin")), None), lines[-20:])
