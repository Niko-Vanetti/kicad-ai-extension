# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pistas de masa que sobran: donde el plano ya une, una pista de GND por dentro no hace nada y ensucia la placa.

El enrutador las traza porque así es seguro que todo queda unido. Se quitan, se rellena el plano y el DRC dice si alguna hacía falta."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from ..fab.pcbfile import _child, _children
from .model import Layout, Track, turn_box

TRIES = 4
_NEAR = 0.05
_COUNT = ("unconnected_items", "starved_thermal")      # lo que delata a una pista que sí hacía falta


def poured(layout: Layout, net: str) -> set[str]:
    """Las capas donde esa red tiene plano."""
    out: set[str] = set()
    for z in _children(layout.tree, "zone"):
        name = _child(z, "net_name") or _child(z, "net")
        if name and str(name[-1]) == net and not _child(z, "keepout"):
            for key in ("layer", "layers"):
                out |= {str(x) for x in (_child(z, key) or ())[1:]}
    return out


def _chains(tracks: list[Track], joint) -> list[list[Track]]:
    """Los tramos que se siguen unos a otros, de pad o vía (joint) a pad o vía: así se puede quedar solo el que hace falta."""
    at: dict[tuple, list[Track]] = {}
    for t in tracks:
        for end in (t.a, t.b):
            at.setdefault((t.layer, round(end[0], 2), round(end[1], 2)), []).append(t)
    left, out = {t.id: t for t in tracks}, []
    while left:
        chain, todo = [], [left.pop(next(iter(left)))]
        while todo:
            t = todo.pop()
            chain.append(t)
            for end in (e for e in (t.a, t.b) if not joint(e)):
                todo += [left.pop(o.id) for o in at[(t.layer, round(end[0], 2), round(end[1], 2))] if o.id in left]
        out.append(chain)
    return out


def _cut(text: str, ids: set[str]) -> str:
    return re.sub(r'\n\t\(segment\n.*?\n\t\)', lambda m: "" if (u := re.search(r'\(uuid "([^"]+)"', m[0])) and u[1] in ids else m[0], text, flags=re.S)


def _faults(board: Path, runner) -> dict[frozenset, list[tuple[float, float]]]:
    report = board.with_suffix(".drc.json")
    runner(board, report)
    data = json.loads(report.read_text(encoding="utf-8"))
    found = [*data.get("unconnected_items", []), *(v for v in data.get("violations", []) if v.get("type") in _COUNT)]
    return {frozenset(i["uuid"] for i in v["items"]) | {v.get("type", "")}: [(i["pos"]["x"], i["pos"]["y"]) for i in v["items"]] for v in found}


def _drc(board: Path, report: Path) -> None:
    from ..fab.gerbers import _run, find_kicad_cli
    if not (cli := find_kicad_cli()):
        raise FileNotFoundError("kicad-cli")
    _run([cli, "pcb", "drc", "--refill-zones", "--format", "json", "--severity-error", "--severity-warning", "-o", str(report), str(board)])


def spare(text: str, beside: Path, net: str, mine=lambda t: True, runner=_drc) -> list[Track]:
    """Los tramos de esa red que sobran. text: la placa ruteada; beside: de dónde sale su proyecto; mine: los que se pueden quitar."""
    layout = Layout.read(text)
    layers = poured(layout, net)
    loose = [t for t in layout.tracks() if t.net == net and t.layer in layers and t.id and not t.locked and t.a != t.b
             and f'(uuid "{t.id}")' in text and mine(t)]
    if not loose:
        return []
    pads = []
    for p in layout.parts.values():
        for q in p.pads:
            if q.net == net:
                b = turn_box(q.box, p.rot)
                pads.append((b[0] + p.x, b[1] + p.y, b[2] + p.x, b[3] + p.y))
    reach = lambda at: [b for b in pads if b[0] - _NEAR <= at[0] <= b[2] + _NEAR and b[1] - _NEAR <= at[1] <= b[3] + _NEAR] or [
        (at[0] - _NEAR, at[1] - _NEAR, at[0] + _NEAR, at[1] + _NEAR)]
    on = lambda end, b: b[0] - _NEAR <= end[0] <= b[2] + _NEAR and b[1] - _NEAR <= end[1] <= b[3] + _NEAR
    vias = {(round(t.a[0], 2), round(t.a[1], 2)) for t in layout.tracks() if t.net == net and t.a == t.b}
    chains = _chains(loose, lambda e: (round(e[0], 2), round(e[1], 2)) in vias or any(on(e, b) for b in pads))
    with tempfile.TemporaryDirectory(prefix="kicad-ai-placa-") as folder:
        board = Path(folder) / beside.name
        for ext in (".kicad_pro", ".kicad_dru"):
            if beside.with_suffix(ext).is_file():
                shutil.copyfile(beside.with_suffix(ext), board.with_suffix(ext))
        try:
            board.write_text(text, encoding="utf-8")
            before = _faults(board, runner)
            for _ in range(TRIES):
                board.write_text(_cut(text, {t.id for c in chains for t in c}), encoding="utf-8")
                new = [at for key, spots in _faults(board, runner).items() if key not in before for at in spots]
                if not new:
                    return [t for c in chains for t in c]
                boxes = [b for at in new for b in reach(at)]
                kept = [c for c in chains if not any(on(end, b) for t in c for end in (t.a, t.b) for b in boxes)]
                if len(kept) == len(chains) or not kept:
                    break
                chains = kept
        except (OSError, ValueError, KeyError, RuntimeError):
            pass            # sin DRC no se sabe si hacían falta: se quedan
    return []
