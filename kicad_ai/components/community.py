"""Base comunitaria de componentes simulados.

- CommunityIndex: lee el índice público (index.json) y los registros, busca
  por número de parte y propone equivalentes. Solo lectura.
- ShareQueue: prepara la subida de un componente y la deja esperando. Nada
  sale del equipo hasta que la persona lo aprueba en la ventana de la
  extensión (ruta /api/components/shares del servidor local). Las
  herramientas del chat pueden pedir una subida, nunca aprobarla.
- Backends de subida: ExportBackend (guarda el archivo para subirlo a mano)
  y GitHubBackend (fork + rama + pull request con el token de la persona).

Mientras Niko no decida dónde vive la base, la extensión no trae ninguna
dirección por defecto: se configura con KICAD_AI_COMMUNITY_INDEX y
KICAD_AI_COMMUNITY_REPO.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .library import default_root, rank_equivalents, _norm_mpn
from .record import ComponentRecord, validate_record_dict

USER_AGENT = "kicad-ai-extension"


def _get_json(url: str, timeout: float = 15.0) -> Any:
    if url.startswith(("http://", "https://")):
        if not url.startswith("https://"):
            raise ValueError("La base comunitaria se lee solo por https")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (solo https)
            return json.loads(resp.read(5_000_000).decode("utf-8"))
    return json.loads(Path(url).read_text(encoding="utf-8"))


class CommunityIndex:
    """index.json = {"schema": 1, "generated": "...", "parts": [entradas]}.

    base: carpeta o dirección https de la base (la que contiene index.json y
    parts/). Un registro vive en <base>/parts/<familia>/<fabricante>/<mpn>.json.
    """

    def __init__(self, base: str | None = None, cache_dir: Path | None = None):
        self.base = (base or os.environ.get("KICAD_AI_COMMUNITY_INDEX") or "").rstrip("/")
        self.cache = (cache_dir or default_root().parent) / "community-index.json"
        self._entries: list[dict] | None = None

    @property
    def configured(self) -> bool:
        return bool(self.base)

    def entries(self, refresh: bool = False) -> list[dict]:
        if self._entries is not None and not refresh:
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
        self._entries = list(data.get("parts", []))
        return self._entries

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
        data = _get_json(f"{self.base}/parts/{rec_id}.json")
        return ComponentRecord.from_dict(data)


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


def repo_path(rec: ComponentRecord) -> str:
    return f"parts/{rec.id}.json"


@dataclass
class ShareRequest:
    id: str
    record: ComponentRecord
    created: float
    status: str = "waiting_for_user"     # waiting_for_user | approved | rejected | sent | failed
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


class ShareBackend:
    name = "base"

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
        fork = self._call("POST", f"/repos/{self.repo}/forks", {"default_branch_only": True})
        fork_name = fork["full_name"]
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
        self._call("PUT", f"/repos/{fork_name}/contents/{repo_path(rec)}", {
            "message": f"Añade {rec.manufacturer} {rec.mpn} ({rec.family})",
            "content": base64.b64encode(rec.to_json().encode()).decode(),
            "branch": branch})
        owner = fork_name.split("/")[0]
        pr = self._call("POST", f"/repos/{self.repo}/pulls", {
            "title": f"[{rec.family}] {rec.manufacturer} {rec.mpn}",
            "head": f"{owner}:{branch}", "base": default,
            "body": _pr_body(rec)})
        return {"pull_request": pr.get("html_url")}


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


class ShareQueue:
    def __init__(self):
        self._lock = threading.Lock()
        self._items: dict[str, ShareRequest] = {}

    def request(self, rec: ComponentRecord) -> ShareRequest:
        errors = validate_record_dict(rec.to_dict()) + privacy_problems(rec)
        if not rec.validation.get("passed"):
            errors.append("el modelo no pasó sus comprobaciones en ngspice")
        if errors:
            raise ValueError("No se puede compartir: " + "; ".join(errors))
        req = ShareRequest(secrets.token_urlsafe(9), rec, time.time())
        with self._lock:
            self._items[req.id] = req
        return req

    def pending(self) -> list[dict]:
        with self._lock:
            return [r.summary() for r in self._items.values()]

    def decide(self, request_id: str, approve: bool, backend: ShareBackend | None) -> dict:
        """Solo lo llama la ventana de la extensión cuando la persona pulsa
        Subir o Descartar."""
        with self._lock:
            req = self._items.get(request_id)
            if req is None or req.status != "waiting_for_user":
                raise KeyError("Esa subida ya no está pendiente")
            req.status = "approved" if approve else "rejected"
        if not approve:
            return req.summary()
        if backend is None:
            backend = ExportBackend()
        try:
            req.result = backend.submit(req.record)
            req.status = "sent"
        except Exception as exc:  # el fallo se muestra en la ventana
            req.status, req.result = "failed", {"error": f"{type(exc).__name__}: {exc}"}
        return req.summary()


def backend_from_env() -> ShareBackend:
    repo = os.environ.get("KICAD_AI_COMMUNITY_REPO")
    token = os.environ.get("KICAD_AI_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if repo and token:
        return GitHubBackend(repo, token)
    return ExportBackend()
