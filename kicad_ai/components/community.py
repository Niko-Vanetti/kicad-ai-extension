"""Base comunitaria de componentes simulados.

- CommunityIndex: lee el índice público (index.json) y los registros, busca
  por número de parte y propone equivalentes. Solo lectura.
- ShareQueue: prepara la subida de un componente. Nada sale del equipo
  hasta que la persona decide en «Colocar símbolos», botón «Compartir modelos»: aprueba cada subida
  o, tras leer el aviso, deja activado compartir siempre las piezas de
  fabricante. Las herramientas del chat pueden pedir una subida, nunca
  aprobarla ni cambiar esa preferencia.
- SharePolicy: esa preferencia, guardada en ~/.kicad-ai/settings.json.
- offer_share: lo que pasa al crear un componente. Las piezas de fabricante
  se comparten por defecto; las propias (origin="propio") nunca salen.
- Backends de subida: GhCli (pull request con la sesión de GitHub que la
  persona ya tiene en este equipo: sale solo), GitHubBackend (lo mismo con un
  token), RelayBackend (el servicio de subidas de la base: no hace falta
  cuenta de GitHub), LinkBackend (sin sesión: un enlace a GitHub con el archivo ya
  escrito) y ExportBackend (guarda el archivo si no hay base configurada).

En la base cada pieza tiene su carpeta, Components/<PIEZA>, con su 3D/ y su Sim/. parts/<id>.json es
la ruta de antes: la base la mantiene igual y la sigue aceptando, y aquí se usa cuando no se sabe cuál
es la carpeta (sin red, o con un índice guardado de antes del cambio).

La base vive en el repositorio público DEFAULT_REPO; KICAD_AI_COMMUNITY_INDEX
y KICAD_AI_COMMUNITY_REPO la cambian (vacías la desactivan).
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .library import default_root, rank_equivalents, _norm_mpn
from .record import ComponentRecord, validate_record_dict

USER_AGENT = "kicad-ai-extension"
INDEX_FILE = "community-index.json"
SIMULATION = "Sim/simulacion.json"      # dentro de Components/<PIEZA>/
INDEX_S = 900           # cada cuánto se vuelve a leer lo que hay en la base
DEFAULT_REPO = "Niko-Vanetti/kicad-ai-components"
DEFAULT_INDEX = f"https://raw.githubusercontent.com/{DEFAULT_REPO}/main"


def _get_json(url: str, timeout: float = 15.0) -> Any:
    if url.startswith(("http://", "https://")):
        if not url.startswith("https://"):
            raise ValueError("La base comunitaria se lee solo por https")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (solo https)
            return json.loads(resp.read(5_000_000).decode("utf-8"))
    return json.loads(Path(url).read_text(encoding="utf-8"))


_FOLDER = re.compile(r"[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*")


def _folders(data: dict) -> list[dict]:
    """Las carpetas de Components/ que dice el índice; ninguna si es de antes del cambio."""
    found = data.get("components") if isinstance(data, dict) else None
    return [c for c in found if isinstance(c, dict) and _FOLDER.fullmatch(str(c.get("id") or ""))] \
        if isinstance(found, list) else []


class CommunityIndex:
    """index.json = {"schema": 1, "parts": [simulaciones], "components": [carpetas]}.

    base: carpeta o dirección https de la base (la que contiene index.json). Un registro vive en
    <base>/Components/<PIEZA>/Sim/simulacion.json, con copia en <base>/parts/<id>.json.
    """

    def __init__(self, base: str | None = None, cache_dir: Path | None = None):
        if base is None:
            base = os.environ.get("KICAD_AI_COMMUNITY_INDEX", DEFAULT_INDEX)
        self.base = base.rstrip("/")
        self.cache = (cache_dir or default_root().parent) / INDEX_FILE
        self._entries: list[dict] | None = None
        self._components: list[dict] = []
        self._read_at = 0.0

    @property
    def configured(self) -> bool:
        return bool(self.base)

    def entries(self, refresh: bool = False) -> list[dict]:
        if self._entries is not None and not refresh and time.monotonic() - self._read_at < INDEX_S:
            return self._entries
        if not self.configured:
            self._entries = []
            return self._entries
        try:
            data = _get_json(f"{self.base}/index.json")
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(json.dumps(data), encoding="utf-8")
        except (OSError, urllib.error.URLError, ValueError, json.JSONDecodeError):
            if not self.cache.exists():
                raise
            data = json.loads(self.cache.read_text(encoding="utf-8"))  # sin red: la copia local
        self._entries, self._read_at = list(data.get("parts", [])), time.monotonic()
        self._components = _folders(data)
        return self._entries

    def components(self) -> list[dict]:
        """Una entrada por carpeta: `id` es su nombre en Components/, `files` lo que lleva dentro
        («3D/modelo.glb», «Sim/datos.json») y `simulation`, el id de su registro si tiene."""
        self.entries()
        return self._components

    def find_mpn(self, mpn: str) -> list[dict]:
        want = _norm_mpn(mpn)
        return [e for e in self.entries()
                if _norm_mpn(e["mpn"]) == want
                or any(_norm_mpn(a) == want for a in e.get("aliases", []))]

    def equivalents(self, family: str, specs: dict, limit: int = 5,
                    polarity: str | None = None) -> list[dict]:
        return rank_equivalents(family, specs, self.entries(), limit, polarity)

    def fetch(self, rec_id: str) -> ComponentRecord:
        if not re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+/[a-z0-9-]+", rec_id):
            raise ValueError(f"id no válido: {rec_id}")
        try:
            home = next((c["id"] for c in self.components() if c.get("simulation") == rec_id), None)
        except (OSError, ValueError):       # sin índice: queda la ruta de antes
            home = None
        if home:
            try:
                rec = ComponentRecord.from_dict(_get_json(f"{self.base}/Components/{home}/{SIMULATION}"))
                if rec.id == rec_id:
                    return rec
            except (OSError, ValueError):   # la carpeta cambió de nombre después de leer el índice
                pass
        return ComponentRecord.from_dict(_get_json(f"{self.base}/parts/{rec_id}.json"))


# ------------------------------------------------------------- subidas ----

_PRIVATE = [
    (re.compile(r"[A-Za-z]:\\|/home/|/Users/|~/"), "una ruta de tu equipo"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "una dirección de correo"),
    (re.compile(r"(?i)(api[_-]?key|token|secret|password|sk-[a-z0-9]{8,})"),
     "algo que parece una clave"),
]


def privacy_problems(rec: ComponentRecord) -> list[str]:
    """Lo que no debe salir del equipo dentro de un registro."""
    text = rec.to_json()
    return [f"el registro contiene {what}" for rx, what in _PRIVATE if rx.search(text)]


def folder_name(mpn: str) -> str:
    """La carpeta de una pieza en la base: su número de parte, como lo escribe el fabricante. Es la misma
    regla que `clean` en tools/carpetas.py de la base, que rechaza cualquier otro nombre."""
    text = unicodedata.normalize("NFKD", mpn).encode("ascii", "ignore").decode()
    return re.sub(r"[.-]*-[.-]*", "-", re.sub(r"[^A-Za-z0-9.]+", "-", text)).strip("-.")[:80].rstrip("-.")


def repo_path(rec: ComponentRecord) -> str:
    """Dónde va en la base. Lo dice el último índice que se leyó. Si no lo aclara (no hay, es de antes
    de las carpetas, u otra pieza ya usa ese nombre), parts/<id>.json: la base lo pone en su sitio."""
    try:
        data = json.loads((default_root().parent / INDEX_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    there, name = _folders(data), folder_name(rec.mpn)
    home = next((c["id"] for c in there if c.get("simulation") == rec.id), None)
    if home is None and there and _FOLDER.fullmatch(name) and name.lower() not in {c["id"].lower() for c in there}:
        home = name
    return f"Components/{home}/{SIMULATION}" if home else f"parts/{rec.id}.json"


@dataclass
class ShareRequest:
    id: str
    record: ComponentRecord
    created: float
    status: str = "waiting_for_user"     # waiting_for_user | approved | ready | rejected | sent | failed
    result: dict = field(default_factory=dict)

    def summary(self) -> dict:
        r = self.record
        return {
            "request_id": self.id, "status": self.status, "record_id": r.id,
            "path_in_database": repo_path(r),
            "what_is_sent": ["el archivo JSON del componente, tal como se muestra",
                             "tu usuario de GitHub, como autor del pull request"],
            "what_is_not_sent": ["tu proyecto, esquemático o PCB", "el PDF del datasheet",
                                 "tus claves de API ni rutas de tu equipo"],
            "validated": bool(r.validation.get("passed")),
            "content": r.to_dict(), "result": self.result,
        }


class TryLater(RuntimeError):
    """No hay red o el servicio está ocupado: la subida se queda esperando y sale sola más tarde."""


class ShareBackend:
    name = "base"
    by_link = False      # True: nada sale hasta que la persona lo propone en GitHub

    def submit(self, rec: ComponentRecord) -> dict:
        raise NotImplementedError


class ExportBackend(ShareBackend):
    """Guarda el registro en una carpeta para subirlo a mano."""

    name = "export"

    def __init__(self, folder: Path | None = None):
        self.folder = folder or default_root().parent / "para-subir"

    def submit(self, rec: ComponentRecord) -> dict:
        path = self.folder / repo_path(rec)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rec.to_json(), encoding="utf-8")
        return {"saved": str(path),
                "next": "Súbelo a la base comunitaria con un pull request en la carpeta "
                        + repo_path(rec).rsplit("/", 1)[0]}


MAX_LINK = 4300     # GitHub responde con un error a partir de unos 4.500 caracteres


def upload_text(rec: ComponentRecord) -> str:
    """El registro tal como se propone: una sección por línea, para que quepa en
    un enlace, y sin el detalle de la simulación, que GitHub repite al revisarlo."""
    data = rec.to_dict()
    data["validation"] = {k: v for k, v in rec.validation.items()
                          if k in ("simulator", "passed", "date")}
    rows = (f"{json.dumps(k)}: " + json.dumps(v, ensure_ascii=False, separators=(",", ":"))
            for k, v in data.items())
    return "{\n" + ",\n".join(rows) + "\n}\n"


class RelayBackend(ShareBackend):
    """El servicio de subidas de la base: abre el pull request con su propia clave, así que la
    persona no necesita cuenta de GitHub. Solo recibe el archivo de la pieza."""

    name = "servicio"

    def __init__(self, url: str, opener: Callable | None = None):
        if not url.startswith("https://"):
            raise ValueError("El servicio de subidas se usa solo por https")
        self.url = url.rstrip("/")
        self._open = opener or (lambda req: urllib.request.urlopen(req, timeout=60))  # noqa: S310

    def submit(self, rec: ComponentRecord) -> dict:
        return self.send({repo_path(rec): rec.to_json().encode()})

    def send(self, files: dict[str, bytes]) -> dict:
        body = json.dumps({"files": {k: base64.b64encode(v).decode() for k, v in files.items()}})
        req = urllib.request.Request(f"{self.url}/v1/piezas", method="POST", data=body.encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
        try:
            with self._open(req) as resp:
                return json.loads(resp.read(100_000))
        except urllib.error.HTTPError as err:
            try:
                why = str(json.loads(err.read(10_000)).get("error") or "")
            except (ValueError, AttributeError, OSError):
                why = ""
            if err.code == 429 or err.code >= 500:
                raise TryLater(why or f"el servicio respondió {err.code}") from err
            raise ValueError(why or f"el servicio respondió {err.code}") from err
        except (OSError, ValueError) as err:
            raise TryLater("no hay conexión con la base") from err


class _Service:
    """Dónde está el servicio de subidas. Lo dice `servicio.json` de la base, así que cambiarlo de
    sitio no exige una versión nueva del programa."""

    def __init__(self):
        self._known: tuple[float, str, str] | None = None

    def url(self) -> str:
        if (fixed := os.environ.get("KICAD_AI_UPLOAD_URL")) is not None:
            return fixed
        base = os.environ.get("KICAD_AI_COMMUNITY_INDEX", DEFAULT_INDEX).rstrip("/")
        if not base:
            return ""
        now = time.monotonic()
        if self._known and self._known[1] == base and now < self._known[0]:
            return self._known[2]
        saved = default_root().parent / "servicio.json"
        try:
            data, wait = _get_json(f"{base}/servicio.json", 5), 3600
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_text(json.dumps(data), encoding="utf-8")
        except (OSError, ValueError):       # sin red: el último que se supo
            wait = 300
            try:
                data = json.loads(saved.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        url = str(data.get("subidas") or "") if isinstance(data, dict) else ""
        self._known = (now + wait, base, url if url.startswith("https://") else "")
        return self._known[2]


SERVICE = _Service()


class LinkBackend(ShareBackend):
    """La página de GitHub con el modelo ya escrito. La persona lo revisa y lo
    propone con su propia cuenta: aquí no se usa ningún token."""

    name = "link"
    by_link = True

    def __init__(self, repo: str = DEFAULT_REPO):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError("repo debe ser propietario/nombre")
        self.repo = repo

    def submit(self, rec: ComponentRecord) -> dict:
        folder, name = repo_path(rec).rsplit("/", 1)
        page = f"https://github.com/{self.repo}/new/main/{folder}?"
        text = upload_text(rec)
        url = page + urllib.parse.urlencode({"filename": name, "value": text}, safe=":,/@")
        if len(url) <= MAX_LINK:
            return {"publish": url}
        # No cabe en un enlace: la ventana lo copia y la persona lo pega.
        return {"publish": page + urllib.parse.urlencode({"filename": name}), "paste": text}


class GitHubBackend(ShareBackend):
    """Fork de la base + rama + archivo + pull request, con el token de la
    persona (permiso de escritura en sus propios repos). No guarda el token."""

    name = "github"
    API = "https://api.github.com"

    def __init__(self, repo: str, token: str,
                 opener: Callable[[urllib.request.Request], Any] | None = None):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError("repo debe ser propietario/nombre")
        self.repo, self.token = repo, token
        self._open = opener or (lambda req: urllib.request.urlopen(req, timeout=30))  # noqa: S310

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            self.API + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "User-Agent": USER_AGENT,
                     "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28"})
        with self._open(req) as resp:
            raw = resp.read()
        return json.loads(raw) if raw else {}

    def submit(self, rec: ComponentRecord) -> dict:
        upstream = self._call("GET", f"/repos/{self.repo}")
        default = upstream["default_branch"]
        if (upstream.get("permissions") or {}).get("push"):
            fork_name = self.repo           # quien mantiene la base no necesita una copia
        else:
            fork_name = self._call("POST", f"/repos/{self.repo}/forks",
                                   {"default_branch_only": True})["full_name"]
        for _ in range(10):  # el fork tarda unos segundos en existir
            try:
                ref = self._call("GET", f"/repos/{fork_name}/git/ref/heads/{default}")
                break
            except urllib.error.HTTPError:
                time.sleep(2)
        else:
            raise RuntimeError("El fork no estuvo listo a tiempo")
        branch = f"componente/{rec.id.replace('/', '-')}-{secrets.token_hex(3)}"
        self._call("POST", f"/repos/{fork_name}/git/refs",
                   {"ref": f"refs/heads/{branch}", "sha": ref["object"]["sha"]})
        body = {"message": f"Añade {rec.manufacturer} {rec.mpn} ({rec.family})",
                "content": base64.b64encode(rec.to_json().encode()).decode(), "branch": branch}
        where = f"/repos/{fork_name}/contents/{repo_path(rec)}"
        try:                                # si la pieza ya estaba, esto es una versión nueva
            body["sha"] = self._call("GET", f"{where}?ref={branch}")["sha"]
            body["message"] = body["message"].replace("Añade", "Actualiza")
        except (urllib.error.HTTPError, KeyError):
            pass
        self._call("PUT", where, body)
        owner = fork_name.split("/")[0]
        pr = self._call("POST", f"/repos/{self.repo}/pulls", {
            "title": f"[{rec.family}] {rec.manufacturer} {rec.mpn}",
            "head": f"{owner}:{branch}", "base": default,
            "body": _pr_body(rec)})
        return {"pull_request": pr.get("html_url")}


class GhCli(GitHubBackend):
    """Lo mismo con el programa oficial de GitHub (gh) y la sesión que la persona ya abrió en
    él. La clave se queda en gh: aquí ni se lee."""

    name = "gh"
    _ready: tuple[float, bool] | None = None
    _keeps: dict[str, bool] = {}

    def __init__(self, repo: str, run: Callable | None = None):
        super().__init__(repo, "")
        self._run = run or self._gh

    @staticmethod
    def _gh(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
        exe = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
        return subprocess.run([exe, *args], input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=60,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    @classmethod
    def signed_in(cls) -> bool:
        """Se pregunta cada diez minutos como mucho."""
        if cls._ready is None or time.monotonic() - cls._ready[0] > 600:
            try:
                ok = cls._gh(["auth", "status", "--hostname", "github.com"]).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
            cls._ready = (time.monotonic(), ok)
        return cls._ready[1]

    @classmethod
    def maintains(cls, repo: str) -> bool:
        """Si esa sesión puede escribir en la base: lo suyo entra sin pasar por el servicio."""
        if repo not in cls._keeps:
            try:
                done = cls._gh(["api", f"repos/{repo}", "--jq", ".permissions.push"])
            except (OSError, subprocess.SubprocessError):
                return False
            if done.returncode:
                return False
            cls._keeps[repo] = done.stdout.strip() == "true"
        return cls._keeps[repo]

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        args = ["api", "--method", method, path.lstrip("/")]
        done = self._run(args + (["--input", "-"] if body is not None else []),
                         json.dumps(body) if body is not None else None)
        if done.returncode:
            found = re.search(r"HTTP (\d{3})", done.stderr or "")
            raise urllib.error.HTTPError(path, int(found[1]) if found else 500,
                                         (done.stderr or "").strip()[:300], None, None)
        return json.loads(done.stdout) if done.stdout.strip() else {}


def _pr_body(rec: ComponentRecord) -> str:
    v = rec.validation
    lines = [f"Componente `{rec.id}` v{rec.version}, creado con KiCad AI desde su datasheet.",
             "", f"- Familia: {rec.family}", f"- Simulador: {v.get('simulator')}",
             f"- Comprobaciones: {'todas pasan' if v.get('passed') else 'alguna falla'}"]
    if rec.derived_from:
        lines.append(f"- Deriva de `{rec.derived_from['id']}`; cambia: "
                     + ", ".join(rec.derived_from.get("changed", [])))
    if rec.model.get("estimates"):
        lines.append("- Valores estimados: " + "; ".join(rec.model["estimates"]))
    lines += ["", "Datasheet: " + (rec.datasheet.get("url") or "sin enlace")]
    return "\n".join(lines)


OPEN = ("waiting_for_user", "ready", "retry")      # lo que todavía puede salir


class ShareQueue:
    """Las subidas. Con `store` (una carpeta, o quien la dé) sobreviven al cierre del programa y las
    ven todas sus ventanas: lo que no pudo salir sin red sale otro día."""

    def __init__(self, store: Path | Callable[[], Path] | None = None):
        self._lock = threading.RLock()
        self._items: dict[str, ShareRequest] = {}
        self._store = store

    def _folder(self) -> Path | None:
        return self._store() if callable(self._store) else self._store

    def _load(self) -> None:
        folder = self._folder()
        if folder is None:
            return
        found = {}
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
                found[d["id"]] = ShareRequest(d["id"], ComponentRecord.from_dict(d["record"]), d["created"],
                                              d["status"], d["result"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
        self._items = found

    def _keep(self, req: ShareRequest) -> None:
        folder = self._folder()
        if folder is None:
            return
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{req.record.id.replace('/', '--')}.json"
        part = path.with_suffix(f".{os.getpid()}.parte")
        part.write_text(json.dumps({"id": req.id, "created": req.created, "status": req.status, "result": req.result,
                                    "record": req.record.to_dict()}, ensure_ascii=False), encoding="utf-8")
        part.replace(path)

    def knows(self, rec: ComponentRecord) -> bool:
        """Si esta versión ya se envió, se descartó o está esperando."""
        with self._lock:
            self._load()
            return any(r.record.id == rec.id and r.record.version == rec.version for r in self._items.values())

    def request(self, rec: ComponentRecord) -> ShareRequest:
        if rec.origin == "propio":
            raise ValueError("Es una pieza propia: se queda en tu equipo y no se comparte")
        errors = validate_record_dict(rec.to_dict()) + privacy_problems(rec)
        if not str(rec.datasheet.get("url", "")).startswith("https://"):
            errors.append("falta el enlace público (https) del datasheet")
        if not rec.validation.get("passed"):
            errors.append("el modelo no pasó sus comprobaciones en ngspice")
        if errors:
            raise ValueError("No se puede compartir: " + "; ".join(errors))
        req = ShareRequest(secrets.token_urlsafe(9), rec, time.time())
        with self._lock:
            self._load()
            # Una corrección sustituye a la versión que todavía no se propuso.
            for old in [r.id for r in self._items.values() if r.record.id == rec.id
                        and (r.status in OPEN or self._folder())]:
                del self._items[old]
            self._items[req.id] = req
            self._keep(req)
        return req

    def pending(self) -> list[dict]:
        """Lo que se enseña: todo lo que está por salir y lo que acabó en la última semana."""
        with self._lock:
            self._load()
            return [r.summary() for r in self._items.values()
                    if r.status in OPEN or time.time() - r.created < 7 * 86400]

    def decide(self, request_id: str, approve: bool, backend: ShareBackend | None) -> dict:
        """Lo llaman la ventana de la extensión, cuando la persona pulsa Subir o
        Descartar, y la sincronización, si eligió compartir siempre."""
        with self._lock:
            self._load()
            req = self._items.get(request_id)
            if req is None or not (req.status in ("waiting_for_user", "retry")
                                   or (req.status == "ready" and not approve)):
                raise KeyError("Esa subida ya no está pendiente")
            # Mientras sale, en el disco sigue por enviar: si el programa se cierra, no se pierde.
            if not approve:
                req.status = "rejected"
                self._keep(req)
            else:
                req.status = "retry"
                self._keep(req)
                req.status = "approved"
        if not approve:
            return req.summary()
        if backend is None:
            backend = ExportBackend()
        try:
            req.result = backend.submit(req.record)
            req.status = "ready" if backend.by_link else "sent"
        except TryLater as exc:
            req.status, req.result = "retry", {"error": str(exc)}
        except Exception as exc:  # el fallo se muestra en la ventana
            req.status, req.result = "failed", {"error": f"{type(exc).__name__}: {exc}"}
        with self._lock:
            self._keep(req)
        return req.summary()


class SharePolicy:
    """Qué hacer con las piezas de fabricante: "auto" (compartir siempre) o
    "ask" (preguntar cada vez). None: la persona aún no ha visto el aviso, y
    hasta entonces todo espera en «Colocar símbolos», botón «Compartir modelos». Solo la ventana la
    cambia (ruta /api/components/settings)."""

    VALUES = ("auto", "ask")

    def __init__(self, path: Path | None = None):
        self.path = path or default_root().parent / "settings.json"

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def get(self) -> str | None:
        value = self._load().get("share_public_parts")
        return value if value in self.VALUES else None

    def set(self, value: str) -> None:
        if value not in self.VALUES:
            raise ValueError("share_public_parts debe ser auto o ask")
        data = self._load()
        data["share_public_parts"] = value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def offer_share(rec: ComponentRecord, queue: ShareQueue, policy: SharePolicy,
                backend_factory: Callable[[], ShareBackend] | None = None) -> dict:
    """Se llama al crear un componente. Devuelve qué pasó, para contárselo a
    la persona."""
    if rec.origin == "propio":
        return {"shared": False, "status": "private",
                "tell_user": "Es una pieza propia: se queda solo en tu equipo."}
    try:
        req = queue.request(rec)
    except ValueError as exc:
        return {"shared": False, "status": "not_shareable", "reason": str(exc)}
    backend = (backend_factory or backend_from_env)()
    if backend.by_link:
        result = queue.decide(req.id, True, backend)
        return {"shared": False, "status": result["status"], "request_id": req.id,
                "tell_user": "El modelo ya funciona en este equipo. Si quieres que lo tengan los "
                             "demás, en «Colocar símbolos», botón «Compartir modelos», pulsa "
                             "«Abrir en GitHub»: sale ya escrito y solo hay que proponerlo. "
                             "Hasta entonces no se envía nada."}
    mode = policy.get()
    if mode == "auto":
        result = queue.decide(req.id, True, backend)
        if result["status"] == "retry":
            return {"shared": False, "status": "retry", "request_id": req.id,
                    "tell_user": "El modelo ya funciona en este equipo. Ahora no pude subirlo a la base "
                                 f"compartida ({result['result']['error']}); sale solo más tarde."}
        return {"shared": result["status"] == "sent", "status": result["status"],
                "request_id": req.id, "result": result["result"],
                "tell_user": "Como es una pieza de fabricante, la compartí con la base "
                             "comunitaria, como tienes configurado. Lo ves en la ventana "
                             "Componentes."}
    return {"shared": False, "status": "waiting_for_user", "request_id": req.id,
            "tell_user": ("La subida a la base comunitaria espera en la ventana "
                          "Componentes. " + ("Allí verás el aviso de cómo se comparten "
                          "las piezas de fabricante." if mode is None else
                          "Ahí ves qué se envía y la apruebas."))}


def backend_from_env() -> ShareBackend:
    repo = os.environ.get("KICAD_AI_COMMUNITY_REPO", DEFAULT_REPO)
    token = os.environ.get("KICAD_AI_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if repo and token:
        return GitHubBackend(repo, token)
    if repo and (url := SERVICE.url()):
        if os.environ.get("KICAD_AI_GH", "1") != "0" and GhCli.signed_in() and GhCli.maintains(repo):
            return GhCli(repo)
        return RelayBackend(url)
    if repo and os.environ.get("KICAD_AI_GH", "1") != "0" and GhCli.signed_in():
        return GhCli(repo)
    return LinkBackend(repo) if repo else ExportBackend()
