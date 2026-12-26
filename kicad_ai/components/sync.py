# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""La biblioteca de este equipo y la base compartida, al día la una con la otra sin que nadie lo pida.

- Sale lo que se creó aquí y la base no tiene: lo que no pudo subir sin red, lo que se hizo antes de activar «Subir
  siempre» y las fichas de tensiones. Solo si la persona eligió compartir siempre; lo que descartó no vuelve a salir.
- Entra la versión nueva de cada pieza que ya está en este equipo. La anterior se guarda al lado. Las que no se usan
  no se bajan: la IA las trae cuando hacen falta.

Corre al rato de abrir KiCad y cada media hora. Las ventanas de KiCad se turnan con la fecha de un archivo.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from ..parts import shelf
from .community import CommunityIndex, SharePolicy, ShareQueue, TryLater, backend_from_env, offer_share
from .kicad_link import sim_fields
from .library import LocalLibrary, default_root
from .record import version_key

EVERY_S = 1800
TURN_S = 600            # entre dos pasadas, aunque sean de ventanas distintas
AT_ONCE = 5             # subidas por pasada: la base acepta diez por minuto


def _my_turn(stamp: Path) -> bool:
    try:
        if time.time() - stamp.stat().st_mtime < TURN_S:
            return False
    except OSError:
        stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    return True


def push(library: LocalLibrary, there: dict[str, dict], queue: ShareQueue, policy: SharePolicy,
         backend_factory=backend_from_env) -> int:
    """Lo que falta por subir. Se para en cuanto la base no responde."""
    if policy.get() != "auto":
        return 0
    backend = backend_factory()
    if backend.by_link or backend.name == "export":
        return 0                    # sin un camino automático, cada subida la decide la persona
    sent = 0
    for item in queue.pending():
        if item["status"] in ("waiting_for_user", "retry"):
            if sent >= AT_ONCE:
                return sent
            if queue.decide(item["request_id"], True, backend)["status"] == "retry":
                return sent
            sent += 1
    for rec in library.all():
        old = there.get(rec.id)
        if sent >= AT_ONCE:
            break
        if rec.origin != "fabricante" or not rec.validation.get("passed") or queue.knows(rec) \
                or (old and version_key(old["version"]) >= version_key(rec.version)):
            continue
        out = offer_share(rec, queue, policy, lambda: backend)
        if out["status"] == "retry":
            break
        sent += out["status"] == "sent"
    return sent


def pull(library: LocalLibrary, there: dict[str, dict], index: CommunityIndex) -> list[str]:
    """Las piezas de este equipo que alguien corrigió."""
    fresh = []
    for rec in library.all():
        new = there.get(rec.id)
        if rec.origin != "fabricante" or not new or version_key(new["version"]) <= version_key(rec.version):
            continue
        got = index.fetch(rec.id)
        path = library.path_for(rec.id)
        path.with_suffix(".anterior").write_bytes(path.read_bytes())
        library.save(got)
        shelf.set_fields(shelf.safe_name(got.mpn), sim_fields(got))
        fresh.append(got.id)
    return fresh


def run(library: LocalLibrary | None = None, index: CommunityIndex | None = None, queue: ShareQueue | None = None,
        policy: SharePolicy | None = None, backend_factory=backend_from_env, stamp: Path | None = None) -> dict:
    """Una pasada. Sin red no hace nada y lo intenta la siguiente."""
    from .agent_tools import SHARE_POLICY, SHARE_QUEUE
    index = index or CommunityIndex()
    if os.environ.get("KICAD_AI_NO_UPDATES") or not index.configured \
            or not _my_turn(stamp or default_root().parent / "sincronizado"):
        return {"skipped": True}
    library, queue, policy = library or LocalLibrary(), queue or SHARE_QUEUE, policy or SHARE_POLICY
    try:
        there = {e["id"]: e for e in index.entries(refresh=True)}
        out = {"received": pull(library, there, index), "sent": push(library, there, queue, policy, backend_factory)}
        from .. import fichas
        for path in sorted(fichas.own_dir().glob("*.json")):
            if fichas.share(path, policy).get("shared") == "later":
                break
        return out
    except (OSError, ValueError, KeyError, TryLater) as err:
        return {"error": str(err)}


def keep_running(stop: threading.Event | None = None) -> None:
    """La pasada de ahora y las siguientes, hasta que se cierre la ventana. Se llama desde un hilo propio."""
    stop = stop or threading.Event()
    while True:
        try:
            run()
        except Exception as err:  # noqa: BLE001  (la sincronización nunca estropea lo demás)
            print(f"sincronización: {type(err).__name__}: {err}")
        if stop.wait(EVERY_S):
            return
