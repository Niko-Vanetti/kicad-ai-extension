"""Prueba varias rutas sobre copias y propone la mejor, o ninguna.

La placa de la persona solo se lee. Un intento se descarta si deja más conexiones
abiertas, más errores de DRC o más errores en los avisos que la placa actual, o si
cambió una red que no debía. El DRC usa las reglas originales del proyecto.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..fab.gerbers import run_drc
from ..layout.rules import evaluate, rules_of, rules_path
from ..sim.board import Board
from . import engine
from .guide import (EXACT, MANUAL, Intent, build_guide, default_clearance, guide_classes,
                    guided_project)

FACTORS = (1.0, 1.5, 2.0)       # separación pedida, en veces la de la placa


def _copper(board: Board) -> dict[str, Counter]:
    """Cobre de cada red, sin importar el orden ni el sentido de los tramos."""
    out: dict[str, Counter] = {}
    r = lambda p: (round(p[0], 3), round(p[1], 3))
    for s in board.segs:
        out.setdefault(s.net, Counter())[
            (s.layer, *sorted((r(s.a), r(s.b))), round(s.width_mm, 3))] += 1
    for v in board.vias:
        out.setdefault(v.net, Counter())[("via", *r((v.x, v.y)), round(v.size_mm, 3))] += 1
    return out


def changed_nets(before: Board, after: Board, only_added_ok: bool = False) -> set[str]:
    a, b = _copper(before), _copper(after)
    empty: Counter = Counter()
    return {n for n in set(a) | set(b)
            if (a.get(n, empty) - b.get(n, empty) if only_added_ok
                else a.get(n, empty) != b.get(n, empty))}


def _stats(path: Path, drc: dict, found: dict) -> dict:
    b = Board.from_pcb_file(str(path))
    return {"abiertas": drc["unconnected"], "drc": drc["by_type"], "avisos": found["counts"],
            "diafonia": sum(1 for p in found["problems"] if p["id"].startswith("sep-")),
            "reglas": sorted(p["id"] for p in found["problems"] if p["id"].startswith("ds-")),
            "vias": len(b.vias), "pista_mm": round(sum(s.length_mm for s in b.segs), 1)}


def reject_reason(before: dict, after: dict, mode: str, touched: set[str]) -> str:
    """Por qué no vale un intento; vacío si vale."""
    if touched:
        return "cambió redes que no debía: " + ", ".join(sorted(touched)[:6])
    if after["abiertas"] > before["abiertas"]:
        return f"deja {after['abiertas']} conexiones abiertas (antes {before['abiertas']})"
    worse = [k for k, v in after["drc"].items() if v > before["drc"].get(k, 0)]
    if worse:
        return "empeora el DRC: " + ", ".join(worse)
    broken = set(after["reglas"]) - set(before["reglas"])
    if broken:
        return "rompe reglas de datasheet: " + ", ".join(sorted(broken)[:6])
    if after["avisos"]["error"] > before["avisos"]["error"]:
        return "añade errores en los avisos"
    if mode == "completar":
        return "" if after["abiertas"] < before["abiertas"] else "no completó ninguna conexión"
    if after["avisos"]["senal"] >= before["avisos"]["senal"]:
        return "no reduce los avisos de señal"
    return ""


def _rank(a: dict) -> tuple:
    s = a["despues"]
    return (s["abiertas"], s["avisos"]["senal"], s["avisos"]["mejora"], s["vias"], s["pista_mm"])


def _judge(folder: Path, src: Path, routed: Path) -> tuple[Path, dict, dict]:
    """Copia la ruta junto al proyecto original y la mide."""
    folder.mkdir(parents=True, exist_ok=True)
    board = folder / src.name
    shutil.copyfile(routed, board)
    if rules_path(src).is_file():
        shutil.copyfile(rules_path(src), rules_path(board))
    for ext in (".kicad_pro", ".kicad_dru"):
        if src.with_suffix(ext).is_file():
            shutil.copyfile(src.with_suffix(ext), board.with_suffix(ext))
    with ThreadPoolExecutor(2) as pool:
        drc = pool.submit(run_drc, str(board), str(folder))
        found = pool.submit(engine.measure, board)
        return board, drc.result(), found.result()


def propose(board_path: str, intents: list[dict] | None = None, mode: str = "avisos",
            seconds: int = 45, ignore_placement: bool = False) -> dict:
    src = Path(board_path).resolve()
    seconds = max(10, min(int(seconds), 600))
    wishes = [Intent.from_dict(d) for d in intents or []]
    pro = src.with_suffix(".kicad_pro")
    project = json.loads(pro.read_text(encoding="utf-8")) if pro.is_file() else {}
    dru = src.with_suffix(".kicad_dru")
    rules = dru.read_text(encoding="utf-8") if dru.is_file() else ""
    original = Board.from_pcb_file(str(src))
    layout_rules = rules_of(original, src)
    misplaced = [f for f in evaluate(original, layout_rules)
                 if f.stage == "colocacion" and f.ok is False]
    if misplaced and mode == "completar" and not ignore_placement:
        return {"modo": mode, "propuesta": None,
                "colocacion_pendiente": [f.to_dict() for f in misplaced],
                "resumen": "Antes de rutear hay que corregir la colocación: "
                           + "; ".join(f.measured for f in misplaced) + ". Rutear ahora sería "
                           "trabajo perdido."}
    started = src.stat().st_mtime_ns

    with tempfile.TemporaryDirectory(prefix="kicad-ai-ruteo-") as tmp_name:
        tmp = Path(tmp_name)
        _, drc, found = _judge(tmp / "antes", src, src)
        before = _stats(src, drc, found)
        guide = build_guide(original, found["problems"], project, rules, wishes, mode,
                            layout_rules)
        out = {"modo": mode, "origen": str(src), "antes": before,
               "redes_ruteadas": sorted(guide.reroute),
               "redes_protegidas": guide.protected, "a_mano": guide.manual,
               "notas": guide.notes, "propuesta": None}
        if misplaced:
            out["notas"].append("Hay piezas mal colocadas; corrígelas antes de afinar el ruteo: "
                                + "; ".join(f.measured for f in misplaced) + ".")
        if mode == "avisos" and not guide.reroute:
            out["resumen"] = ("No hay avisos que se arreglen moviendo pistas de señal. Lo que "
                              "quede toca potencia, piezas o decisiones de diseño.")
            return out
        if mode == "completar" and not before["abiertas"]:
            out["resumen"] = "La placa ya no tiene conexiones abiertas."
            return out

        script, python = engine.ensure_router(), engine.find_pcb_python()
        threads = max(1, min(6, (os.cpu_count() or 2) // (2 * len(FACTORS))))

        def attempt(factor: float) -> dict:
            gap = round(default_clearance(project) * factor, 3)
            result = {"separacion_mm": gap}
            try:
                work = tmp / f"guia-{factor:g}"
                work.mkdir()
                b = work / src.name
                shutil.copyfile(src, b)
                if rules:
                    shutil.copyfile(dru, b.with_suffix(".kicad_dru"))
                guided = guided_project(project, guide, gap)
                b.with_suffix(".kicad_pro").write_text(json.dumps(guided), encoding="utf-8")
                if guide.reroute:
                    engine.strip(python, b, guide.reroute)
                engine.route(python, script, b, seconds, threads, guide_classes(guided, MANUAL),
                             guide_classes(guided, EXACT))
                final, d, f = _judge(tmp / f"intento-{factor:g}", src, b)
                after = _stats(final, d, f)
                routed = Board.from_pcb_file(str(final))
                touched = (changed_nets(original, routed) - guide.reroute if mode == "avisos"
                           else changed_nets(original, routed, only_added_ok=True))
                result.update(despues=after, archivo=final, problemas=f["problems"],
                              descartado=reject_reason(before, after, mode, touched))
            except Exception as exc:       # un intento roto no tumba a los demás
                result["descartado"] = str(exc)
            return result

        with ThreadPoolExecutor(len(FACTORS)) as pool:
            tries = list(pool.map(attempt, FACTORS))
        good = sorted((t for t in tries if not t["descartado"]), key=_rank)
        out["intentos"] = [{k: t[k] for k in ("separacion_mm", "despues", "descartado") if k in t}
                           for t in tries]
        if src.stat().st_mtime_ns != started:
            out["notas"].append("Guardaste la placa mientras se ruteaba: la propuesta parte de "
                                "la versión anterior.")
        if not good:
            out["resumen"] = ("Ningún intento mejora la placa sin empeorar algo, así que no "
                              "propongo ninguno. Queda como está.")
            return out
        best = good[0]
        dest = src.parent / ".kicad-ai" / "ruteo" / time.strftime("%Y%m%d-%H%M%S")
        dest.mkdir(parents=True, exist_ok=True)
        for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
            f = best["archivo"].with_suffix(ext)
            if f.is_file():
                shutil.copyfile(f, dest / f.name)
        if rules_path(src).is_file():
            shutil.copyfile(rules_path(src), rules_path(dest / src.name))
        old = {p["id"] for p in found["problems"]}
        a = best["despues"]
        out["propuesta"] = {
            "archivo": str(dest / src.name), "separacion_mm": best["separacion_mm"], "despues": a,
            "avisos_nuevos": [{"titulo": p["title"], "resumen": p["summary"], "sitio": p["place"]}
                              for p in best["problemas"] if p["id"] not in old][:20]}
        out["resumen"] = (
            f"Conexiones abiertas: {before['abiertas']} → {a['abiertas']}. Avisos de señal: "
            f"{before['avisos']['senal']} → {a['avisos']['senal']}. DRC sin empeorar. Es una "
            "copia: tu placa no cambió.")
        (dest / "informe.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
        return out
