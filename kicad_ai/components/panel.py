"""Lo que muestra la ventana de colocar símbolos de KiCad AI.

Busca en las bibliotecas que el usuario ya tiene (ver catalog.py), dice cómo
se simula cada pieza, lo que cuesta en la tienda y lleva la cola de subidas a la base
comunitaria. La pieza que se coloca en el esquema es siempre la de su
biblioteca de origen.
"""

from __future__ import annotations

import re
import threading
import time
import urllib.error
from pathlib import Path

from .catalog import SymbolCatalog, SymbolEntry
from .library import LocalLibrary, _norm_mpn

_catalogs: dict[str, SymbolCatalog] = {}
_lock = threading.Lock()

# Lo que se manda de cada resultado: lo justo para la lista y la ficha.
_HIT_FIELDS = ("lib_id", "lib", "name", "value", "description", "keywords", "footprint",
               "fp_filters", "datasheet", "source")

# La base comunitaria se lee una vez; si falla, no se reintenta en cada clic.
_community = None
_community_failed: tuple[float, str] | None = None
RETRY_COMMUNITY_S = 300


def catalog(project_dir: str | None, refresh: bool = False,
            factory=SymbolCatalog) -> SymbolCatalog:
    """Un catálogo por proyecto, cargado una sola vez (la caché en disco hace
    que la primera carga también sea rápida después del primer uso)."""
    key = str(Path(project_dir).resolve()) if project_dir else ""
    with _lock:
        cat = _catalogs.get(key)
        if cat is None or refresh:
            cat = factory(project_dir=Path(project_dir) if project_dir else None).load()
            _catalogs[key] = cat
        return cat


def warm() -> None:
    """Deja leído el índice de bibliotecas antes de la primera búsqueda."""
    try:
        catalog(None)
    except Exception:  # la búsqueda real dirá qué pasa
        pass


def _ai_models(library: LocalLibrary) -> dict[str, list[dict]]:
    """Modelos de simulación que la IA ya creó, por número de pieza."""
    by_mpn: dict[str, list[dict]] = {}
    for entry in library.entries():
        for mpn in (entry.get("mpn", ""), *entry.get("aliases", [])):
            if mpn:
                by_mpn.setdefault(_norm_mpn(mpn), []).append(entry)
    return by_mpn


def sim_status(entry: SymbolEntry, ai_models: dict[str, list[dict]]) -> str:
    """"simbolo" si el símbolo trae su modelo, "ia" si hay uno creado desde el
    datasheet para esa pieza, "" si todavía no se puede simular."""
    if entry.sim_device or entry.sim_library:
        return "simbolo"
    for name in (entry.value, entry.name):
        if name and _norm_mpn(name) in ai_models:
            return "ia"
    return ""


def search(query: str, project_dir: str | None = None, limit: int = 60,
           include_power: bool = False, library: LocalLibrary | None = None,
           cat: SymbolCatalog | None = None) -> dict:
    cat = cat or catalog(project_dir)
    every = cat.search(query, limit=None, include_power=include_power)
    hits = every[:limit]
    models = _ai_models(library or LocalLibrary())
    out = []
    for hit in hits:
        d = hit.to_dict()
        item = {k: d.get(k, "") for k in _HIT_FIELDS}
        item["sim"] = sim_status(hit.entry, models)
        out.append(item)
    return {"query": query, "hits": out, "total": len(every), "symbols": len(cat.entries),
            "libraries": len(cat.sources)}


def detail(lib_id: str, project_dir: str | None = None,
           library: LocalLibrary | None = None, community=None,
           cat: SymbolCatalog | None = None) -> dict:
    cat = cat or catalog(project_dir)
    hit = cat.get(lib_id)
    if hit is None:
        raise ValueError(f"No encuentro {lib_id} en tus bibliotecas")
    entry = hit.entry
    models = _ai_models(library or LocalLibrary())
    out = hit.to_dict()
    out["sim"] = sim_status(entry, models)
    found: list[dict] = []
    for name in (entry.value, entry.name):
        for m in models.get(_norm_mpn(name), []) if name else []:
            if m not in found:
                found.append(m)
    out["ai_models"] = found
    out["community"], out["community_error"] = [], ""
    try:
        parts = _community_parts(community, (entry.value, entry.name))
        out["community"] = parts
    except Exception as exc:  # sin conexión: la ficha se muestra igual
        out["community_error"] = _community_message(exc)
    return out


# Símbolos que no son una pieza concreta: no tienen un precio.
_GENERIC = re.compile(r"(Connector|Device|Switch|Jumper|Mechanical|Graphic|power|Simulation|Motor$)")


def offer(lib_id: str, source=None) -> dict:
    """La más barata con stock de las que se llaman como el símbolo. Vacío si no es una pieza concreta o no está."""
    lib, _, name = lib_id.partition(":")
    base = _norm_mpn(name.split("_")[0].rstrip("x"))
    if _GENERIC.match(lib) or len(base) < 4 or not re.search(r"\d", base):
        return {}
    if source is None:
        from ..fab.service import stock_source
        source = stock_source()
    find = getattr(source, "find", source.search)
    same = [p for p in find(name.split("_")[0].rstrip("x")) if _norm_mpn(p.mfr).startswith(base)]
    if not same:
        return {}
    best = min(same, key=lambda p: (not p.stock, p.unit_price(1) is None, p.unit_price(1) or 0))
    price = best.unit_price(1)
    return {"lcsc": best.lcsc, "mfr": best.mfr, "package": best.package, "stock": best.stock or 0,
            "price": "" if price is None else f"{price:.{2 if price >= 1 else 3}f} USD".replace(".", ",")}


def _community_parts(community, names) -> list[dict]:
    global _community, _community_failed
    if community is None:
        if _community_failed and time.monotonic() - _community_failed[0] < RETRY_COMMUNITY_S:
            raise RuntimeError(_community_failed[1])
        if _community is None:
            from .community import CommunityIndex
            _community = CommunityIndex()
        community = _community
    if not community.configured:
        return []
    found, seen = [], set()
    try:
        for name in names:
            for m in community.find_mpn(name) if name else []:
                if m.get("id") not in seen:
                    seen.add(m.get("id"))
                    found.append(m)
    except Exception as exc:
        if community is _community:
            _community_failed = (time.monotonic(), _community_message(exc))
        raise
    if community is _community:
        _community_failed = None
    return found


def _community_message(exc: BaseException) -> str:
    if isinstance(exc, RuntimeError) and str(exc).startswith("La base comunitaria"):
        return str(exc)
    if isinstance(exc, urllib.error.HTTPError) and exc.code == 404:
        return "La base comunitaria todavía no tiene su índice publicado"
    return "La base comunitaria no responde ahora; se vuelve a intentar en unos minutos"


def shares(queue=None, policy=None, backend_factory=None) -> dict:
    from .agent_tools import SHARE_POLICY, SHARE_QUEUE
    from .community import backend_from_env
    queue = queue or SHARE_QUEUE
    policy = policy or SHARE_POLICY
    items = []
    for s in queue.pending():
        rec = s.get("content", {})
        items.append({
            "request_id": s["request_id"], "status": s["status"],
            "record_id": s["record_id"], "path_in_database": s["path_in_database"],
            "title": " ".join(x for x in (rec.get("manufacturer"), rec.get("mpn")) if x),
            "family": rec.get("family", ""),
            "what_is_sent": s["what_is_sent"], "what_is_not_sent": s["what_is_not_sent"],
            "validated": s["validated"], "result": s.get("result"),
        })
        items[-1].update(_share_outcome(s["status"], s.get("result") or {}))
    return {"shares": items, "policy": policy.get(),
            "by_link": (backend_factory or backend_from_env)().by_link}


def _short_folder(saved) -> str:
    """La carpeta «para-subir», escrita corta: la ruta entera no cabe en la columna."""
    path = Path(saved)
    for parent in path.parents:
        if parent.name == "para-subir":
            path = parent
            break
    try:
        return "~/" + path.relative_to(Path.home()).as_posix()
    except ValueError:
        return path.as_posix()


def _share_outcome(status: str, result: dict) -> dict:
    """Lo que la fila y su nota dicen de verdad: un enlace preparado o un archivo
    guardado en el equipo no es «subido»."""
    if status == "ready":
        paste = result.get("paste", "")
        return {"state": "ready", "publish": result["publish"], "paste": paste,
                "note": ("El modelo es largo: se copia solo y lo pegas en la página. "
                         if paste else "Se abre con el modelo ya escrito. ")
                        + "Entra con tu cuenta y pulsa «Commit changes» y «Propose changes»."}
    if status == "sent" and result.get("pull_request"):
        return {"state": "sent", "note": "Quedó propuesta en la base comunitaria. Allí se vuelve a "
                                         "comprobar antes de que la reciban los demás."}
    if status == "sent" and result.get("status") == "present":
        return {"state": "sent", "note": "La base comunitaria ya la tenía."}
    if status == "retry":
        return {"state": "retry", "note": "Sale sola más tarde: " + str(result.get("error", ""))}
    if status == "sent" and result.get("saved"):
        return {"state": "saved", "saved": str(result["saved"]),
                "note": "No hay una base comunitaria configurada, así que lo guardé en "
                        + _short_folder(result["saved"]) + " para subirlo a mano."}
    if status == "failed":
        return {"state": "failed", "note": "No se pudo subir: " + str(result.get("error", ""))}
    return {"state": status, "note": ""}


def decide(request_id: str, approve: bool, queue=None, backend_factory=None) -> dict:
    """Solo lo llama el panel cuando la persona pulsa Subir o Descartar."""
    from .agent_tools import SHARE_QUEUE
    from .community import backend_from_env
    queue = queue or SHARE_QUEUE
    backend = (backend_factory or backend_from_env)() if approve else None
    try:
        return queue.decide(request_id, approve, backend)
    except KeyError as exc:
        raise ValueError(str(exc.args[0])) from None


def set_policy(value: str, queue=None, policy=None, backend_factory=None) -> dict:
    """La persona elige en el panel si sus piezas de fabricante se comparten
    siempre ("auto") o se pregunta cada vez ("ask"). Con "auto", lo que ya
    esperaba sale ahora, igual que en la ventana del navegador."""
    from .agent_tools import SHARE_POLICY, SHARE_QUEUE
    from .community import backend_from_env
    queue = queue or SHARE_QUEUE
    policy = policy or SHARE_POLICY
    policy.set(value)
    sent = []
    if policy.get() == "auto":
        for item in queue.pending():
            if item["status"] == "waiting_for_user":
                sent.append(queue.decide(item["request_id"], True,
                                         (backend_factory or backend_from_env)()))
    return {"policy": policy.get(), "sent": len(sent)}
