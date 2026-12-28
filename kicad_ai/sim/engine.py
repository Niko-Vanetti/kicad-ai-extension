"""Motor de simulación: ngspice.

KiCad 10 trae ngspice como biblioteca compartida (libngspice) para su propio
simulador, pero no ofrece a los plugins una API para usarlo. Por eso la
extensión carga esa misma biblioteca con ctypes. Si no la encuentra, usa el
programa `ngspice` en modo por lotes (útil en Linux y para las pruebas).

La biblioteca compartida es la única que permite fuentes `external`: su valor
lo pide ngspice en cada paso de tiempo a este programa. Así se conecta un
microcontrolador emulado en vivo (ver firmware_link.py).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import functools
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..install import own_bin


class SimulationError(RuntimeError):
    """ngspice no pudo leer o correr el circuito."""


@dataclass
class SimResult:
    """Vectores de una simulación. Las claves van en minúsculas, como las
    nombra ngspice: v(net), i(vfuente), @r1[i]."""

    analysis: str
    vectors: dict[str, list[float]] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    # Solo en análisis de CA: fase en grados de cada vector complejo. En
    # `vectors` queda su módulo (la frecuencia queda tal cual).
    phase: dict[str, list[float]] = field(default_factory=dict)
    partial: bool = False       # se detuvo al llegar al límite de tiempo

    @property
    def time(self) -> list[float]:
        return self.vectors.get("time", [])

    def get(self, name: str) -> list[float]:
        key = name.lower()
        for candidate in (key, f"v({key})"):
            if candidate in self.vectors:
                return self.vectors[candidate]
        raise KeyError(f"La simulación no tiene el vector {name}")

    def names(self) -> list[str]:
        return sorted(self.vectors)


def canonical_name(name: str) -> str | None:
    """Unifica los nombres de la biblioteca y del programa por lotes:
    voltajes como v(net) y corrientes como i(ref). Devuelve None para los
    nodos internos que ngspice crea dentro de un elemento (t1#int1)."""
    key = name.lower()
    if key == "time" or key == "frequency":
        return key
    if key.startswith("i(") and key.endswith(")"):
        key = key[2:-1]
    if key.startswith("v(") and key.endswith(")"):
        key = key[2:-1]
        if "#" in key:
            return None
        return f"v({key})"
    if key.startswith("@") and key.endswith("]") and "[" in key:
        ref, prop = key[1:-1].split("[", 1)
        if prop in ("i", "id"):
            return f"i({ref})"
        if len(prop) == 2 and prop[0] == "i":
            # Transistores: @q1[ic] -> i(q1:c), @m1[id] ya se cubrió arriba.
            return f"i({ref}:{prop[1]})"
        return None
    if key.endswith("#branch"):
        return f"i({key[:-7]})"
    if "#" in key:
        return None
    if key.startswith("@"):
        return None
    if name.lower().startswith("i("):
        return f"i({key})"
    return f"v({key})"


def _canonical(vectors: dict[str, list[float]]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for name, values in vectors.items():
        key = canonical_name(name)
        if key:
            out[key] = list(values)
    return out


# ---------------------------------------------------------------------------
# Búsqueda de la biblioteca

def _candidate_libraries() -> list[str]:
    env = os.environ.get("KICAD_AI_NGSPICE")
    found: list[str] = [env] if env else []
    if own := own_bin():        # el ngspice que viene con este KiCad AI
        for folder in (own, own.parent / "lib"):
            for pattern in ("ngspice.dll", "libngspice*.dll", "libngspice.so*"):
                found += [str(p) for p in sorted(folder.glob(pattern))]
    if sys.platform.startswith("win"):
        roots = [Path(os.environ.get("ProgramFiles", r"C:\Program Files"))]
        if local := os.environ.get("LOCALAPPDATA"):
            roots.append(Path(local) / "Programs")
        for base in roots:
            kicad = base / "KiCad"
            if kicad.is_dir():
                found += [str(p) for p in sorted(kicad.glob("*/bin/libngspice*.dll"), reverse=True)]
                found += [str(p) for p in sorted(kicad.glob("*/bin/ngspice.dll"), reverse=True)]
    elif sys.platform == "darwin":
        found += [str(p) for p in Path("/Applications/KiCad/KiCad.app/Contents/Frameworks")
                  .glob("libngspice*.dylib")]
    name = ctypes.util.find_library("ngspice")
    if name:
        found.append(name)
    found += ["libngspice.so.0", "libngspice.so"]
    return found


@functools.lru_cache(maxsize=1)
def find_library() -> str | None:
    for candidate in _candidate_libraries():
        try:
            ctypes.CDLL(candidate)
            return candidate
        except OSError:
            continue
    return None


# ---------------------------------------------------------------------------
# Biblioteca compartida

class _VecInfo(ctypes.Structure):
    _fields_ = [("vname", ctypes.c_char_p), ("vtype", ctypes.c_int),
                ("vflags", ctypes.c_short), ("vrealdata", ctypes.POINTER(ctypes.c_double)),
                ("vcompdata", ctypes.c_void_p), ("vlength", ctypes.c_int)]


_SendChar = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
_SendStat = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
_Exit = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool,
                         ctypes.c_int, ctypes.c_void_p)


class _VecValue(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("creal", ctypes.c_double),
                ("cimag", ctypes.c_double), ("is_scale", ctypes.c_bool),
                ("is_complex", ctypes.c_bool)]


class _VecValuesAll(ctypes.Structure):
    _fields_ = [("veccount", ctypes.c_int), ("vecindex", ctypes.c_int),
                ("vecsa", ctypes.POINTER(ctypes.POINTER(_VecValue)))]


_SendData = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(_VecValuesAll), ctypes.c_int,
                             ctypes.c_int, ctypes.c_void_p)
_SendInit = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
_BGRun = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)
_GetSrc = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_double), ctypes.c_double,
                           ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
_GetSync = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_double, ctypes.POINTER(ctypes.c_double),
                            ctypes.c_double, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                            ctypes.c_void_p)

# Fuente externa: recibe (nombre de la fuente en minúsculas, tiempo en s) y
# devuelve voltios (o amperios para una fuente de corriente).
ExternalSource = Callable[[str, float], float]
# Se llama en cada punto aceptado con (tiempo, {v(net): valor, ...}).
StepObserver = Callable[[float, dict[str, float]], None]


STEP_GROWTH = 16


class NgspiceShared:
    """Una instancia por proceso: ngspice compartido no es reentrante."""

    _lock = threading.Lock()
    _instance: "NgspiceShared | None" = None
    _release: Callable[[], None] | None = None   # detiene la simulación viva que lo ocupa

    def __init__(self, path: str) -> None:
        self.path = path
        self._lib = ctypes.CDLL(path)
        self._log: list[str] = []
        self._dead = False
        self._finished = threading.Event()
        self._known: dict[bytes, str | None] = {}       # nombres ya traducidos: se piden en cada paso
        self._sources: dict[bytes, str] = {}
        self.external: ExternalSource | None = None
        self.on_step: StepObserver | None = None
        self._synced = False
        self.limit_step: Callable[[float], float] | None = None     # (tiempo) → lo más largo que puede ser el paso
        self._keep = [
            _SendChar(self._on_char), _SendStat(lambda *_: 0), _Exit(self._on_exit),
            _SendData(self._on_data), _SendInit(lambda *_: 0), _BGRun(self._on_thread),
            _GetSrc(self._on_vsrc), _GetSrc(self._on_isrc), _GetSync(self._on_sync),
        ]
        lib = self._lib
        lib.ngSpice_Init.restype = ctypes.c_int
        lib.ngSpice_Command.argtypes = [ctypes.c_char_p]
        lib.ngSpice_Circ.argtypes = [ctypes.POINTER(ctypes.c_char_p)]
        lib.ngGet_Vec_Info.argtypes = [ctypes.c_char_p]
        lib.ngGet_Vec_Info.restype = ctypes.POINTER(_VecInfo)
        lib.ngSpice_CurPlot.restype = ctypes.c_char_p
        if hasattr(lib, "ngCM_Input_Path"):
            lib.ngCM_Input_Path.argtypes = [ctypes.c_char_p]
            lib.ngCM_Input_Path.restype = ctypes.c_char_p
        lib.ngSpice_AllVecs.argtypes = [ctypes.c_char_p]
        lib.ngSpice_AllVecs.restype = ctypes.POINTER(ctypes.c_char_p)
        lib.ngSpice_Init(*self._keep[:6], None)
        self._sync(False)
        if sys.platform.startswith("win") and not os.environ.get("SPICE_SCRIPTS"):
            # KiCad instala los modelos XSPICE aparte de la biblioteca y no
            # incluye spinit. Las comillas simples permiten rutas con espacios.
            model_dir = Path(path).parent.parent / "lib" / "ngspice"
            for model in sorted(model_dir.glob("*.cm")):
                self._cmd(f"codemodel '{model.as_posix()}'")

    @classmethod
    def get(cls, path: str) -> "NgspiceShared":
        if cls._instance is not None and cls._instance._dead:
            cls._instance._unload()
            cls._instance = None
        if cls._instance is None:
            cls._instance = cls(path)
        return cls._instance

    # ---- retrollamadas de ngspice ----
    def _on_char(self, text, _ident, _user):
        line = text.decode(errors="replace")
        for prefix in ("stdout ", "stderr "):
            if line.startswith(prefix):
                line = line[len(prefix):]
        self._log.append(line)
        return 0

    def _on_exit(self, status, _unload, _quit, _ident, _user):
        # ngspice pide que se le vuelva a cargar tras un error grave
        self._dead = True
        self._log.append(f"ngspice terminó con estado {status}")
        return 0

    def _on_data(self, data, count, _ident, _user):
        if self.on_step is None or not data:
            return 0
        values: dict[str, float] = {}
        time, known, vectors = 0.0, self._known, data.contents.vecsa
        for k in range(data.contents.veccount):
            vec = vectors[k].contents
            if vec.is_scale:
                time = vec.creal
                continue
            name = vec.name
            try:
                key = known[name]
            except KeyError:
                key = known[name] = canonical_name(name.decode().lower())
            if key:
                values[key] = vec.creal
        self.on_step(time, values)
        return 0

    def _on_vsrc(self, value_ptr, time, name, _ident, _user):
        known = self._sources.get(name)
        if known is None:
            known = self._sources[name] = name.decode().lower()
        value_ptr[0] = self.external(known, time) if self.external else 0.0
        return 0

    def _on_isrc(self, value_ptr, time, name, _ident, _user):
        return self._on_vsrc(value_ptr, time, name, _ident, _user)

    def _sync(self, on: bool) -> None:
        """Con el control del paso conectado ngspice calcula de otra manera, más lento y menos fino en los flancos: solo
        se conecta cuando alguien lo pide. Una vez conectado se queda: ngspice no sabe soltarlo, y si se le quita la
        función llama a una dirección vacía y KiCad AI se cierra. Sin `limit_step`, `_on_sync` no cambia nada."""
        self._synced = self._synced or on
        self._lib.ngSpice_Init_Sync(self._keep[6], self._keep[7], self._keep[8] if self._synced else _GetSync(0),
                                    ctypes.byref(ctypes.c_int(0)), None)

    def _on_sync(self, time, delta_ptr, _old, redo, _ident, _loc, _user):
        if self.limit_step is not None:
            most, wanted = self.limit_step(time), delta_ptr[0]
            # Tras un flanco ngspice solo dobla el paso cada vez. Se le propone crecer más deprisa: si el error sale
            # grande él mismo lo rechaza y repite, y entonces (`redo`) manda el suyo.
            delta_ptr[0] = min(most, wanted if redo else wanted * STEP_GROWTH)
        return 0

    def _unload(self) -> None:
        free = getattr(ctypes, "windll", None)
        if free is not None:
            free.kernel32.FreeLibrary(ctypes.c_void_p(self._lib._handle))
        else:
            import _ctypes
            _ctypes.dlclose(self._lib._handle)

    # ---- uso ----
    def _cmd(self, command: str) -> None:
        self._lib.ngSpice_Command(command.encode())

    def _run_limited(self, limit_s: float) -> bool:
        """Corre en el hilo de ngspice y lo detiene al pasar el límite. Devuelve
        True si lo detuvo: queda lo simulado hasta ese momento."""
        # ngSpice_running() todavía dice que no justo después de arrancar, así
        # que el final lo avisa la retrollamada del hilo.
        end = time.monotonic() + limit_s
        self._finished.clear()
        self._cmd("bg_run")
        while not self._finished.wait(0.05) and not self._dead:
            if time.monotonic() > end:
                self._cmd("bg_halt")
                return True
        return False

    def _on_thread(self, finished, _ident, _user):
        if finished:
            self._finished.set()
        return 0

    def _load(self, deck: str, external: ExternalSource | None, on_step: StepObserver | None,
              compat: str, folder: str | None) -> None:
        self._log = []
        self._cmd(f"set ngbehavior={compat}" if compat else "unset ngbehavior")
        # los modelos digitales leen sus archivos (d_state, d_source) de aquí
        if hasattr(self._lib, "ngCM_Input_Path"):
            self._lib.ngCM_Input_Path(str(folder or ".").encode())
        self.external = external
        self.on_step = on_step
        self._cmd("destroy all")
        self._cmd("reset")
        lines = [line.encode() for line in deck.splitlines()] + [None]
        array = (ctypes.c_char_p * len(lines))(*lines)
        if self._lib.ngSpice_Circ(array) or self._dead:
            raise SimulationError("\n".join(self._log[-15:]))
        if any("error" in line.lower() and "warning" not in line.lower()
               for line in self._log):
            raise SimulationError("\n".join(self._log[-15:]))

    def run_live(self, deck: str, external: ExternalSource, on_step: StepObserver,
                 stop: threading.Event, compat: str = "", folder: str | None = None,
                 limit_step: Callable[[float], float] | None = None) -> None:
        """Corre sin fin hasta que se active `stop`. El ritmo lo pone `on_step`: puede
        esperar, pero tiene que volver en cuanto se active `stop`. No guarda resultado."""
        with self._lock:
            NgspiceShared._release = stop.set
            try:
                self._load(deck, external, on_step, compat, folder)
                self.limit_step = limit_step
                self._sync(limit_step is not None)
                self._finished.clear()
                self._cmd("bg_run")
                while not self._finished.wait(0.02) and not self._dead:
                    if stop.is_set():
                        self._cmd("bg_halt")
                        break
                if self._dead or not stop.is_set():
                    raise SimulationError("\n".join(self._log[-15:]))
            finally:
                NgspiceShared._release = None
                self.external = self.on_step = self.limit_step = None
                if not self._dead:
                    self._sync(False)
                    self._cmd("destroy all")

    def script(self, deck: str) -> list[str]:
        """Corre un circuito que trae su propio bloque .control y devuelve lo que escribió."""
        body, orders, inside = [], [], False
        for line in deck.splitlines():
            word = line.strip().lower()
            if word in (".control", ".endc"):
                inside = word == ".control"
            else:
                (orders if inside else body).append(line)
        release = NgspiceShared._release
        if release is not None:
            release()
        with self._lock:
            self._load("\n".join(body), None, None, "", None)
            for order in filter(None, map(str.strip, orders)):
                # El circuito entra en minúsculas; las órdenes hay que ponerlas igual.
                self._cmd(order if order.lower().startswith("echo") else order.lower())
                if self._dead:
                    raise SimulationError("\n".join(self._log[-15:]))
            return list(self._log)

    def run(self, deck: str, external: ExternalSource | None = None,
            on_step: StepObserver | None = None, compat: str = "",
            folder: str | None = None, limit_s: float | None = None) -> SimResult:
        release = NgspiceShared._release
        if release is not None:
            release()
        with self._lock:
            self._load(deck, external, on_step, compat, folder)
            partial = self._run_limited(limit_s) if limit_s else self._cmd("run")
            if self._dead:
                raise SimulationError("\n".join(self._log[-15:]))
            plot = self._lib.ngSpice_CurPlot().decode()
            names_ptr = self._lib.ngSpice_AllVecs(plot.encode())
            result = SimResult(analysis=plot, log=list(self._log), partial=bool(partial))
            i = 0
            while names_ptr[i]:
                name = names_ptr[i].decode()
                info = self._lib.ngGet_Vec_Info(f"{plot}.{name}".encode())
                if info and info.contents.vrealdata:
                    n = info.contents.vlength
                    result.vectors[name.lower()] = info.contents.vrealdata[:n]
                elif info and info.contents.vcompdata:
                    # CA: pares (real, imaginario); se guardan módulo y fase.
                    n = info.contents.vlength
                    raw = ctypes.cast(info.contents.vcompdata,
                                      ctypes.POINTER(ctypes.c_double))[:2 * n]
                    pairs = list(zip(raw[0::2], raw[1::2]))
                    result.vectors[name.lower()] = [math.hypot(a, b) for a, b in pairs]
                    result.phase[name.lower()] = [math.degrees(math.atan2(b, a))
                                                  for a, b in pairs]
                i += 1
            self.external = None
            self.on_step = None
            result.vectors = _canonical(result.vectors)
            result.phase = _canonical(result.phase)
            if not result.vectors:
                raise SimulationError("\n".join(self._log[-15:]) or "ngspice no devolvió datos")
            return result


# ---------------------------------------------------------------------------
# Programa ngspice por lotes (sin fuentes externas)

def _parse_ascii_raw(text: str) -> SimResult:
    lines = text.splitlines()
    names: list[str] = []
    n_points = 0
    plotname = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("Plotname:"):
            plotname = line.split(":", 1)[1].strip()
        elif line.startswith("No. Points:"):
            n_points = int(line.split(":", 1)[1])
        elif line.startswith("Variables:"):
            i += 1
            while i < len(lines) and not lines[i].startswith("Values:"):
                parts = lines[i].split()
                if len(parts) >= 2:
                    names.append(parts[1].lower())
                i += 1
            break
        i += 1
    data: list[list[float]] = [[] for _ in names]
    phase: list[list[float]] = [[] for _ in names]
    values = " ".join(lines[i + 1:]).split()
    k = 0
    for _ in range(n_points):
        k += 1  # índice del punto
        for j in range(len(names)):
            parts = values[k].split(",")
            re_ = float(parts[0])
            im_ = float(parts[1]) if len(parts) > 1 else 0.0
            data[j].append(math.hypot(re_, im_) if len(parts) > 1 else re_)
            phase[j].append(math.degrees(math.atan2(im_, re_)))
            k += 1
    result = SimResult(analysis=plotname, vectors=_canonical(dict(zip(names, data))))
    if plotname.lower().startswith("ac"):
        result.phase = _canonical(dict(zip(names, phase)))
    return result


def run_cli(deck: str, program: str | None = None) -> SimResult:
    """ngspice -b. El programa sale de KICAD_AI_NGSPICE_BIN o del PATH."""
    exe = shutil.which(program or os.environ.get("KICAD_AI_NGSPICE_BIN") or "ngspice")
    if not exe:
        raise SimulationError("No encontré ngspice.")
    with tempfile.TemporaryDirectory() as tmp:
        cir = Path(tmp) / "circuito.cir"
        raw = Path(tmp) / "salida.raw"
        cir.write_text(deck, encoding="utf-8")
        proc = subprocess.run([exe, "-b", "-r", str(raw), str(cir)], cwd=tmp,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                              env={**os.environ, "SPICE_ASCIIRAWFILE": "1"})
        if not raw.exists():
            raise SimulationError((proc.stdout + proc.stderr)[-2000:])
        result = _parse_ascii_raw(raw.read_text(encoding="utf-8", errors="replace"))
        result.log = (proc.stdout + proc.stderr).splitlines()
        return result


# ---------------------------------------------------------------------------

def simulate(deck: str, external: ExternalSource | None = None,
             prefer: str = "auto", on_step: StepObserver | None = None,
             compat: str = "", folder: str | None = None,
             limit_s: float | None = None) -> SimResult:
    """Corre un netlist de SPICE completo (con su línea .tran/.op y .end).

    prefer: "auto" (biblioteca y, si falta, programa), "shared" o "cli".
    """
    if prefer in ("auto", "shared"):
        lib = find_library()
        if lib:
            return NgspiceShared.get(lib).run(deck, external, on_step, compat, folder, limit_s)
        if prefer == "shared" or external is not None or on_step is not None:
            raise SimulationError(
                "No encontré libngspice. Viene con KiCad 10; si la tienes en otra "
                "carpeta, pon su ruta en la variable KICAD_AI_NGSPICE.")
    return run_cli(deck)
