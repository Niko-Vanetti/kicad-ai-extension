# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo que la persona ve mientras la IA trabaja: su lista de tareas, cuánto lleva y las hojas de
datos que está leyendo. Salen como eventos «plan», «progress» y «show» del puente del panel."""

from __future__ import annotations

import base64
import re
import threading
from pathlib import Path
from typing import Any, Callable

from . import clips

STATES = ("todo", "doing", "done")
MAX_STEPS = 12
MAX_PAGES = 6           # de una lectura larga se enseñan las primeras
KEEP_IMAGES = 300
_OF = re.compile(r"(\d+) de (\d+)")

PLAN_PROMPT = """La persona ve tu lista de tareas en el chat (work_plan) y la va siguiendo:
- En cuanto sepas qué pide, si lleva más de un par de pasos, la apuntas entera, de tres a ocho tareas cortas en lenguaje
  llano («Leer los datasheets», «Dibujar la alimentación», «Pasar el ERC»), con la primera en doing.
- Al acabar cada una la vuelves a mandar con esa en done y la siguiente en doing. Solo va en done lo que está hecho y
  comprobado. Terminas la respuesta con todas en done, o dices por qué quedó alguna.
También ve la hoja que lees y las capturas que salen de ella. Después de leer un datasheet, y antes de usar sus datos,
apuntas con datasheet_note los que te quedas, todos los de esa pieza en una llamada: el valor que mandó en el diseño, con
la página y el renglón de donde sale."""


def _line(text: Any, most: int) -> str:
    return " ".join(str(text or "").split())[:most]


class Desk:
    def __init__(self) -> None:
        self.say: Callable[[dict], None] = lambda event: None
        self.plan: list[dict] = []
        self.made: set[str] = set()             # lo que se terminó en esta respuesta: "sch", "pcb"
        self._names: dict[str, str] = {}        # archivo del datasheet -> pieza
        self._asked = False
        self._part = 0.0
        self._show = 0
        self._last = ""                         # el último datasheet que se enseñó

    def begin(self) -> None:
        """Empieza una respuesta. Un plan a medias sigue valiendo: puede que solo pidan continuar."""
        self.made.clear()
        self._asked, self._part = False, 0.0
        if self.plan and all(s["state"] == "done" for s in self.plan):
            self.plan = []

    def halt(self) -> None:
        """La persona paró la respuesta: no se dibuja ni una página más."""
        self._show += 1

    def forget(self) -> None:
        self.plan = []

    # ---- la lista ----

    def set_plan(self, steps: list[dict]) -> dict:
        plan = [{"text": " ".join(str(s.get("text") or "").split())[:90],
                 "state": s.get("state") if s.get("state") in STATES else "todo"} for s in steps]
        plan = [s for s in plan if s["text"]][:MAX_STEPS]
        if not plan:
            raise ValueError("El plan necesita al menos una tarea con text.")
        self.plan, self._part, self._asked = plan, 0.0, True
        self.say({"type": "plan", "steps": plan})
        return {"done": sum(s["state"] == "done" for s in plan), "total": len(plan)}

    def ask(self, questions: list[dict]) -> dict:
        clean = []
        for q in questions[:4]:
            options = [{"label": _line(o.get("label"), 70), "about": _line(o.get("about"), 160)} for o in q.get("options") or []]
            options = [o for o in options if o["label"]][:4]
            if _line(q.get("question"), 240) and len(options) > 1:
                clean.append({"question": _line(q["question"], 240), "options": options})
        if not clean:
            raise ValueError("Cada pregunta lleva question y al menos dos opciones con label.")
        self.say({"type": "ask", "questions": clean})
        return {"asked": len(clean), "next": "La persona ya las tiene delante, con sus opciones. Termina aquí tu respuesta, "
                                             "sin repetirlas: lo que elija llega en su próximo mensaje."}

    def progress(self, detail: str) -> None:
        """Lo que lleva la tarea en marcha, si el detalle lo dice («Cable · 3 de 12»)."""
        if found := _OF.search(detail):
            now, total = int(found[1]), int(found[2])
            if 0 < now <= total:
                self._part = (now - 1) / total
                self.say({"type": "progress", "part": round(self._part, 3)})

    # ---- lo que lee ----

    def title(self, path: Any) -> str:
        """La pieza de ese PDF. Si no se bajó en esta conversación, lo que pone en su primera página."""
        path = Path(str(path or ""))
        key = path.name.lower()
        if not self._names.get(key):
            self._names[key] = clips.part_in(path) or ("Datasheet" if re.fullmatch(r"[0-9a-f]{12,}", path.stem) else path.stem)
        return self._names[key]

    def name(self, path: Any, part: str) -> None:
        self._names[Path(str(path)).name.lower()] = part

    def before(self, name: str, args: dict) -> None:
        if name == "datasheet_read":
            first = max(1, int(args.get("first_page") or 1))
            self.show(args.get("path"), range(first, max(first, int(args.get("last_page") or first)) + 1))
        elif name == "datasheet_page_image":
            self.show(args.get("path"), [int(args.get("page") or 1)], args.get("region"))

    def after(self, name: str, args: dict, result: Any) -> Any:
        if not isinstance(result, dict):
            return result
        self._found(args, result)
        if name == "datasheet_download" and result.get("path"):
            if args.get("part"):
                self.name(result["path"], str(args["part"]))
            self.show(result["path"], [1])
        elif name == "sch_draw" and result.get("done"):
            self.made.add("sch")
        elif name == "pcb_make" and "errores" in result and not result.get("no_cabe"):
            self.made.add("pcb")
        if not self._asked and not self.plan and name in ("sch_look", "sch_find_symbol", "sch_hierarchy", "pcb_look", "pcb_shop"):
            self._asked = True                  # una vez: si es un recado de un paso, no hace falta
            return {**result, "plan": "Si esto lleva varios pasos, apunta ahora tu lista con work_plan: la persona la sigue."}
        return result

    def plan_view(self, path: str, title: str) -> None:
        """Un plano que hizo la IA, en el mismo sitio donde se ven los datasheets."""
        self.name(path, title)
        self.show(path, [1])

    def _found(self, args: dict, result: dict) -> None:
        """Si la IA apunta un dato con su cita, se enseña de dónde salió."""
        path = next((v for v in (args.get("path"), args.get("pdf"), result.get("path"), self._last)
                     if str(v or "").lower().endswith(".pdf")), None)
        quotes = clips.quotes_in(args) if path else {}
        if quotes:
            self.show(path, sorted(quotes), quotes=quotes)

    def show(self, path: Any, pages, region=None, quotes: dict[int, list[tuple[str, str]]] | None = None) -> None:
        """Dibuja esas páginas con sus recortes y las enseña. En su hilo: la lectura no espera por ellas."""
        path = Path(str(path or "")).expanduser()
        pages = list(pages)
        if not path.is_file():
            return
        self._show += 1
        self._last = str(path)
        turn, say = self._show, self.say

        def run() -> None:
            from .components.pdf_image import page_image
            title, shown = self.title(path), 0
            for page in pages[:MAX_PAGES]:
                if turn != self._show:          # ya lee otra cosa
                    return
                try:
                    image = _keep(path, page, None, page_image)
                    cuts = clips.cut(path, page, image.parent, image.stem, (quotes or {}).get(page), region)
                except Exception:  # noqa: BLE001  (es solo para mirar: sin ella se sigue igual)
                    return
                if turn != self._show:
                    return
                shown += 1
                say({"type": "show", "title": title, "page": page, "image": str(image),
                     "first": shown == 1, "clips": cuts, "path": str(path)})
        threading.Thread(target=run, daemon=True, name="ver-datasheet").start()


def page_of(path: str, page: int) -> dict:
    """Una página cualquiera de ese PDF, para quien quiere comprobarlo por su cuenta."""
    from .components import pdf_image
    file = Path(path).expanduser()
    if not file.is_file():
        raise FileNotFoundError("Ese PDF ya no está en el equipo.")
    with pdf_image._lock:
        doc = pdf_image._pdfium().PdfDocument(str(file))
        total = len(doc)
        doc.close()
    page = max(1, min(int(page), total))
    return {"type": "page", "page": page, "pages": total, "image": str(_keep(file, page, None, pdf_image.page_image))}


def _keep(path: Path, page: int, region, draw: Callable) -> Path:
    from .components.library import default_root
    folder = default_root().parent / "cache" / "paginas"
    cut = "" if not region else "-" + "-".join(f"{round(float(v) * 1000)}" for v in region)
    out = folder / f"{re.sub(r'[^A-Za-z0-9]+', '_', path.stem)[:60]}-{page}{cut}.png"
    if out.is_file() and out.stat().st_mtime >= path.stat().st_mtime:
        return out
    data = base64.b64decode(draw(path, page, region)["_images"][0]["data"])
    folder.mkdir(parents=True, exist_ok=True)
    old = sorted(folder.glob("*.png"), key=lambda p: p.stat().st_mtime)
    for one in old[:max(0, len(old) - KEEP_IMAGES)]:
        one.unlink(missing_ok=True)
    fresh = out.with_suffix(f".{threading.get_ident()}")
    fresh.write_bytes(data)
    fresh.replace(out)
    return out


def register_desk_tools(tool: Callable, desk: Desk) -> None:
    @tool("work_plan",
          "Tu lista de tareas de este encargo, a la vista de la persona en el chat. Mándala entera cada vez, con el estado "
          "de cada tarea: todo (falta), doing (en marcha, solo una) o done (hecha y comprobada).",
          {"steps": {"type": "array", "items": {
              "type": "object", "required": ["text", "state"], "additionalProperties": False,
              "properties": {"text": {"type": "string", "description": "En pocas palabras, sin tecnicismos"},
                             "state": {"type": "string", "enum": list(STATES)}}}}}, ["steps"])
    def _(args) -> Any:
        return desk.set_plan(args["steps"])

    @tool("ask_person",
          "Consulta a la persona decisiones del diseño: las contesta con un clic. Úsala solo cuando lo que elija cambia lo "
          "que haces. Después de llamarla terminas la respuesta y esperas.",
          {"questions": {"type": "array", "items": {
              "type": "object", "required": ["question", "options"], "additionalProperties": False, "properties": {
                  "question": {"type": "string", "description": "Corta y concreta"},
                  "options": {"type": "array", "description": "De dos a cuatro, primero la que recomiendas", "items": {
                      "type": "object", "required": ["label", "about"], "additionalProperties": False, "properties": {
                          "label": {"type": "string", "description": "La opción, en pocas palabras"},
                          "about": {"type": "string", "description": "Su ventaja y su coste, con números"}}}}}}}},
          ["questions"])
    def _(args) -> Any:
        return desk.ask(args["questions"])

    @tool("datasheet_note",
          "Apunta los datos que te quedas de un datasheet: la persona los ve debajo de la captura de donde salen. Solo se "
          "enseñan los que llevan una cita que está de verdad en esa página.",
          {"path": {"type": "string", "description": "La ruta del PDF"},
           "part": {"type": "string", "description": "Número de pieza"},
           "notes": {"type": "array", "items": {
               "type": "object", "required": ["page", "quote", "says"], "additionalProperties": False, "properties": {
                   "page": {"type": "integer", "description": "Página del PDF, contando desde 1"},
                   "quote": {"type": "string", "description": "Texto literal de esa página, copiado de datasheet_read"},
                   "says": {"type": "string", "description": "El dato y para qué lo usas, en una frase corta: «Aguanta 30 V: "
                                                             "sobra para el motor de 12 V»"}}}}}, ["path", "part", "notes"])
    def _(args) -> Any:
        from .layout.rules import quote_in_pdf
        path = str(Path(str(args["path"])).expanduser())
        desk.name(path, args["part"])
        lost = [n["quote"] for n in args["notes"] if not quote_in_pdf(path, int(n["page"]), str(n["quote"]))]
        return {"noted": len(args["notes"]) - len(lost),
                **({"not_found": lost, "next": "Esas citas no están en su página: cópialas tal cual."} if lost else {})}
