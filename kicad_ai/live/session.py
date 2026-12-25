"""La sesión en vivo: el contexto que comparten la persona y la IA.

Qué hace:
- Sondea la placa (KiCad 10 no avisa de cambios) y guarda qué cambió, quién
  lo hizo (la persona o la IA) y qué tiene seleccionado la persona.
- Guarda las recomendaciones (del simulador, de reglas o de la IA) y las
  dibuja sobre la placa real.
- Aplica un cambio solo si la persona lo aprobó en la ventana (uno por uno o
  con un plan aprobado). Cada cambio es un commit de KiCad: se deshace con
  live_undo o con "Deshacer" en la ventana; Ctrl+Z es solo para los de la persona.
- Arma el resumen que la IA lee antes de contestar, para que sepa qué hiciste
  tú, qué hizo ella y qué queda pendiente.

No hay modos: el mismo contexto y las mismas herramientas sirven para
revisar, acompañar, diseñar entero, simular o medir.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import asdict
from typing import Any

from .adapter import ApplyError, BoardAdapter, BoardBusy, BoardGone
from .model import (APPLIED, APPROVED, CONFLICT, DISMISSED, EACH_CHANGE, NEEDS_SCHEMATIC,
                    PROPOSED, UNDONE, AiAction, ChangeEvent, Plan, Recommendation,
                    recommendation_from_dict)
from .overlay import DEFAULT_LAYER, GROUP_NAME, Mark, marker_message, primitives_for
from .planner import candidate_for, compile_recommendation, schematic_request
from .snapshot import BoardSnapshot, diff, summarize_events

OPEN_STATES = (PROPOSED, APPROVED, NEEDS_SCHEMATIC, CONFLICT)


class NotApproved(PermissionError):
    """La IA intentó aplicar algo que la persona no aprobó."""


class LiveSession:
    def __init__(self, board: BoardAdapter, poll_s: float = 1.0,
                 overlay_layer: str = DEFAULT_LAYER, native_markers: bool = True,
                 history: int = 400) -> None:
        self.board = board
        self.poll_s = poll_s
        self.overlay_layer = overlay_layer
        self.native_markers = native_markers
        self.snapshot: BoardSnapshot | None = None
        self.events: deque[ChangeEvent] = deque(maxlen=history)
        self.recs: dict[str, Recommendation] = {}
        self.plans: dict[str, Plan] = {}
        self.actions: list[AiAction] = []
        self.marks: list[Mark] = []
        self.busy = False
        self.connected = False
        self.last_error = ""
        self._overlay_ids: list[str] = []
        self._marker_ids: dict[str, str] = {}       # rec_id -> id del marcador DRC
        self._ai_touched: set[str] = set()          # ids que tocó la IA desde la última foto
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._version = 0                           # sube con cada cambio, para la ventana
        self.route = None                           # RoutePlayer del ruteo a la vista

    # ---- sondeo ----------------------------------------------------------

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="kicad-ai-live", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        delay = self.poll_s
        while not self._stop.is_set():
            self.refresh()
            # Si KiCad está ocupado o cerrado, se espera más para no estorbar
            delay = min(delay * 2, 5.0) if self.busy or not self.connected else self.poll_s
            self._stop.wait(delay)

    def refresh(self) -> list[ChangeEvent]:
        with self._lock:
            try:
                snap = self.board.snapshot()
            except BoardBusy:
                self.busy = True
                return []
            except BoardGone as exc:
                self.connected = False
                self.last_error = str(exc)
                return []
            self.busy = False
            self.connected = True
            overlay = set(self._overlay_ids) | set(self._marker_ids.values())
            for item_id in list(snap.items):
                if item_id in overlay or snap.items[item_id].get("name") == GROUP_NAME:
                    snap.items.pop(item_id)
            events = diff(self.snapshot, snap, self._ai_touched)
            self._ai_touched.clear()
            self.snapshot = snap
            if events:
                self.events.extend(events)
                self._version += 1
                self._after_user_changes(events)
            return events

    def _after_user_changes(self, events: list[ChangeEvent]) -> None:
        """Lo que la sesión hace sola tras un cambio: si llegó del esquemático
        una pieza que la persona ya aprobó colocar, la coloca; si la persona
        tocó algo sobre lo que había una recomendación, la marca para revisar."""
        added_fp = any(e.kind == "añadido" and e.item_type == "footprint" for e in events)
        for rec in list(self.recs.values()):
            if rec.status == NEEDS_SCHEMATIC and added_fp and candidate_for(rec, self.snapshot):
                rec.status = APPROVED
                self.apply(rec.id)
            elif rec.status in (PROPOSED, APPROVED) and self._stale(rec):
                rec.status = CONFLICT

    def _stale(self, rec: Recommendation) -> bool:
        if not self.snapshot or not rec.based_on:
            return False
        return any(self.snapshot.signature(i) != sig for i, sig in rec.based_on.items())

    # ---- recomendaciones -------------------------------------------------

    def add_recommendation(self, data: dict[str, Any] | Recommendation) -> Recommendation:
        rec = data if isinstance(data, Recommendation) else recommendation_from_dict(data)
        with self._lock:
            if self.snapshot is None:
                self.refresh()
            rec.based_on = self._signatures_for(rec)
            self.recs[rec.id] = rec
            self._version += 1
            self.repaint()
            if self.native_markers and rec.severity == "critical":
                self._inject(rec)
        return rec

    def _signatures_for(self, rec: Recommendation) -> dict[str, str]:
        out = {}
        if not self.snapshot:
            return out
        for ref in (rec.anchor.near_ref, rec.target_ref):
            found = self.snapshot.by_ref(ref) if ref else None
            if found:
                out[found[0]] = self.snapshot.signature(found[0])
        return out

    def _inject(self, rec: Recommendation) -> None:
        ids = list(rec.based_on)
        try:
            marker = self.board.inject_marker(rec.anchor.x_mm, rec.anchor.y_mm, "error",
                                              marker_message(rec), ids)
        except (BoardBusy, ApplyError) as exc:
            self.last_error = f"No pude poner el marcador de {rec.id}: {exc}"
            return
        if marker:
            self._marker_ids[rec.id] = marker

    def approve(self, rec_id: str) -> Recommendation:
        """Solo la llama la ventana (botón Aprobar). La IA no tiene esta herramienta."""
        rec = self._rec(rec_id)
        if rec.status in (PROPOSED, CONFLICT):
            if rec.status == CONFLICT:  # la persona la revisó con la placa como está ahora
                rec.based_on = self._signatures_for(rec)
            rec.status = APPROVED
            self._version += 1
        return rec

    def dismiss(self, rec_id: str) -> Recommendation:
        rec = self._rec(rec_id)
        rec.status = DISMISSED
        self._version += 1
        self.repaint()
        return rec

    def _rec(self, rec_id: str) -> Recommendation:
        rec = self.recs.get(rec_id)
        if rec is None:
            raise KeyError(f"No existe la recomendación {rec_id}")
        return rec

    # ---- planes (encargos grandes) ---------------------------------------

    def propose_plan(self, goal: str, steps: list[str], allowed_ops: list[str],
                     allowed_refs: list[str] | None = None, scope: str = "") -> Plan:
        plan = Plan(goal=goal, steps=steps, allowed_ops=allowed_ops,
                    allowed_refs=allowed_refs or [], scope=scope)
        self.plans[plan.id] = plan
        self._version += 1
        return plan

    def approve_plan(self, plan_id: str) -> Plan:
        """Solo desde la ventana."""
        plan = self.plans[plan_id]
        plan.status = APPROVED
        self._version += 1
        return plan

    def end_plan(self, plan_id: str, status: str = DISMISSED) -> Plan:
        plan = self.plans[plan_id]
        plan.status = status
        self._version += 1
        return plan

    def approval_for(self, rec: Recommendation, operations) -> str | None:
        """Quién autoriza el cambio: la propia recomendación aprobada o un plan
        aprobado que cubre todos sus pasos. None si nadie."""
        if rec.status == APPROVED:
            return EACH_CHANGE
        for plan in self.plans.values():
            if plan.scope:                  # p. ej. el del ruteo a la vista: solo para él
                continue
            if operations and all(plan.covers(op) for op in operations):
                return plan.id
        return None

    # ---- aplicar y deshacer ----------------------------------------------

    def apply(self, rec_id: str, route_short: bool = False) -> dict[str, Any]:
        with self._lock:
            rec = self._rec(rec_id)
            if rec.status in (APPLIED, DISMISSED, UNDONE):
                return {"ok": False, "estado": rec.status}
            self.refresh()
            if rec.status == CONFLICT or self._stale(rec):
                rec.status = CONFLICT
                return {"ok": False, "estado": CONFLICT,
                        "motivo": "La placa cambió desde que hice esta recomendación. "
                                  "Revísala de nuevo antes de aplicarla."}
            plan = compile_recommendation(rec, self.snapshot, route_short=route_short)
            if plan.pending_schematic:
                if rec.status != APPROVED:
                    raise NotApproved(f"{rec.id} espera tu aprobación en la ventana.")
                rec.status = NEEDS_SCHEMATIC
                self._version += 1
                return {"ok": False, "estado": NEEDS_SCHEMATIC,
                        "esquematico": plan.pending_schematic, "notas": plan.notes}
            if not plan.operations:
                return {"ok": False, "estado": rec.status, "notas": plan.notes}
            authority = self.approval_for(rec, plan.operations)
            if authority is None:
                raise NotApproved(f"{rec.id} espera tu aprobación en la ventana.")
            action = AiAction(title=f"IA: {rec.title}", operations=plan.operations,
                              recommendation_id=rec.id)
            try:
                created, before, modified = self.board.apply(plan.operations, action.title)
            except (ApplyError, BoardBusy) as exc:
                action.status = "fallido"
                action.error = str(exc)
                self.actions.append(action)
                self._version += 1
                return {"ok": False, "estado": rec.status, "motivo": str(exc)}
            action.created_ids, action.before = created, before
            self._ai_touched.update(created + modified)
            self.actions.append(action)
            rec.status, rec.action_id = APPLIED, action.id
            self._clear_marker(rec.id)
            self._version += 1
            self.refresh()
            # Firma de lo que dejó la IA, para saber si la persona lo tocó después
            action.after = {i: self.snapshot.signature(i) for i in created + modified}
            self.repaint()
            return {"ok": True, "estado": APPLIED, "cambio": action.id,
                    "autorizado_por": authority, "notas": plan.notes}

    def undo(self, action_id: str, force: bool = False) -> dict[str, Any]:
        with self._lock:
            action = next((a for a in self.actions if a.id == action_id), None)
            if action is None or action.status != "aplicado":
                return {"ok": False, "motivo": "Ese cambio no está aplicado."}
            self.refresh()
            touched = [i for i, sig in action.after.items() if self.snapshot.signature(i) != sig]
            if touched and not force:
                return {"ok": False, "motivo": "Cambiaste algo de lo que movió la IA después. "
                        "Deshacer volvería atrás también tu cambio.", "items": touched}
            before = action.before
            try:
                self.board.restore(before, action.created_ids, f"Deshacer {action.title}")
            except (ApplyError, BoardBusy) as exc:
                return {"ok": False, "motivo": str(exc)}
            self._ai_touched.update(list(before) + action.created_ids)
            action.status = "deshecho"
            rec = self.recs.get(action.recommendation_id or "")
            if rec:
                rec.status = UNDONE
            self._version += 1
            self.refresh()
            return {"ok": True}

    # ---- ruteo a la vista ----------------------------------------------------

    def load_route(self, proposal: str, origin: str | None = None, group_size: int = 4,
                   delay_s: float = 0.4):
        """Prepara la ruta de una copia de route_suggest y propone su plan. Empieza
        solo cuando la persona aprueba el plan en la ventana y se pulsa «Empezar»."""
        from .route_play import DONE, STOPPED, load_route
        with self._lock:
            if self.route is not None and self.route.state not in (DONE, STOPPED):
                raise ValueError("Ya hay un ruteo a la vista sin terminar: páralo antes.")
            if self.snapshot is None:
                self.refresh()
            self.route = load_route(self, proposal, origin, group_size, delay_s)
            self._version += 1
            return self.route

    def route_control(self, action: str, force: bool = False) -> dict[str, Any]:
        """Empezar, pausar, seguir, parar o volver atrás un grupo."""
        player = self.route
        if player is None:
            return {"ok": False, "motivo": "No hay ningún ruteo a la vista preparado."}
        handlers = {"start": player.start, "pause": player.pause, "resume": player.resume,
                    "stop": player.stop, "back": lambda: player.back(force)}
        if action not in handlers:
            raise ValueError(f"Acción de ruteo desconocida: {action}")
        result = handlers[action]()
        result["ruteo"] = player.status()
        return result

    # ---- marcas ------------------------------------------------------------

    def _pad_xy(self, ref: str | None, pad: str | None):
        if not self.snapshot or not ref:
            return None
        pads = self.snapshot.pads_of(ref)
        chosen = next((p for p in pads if pad is None or str(p.get("number")) == pad), None)
        if chosen:
            return chosen["x_mm"], chosen["y_mm"]
        found = self.snapshot.by_ref(ref)
        return (found[1]["x_mm"], found[1]["y_mm"]) if found else None

    def open_recs(self) -> list[Recommendation]:
        return [r for r in self.recs.values() if r.status in OPEN_STATES]

    def repaint(self) -> None:
        """Vuelve a dibujar todas las marcas: borra las anteriores y dibuja las
        actuales en un solo paso cada una."""
        with self._lock:
            prims = primitives_for(self.open_recs(), self._pad_xy, self.overlay_layer, self.marks)
            try:
                if self._overlay_ids:
                    self.board.erase(self._overlay_ids, GROUP_NAME)
                    self._overlay_ids = []
                if prims:
                    self._overlay_ids = self.board.draw(prims, GROUP_NAME)
            except (BoardBusy, ApplyError) as exc:
                self.last_error = f"No pude dibujar las marcas: {exc}"

    def clear_marks(self) -> None:
        with self._lock:
            if self._overlay_ids:
                self.board.erase(self._overlay_ids, GROUP_NAME)
            self._overlay_ids = []
            for rec_id in list(self._marker_ids):
                self._clear_marker(rec_id)
            self.marks = []
            self._version += 1

    def _clear_marker(self, rec_id: str) -> None:
        marker = self._marker_ids.pop(rec_id, None)
        if marker:
            try:
                self.board.erase([marker], "")
            except (BoardBusy, ApplyError):
                pass

    def set_marks(self, marks: list[dict[str, Any]]) -> None:
        """Mediciones del simulador para ver sobre la placa."""
        self.marks = [Mark(**m) for m in marks]
        self._version += 1
        self.repaint()

    def focus(self, rec_id: str) -> None:
        rec = self._rec(rec_id)
        ids = list(rec.based_on)
        if ids:
            self.board.select(ids)

    # ---- lo que lee la IA y lo que pinta la ventana ------------------------

    def context_for_ai(self) -> dict[str, Any]:
        snap = self.snapshot
        selection = [snap.label(i) for i in snap.selection] if snap else []
        return {
            "placa_abierta": self.connected,
            **({} if self.connected else {"motivo": self.last_error}),
            "kicad_ocupado": self.busy,
            "placa": snap.board_name if snap else None,
            "seleccion_de_la_persona": selection,
            "ultimos_cambios": summarize_events(list(self.events), reader="ia"),
            "recomendaciones_abiertas": [
                {"id": r.id, "estado": r.status, "titulo": r.title, "motivo": r.reason,
                 "x_mm": r.anchor.x_mm, "y_mm": r.anchor.y_mm, "net": r.anchor.net,
                 "junto_a": r.anchor.near_ref} for r in self.open_recs()],
            "planes": [{"id": p.id, "objetivo": p.goal, "estado": p.status, "pasos": p.steps}
                       for p in self.plans.values() if p.status in (PROPOSED, APPROVED)],
            "cambios_de_la_ia": [{"id": a.id, "titulo": a.title, "estado": a.status,
                                  "error": a.error} for a in self.actions[-10:]],
            "capacidades": self.board.capabilities(),
            "ruteo_a_la_vista": self.route.status() if self.route else None,
        }

    def state(self) -> dict[str, Any]:
        """Todo lo que la ventana necesita para pintar la vista previa."""
        snap = self.snapshot
        geometry = []
        if snap:
            for item_id, it in snap.items.items():
                if it.get("type") in ("footprint", "track", "arc", "via"):
                    geometry.append({"id": item_id, **{k: v for k, v in it.items() if k != "pads"}})
        return {
            "version": self._version,
            "connected": self.connected,
            "busy": self.busy,
            "error": self.last_error,
            "outline": snap.outline_mm if snap else [],
            "selection": snap.selection if snap else [],
            "geometry": geometry,
            "recommendations": [r.to_dict() for r in self.recs.values()],
            "schematic": {r.id: schematic_request(r) for r in self.recs.values()
                          if r.status == NEEDS_SCHEMATIC},
            "plans": [asdict(p) for p in self.plans.values()],
            "actions": [{"id": a.id, "title": a.title, "status": a.status, "error": a.error,
                         "recommendation": a.recommendation_id, "at": a.at}
                        for a in self.actions],
            "marks": [asdict(m) for m in self.marks],
            "events": summarize_events(list(self.events), limit=20),
            "capabilities": self.board.capabilities(),
            "route": self.route.status() if self.route else None,
            "at": time.time(),
        }
