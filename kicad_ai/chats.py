# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""La conversación de cada proyecto, guardada en esta computadora.

Se escribe según ocurre, una línea JSON por suceso, para que ni un apagón la borre. Al volver a
abrir el proyecto el panel la enseña otra vez, y a la IA (la misma u otra) se le cuenta en texto.
Vive en la carpeta de datos de KiCad AI y no en la del proyecto, que mucha gente publica."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import uuid
from pathlib import Path

MANAGER = "gestor"          # el de la ventana principal cuando no hay ningún proyecto abierto
SHOWN = 400                 # mensajes y pasos que vuelven al panel
MAX_BYTES = 4_000_000       # a partir de aquí se queda lo más nuevo
TOLD = 36_000               # letras que se le cuentan a la IA
LONG = 3_000                # y de un solo mensaje

_lock = threading.Lock()


def folder() -> Path:
    from .components.library import default_root
    return default_root().parent / "chats"


def _path(project: str) -> Path:
    if project == MANAGER:
        return folder() / f"{MANAGER}.jsonl"
    key = os.path.normcase(os.path.abspath(project))
    return folder() / f"{_stem(project)}-{hashlib.sha1(key.encode()).hexdigest()[:10]}.jsonl"


def _stem(project: str) -> str:
    return re.sub(r"[^\w-]+", "_", Path(project).stem)[:40] or "proyecto"


def _alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x1000, False, pid)     # solo preguntar por él
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return code.value == 259                            # sigue en marcha
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def _read(path: Path) -> list[dict]:
    """Lo escrito desde la última «Conversación nueva». Una línea cortada por un apagón se salta."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict] = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "new":
            out = []
        elif entry.get("type") != "project":
            out.append(entry)
    return out


def moved(old: str | Path, new: str | Path) -> None:
    """El proyecto cambió de nombre o de carpeta: su conversación va con él."""
    a, b = _path(str(old)), _path(str(new))
    try:
        with _lock:
            if a.is_file() and not b.exists():
                a.rename(b)
                _append(b, {"type": "project", "path": str(new)})
    except OSError:
        pass


def _find(project: str) -> Path:
    """Su archivo. Si movieron la carpeta desde Windows, el que se quedó sin proyecto con ese nombre."""
    path = _path(project)
    if project == MANAGER or path.exists():
        return path
    lost = []
    for other in folder().glob(f"{_stem(project)}-*.jsonl"):
        where = ""
        try:
            for line in other.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith('{"type": "project"'):
                    where = str(json.loads(line).get("path") or "")
        except (OSError, ValueError):
            continue
        if where and Path(where).name == Path(project).name and not Path(where).exists():
            lost.append(other)
    if len(lost) == 1:
        try:
            lost[0].rename(path)
            _append(path, {"type": "project", "path": project})
        except OSError:
            pass
    return path


def _append(path: Path, entry: dict, safe: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False, default=str) + "\n"
    with path.open("ab+") as out:
        if out.tell():                      # tras un apagón la última línea puede no tener final
            out.seek(-1, os.SEEK_END)
            if out.read(1) != b"\n":
                line = "\n" + line
        out.write(line.encode("utf-8", errors="replace"))
        if safe:
            out.flush()
            os.fsync(out.fileno())


class Chat:
    """La conversación de un proyecto, vista desde una ventana. Escribir nunca estropea el chat."""

    def __init__(self, project: str = "") -> None:
        self.project = project
        self.me = uuid.uuid4().hex[:8]
        self._path = _find(project) if project else None
        self._held: list[dict] = []         # sin proyecto guardado no hay dónde: espera a que lo haya
        self._answer = ""
        self._seen = 0                      # hasta dónde sabe la IA de esta ventana
        self._count = 0                     # cuántos sucesos se enseñaron
        self._shown: tuple[int, int] | None = None      # cómo estaba el archivo la última vez que se enseñó

    def adopt(self, project: str) -> None:
        """El dibujo sin guardar ya es un proyecto."""
        self.project, self._path = project, _find(project)
        held, self._held = self._held, []
        for entry in held:
            self._write(entry)

    def carry(self, project: str) -> "Chat":
        """Desde la ventana principal se creó o abrió `project`: lo hablado para eso pasa a su conversación.
        Sin proyecto era toda la charla, y se muda; desde otro proyecto, solo el encargo de ahora."""
        entries = self.entries()
        if self.project != MANAGER:
            asked = [i for i, e in enumerate(entries) if e.get("type") == "user"]
            entries = entries[asked[-1]:] if asked else []
        other = Chat(project)
        other.me, other._answer = self.me, self._answer
        for entry in entries:
            other._write({k: v for k, v in entry.items() if k != "pid"})
        if self.project == MANAGER:
            self._answer = ""
            self._write({"type": "new"})
        other.caught_up()
        return other

    def entries(self) -> list[dict]:
        with _lock:
            return _read(self._path) if self._path else list(self._held)

    # ---- escribir ----

    def said(self, text: str) -> None:
        self._write({"type": "user", "text": text}, safe=True)

    def add(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "text":
            self._answer += event.get("text") or ""
            return
        if self._answer.strip():
            self._write({"type": "text", "text": self._answer.strip()}, safe=True)
        self._answer = ""
        if kind in ("tool_call", "tool_result", "notice", "error"):
            self._write({k: event[k] for k in ("type", "step", "label", "detail", "activity", "ok", "outcome",
                                               "summary", "text", "fixes") if event.get(k) not in (None, "")})
        elif kind == "plan":
            self._write({"type": "plan", "steps": event.get("steps") or []})
        elif kind == "ask" and not event.get("permit") and event["questions"]:         # las opciones no vuelven a salir: quedan escritas
            self._write({"type": "text", "text": "\n\n".join(
                f"**{q['question']}**\n" + "\n".join(f"- {o['label']}" for o in q["options"]) for q in event["questions"])})
        elif kind == "done":
            self._write({"type": "done"}, safe=True)
            self.keep_view()

    def new(self) -> None:
        """Conversación nueva: lo anterior deja de contar."""
        self._answer = ""
        self._write({"type": "new"})
        self._seen = 0

    def _write(self, entry: dict, safe: bool = False) -> None:
        if self._path is None:
            self._held = [] if entry["type"] == "new" else [*self._held, entry]
            return
        try:
            with _lock:
                if not self._path.exists():
                    if entry["type"] == "new":
                        return
                    _append(self._path, {"type": "project", "path": self.project})
                elif self._path.stat().st_size > MAX_BYTES:
                    self._shrink()
                _append(self._path, {**entry, "by": self.me, "pid": os.getpid()}, safe)
        except OSError:
            pass

    def _shrink(self) -> None:
        keep, size = [], 0
        for entry in reversed(_read(self._path)):
            size += len(json.dumps(entry, ensure_ascii=False, default=str).encode("utf-8", errors="replace"))
            if size > MAX_BYTES // 2:
                break
            keep.append(entry)
        lines = [{"type": "project", "path": self.project}, *reversed(keep)]
        fresh = self._path.with_suffix(".tmp")
        fresh.write_text("".join(json.dumps(x, ensure_ascii=False, default=str) + "\n" for x in lines), encoding="utf-8",
                         errors="replace")
        fresh.replace(self._path)
        self._seen = min(self._seen, len(keep))

    # ---- leer ----

    def _stamp(self) -> tuple[int, int] | None:
        try:
            now = self._path.stat() if self._path else None
        except OSError:
            now = None
        return now and (now.st_mtime_ns, now.st_size)

    def news(self) -> dict | None:
        """La conversación, si otra ventana de este proyecto escribió algo desde la última vez."""
        stamp = self._stamp()
        if stamp is None or stamp == self._shown:
            return None
        before, entries = self._count, self.entries()
        if len(entries) >= before and all(e.get("by") == self.me for e in entries[before:]):
            self._shown, self._count = stamp, len(entries)
            return None
        return self.view()

    def keep_view(self) -> None:
        """Lo que se enseña, listo al lado del chat: el panel lo pinta al instante, sin encender este motor."""
        if self._path is None or not self._path.exists():
            return
        shown, count = self._shown, self._count
        view = self.view()
        self._shown, self._count = shown, count
        if view["cut"] or view["elsewhere"]:
            return                          # depende de quién siga vivo: eso se mira cada vez
        fresh = self._path.with_suffix(f".{self.me}")
        try:
            fresh.write_text(json.dumps({"type": "chat", "project": self.project, "size": self._path.stat().st_size, **view},
                                        ensure_ascii=False, default=str), encoding="utf-8", errors="replace")
            fresh.replace(self._path.with_suffix(".vista"))
        except OSError:
            fresh.unlink(missing_ok=True)

    def view(self) -> dict:
        """Lo que el panel vuelve a enseñar, y si la última respuesta se quedó a medias."""
        self._shown = self._stamp()
        entries = self.entries()
        self._count = len(entries)
        rows: list[dict] = []
        steps: dict[tuple, dict] = {}
        for e in entries:
            kind = e.get("type")
            if kind == "user":
                steps.clear()               # los números de paso empiezan otra vez en cada ventana
                rows.append({"role": "user", "text": e.get("text", "")})
            elif kind == "text":
                rows.append({"role": "ai", "text": e.get("text", "")})
            elif kind in ("notice", "error"):
                rows.append({"role": "notice", "text": e.get("text", "")})
            elif kind == "tool_call":
                row = {"role": "tool", "text": e.get("label", ""), "detail": e.get("detail", ""),
                       "activity": e.get("activity", ""), "ok": None}
                steps[e.get("by"), e.get("step")] = row
                rows.append(row)
            elif kind == "tool_result":
                if row := steps.get((e.get("by"), e.get("step"))):
                    row.update(ok=e.get("ok", True), outcome=e.get("outcome", ""), summary=e.get("summary", ""))
                for step in e.get("fixes") or []:
                    if row := steps.get((e.get("by"), step)):
                        row["fixed"] = True
        at, plan = next(((i, e.get("steps") or []) for i, e in reversed(list(enumerate(entries))) if e.get("type") == "plan"), (0, []))
        if all(s.get("state") == "done" for s in plan) and any(e.get("type") == "user" for e in entries[at:]):
            plan = []       # acabada, y ya se habla de otra cosa
        last = entries[-1] if entries else {}
        return {"rows": [r for r in rows if r["text"]][-SHOWN:], "cut": self.cut(entries), "plan": plan,
                "elsewhere": bool(last) and last.get("by") not in (None, self.me) and last.get("type") != "done"
                and _alive(int(last.get("pid") or 0))}

    @staticmethod
    def cut(entries: list[dict]) -> bool:
        """KiCad se cerró, o se fue la luz, con la IA contestando."""
        return bool(entries) and entries[-1].get("type") != "done" and not _alive(int(entries[-1].get("pid") or 0))

    def recall(self, fresh: bool) -> str:
        """Lo que la IA de esta ventana no sabe: todo si acaba de empezar, o lo hablado en la otra."""
        entries = self.entries()
        self._seen = self._seen if self._seen <= len(entries) else 0      # la otra ventana empezó de nuevo
        news = entries if fresh else [e for e in entries[self._seen:] if e.get("by") not in (None, self.me)]
        told = _tell(news)
        if not told:
            return ""
        if not fresh:
            return ("[Mientras tanto, en la otra ventana de este mismo proyecto (la del esquema o la de la placa) se habló e "
                    f"hizo esto:]\n{told}\n[Fin. El mensaje de ahora:]")
        cut = "\nTu última respuesta se cortó porque KiCad se cerró: puede haber un paso a medias." if self.cut(entries) else ""
        return ("[Esta conversación ya venía de antes en este proyecto. Esto es lo hablado y los pasos que diste tú, de lo más "
                "viejo a lo más nuevo. Cuéntalo como sabido: no lo vuelvas a preguntar ni a buscar. El diseño pudo cambiar "
                f"después: míralo antes de tocarlo.]\n{told}{cut}\n[Fin de lo anterior. El mensaje de ahora:]")

    def caught_up(self) -> None:
        self._seen = len(self.entries())


def _tell(entries: list[dict]) -> str:
    """La conversación en texto. Si es larga, el primer encargo y lo más nuevo."""
    lines: list[str] = []
    labels: dict[tuple, str] = {}
    for e in entries:
        kind, text = e.get("type"), str(e.get("text") or "").strip()
        if len(text) > LONG:
            text = f"{text[:LONG * 2 // 3]} […] {text[-LONG // 3:]}"
        if kind == "user":
            lines.append(f"Persona: {text}")
        elif kind == "text":
            lines.append(f"Tú: {text}")
        elif kind == "error":
            lines.append(f"(fallo: {text[:300]})")
        elif kind == "tool_call":
            labels[e.get("by"), e.get("step")] = " ".join(str(e.get(k) or "") for k in ("label", "detail")).strip()[:200]
        elif kind == "tool_result":
            what = labels.pop((e.get("by"), e.get("step")), "")
            result = str(e.get("summary") or "")[:300]
            if what:
                lines.append(f"- {what}" + (f": {result}" if result else "") + ("" if e.get("ok", True) else " (falló)"))
    lines += [f"- {what} (sin terminar)" for what in labels.values()]
    plan = next((e.get("steps") for e in reversed(entries) if e.get("type") == "plan"), None) or []
    if any(s.get("state") != "done" for s in plan):
        lines.append("(Tu lista de tareas quedó así: " + "; ".join(
            f"{s.get('text')} [{'hecha' if s.get('state') == 'done' else 'falta'}]" for s in plan) + ")")
    size, keep = 0, []
    for line in reversed(lines):
        size += len(line) + 1
        if size > TOLD:
            break
        keep.append(line)
    if len(keep) < len(lines):
        first = next((x for x in lines if x.startswith("Persona: ")), "")
        keep += ["[…]"] + ([first] if first and first not in keep else [])
    return "\n".join(reversed(keep))
