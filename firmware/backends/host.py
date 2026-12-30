"""Simulador propio en la PC ("ksim"): cubre todas las variantes ESP32.

Compila el código fuente de la aplicación (la carpeta `main/` de un proyecto
ESP-IDF o el sketch .ino de Arduino) con el compilador de C de la PC, contra
los modelos de `firmware/simhost/`, y lo corre en tiempo virtual. Entrega los
pines (niveles, dirección, PWM) y advertencias como GPIO inexistente, pin solo
de entrada o pin de la flash.

Nivel: API, no instrucciones. No corre el código máquina del chip, así que no
ve errores del compilador de Espressif, del arranque ni de los periféricos que
no están modelados (redes Wi-Fi, BLE, I2C, ADC de ESP-IDF, colas, semáforos).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import arduino_libs, ksim, zigcc
from ..targets import LEVEL_HOST, Target
from ..toolchain import LineSink, ToolStatus, run_streaming
from .base import SimBackend, SimResult, SimRun, SimulationError

_KEYWORDS = {"if", "for", "while", "switch", "return", "else", "do", "sizeof"}
# Definición de función al inicio de línea: "tipo nombre(args) {"
_FUNC_RE = re.compile(
    r"^(?!\s)((?:[A-Za-z_][\w:<>]*[\s\*&]+)+)([A-Za-z_]\w*)\s*\(([^;{}()]*)\)\s*(?:const\s*)?\{",
    re.MULTILINE)
_UNDEF_RE = re.compile(r"undefined reference to [`'](\w+)")
_NOHDR_RE = re.compile(r"fatal error: ([\w/\.\-]+): No such file")


def arduino_translation_unit(sources: list[Path]) -> str:
    """Une los .ino como lo hace Arduino: el principal primero, prototipos antes
    de la primera función y `#include <Arduino.h>` arriba."""
    text = ""
    for src in sources:
        text += f'#line 1 "{src.name}"\n' + src.read_text(encoding="utf-8", errors="replace") + "\n"
    protos = []
    first = None
    for m in _FUNC_RE.finditer(text):
        ret, name, args = m.group(1).strip(), m.group(2), m.group(3).strip()
        if name in _KEYWORDS or ret.split()[0] in _KEYWORDS or ret in ("static", "else"):
            continue
        if first is None:
            first = m.start()
        protos.append(f"{ret} {name}({args});")
    if first is None:
        return "#include <Arduino.h>\n" + text
    head, tail = text[:first], text[first:]
    # Tras los prototipos, #line vuelve a apuntar al archivo y renglón correctos.
    start = head.rfind('#line 1 "')
    name = head[start + 9:head.index('"', start + 9)]
    row = head.count("\n", head.index("\n", start)) if head.count("\n", start) else 1
    marker = f'#line {row} "{name}"\n'
    return "#include <Arduino.h>\n" + head + "\n".join(protos) + "\n" + marker + tail


def collect_sources(project: Path) -> tuple[str, list[Path]]:
    """("idf" o "arduino", archivos). Lanza SimulationError si no hay código."""
    inos = sorted(project.glob("*.ino"))
    if inos:
        main = project / f"{project.name}.ino"
        inos.sort(key=lambda p: (p != main, p.name))
        extra = sorted(project.glob("*.c")) + sorted(project.glob("*.cpp"))
        return "arduino", inos + extra
    main_dir = project / "main"
    files = sorted(main_dir.glob("*.c")) + sorted(main_dir.glob("*.cpp"))
    if not files:
        raise SimulationError(f"No encontré código en {project}: hace falta main/*.c o un .ino.")
    return "idf", files


ARDUINO_FLAGS = ["-DARDUINO=10819", "-DESP32", "-DARDUINO_ARCH_ESP32"]      # lo que define el núcleo ESP32 3.x
CACHE_FORMAT = "ksim-cache-1"


def cache_root() -> Path:
    home = os.environ.get("KICAD_AI_HOME") or str(Path.home() / ".kicad-ai")
    return Path(home) / "cache" / "ksim"


def _digest(*parts: str) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(part.encode("utf-8", "surrogatepass"))
        h.update(b"\0")
    return h.hexdigest()


def _file_digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _tree_digest(root: Path) -> str:
    """Contenido de todos los archivos de una carpeta (el simulador: encabezados y fuentes)."""
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def _headers_digest(project: Path) -> str:
    """Encabezados del proyecto: si cambia uno, se recompila el código del usuario."""
    files = []
    for folder in (project, project / "main"):
        if folder.is_dir():
            files += sorted(p for p in folder.iterdir()
                            if p.suffix.lower() in (".h", ".hpp", ".hh", ".inc") and p.is_file())
    return _digest(*(f"{p.name}:{_file_digest(p)}" for p in files))


def _compiler_id(cmd: list[str]) -> str:
    """El compilador por su ruta real, tamaño y fecha, más sus argumentos fijos."""
    exe = shutil.which(cmd[0]) or cmd[0]
    try:
        real = Path(exe).resolve()
        st = real.stat()
        ident = f"{real}:{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        ident = exe
    return ident + " " + " ".join(cmd[1:])


def _write_once(path: Path, text: str) -> None:
    """Escribe solo si cambió: la fecha del archivo no debe mover nada."""
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def explain_build_error(lines: list[str]) -> str:
    missing = sorted(set(_UNDEF_RE.findall("\n".join(lines))))
    headers = sorted(set(_NOHDR_RE.findall("\n".join(lines))))
    parts = []
    if headers:
        parts.append("El simulador propio todavía no modela estos encabezados: "
                     + ", ".join(headers) + ".")
    if missing:
        parts.append("Ni estas funciones: " + ", ".join(missing[:20]) + ".")
    if parts:
        parts.append("Esa parte del código solo corre en el QEMU o en el chip real.")
    return " ".join(parts)


class HostBackend(SimBackend):
    name = "host"
    sees_pins = True
    needs_image = False

    def __init__(self, wall_timeout_s: float = 120.0, allow_zig: bool = True,
                 cross_target: str | None = None) -> None:
        self.wall_timeout_s = wall_timeout_s
        self.allow_zig = allow_zig
        # Solo con Zig: compilar para otro sistema (p. ej. "x86_64-windows-gnu") para
        # comprobar en Linux que el simulador también compila para Windows.
        self.cross_target = cross_target

    def unavailable_reason(self, target: Target, tools: ToolStatus) -> str | None:
        if tools.cc and tools.cxx:
            return None
        if self.allow_zig and (zigcc.installed_zig() or zigcc._platform_key() in zigcc.WHEELS):
            return None        # se usa Zig, que se descarga la primera vez
        return "Falta un compilador de C y C++ de la PC (gcc o clang)."

    def compilers(self, tools: ToolStatus, on_line: LineSink | None = None
                  ) -> tuple[list[str], list[str]]:
        """Órdenes de C y C++: Zig, que viene con KiCad AI. Sin él, las de la PC; y si tampoco
        hay, Zig se descarga solo una vez."""
        ready = self.allow_zig and zigcc.installed_zig()
        if tools.cc and tools.cxx and not self.cross_target and not ready:
            return zigcc.compiler_commands(tools.cc, tools.cxx)
        if not self.allow_zig:
            raise SimulationError("Falta un compilador de C y C++ de la PC (gcc o clang).")
        try:
            zig = str(zigcc.install_zig(on_line=on_line))
        except (zigcc.ZigError, OSError) as exc:
            raise SimulationError(f"No pude preparar el compilador Zig: {exc}") from exc
        cc, cxx = zigcc.compiler_commands(zig, zig)
        if self.cross_target:
            cc, cxx = [*cc, "-target", self.cross_target], [*cxx, "-target", self.cross_target]
        return cc, cxx

    # ---- compilación -----------------------------------------------------

    def compile(self, sim: SimRun, tools: ToolStatus,
                on_line: LineSink | None = None) -> Path:
        """Compila el proyecto para la PC. Guarda cada objeto y el ejecutable en la caché
        (`~/.kicad-ai/cache/ksim`), con una clave hecha del compilador, las banderas y el
        contenido de todo lo que entra: si nada cambió, no se compila nada."""
        if sim.project is None:
            raise SimulationError("El simulador propio necesita la carpeta del proyecto.")
        project = Path(sim.project).resolve()
        kind, sources = collect_sources(project)
        cc, cxx = self.compilers(tools, on_line)
        root = cache_root()
        headers = ksim.target_headers(sim.target)
        gen = root / "gen" / _digest(*(f"{k}\0{v}" for k, v in sorted(headers.items())))
        gen.mkdir(parents=True, exist_ok=True)
        for name, text in headers.items():
            _write_once(gen / name, text)
        inc = ["-I", str(gen), "-I", str(ksim.INCLUDE_DIR)]
        if kind == "idf":
            inc += ["-I", str(project / "main")]
        jobs: list[tuple[list[str], Path, bool]] = []      # (orden, fuente, es del usuario)
        for src in ksim.SOURCES_C:
            jobs.append(([*cc, "-std=gnu17"], src, False))
        if kind == "arduino":
            cxx = [*cxx, *ARDUINO_FLAGS]
            try:
                folders, library = arduino_libs.resolve(project, sources)
            except RuntimeError as exc:
                raise SimulationError(str(exc)) from exc
            for folder in folders:
                inc += ["-I", str(folder)]
            for src in library:
                compiler = [*cc, *ARDUINO_FLAGS, "-std=gnu17"] if src.suffix == ".c" else [*cxx, "-std=gnu++17"]
                jobs.append(([*compiler, "-w"], src, True))
            for src in ksim.SOURCES_CXX:
                jobs.append(([*cxx, "-std=gnu++17"], src, False))
            text = arduino_translation_unit([s for s in sources if s.suffix == ".ino"])
            sketch = gen / f"sketch-{_digest(str(project), text)[:16]}.ino.cpp"
            _write_once(sketch, text)
            jobs.append(([*cxx, "-std=gnu++17", "-I", str(project)], sketch, True))
            sources = [s for s in sources if s.suffix != ".ino"]
        for src in sources:
            compiler = [*cxx, "-std=gnu++17"] if src.suffix == ".cpp" else [*cc, "-std=gnu17"]
            jobs.append((compiler, src, True))

        flags = ["-O1", "-g", "-pthread", "-Wall", "-Wno-unused-parameter", *inc]
        base = _digest(CACHE_FORMAT, _compiler_id(cc), _compiler_id(cxx), " ".join(flags),
                       _tree_digest(ksim.SIMHOST_DIR))
        own_headers = _headers_digest(project)
        obj_dir = root / "obj"
        obj_dir.mkdir(parents=True, exist_ok=True)
        planned = []
        for compiler, src, user in jobs:
            key = _digest(base, " ".join(compiler), str(src) if user else src.name,
                          own_headers if user else "", _file_digest(src))
            planned.append((compiler, src, obj_dir / f"{key}.o"))

        lock = threading.Lock()

        def emit(line: str) -> None:
            if on_line:
                with lock:
                    on_line(line)

        def build(item) -> str | None:
            compiler, src, obj = item
            if obj.is_file():
                return None
            tmp = obj.with_name(f"{obj.stem}.{os.getpid()}.{threading.get_ident()}.tmp.o")
            cmd = [*compiler, *flags, "-c", str(src), "-o", str(tmp)]
            code, lines = run_streaming(cmd, cwd=root, on_line=emit, timeout_s=120)
            if code != 0:
                tmp.unlink(missing_ok=True)
                hint = explain_build_error(lines)
                return (f"No compiló {src.name} para el simulador propio. "
                        + (hint or "\n".join(lines[-20:])))
            os.replace(tmp, obj)
            return None

        missing = [item for item in planned if not item[2].is_file()]
        if missing:
            # Las compilaciones no dependen unas de otras: van a la vez (son programas
            # aparte, con la entrada cerrada; no hay procesos de Python).
            with ThreadPoolExecutor(max_workers=max(1, min(len(missing), os.cpu_count() or 2))) as pool:
                for error in pool.map(build, missing):
                    if error:
                        raise SimulationError(error)

        windows = os.name == "nt" or "windows" in (self.cross_target or "")
        name = "firmware_host.exe" if windows else "firmware_host"
        link = [*cxx, "-pthread", *[str(o) for _c, _s, o in planned], "-lm"]
        exe_dir = root / "exe" / _digest(base, *(o.name for _c, _s, o in planned), " ".join(cxx))
        cached = exe_dir / name
        if not cached.is_file():
            exe_dir.mkdir(parents=True, exist_ok=True)
            tmp = exe_dir / f"{os.getpid()}.{threading.get_ident()}.tmp{'.exe' if windows else ''}"
            code, lines = run_streaming([*link, "-o", str(tmp)], cwd=root, on_line=on_line,
                                        timeout_s=120)
            if code != 0:
                tmp.unlink(missing_ok=True)
                hint = explain_build_error(lines)
                raise SimulationError("No enlazó el firmware para el simulador propio. "
                                      + (hint or "\n".join(lines[-20:])))
            os.replace(tmp, cached)
        sim.workdir.mkdir(parents=True, exist_ok=True)
        exe = sim.workdir / name
        try:
            shutil.copy2(cached, exe)
        except OSError:
            # En Windows un ejecutable que sigue corriendo no se puede reemplazar.
            exe = sim.workdir / f"firmware_host_{os.getpid()}_{threading.get_ident()}{'.exe' if windows else ''}"
            shutil.copy2(cached, exe)
        return exe

    # ---- ejecución -------------------------------------------------------

    def run(self, sim: SimRun, tools: ToolStatus,
            on_line: LineSink | None = None) -> SimResult:
        reason = self.unavailable_reason(sim.target, tools)
        if reason:
            raise SimulationError(reason)
        exe = self.compile(sim, tools, on_line)
        events = sim.workdir / "events.txt"
        env = {"PATH": os.environ.get("PATH", "") if os.name == "nt" else "/usr/bin:/bin",
               **{k: os.environ[k] for k in ("SYSTEMROOT", "SystemRoot") if k in os.environ},
               "KSIM_EVENTS": str(events),
               "KSIM_END_US": str(sim.timeout_ms * 1000)}
        if sim.stimulus:
            stim = sim.workdir / "stimulus.txt"
            ksim.write_stimulus(stim, sim.stimulus)
            env["KSIM_STIMULUS"] = str(stim)
        serial: list[str] = []
        hit = {"v": None}

        def watch(line: str) -> None:
            serial.append(line)
            if on_line:
                on_line(line)
            if sim.expect_text and sim.expect_text in line:
                hit["v"] = "ok"
            if sim.fail_text and sim.fail_text in line:
                hit["v"] = "fail"

        code, _ = run_streaming([str(exe)], cwd=sim.workdir, on_line=watch,
                                timeout_s=self.wall_timeout_s, env=env,
                                stop_when=lambda _l: hit["v"] is not None)
        report = ksim.parse_events(events.read_text(encoding="utf-8", errors="replace")
                                   if events.exists() else "", sim.probes)
        note = ("Simulador propio: tu código fuente corre en la PC con modelos de la API de "
                f"{sim.target.name} en tiempo virtual. No es el código máquina del chip.")
        if hit["v"] == "fail" or code == 3:
            code = 1
        elif hit["v"] == "ok":
            code = 0
        elif code == -9:
            note += (f" La PC tardó más de {self.wall_timeout_s:.0f} s reales: puede haber "
                     "un lazo que nunca cede el turno (sin vTaskDelay ni delay).")
            code = 2
        elif sim.expect_text:
            code = 42
        return SimResult(self.name, code, serial, report.trace, note,
                         report.warnings, LEVEL_HOST)
