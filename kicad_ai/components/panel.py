"""Lo que muestra la pestaña Componentes del panel de abajo de KiCad AI.

Busca en las bibliotecas que el usuario ya tiene (ver catalog.py), dice si
cada pieza ya se puede simular y lleva la cola de subidas a la base
comunitaria. Nada de aquí crea símbolos ni bibliotecas: la pieza que se
coloca en el esquema es siempre la de su biblioteca de origen.
"""

from __future__ import annotations

import threading
from pathlib import Path

from .catalog import SymbolCatalog, SymbolEntry
from .library import LocalLibrary, _norm_mpn

_catalogs: dict[str, SymbolCatalog] = {}
_lock = threading.Lock()

# Lo que se manda de cada resultado: lo justo para la lista y la ficha.
_HIT_FIELDS = ("lib_id", "lib", "name", "value", "description", "keywords", "footprint",
               "datasheet", "source")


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
    hits = cat.search(query, limit=limit, include_power=include_power)
    models = _ai_models(library or LocalLibrary())
    out = []
    for hit in hits:
        d = hit.to_dict()
        item = {k: d.get(k, "") for k in _HIT_FIELDS}
        item["sim"] = sim_status(hit.entry, models)
        out.append(item)
    return {"query": query, "hits": out, "symbols": len(cat.entries),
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
        if community is None:
            from .community import CommunityIndex
            community = CommunityIndex()
        if community.configured:
            seen: set[str] = set()
            for name in (entry.value, entry.name):
                for m in community.find_mpn(name) if name else []:
                    if m.get("id") not in seen:
                        seen.add(m.get("id"))
                        out["community"].append(m)
    except Exception as exc:  # sin conexión: la ficha se muestra igual
        out["community_error"] = f"No pude leer la base comunitaria: {exc}"
    return out


def shares(queue=None, policy=None) -> dict:
    from .agent_tools import SHARE_POLICY, SHARE_QUEUE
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
    return {"shares": items, "policy": policy.get()}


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
