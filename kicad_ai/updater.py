"""Actualiza la aplicación KiCad AI en las distribuciones identificadas por CI.

El panel pregunta con {"cmd": "update", "action": ...} (ver handle) y nada le hace esperar:
la descarga va en un hilo y la sustitución la hace un ayudante suelto cuando KiCad se cierra.
Todo lo que se guarda vive en <ajustes>/ai-updates. Los nombres llevan una clave por carpeta
instalada, así que dos copias de KiCad AI con los mismos ajustes no se mezclan:
    estado.json          última respuesta de GitHub    saltada.txt      versión que no se ofrece
    nueva-<clave>.json   «<app>.nueva» a medias        lista-<clave>.json    ya preparada
    anterior-<clave>.txt «<app>.anterior» que se puede borrar
"""
import errno
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid
import zipfile

REPO = "Niko-Vanetti/kicad-ai-extension"
API = f"https://api.github.com/repos/{REPO}/releases/"
PAGE = f"https://github.com/{REPO}/releases/latest"
BUILD = Path(__file__).with_name("release.txt")
ASSETS = {"win32": "KiCad-AI-Windows-x64.zip", "linux": "KiCad-AI-Linux-x64.tar.gz"}
WINDOWS = sys.platform == "win32"
ROOT = "KiCad AI" if WINDOWS else "kicad-ai"        # la carpeta que trae el paquete
EXE = "bin/kicad.exe" if WINDOWS else "bin/kicad"
MARK = "org.niko.kicad-ai/kicad_ai/release.txt"
CACHE_S = 6 * 3600
MARGIN = 200 * 2**20
WATCH_S, POLL_S, LIMIT_S = 20, 1, 12 * 3600         # tiempos del ayudante
LOCK_S = 60

_guard = threading.RLock()
_jobs = {}          # carpeta y clave -> Job de este proceso
_forced = set()     # ajustes en los que la persona pidió buscar a mano
_helpers = []       # ayudantes lanzados


class Problem(Exception):
    """Fallo con un texto pensado para la persona."""


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, tag):
        self.id, self.version = uuid.uuid4().hex, tag
        self.percent, self.text, self.error = 0, "Descargando", ""
        self.cancelled = threading.Event()
        self.thread, self.saved = None, 0.0


# ---- utilidades -----------------------------------------------------------

def version(tag):
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag, re.ASCII)
    if not match:
        raise ValueError("Etiqueta no válida")
    return tuple(map(int, match.groups()))


def fetch(url):
    return urlopen(Request(url, headers={"User-Agent": "KiCad-AI-updater"}), timeout=30)


def release(endpoint):
    with fetch(API + endpoint) as response:
        return json.loads(response.read(2**20))


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path, data):
    """Escritura atómica. En Windows falla mientras otro proceso lee el archivo: se repite."""
    raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
    partial = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        partial.write_bytes(raw)
        _replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def _replace(source, target):
    for attempt in range(20):
        try:
            return os.replace(source, target)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def _lock(path):
    """Cerrojo entre procesos; se suelta al cerrarlo o al morir. None si lo tiene otro."""
    handle = None
    try:
        handle = open(path, "a+b")
        if WINDOWS:
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        if handle:
            handle.close()
        return None


def _long(path):
    """Ruta sin el límite de 260 letras de Windows."""
    text = str(path)
    return "\\\\?\\" + text if WINDOWS and not text.startswith("\\\\") else text


def _remove_tree(path):
    def retry(function, name, _info):
        os.chmod(name, stat.S_IRWXU)
        function(name)
    shutil.rmtree(_long(path), onerror=retry)


def _tree_size(path):
    total, pending = 0, [_long(path)]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                else:
                    total += entry.stat(follow_symlinks=False).st_size
    return total


def _short_notes(body):
    lines = [re.sub(r"[*_`]|^\s*[-+>]\s+", "", line).strip() for line in str(body or "").splitlines()
             if not line.lstrip().startswith(("#", "<", "!["))]
    text = " ".join(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", " ".join(lines)).split())
    return text if len(text) <= 300 else text[:300].rsplit(" ", 1)[0] + "…"


def _valid(found):
    """La versión guardada, si está entera; el archivo pudo quedar dañado."""
    try:
        version(found["tag"])
        if type(found["size"]) is int and 0 < found["size"] <= 2**31 and isinstance(found["notes"], str) \
                and re.fullmatch("sha256:[0-9a-f]{64}", found["digest"]):
            return found
    except (KeyError, TypeError, ValueError):
        pass
    return None


def _parse(latest, name):
    if latest["draft"] or latest["prerelease"]:
        return None
    asset = next((a for a in latest["assets"] if a["name"] == name), {})
    return _valid({"tag": latest["tag_name"], "size": asset.get("size"), "digest": asset.get("digest"),
                   "notes": _short_notes(latest.get("body"))})


def download(asset, target, url, progress=lambda done: None):
    size = asset["size"]
    digest = asset["digest"]
    if not (0 < size <= 2**31 and re.fullmatch("sha256:[0-9a-f]{64}", digest)):
        raise ValueError("Faltan datos de verificación")
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=target.name, suffix=".part", delete=False) as tmp:
        partial = Path(tmp.name)
    try:
        with fetch(url) as source, partial.open("wb") as out:
            sha = hashlib.sha256()
            while chunk := source.read(2**18):
                if out.tell() + len(chunk) > size:
                    raise ValueError("Tamaño excesivo")
                out.write(chunk)
                sha.update(chunk)
                progress(out.tell())
            if out.tell() != size or "sha256:" + sha.hexdigest() != digest:
                raise ValueError("Descarga incompleta o dañada")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


# ---- extracción -----------------------------------------------------------

def _inside(name):
    """Las partes de la ruta dentro de la raíz del paquete; ValueError si se sale."""
    parts = name.rstrip("/").split("/")
    if parts[0] != ROOT or any(p in ("", ".", "..") or "\0" in p for p in parts) or "\\" in name \
            or WINDOWS and any(re.search(r'[:*?"<>|\x00-\x1f]|[. ]$', p) for p in parts):
        raise ValueError(f"Ruta no permitida en el paquete: {name!r}")
    return parts[1:]


def _copy(source, target, step):
    with open(target, "xb") as out:                 # «x»: nada se escribe dos veces
        while chunk := source.read(2**20):
            out.write(chunk)
            step(len(chunk))


def _unzip(package, base, check_room, progress):
    done = 0

    def step(count):
        nonlocal done
        done += count
        progress(done / max(total, 1))

    with zipfile.ZipFile(package) as archive:
        members = archive.infolist()
        total = sum(m.file_size for m in members)
        check_room(total)
        for member in members:
            parts = _inside(member.orig_filename)
            if stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise ValueError("El paquete trae un enlace")
            target = os.path.join(base, *parts)
            if member.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with archive.open(member) as source:
                _copy(source, target, step)


def _untar(package, base, check_room, progress):
    size = os.path.getsize(package)
    links, files = set(), set()
    with open(package, "rb") as raw, tarfile.open(fileobj=raw, mode="r:gz") as archive:
        def step(_count):
            progress(raw.tell() / size)

        for member in archive:
            parts = _inside(member.name)
            # Se escribe siempre a través de carpetas de verdad, nunca de un enlace del paquete.
            if any(tuple(parts[:n]) in links for n in range(1, len(parts) + 1)):
                raise ValueError("El paquete escribe a través de un enlace")
            target = os.path.join(base, *parts)
            if member.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if member.isreg():
                check_room(member.size)
                _copy(archive.extractfile(member), target, step)
                os.chmod(target, member.mode & 0o755 | 0o600)
                files.add(tuple(parts))
            elif member.issym():
                # Solo «../../a/b»: los «..» van delante y no pasan de la raíz.
                goal = member.linkname.split("/")
                ups = next((i for i, p in enumerate(goal) if p != ".."), len(goal))
                if member.linkname.startswith("/") or ".." in goal[ups:] or ups > len(parts) - 1:
                    raise ValueError("El paquete trae un enlace que se sale")
                os.symlink(member.linkname, target)
                links.add(tuple(parts))
            elif member.islnk() and tuple(goal := _inside(member.linkname)) in files:
                os.link(os.path.join(base, *goal), target)
                files.add(tuple(parts))
            else:
                raise ValueError("El paquete trae algo que no es un archivo")


# ---- el actualizador ------------------------------------------------------

class Updater:
    def __init__(self, settings):
        self.settings = Path(settings)
        self.folder = self.settings / "ai-updates"
        self.name = ASSETS.get(sys.platform)
        try:
            self.current = BUILD.read_text(encoding="utf-8-sig").strip()
            self.installed = version(self.current)
        except (OSError, ValueError):
            self.current, self.installed = "", None
        self.app = next((p for p in BUILD.resolve().parents if (p / EXE).is_file()), None)
        place = os.path.normcase(str(self.app or BUILD.resolve().parent))
        self.key = hashlib.sha256(place.encode("utf-8", "surrogatepass")).hexdigest()[:8]
        self.slot = (str(self.folder), self.key)
        self.pending = self.folder / f"nueva-{self.key}.json"
        self.marker = self.folder / f"lista-{self.key}.json"
        self.old = self.folder / f"anterior-{self.key}.txt"
        self.failed = self.folder / f"fallo-{self.key}.txt"
        self.progress_file = self.folder / f"progreso-{self.key}.json"
        self.cancel_file = self.folder / f"cancelar-{self.key}.txt"
        self.work_lock = self.folder / f"trabajo-{self.key}.lock"
        self.helper_lock = self.folder / f"ayudante-{self.key}.lock"

    # -- lo guardado

    def enabled(self):
        if not self.name or platform.machine().lower() not in ("amd64", "x86_64") \
                or self.installed is None or os.getenv("KICAD_AI_NO_UPDATES"):
            return False
        if str(self.settings) in _forced:
            return True
        try:
            config = json.loads((self.settings / "kicad.json").read_text(encoding="utf-8-sig"))
            return config["system"]["check_for_kicad_updates"] is True
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def _skipped(self, tag):
        if str(self.settings) in _forced:
            return False
        try:
            return (self.folder / "saltada.txt").read_text(encoding="utf-8").strip() == tag
        except (OSError, ValueError):
            return False

    def _offer(self):
        found = _valid(_read(self.folder / "estado.json").get("release"))
        if found and version(found["tag"]) > self.installed and not self._skipped(found["tag"]):
            return found
        return None

    def _prepared(self):
        """La versión lista para instalar, si su carpeta sigue siendo la que se preparó."""
        data = _read(self.marker)
        try:
            tag, new = data["version"], Path(data["nueva"])
            if version(tag) > self.installed and not self._skipped(tag) and self._ours(data) \
                    and (new / EXE).is_file():
                return data
        except (KeyError, TypeError, ValueError, OSError):
            pass
        return None

    def _ours(self, data):
        """La carpeta apuntada la creó el actualizador: mismo sitio, mismo nombre y misma identidad."""
        try:
            path = Path(data["nueva"])
            return self.app is not None and path.parent == self.app.parent \
                and path.name.startswith(self.app.name + ".nueva") and os.lstat(path).st_ino == data["huella"]
        except (KeyError, TypeError, OSError):
            return False

    # -- respuestas

    def _none(self):
        return {"state": "none", "current": self.current.removeprefix("v")}

    def _error(self, text, tag=""):
        return {"state": "error", "text": text, **({"version": tag.removeprefix("v")} if tag else {})}

    def _idle(self, offline=False):
        """Lo que hay cuando no se está trabajando."""
        if not self.enabled():
            return self._none()
        found, ready = self._offer(), self._prepared()
        if ready and not (found and version(found["tag"]) > version(ready["version"])):
            return {"state": "ready", "version": ready["version"][1:], "current": self.current[1:]}
        if not found or offline:
            return self._none()
        notes = found["notes"]
        try:
            if self.failed.read_text(encoding="utf-8-sig").strip() == found["tag"]:
                notes = f"La última vez no se pudo instalar y se dejó la versión anterior. {notes}".strip()
        except (OSError, ValueError):
            pass
        return {"state": "new", "version": found["tag"][1:], "current": self.current[1:],
                "mb": math.ceil(found["size"] / 1e6), "notes": notes}

    def _others(self):
        """El trabajo que lleva otra ventana de KiCad, o None."""
        if not self.work_lock.exists():
            return None
        if lock := _lock(self.work_lock):
            lock.close()
            return None
        data = _read(self.progress_file)
        try:
            if data["id"] == self.cancel_file.read_text(encoding="utf-8"):
                return None
        except (KeyError, OSError, ValueError):
            pass
        return data if type(data.get("percent")) is int and isinstance(data.get("text"), str) else None

    def state(self):
        if not self.enabled():
            return self._none()
        with _guard:
            job = _jobs.get(self.slot)
            if job and job.error:
                return self._error(job.error, job.version)
            if job:
                return {"state": "working", "percent": job.percent, "text": job.text,
                        "version": job.version[1:]}
        if other := self._others():
            return {"state": "working", "percent": other["percent"], "text": other["text"]}
        return self._idle()

    # -- consulta

    def _latest(self, force=False):
        """Pregunta a GitHub como mucho cada 6 h; entre medias vale lo guardado."""
        path = self.folder / "estado.json"

        def fresh():
            asked = _read(path).get("consultado")
            return not force and isinstance(asked, (int, float)) and 0 <= time.time() - asked < CACHE_S

        if fresh():
            return
        self.folder.mkdir(exist_ok=True)
        lock, limit = None, time.monotonic() + 35
        while not (lock := _lock(self.folder / "consulta.lock")) and time.monotonic() < limit:
            time.sleep(0.1)
        try:
            if fresh():                             # la hizo otra ventana mientras se esperaba
                return
            try:
                found = _parse(release("latest"), self.name)
            except HTTPError:                       # GitHub sí contestó: tampoco se insiste
                _write(path, {**_read(path), "consultado": time.time()})
                raise
            _write(path, {"consultado": time.time(), "release": found})
        finally:
            if lock:
                lock.close()

    def look(self, force=False):
        if force:
            _forced.add(str(self.settings))
        if not self.enabled():
            return self._none()
        now = self.state()
        if now["state"] == "working":
            return now
        with _guard:
            if (job := _jobs.get(self.slot)) and job.error:
                del _jobs[self.slot]
        self._forget_old()
        try:
            self._latest(force)
        except Exception as exc:  # noqa: BLE001  (sin conexión no se molesta a nadie)
            print(f"KiCad AI update: {exc}", file=sys.stderr)
            if force:
                found = self._offer()
                return self._error("No se pudo consultar si hay una versión nueva. Revisa la conexión a "
                                   "internet y vuelve a intentarlo.", found["tag"] if found else "")
            return self._idle(offline=True)
        return self._idle()

    def skip(self, wanted):
        tag = "v" + str(wanted).strip().removeprefix("v")
        version(tag)
        self.folder.mkdir(exist_ok=True)
        _write(self.folder / "saltada.txt", tag.encode())
        _forced.discard(str(self.settings))
        if _read(self.marker).get("version") == tag:
            self._discard()
        return self._idle()

    # -- preparación

    def get(self):
        now = self.state()
        if now["state"] in ("none", "ready", "working"):
            return now
        with _guard:
            if (job := _jobs.get(self.slot)) and not job.error:
                return self.state()
            found = self._offer()
            if not found:
                return self._idle()
            job = _jobs[self.slot] = Job(found["tag"])
            job.thread = threading.Thread(target=self._work, args=(job,), daemon=True, name="kicad-ai-update")
            job.thread.start()
            return self.state()

    def cancel(self):
        with _guard:
            job = _jobs.pop(self.slot, None)
            if job:
                job.cancelled.set()
        if job and job.thread.is_alive():           # para que las demás ventanas no lo den por vivo
            _write(self.cancel_file, job.id.encode())
        elif not job and (other := self._others()):
            _write(self.cancel_file, str(other.get("id", "")).encode())
        elif not job:
            self._discard()
        return self._idle()

    def _discard(self):
        """Descarta lo ya preparado. La marca se quita al momento; la carpeta, en un hilo."""
        if not self.marker.exists():
            return
        _replace(self.marker, self.pending)

        def clean():
            if lock := self._wait_lock():
                with lock:
                    self._clean()
        threading.Thread(target=clean, daemon=True, name="kicad-ai-update-limpia").start()

    def _wait_lock(self, job=None):
        limit = time.monotonic() + LOCK_S
        while not (lock := _lock(self.work_lock)):
            if job and job.cancelled.is_set():
                raise Cancelled
            if time.monotonic() > limit:
                return None
            time.sleep(0.1)
        return lock

    def _step(self, job, percent, text):
        job.percent, job.text = max(job.percent, min(99, int(percent))), text
        if job.cancelled.is_set():
            raise Cancelled
        now = time.monotonic()
        if now - job.saved < 0.25:
            return
        job.saved = now
        try:                                        # para las demás ventanas
            _write(self.progress_file, {"id": job.id, "percent": job.percent, "text": text})
        except OSError:
            pass
        try:
            asked = self.cancel_file.read_text(encoding="utf-8")
        except (OSError, ValueError):
            return
        if asked == job.id:
            raise Cancelled

    def _clean(self):
        """Quita restos de intentos cortados. Se llama con el cerrojo de trabajo."""
        data = _read(self.pending)
        if self._ours(data):
            _remove_tree(data["nueva"])
        self.pending.unlink(missing_ok=True)
        self.progress_file.unlink(missing_ok=True)
        self.cancel_file.unlink(missing_ok=True)
        for path in self.folder.iterdir():          # «v1.0.0…»: lo que dejaba la versión 1.0.0
            if path.is_file() and (path.name.startswith(self.key + "-")
                                   or re.match(r"v\d+\.\d+\.\d+(\.\d+$|-KiCad-AI-)", path.name)):
                path.unlink(missing_ok=True)

    def _helper_alive(self):
        if not self.helper_lock.exists():
            return False
        if WINDOWS:                                 # el ayudante lo abre sin compartir
            try:
                with open(self.helper_lock, "r+b"):
                    return False
            except PermissionError:
                return True
            except OSError:
                return False
        if lock := _lock(self.helper_lock):
            lock.close()
            return False
        return True

    def _forget_old(self):
        """Borra la «.anterior» que el ayudante dio por sustituida y no llegó a borrar."""
        try:
            path, mark = self.old.read_text(encoding="utf-8-sig").splitlines()[:2]
            path = Path(path)
            if self._helper_alive():
                return
            if self.app and path.parent == self.app.parent and path.name.startswith(self.app.name + ".anterior") \
                    and str(os.lstat(path).st_ino) == mark:
                _remove_tree(path)
            self.old.unlink(missing_ok=True)
        except FileNotFoundError:
            self.old.unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            print(f"KiCad AI update: {exc}", file=sys.stderr)

    def _check_app(self):
        manual = f"Descarga la versión nueva de {PAGE} y extráela en otra carpeta."
        app = self.app
        # Sobre /usr o ~/.local se movería también lo de otros programas.
        shared = app and not WINDOWS and (app.name.startswith(".") or app.name in ("usr", "local", "opt"))
        if not app or shared or not (app / "share/kicad").is_dir() or app == app.parent or app == Path.home():
            raise Problem("Este KiCad AI no está en su propia carpeta, como viene en el paquete, y no se puede "
                          "actualizar solo. " + manual)
        return app, manual

    def _make_folder(self, tag):
        app, manual = self._check_app()
        for n in range(1, 100):
            new = app.with_name(app.name + ".nueva" + (f"-{n}" if n > 1 else ""))
            try:
                new.mkdir()
                break
            except FileExistsError:                 # no es del actualizador: se deja
                continue
            except OSError as exc:
                raise Problem(f"No hay permiso para escribir en {app.parent}. " + manual) from exc
        else:
            raise Problem(f"Hay demasiadas carpetas «.nueva» en {app.parent}. " + manual)
        data = {"version": tag, "nueva": str(new), "huella": os.lstat(new).st_ino}
        try:
            _write(self.pending, data)
        except OSError:
            new.rmdir()
            raise
        return new

    def _room(self, path, needed):
        free = shutil.disk_usage(path).free
        if free < needed + MARGIN:
            raise Problem(f"No hay espacio en el disco: hacen falta {(needed + MARGIN) / 1e9:.1f} GB libres "
                          f"y quedan {free / 1e9:.1f} GB.")

    def _prepare(self, job):
        self._latest()
        found = self._offer()
        if not found:
            return
        tag, size = found["tag"], found["size"]
        job.version = tag                           # pudo salir otra desde el aviso
        self.failed.unlink(missing_ok=True)
        app = self._check_app()[0]
        new = self._make_folder(tag)
        self._step(job, 0, "Descargando")
        unpacked = max(_tree_size(app), 2 * size)
        same = os.stat(self.folder).st_dev == os.stat(new).st_dev
        self._room(new, unpacked + (size if same else 0))
        self._room(self.folder, size)

        package = self.folder / f"{self.key}-{self.name}"
        try:
            download(found, package, f"https://github.com/{REPO}/releases/download/{tag}/{self.name}",
                     lambda done: self._step(job, 70 * done / size, "Descargando"))
        except ValueError as exc:
            _write(self.folder / "estado.json", {"consultado": 0, "release": found})    # se vuelve a preguntar
            raise Problem("La descarga llegó incompleta o dañada. Vuelve a intentarlo.") from exc
        try:
            extract = _unzip if self.name.endswith(".zip") else _untar
            extract(package, _long(new), lambda needed: self._room(new, needed),
                    lambda part: self._step(job, 70 + 29 * part, "Preparando"))
            marks = list(new.glob(("bin/scripting/plugins/" if WINDOWS else "share/**/") + MARK))
            if not (new / EXE).is_file() or len(marks) != 1 \
                    or marks[0].read_text(encoding="utf-8-sig").strip() != tag:
                raise ValueError("El contenido no es el de la versión")
        except (ValueError, zipfile.BadZipFile, tarfile.TarError, EOFError, NotImplementedError) as exc:
            raise Problem(f"El paquete de la versión {tag[1:]} no es válido y no se instaló nada.") from exc
        package.unlink(missing_ok=True)
        with _guard:
            if job.cancelled.is_set():
                raise Cancelled
            _replace(self.pending, self.marker)

    def _work(self, job):
        lock, error = None, ""
        try:
            self.folder.mkdir(exist_ok=True)
            if not (lock := self._wait_lock(job)):
                raise Problem("Otra ventana de KiCad ya está preparando la actualización.")
            if self.marker.exists():
                if self._prepared() and self._idle()["state"] == "ready":
                    return                          # la acabó otra ventana mientras se esperaba
                _replace(self.marker, self.pending)
            self._clean()
            self._step(job, 0, "Descargando")
            self._prepare(job)
        except Cancelled:
            pass
        except Problem as exc:
            error = str(exc)
        except (URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
            print(f"KiCad AI update: {exc!r}", file=sys.stderr)
            error = "Se cortó la descarga. Revisa la conexión a internet y vuelve a intentarlo."
        except Exception as exc:  # noqa: BLE001
            print(f"KiCad AI update: {exc!r}", file=sys.stderr)
            error = "Se llenó el disco mientras se preparaba la actualización." \
                if getattr(exc, "errno", 0) == errno.ENOSPC else \
                f"No se pudo preparar la actualización. Vuelve a intentarlo o descárgala de {PAGE}"
        finally:
            if lock:
                try:
                    self._clean()                   # «lista» no se toca: solo lo que quedó a medias
                except OSError as exc:
                    print(f"KiCad AI update: {exc!r}", file=sys.stderr)
                lock.close()
            with _guard:
                job.error = error
                if not error and _jobs.get(self.slot) is job:
                    del _jobs[self.slot]

    # -- sustitución

    def restart(self):
        ready = self._prepared() if self.enabled() else None
        if not ready or self.state()["state"] != "ready":
            return self._error("La actualización todavía no está preparada.")
        tag, app = ready["version"], self.app
        if self._helper_alive():                    # ya hay uno esperando a que se cierre KiCad
            return {"state": "restarting", "version": tag[1:]}
        values = {"App": app, "Nueva": ready["nueva"], "Carpeta": self.folder, "Clave": self.key,
                  "Version": tag, "Huella": os.lstat(app).st_ino,
                  "Vigilia": WATCH_S, "Sondeo": POLL_S, "Limite": LIMIT_S}
        env = {k: v for k, v in os.environ.items()  # lo que KiCad puso para el motor no va al KiCad nuevo
               if not k.upper().startswith(("PYTHON", "KICAD_API_"))
               and k.upper() not in ("VIRTUAL_ENV", "PSMODULEPATH")}
        common = dict(cwd=self.folder, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if WINDOWS:
            script = self.folder / "ayudante.ps1"
            _write(script, HELPER_PS1.replace("\n", "\r\n").encode("utf-8-sig"))
            shell = Path(os.environ.get("SystemRoot", r"C:\Windows"), r"System32\WindowsPowerShell\v1.0\powershell.exe")
            args = [str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)]
            for name, value in values.items():
                args += ["-" + name, str(value)]
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            try:
                helper = subprocess.Popen(args, stdin=subprocess.DEVNULL, **common,
                                          creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB)
            except PermissionError:                 # el trabajo de Windows no deja salir
                helper = subprocess.Popen(args, stdin=subprocess.DEVNULL, creationflags=flags, **common)
        else:
            script = self.folder / "ayudante.sh"
            _write(script, HELPER_SH.encode())
            if not (lock := _lock(self.helper_lock)):
                return {"state": "restarting", "version": tag[1:]}
            with lock:                              # el ayudante hereda el cerrojo por su entrada
                helper = subprocess.Popen(["/bin/sh", str(script), *map(str, values.values())], stdin=lock,
                                          start_new_session=True, **common)
        _helpers.append(helper)
        # KiCad no se cierra hasta saber que hay quien lo vuelva a abrir.
        limit = time.monotonic() + 20
        while helper.poll() is None and time.monotonic() < limit:
            time.sleep(0.2)
            if self._helper_alive() and helper.poll() is None:
                return {"state": "restarting", "version": tag[1:]}
        if helper.poll() is None:
            helper.kill()
        return self._error(f"El sistema no dejó arrancar la sustitución. Descarga la versión nueva de {PAGE}", tag)


def handle(request):
    """Contesta una petición del panel. Nunca lanza: el fallo va en la respuesta."""
    action, answer = request.get("action") or "look", None
    try:
        updater = Updater(request["settings"])
        if action == "look":
            answer = updater.look(request.get("force") is True)
        elif action == "skip":
            answer = updater.skip(request.get("version", ""))
        elif action in ("get", "state", "cancel", "restart"):
            answer = getattr(updater, action)()
        else:
            answer = updater._error(f"Orden desconocida: {action}")
    except Exception as exc:  # noqa: BLE001
        print(f"KiCad AI update: {exc!r}", file=sys.stderr)
        answer = {"state": "none", "current": ""} if action == "look" and request.get("force") is not True else \
            {"state": "error", "text": f"No se pudo completar la actualización. Puedes descargarla de {PAGE}"}
    return {"type": "update", **answer}


# ---- ayudantes ------------------------------------------------------------
# Corren fuera de la aplicación. No matan procesos: esperan. Primero apartan la versión
# instalada, después ponen la nueva, y solo borran la anterior cuando la nueva se sostiene.

HELPER_PS1 = r'''# Sustituye KiCad AI por la versión ya preparada. Lo lanza kicad_ai/updater.py.
param([Parameter(Mandatory)][string]$App, [Parameter(Mandatory)][string]$Nueva,
      [Parameter(Mandatory)][string]$Carpeta, [Parameter(Mandatory)][string]$Clave,
      [string]$Version, [string]$Huella,
      [double]$Vigilia = 20, [double]$Sondeo = 1, [double]$Limite = 43200)
$ErrorActionPreference = 'Stop'
$Exe = 'bin\kicad.exe'
$Lista = "$Carpeta\lista-$Clave.json"
$Registro = "$Carpeta\nueva-$Clave.json"
$Sustituida = "$Carpeta\anterior-$Clave.txt"
$Fin = [DateTime]::UtcNow.AddSeconds($Limite)
$Pasados = New-Object Collections.ArrayList

function Log([string]$Texto) {
    try { [IO.File]::AppendAllText("$Carpeta\ayudante.log", "$(Get-Date -Format s) [$Version] $Texto`r`n") } catch { }
}
function Pausa { Start-Sleep -Milliseconds ([int]($Sondeo * 1000)) }

function Dentro {
    Get-Process | Where-Object {
        try { $_.Path -and $_.Path.StartsWith("$App\", [StringComparison]::OrdinalIgnoreCase) } catch { $false }
    }
}
# Verdadero cuando no queda ningún proceso de la aplicación; falso si se acaba el tiempo.
function Esperar([DateTime]$Hasta) {
    while ($true) {
        $quedan = @(Dentro)
        if ($quedan.Count -eq 0) { return $true }
        foreach ($p in $quedan) {
            while ($true) {
                try { if ($p.HasExited) { break } } catch { break }
                if ([DateTime]::UtcNow -gt $Hasta) { return $false }
                Pausa
            }
        }
        if ([DateTime]::UtcNow -gt $Hasta) { return $false }
        Pausa
    }
}
function Mover([string]$De, [string]$A) {
    for ($i = 1; ; $i++) {
        try {
            if ([IO.File]::Exists($De)) { [IO.File]::Move($De, $A) } else { [IO.Directory]::Move($De, $A) }
            return
        } catch { if ($i -ge 30) { throw } }        # un antivirus la retiene unos segundos
        Pausa
    }
}
function Libre([string]$Ruta) {
    $r = $Ruta
    for ($i = 2; [IO.File]::Exists($r) -or [IO.Directory]::Exists($r); $i++) { $r = "$Ruta-$i" }
    $r
}
# Quita «solo lectura» sin pasar por los enlaces.
function Liberar([string]$Ruta) {
    foreach ($a in [IO.Directory]::GetFileSystemEntries($Ruta)) {
        $t = [IO.File]::GetAttributes($a)
        if ($t -band [IO.FileAttributes]::ReparsePoint) { continue }
        if ($t -band [IO.FileAttributes]::ReadOnly) { [IO.File]::SetAttributes($a, 'Normal') }
        if ($t -band [IO.FileAttributes]::Directory) { Liberar $a }
    }
}
# Borra sin seguir los enlaces que haya dentro.
function Borrar([string]$Ruta) {
    $larga = if ($Ruta.StartsWith('\\')) { $Ruta } else { "\\?\$Ruta" }
    for ($i = 1; $i -le 5 -and [IO.Directory]::Exists($Ruta); $i++) {
        try { [IO.Directory]::Delete($larga, $true) } catch {
            Log "No se pudo borrar $Ruta todavía: $($_.Exception.Message)"
            try { Liberar $larga } catch { }
            Pausa
        }
    }
    -not [IO.Directory]::Exists($Ruta)
}
function Quitar([string]$Archivo) { try { [IO.File]::Delete($Archivo) } catch { } }
function Abrir([string]$Raiz) {
    $i = New-Object Diagnostics.ProcessStartInfo "$Raiz\$Exe"
    $i.UseShellExecute = $true
    $i.WorkingDirectory = $env:USERPROFILE
    [Diagnostics.Process]::Start($i)
}
function Fallo { try { [IO.File]::WriteAllText("$Carpeta\fallo-$Clave.txt", $Version) } catch { } }

# Deja la versión anterior en su sitio y la abre.
function Volver {
    Fallo
    Quitar $Sustituida
    $limpia = $true
    try {
        if ([IO.Directory]::Exists($App)) {
            [void](Esperar ([DateTime]::UtcNow.AddMinutes(10)))
            foreach ($par in $Pasados) {
                try { Mover $par[1] $par[0] } catch { $limpia = $false; Log "No se pudo devolver $($par[1])" }
            }
            Mover $App $Nueva
        }
        Mover $Anterior $App
        Log 'Se volvió a la versión anterior'
        if ($limpia -and [IO.File]::Exists($Registro)) { if (Borrar $Nueva) { Quitar $Registro } }
        [void](Abrir $App)
    } catch {
        Log "No se pudo volver atrás: $($_.Exception.Message). La versión anterior está en $Anterior"
        if ([IO.Directory]::Exists($Anterior)) { [void](Abrir $Anterior) }
    }
}

$cerrojo = $null
for ($i = 0; $i -lt 10 -and -not $cerrojo; $i++) {
    try { $cerrojo = [IO.File]::Open("$Carpeta\ayudante-$Clave.lock", 'OpenOrCreate', 'ReadWrite', 'None') }
    catch { Start-Sleep -Milliseconds 200 }
}
if (-not $cerrojo) { exit 3 }                       # ya hay otro ayudante
try {
    Log "Esperando a que se cierre $App"
    $Anterior = $null
    for ($i = 1; -not $Anterior; $i++) {
        if (-not (Esperar $Fin)) { Log 'KiCad siguió abierto; no se cambió nada'; exit 0 }
        if (-not [IO.File]::Exists($Lista) -or -not [IO.File]::Exists("$Nueva\$Exe")) {
            Log 'La versión preparada ya no está; no se cambió nada'; exit 0
        }
        $destino = Libre "$App.anterior"
        try { [IO.Directory]::Move($App, $destino); $Anterior = $destino } catch {
            if ($i -ge 30) {
                Log "No se pudo apartar la versión instalada: $($_.Exception.Message)"
                Fallo; [void](Abrir $App); exit 1
            }
            Pausa
        }
    }
    try {
        Mover $Nueva $App
        Mover $Lista $Registro
        foreach ($cosa in [IO.Directory]::GetFileSystemEntries($Anterior)) {
            $nombre = [IO.Path]::GetFileName($cosa)
            if ($nombre -in 'bin', 'etc', 'lib', 'share', 'herramientas') { continue }
            $sitio = Libre "$App\$nombre"
            Mover $cosa $sitio
            [void]$Pasados.Add(@($cosa, $sitio))
        }
        [IO.File]::WriteAllText($Sustituida, "$Anterior`n$Huella`n")
        $kicad = Abrir $App
    } catch {
        Log "Falló la sustitución: $($_.Exception.Message)"
        Volver; exit 1
    }
    if ($kicad -and $kicad.WaitForExit([int]($Vigilia * 1000)) -and $kicad.ExitCode -ne 0) {
        Log "La versión nueva se cerró con el error $($kicad.ExitCode)"
        Volver; exit 1
    }
    Quitar $Registro
    Log 'Versión nueva en marcha'
    if (Borrar $Anterior) { Quitar $Sustituida; Log 'Anterior borrada' }
} catch {
    Log "Error: $($_.Exception.Message)"
    exit 1
} finally { $cerrojo.Dispose() }
'''

HELPER_SH = r'''#!/bin/sh
# Sustituye KiCad AI por la versión ya preparada. Lo lanza kicad_ai/updater.py, que le deja
# el cerrojo en la entrada estándar: se suelta solo cuando esto termina.
APP=$1 NUEVA=$2 CARPETA=$3 CLAVE=$4 VERSION=$5 HUELLA=$6 VIGILIA=${7:-20} SONDEO=${8:-1} LIMITE=${9:-43200}
EXE=bin/kicad
LISTA=$CARPETA/lista-$CLAVE.json
REGISTRO=$CARPETA/nueva-$CLAVE.json
SUSTITUIDA=$CARPETA/anterior-$CLAVE.txt
CODIGO=$CARPETA/codigo-$CLAVE.$$
ahora() { date +%s; }
FIN=$(($(ahora) + LIMITE))

log() { printf '%s [%s] %s\n' "$(date +%Y-%m-%dT%H:%M:%S)" "$VERSION" "$1" >> "$CARPETA/ayudante.log"; }
dentro() { ls -l /proc/[0-9]*/exe 2>/dev/null | grep -qF -- "-> $APP/"; }
esperar() {
    while dentro; do
        [ "$(ahora)" -gt "$1" ] && return 1
        sleep "$SONDEO"
    done
}
existe() { [ -e "$1" ] || [ -L "$1" ]; }
libre() {
    r=$1 i=2
    while existe "$r"; do r=$1-$i i=$((i + 1)); done
    printf '%s' "$r"
}
# El código de salida va a un archivo: así se puede mirar sin quedarse esperando.
abrir() {
    ( cd "${HOME:-/}"; "$1/$EXE"; c=$?; [ -e "$CODIGO" ] && echo "$c" > "$CODIGO" ) </dev/null >/dev/null 2>&1 &
}
fallo() { printf '%s' "$VERSION" > "$CARPETA/fallo-$CLAVE.txt"; }

# Deja la versión anterior en su sitio y la abre. Recibe los pares «antes, ahora» de lo pasado.
volver() {
    fallo
    rm -f "$SUSTITUIDA" "$CODIGO"
    limpia=1
    if existe "$APP"; then
        esperar $(($(ahora) + 600))
        while [ $# -ge 2 ]; do
            mv -T -- "$2" "$1" || { limpia=0; log "No se pudo devolver $2"; }
            shift 2
        done
        mv -T -- "$APP" "$NUEVA"
    fi
    if ! existe "$APP" && mv -T -- "$ANTERIOR" "$APP"; then
        log 'Se volvió a la versión anterior'
        [ $limpia = 1 ] && [ -e "$REGISTRO" ] && rm -rf -- "$NUEVA" && rm -f "$REGISTRO"
        abrir "$APP"
    else
        log "No se pudo volver atrás. La versión anterior está en $ANTERIOR"
        abrir "$ANTERIOR"
    fi
    exit 1
}

log "Esperando a que se cierre $APP"
esperar "$FIN" || { log 'KiCad siguió abierto; no se cambió nada'; exit 0; }
[ -f "$LISTA" ] && [ -f "$NUEVA/$EXE" ] || { log 'La versión preparada ya no está; no se cambió nada'; exit 0; }
ANTERIOR=$(libre "$APP.anterior")
if ! mv -T -- "$APP" "$ANTERIOR"; then
    log 'No se pudo apartar la versión instalada'
    fallo; abrir "$APP"; exit 1
fi
set --
mv -T -- "$NUEVA" "$APP" || volver
mv -f -- "$LISTA" "$REGISTRO" || volver
for cosa in "$ANTERIOR"/* "$ANTERIOR"/.[!.]* "$ANTERIOR"/..?*; do
    existe "$cosa" || continue
    nombre=${cosa##*/}
    case $nombre in bin|etc|lib|share|herramientas) continue;; esac
    sitio=$(libre "$APP/$nombre")
    mv -T -- "$cosa" "$sitio" || volver "$@"
    set -- "$@" "$cosa" "$sitio"
done
printf '%s\n%s\n' "$ANTERIOR" "$HUELLA" > "$SUSTITUIDA"
: > "$CODIGO"
abrir "$APP"
hasta=$(($(ahora) + VIGILIA))
while [ "$(ahora)" -lt "$hasta" ] && [ ! -s "$CODIGO" ]; do sleep "$SONDEO"; done
codigo=$(cat "$CODIGO")
if [ "${codigo:-0}" != 0 ]; then
    log "La versión nueva se cerró con el error $codigo"
    volver "$@"
fi
rm -f "$CODIGO" "$REGISTRO"
log 'Versión nueva en marcha'
rm -rf -- "$ANTERIOR" && rm -f "$SUSTITUIDA" && log 'Anterior borrada'
'''
