"""Rutear a la vista: la ruta de route_suggest crece en la placa abierta, de pocas en pocas.

`kicad_ai/route/steps.py` convierte la copia ruteada en grupos pequeños de operaciones
(quitar la ruta vieja de una red, poner unos tramos y vías). Aquí se van aplicando en la
placa abierta por la API de KiCad, un grupo por commit: cada grupo es un paso de deshacer
con su nombre ("IA: rutear /SDA (2/3)"), así que se puede deshacer uno a uno: la IA con back y la persona
con «Atrás».

Reglas:
- Nada empieza sin que la persona apruebe el plan en la ventana. El plan es de ámbito
  "ruteo": no cubre ningún otro cambio de la IA (ver LiveSession.approval_for).
- Antes del primer grupo se comprueba que el cobre de las redes que se tocan es el mismo
  que el de la placa guardada que se ruteó. Si la persona lo cambió, no se empieza.
- Antes de cada grupo se vuelven a leer las pistas y vías (no la placa entera): lo que hay que
  quitar se busca por su geometría y, si ya no está, se para con «conflicto». Lo que ya está
  puesto no se repite. Después solo se leen los items que se acaban de crear o cambiar.
- Si KiCad está ocupado (la persona arrastra algo o tiene un diálogo abierto), se espera
  sin avanzar.
- Pausa, seguir, parar y atrás (deshace el último grupo y deja la reproducción en pausa).
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from ..route.steps import route_plan, snapshot_key
from .adapter import ApplyError, BoardBusy, BoardGone
from .model import APPROVED, DISMISSED, AiAction, Operation
from .snapshot import BoardSnapshot

ROUTE_OPS = ["add_track", "add_via", "add_arc", "delete"]
SCOPE = "ruteo"

# Estados
WAITING = "espera_aprobacion"
READY = "lista"
RUNNING = "corriendo"
PAUSED = "en_pausa"
BUSY = "kicad_ocupado"
DONE = "terminada"
STOPPED = "detenida"
CONFLICT = "conflicto"
FAILED = "error"


def origin_of(proposal: Path) -> Path | None:
    """La placa que se ruteó, según el informe que route_suggest deja junto a la copia."""
    report = Path(proposal).parent / "informe.json"
    if not report.is_file():
        return None
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return Path(data["origen"]) if data.get("origen") else None


class RoutePlayer:
    def __init__(self, session, plan: dict[str, Any], delay_s: float = 0.4) -> None:
        self.session = session
        self.plan = plan
        self.groups: list[dict[str, Any]] = plan["grupos"]
        self.delay_s = delay_s
        self.next = 0
        self.applied: list[tuple[int, str]] = []      # (grupo, id del cambio de la IA)
        self.state = WAITING
        self.note = ""
        self.started = False
        self._run_lock = threading.RLock()            # un grupo a la vez, también con «Atrás»
        self._pause = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        steps = []
        for r in plan["redes"]:
            line = f"{r['red']} ({r['tipo']}): {r['pistas']} pistas, {r['vias']} vías"
            if r["quitar"]:
                line += f", quitando {r['quitar']} tramos de la ruta vieja"
            steps.append(line)
        self.plan_id = session.propose_plan(
            f"Rutear a la vista {len(plan['redes'])} redes en {len(self.groups)} pasos",
            steps, ROUTE_OPS, scope=SCOPE).id

    # ---- estado ----------------------------------------------------------

    def _session_plan(self):
        return self.session.plans.get(self.plan_id)

    def approved(self) -> bool:
        plan = self._session_plan()
        return plan is not None and plan.status == APPROVED

    def status(self) -> dict[str, Any]:
        nxt = self.groups[self.next] if self.next < len(self.groups) else None
        return {"estado": self.state, "plan": self.plan_id, "hechos": self.next,
                "pasos": len(self.groups), "siguiente": nxt["titulo"] if nxt else None,
                "se_puede_deshacer": bool(self.applied), "nota": self.note,
                "redes": self.plan["redes"]}

    def _set(self, state: str, note: str = "") -> None:
        self.state, self.note = state, note
        self.session._version += 1

    # ---- comprobaciones --------------------------------------------------

    def _copper(self) -> dict[str, dict[str, Any]]:
        """Pistas, arcos y vías de la placa abierta, sin leer lo demás."""
        board = self.session.board
        if hasattr(board, "copper"):
            return board.copper()
        self.session.refresh()
        if self.session.busy:
            raise BoardBusy("KiCad está ocupado")
        if not self.session.connected:
            raise BoardGone(self.session.last_error or "KiCad no responde.")
        return {i: it for i, it in self.session.snapshot.items.items()
                if it.get("type") in ("track", "arc", "via")}

    def _after(self, ids: list[str]) -> dict[str, str]:
        """Firma de lo que dejó un grupo, para saber luego si la persona lo tocó."""
        board = self.session.board
        if hasattr(board, "items_by_id"):
            snap = BoardSnapshot(items=board.items_by_id(ids))
        else:
            self.session.refresh()
            snap = self.session.snapshot
        return {i: snap.signature(i) for i in ids}

    def _check_start(self, copper: dict[str, dict[str, Any]]) -> str:
        """Vacío si el cobre de las redes tocadas es el de la placa que se ruteó."""
        now: dict[str, list[str]] = {}
        for item in copper.values():
            key = snapshot_key(item)
            if key is not None and key[1] in self.plan["partida"]:
                now.setdefault(key[1], []).append(repr(key))
        changed = [net for net, keys in self.plan["partida"].items()
                   if sorted(now.get(net, [])) != keys]
        if changed:
            return ("La placa abierta no es la que se ruteó: cambió el cobre de "
                    + ", ".join(sorted(changed)[:6]) + ". Guarda y vuelve a pedir el ruteo.")
        return ""

    def _resolve(self, group: dict[str, Any],
                 copper: dict[str, dict[str, Any]]) -> tuple[list[Operation], str]:
        """Las operaciones del grupo contra la placa de ahora. Devuelve (ops, conflicto)."""
        present: dict[tuple, list[str]] = {}
        for item_id, item in copper.items():
            key = snapshot_key(item)
            if key is not None:
                present.setdefault(key, []).append(item_id)
        ops: list[Operation] = []
        for op in group["ops"]:
            a = op["args"]
            if op["op"] == "delete_copper":
                ids = []
                for item in a["items"]:
                    found = present.get(snapshot_key(item)) or []
                    if not found:
                        return [], (f"Ya no encuentro un tramo de la ruta vieja de {group['red']}: "
                                    "la placa cambió. Vuelve a pedir el ruteo.")
                    ids.append(found.pop())
                ops.append(Operation("delete", {"ids": ids}))
                continue
            if op["op"] == "add_track":
                keys = [snapshot_key({"type": "track", "net": a["net"], "layer": a["layer"],
                                      "start": p0, "end": p1, "width_mm": a["width_mm"]})
                        for p0, p1 in zip(a["points"], a["points"][1:])]
            elif op["op"] == "add_arc":
                keys = [snapshot_key({"type": "arc", **a})]
            else:
                keys = [snapshot_key({"type": "via", **a})]
            if all(present.get(k) for k in keys):
                continue                    # ya estaba (por ejemplo, tras un corte)
            ops.append(Operation(op["op"], dict(a)))
        return ops, ""

    # ---- un grupo ----------------------------------------------------------

    def step(self) -> bool:
        """Aplica el grupo siguiente. False si no se pudo seguir (el estado dice por qué)."""
        with self._run_lock, self.session._lock:
            if self.state == STOPPED:
                return False
            if self.next >= len(self.groups):
                self._finish()
                return False
            if not self.approved():
                self._set(WAITING, "El plan de ruteo espera tu aprobación en la ventana.")
                return False
            try:
                copper = self._copper()
            except BoardBusy:
                self._set(BUSY, "KiCad está ocupado; sigo cuando termines.")
                return False
            except (BoardGone, ApplyError) as exc:
                self._set(FAILED, str(exc) or "KiCad no responde.")
                return False
            if not self.started:
                problem = self._check_start(copper)
                if problem:
                    self._set(CONFLICT, problem)
                    return False
                self.started = True
            group = self.groups[self.next]
            ops, problem = self._resolve(group, copper)
            if problem:
                self._set(CONFLICT, problem)
                return False
            if not ops:
                self.next += 1
                return True
            plan = self._session_plan()
            if not all(plan.covers(op) for op in ops):
                self._set(FAILED, "Un paso no lo cubre el plan aprobado.")
                return False
            action = AiAction(title=f"IA: {group['titulo']}", operations=ops)
            try:
                created, before, modified = self.session.board.apply(ops, action.title)
            except BoardBusy:
                self._set(BUSY, "KiCad está ocupado; sigo cuando termines.")
                return False
            except (ApplyError, BoardGone) as exc:
                action.status, action.error = "fallido", str(exc)
                self.session.actions.append(action)
                self._set(FAILED, f"KiCad rechazó «{group['titulo']}»: {exc}")
                return False
            action.created_ids, action.before = created, before
            self.session._ai_touched.update(created + modified)
            self.session.actions.append(action)
            try:
                action.after = self._after(created + modified)
            except (BoardBusy, BoardGone, ApplyError):
                # El grupo ya está puesto; sin firma, «Atrás» lo deshará sin preguntar.
                action.after = {}
            self.applied.append((self.next, action.id))
            self.next += 1
            self.session._version += 1
            return True

    def _finish(self) -> None:
        if self.state != DONE:
            plan = self._session_plan()
            if plan is not None and plan.status == APPROVED:
                self.session.end_plan(self.plan_id, "terminada")
            self._set(DONE, f"Ruteo terminado: {len(self.groups)} pasos.")

    # ---- mandos ------------------------------------------------------------

    def start(self) -> dict[str, Any]:
        if self.state in (DONE, STOPPED):
            return {"ok": False, "estado": self.state}
        if not self.approved():
            self._set(WAITING, "El plan de ruteo espera tu aprobación en la ventana.")
            return {"ok": False, "estado": WAITING, "motivo": self.note}
        if self._thread and self._thread.is_alive():
            self._pause.clear()
            return {"ok": True, "estado": self.state}
        self._stop.clear()
        self._pause.clear()
        self._set(RUNNING)
        self._thread = threading.Thread(target=self._loop, name="kicad-ai-ruteo", daemon=True)
        self._thread.start()
        return {"ok": True, "estado": RUNNING}

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self._pause.is_set():
                if self.state != PAUSED:
                    self._set(PAUSED)
                self._stop.wait(0.05)
                continue
            if self.next >= len(self.groups):
                with self._run_lock, self.session._lock:
                    self._finish()
                return
            with self._run_lock:
                # Se mira otra vez con el candado: una pausa que llegó mientras tanto gana,
                # y después de «Pausa» no se cuela ningún grupo más.
                if self._pause.is_set() or self._stop.is_set():
                    continue
                if self.state != RUNNING:
                    self._set(RUNNING)
                placed = self.step()
            if placed:
                self._stop.wait(self.delay_s)
                continue
            if self.state == BUSY:
                self._stop.wait(max(self.delay_s, 0.5))
                continue
            return                         # conflicto, error, falta de aprobación o fin

    def pause(self) -> dict[str, Any]:
        self._pause.set()
        with self._run_lock:              # espera a que termine el grupo en curso
            if self.state in (RUNNING, BUSY, READY, WAITING):
                self._set(PAUSED)
        return {"ok": True, "estado": self.state}

    def resume(self) -> dict[str, Any]:
        if self.state in (DONE, STOPPED, FAILED):
            return {"ok": False, "estado": self.state}
        self._pause.clear()
        if self.state == CONFLICT:
            return {"ok": False, "estado": CONFLICT, "motivo": self.note}
        return self.start()

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=10)        # termina el grupo en curso, sin cortarlo
        with self._run_lock:
            plan = self._session_plan()
            if plan is not None and plan.status == APPROVED and self.next < len(self.groups):
                self.session.end_plan(self.plan_id, DISMISSED)
            if self.state != DONE:
                self._set(STOPPED, f"Parado tras {self.next} de {len(self.groups)} pasos. Lo "
                                   "puesto se queda; «Atrás» lo deshace grupo a grupo.")
        return {"ok": True, "estado": self.state}

    def back(self, force: bool = False) -> dict[str, Any]:
        """Deshace el último grupo puesto y deja la reproducción en pausa."""
        self._pause.set()
        with self._run_lock:
            if not self.applied:
                return {"ok": False, "motivo": "No hay ningún paso del ruteo que deshacer."}
            index, action_id = self.applied[-1]
            result = self.session.undo(action_id, force=force)
            if not result.get("ok"):
                return result
            self.applied.pop()
            self.next = index
            if self.state not in (STOPPED, DONE):
                self._set(PAUSED, f"Deshecho: {self.groups[index]['titulo']}.")
            elif self.state == DONE:
                self._set(STOPPED, f"Deshecho: {self.groups[index]['titulo']}.")
            else:
                self.session._version += 1
            return {"ok": True, "estado": self.state, "deshecho": self.groups[index]["titulo"]}


def load_route(session, proposal: str | Path, origin: str | Path | None = None,
               group_size: int = 4, delay_s: float = 0.4) -> RoutePlayer:
    """Prepara el ruteo a la vista de una copia de route_suggest y propone su plan."""
    proposal = Path(proposal)
    if not proposal.is_file():
        raise ValueError(f"No encuentro la copia ruteada {proposal}.")
    src = Path(origin) if origin else origin_of(proposal)
    if src is None or not src.is_file():
        raise ValueError("No sé qué placa se ruteó: falta el informe junto a la copia; "
                         "indica la placa de origen.")
    plan = route_plan(str(src), str(proposal), group_size=group_size)
    if not plan["grupos"]:
        raise ValueError("La copia ruteada no cambia nada de la placa.")
    return RoutePlayer(session, plan, delay_s=delay_s)
