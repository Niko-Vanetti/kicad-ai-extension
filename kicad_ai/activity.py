# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo que hace la IA, contado para la persona: qué busca, qué calcula y qué encontró.

Cada herramienta tiene un tipo de trabajo (el panel lo anima), un título y un detalle sacado de
sus argumentos. Al terminar se resume el resultado con datos que de verdad devolvió."""

from __future__ import annotations

import dis
import re
import threading
from collections import defaultdict, deque
from pathlib import PurePath
from typing import Any, Iterator
from urllib.parse import urlparse

from providers.base import tool_error

# Prefijo -> (tipo de trabajo, título). Gana el primero que coincida.
_KINDS = (
    ("search_web", "web", "Buscando en internet"),
    ("google_web_search", "web", "Buscando en internet"),
    ("WebSearch", "web", "Buscando en internet"),
    ("WebFetch", "web", "Leyendo una página"),
    ("read_url", "web", "Leyendo una página"),
    ("web_fetch", "web", "Leyendo una página"),
    ("web_search", "web", "Buscando en internet"),
    ("project_list", "read", "Mirando tus proyectos"),
    ("project_blocks", "read", "Buscando un bloque ya hecho"),
    ("sch_reuse", "draw", "Reutilizando un bloque"),
    ("project_create", "draw", "Creando el proyecto"),
    ("project_add_board", "draw", "Añadiendo la placa"),
    ("project_open", "read", "Abriendo el proyecto"),
    ("project_editor", "draw", "Preparando el dibujo"),
    ("context_add", "read", "Abriendo lo que me diste"),
    ("context_search", "read", "Buscando en tu contexto"),
    ("context_", "read", "Mirando tu contexto"),
    ("folder_write", "draw", "Escribiendo en tu carpeta"),
    ("github_link", "web", "Vinculando tu GitHub"),
    ("github_publish", "web", "Subiendo el proyecto a GitHub"),
    ("github_", "web", "Mirando tu GitHub"),
    ("work_plan", "check", "Apuntando la lista de tareas"),
    ("ask_person", "check", "Consultándote"),
    ("sch_look", "read", "Mirando el esquema"),
    ("sch_find_symbol", "parts", "Buscando un símbolo"),
    ("sch_draw", "draw", "Dibujando en el esquema"),
    ("sch_hierarchy", "draw", "Montando la hoja principal"),
    ("sch_undo", "draw", "Deshaciendo en el esquema"),
    ("pcb_look", "read", "Mirando la placa"),
    ("pcb_shop", "fab", "Eligiendo las piezas en la tienda"),
    ("pcb_make", "route", "Haciendo la placa"),
    ("pcb_outline", "draw", "Preparando el contorno de la placa"),
    ("pcb_move", "draw", "Moviendo piezas de la placa"),
    ("pcb_swap", "route", "Cambiando una pieza de la placa"),
    ("pcb_check", "check", "Pasando el DRC"),
    ("pcb_undo", "draw", "Deshaciendo en la placa"),
    ("datasheet_topics", "sheet", "Listando todo lo que pide el datasheet"),
    ("sch_check", "check", "Pasando el ERC"),
    ("part_find", "parts", "Buscando la pieza"),
    ("part_make", "parts", "Creando símbolo, huella y 3D"),
    ("component_search", "parts", "Buscando componentes"),
    ("component_build", "sim", "Creando su simulación"),
    ("component_get", "parts", "Mirando un modelo"),
    ("component_", "parts", "Trabajando con componentes"),
    ("datasheet_download", "sheet", "Bajando la hoja de datos"),
    ("datasheet_", "sheet", "Leyendo el datasheet"),
    ("rules_", "sheet", "Leyendo las reglas de diseño"),
    ("calc_", "calc", "Calculando"),
    ("sim_show", "sim", "Encendiendo la simulación"),
    ("sim_run", "sim", "Simulando el circuito"),
    ("sim_view", "sim", "Midiendo en la simulación"),
    ("sim_", "sim", "Preparando la simulación"),
    ("board_simulate", "sim", "Simulando la placa"),
    ("esd_", "sim", "Revisando la protección ESD"),
    ("module_sim", "sim", "Simulando el módulo"),
    ("route_", "route", "Enrutando la placa"),
    ("chip_limits_save", "sheet", "Guardando la ficha del chip"),
    ("chip_limits", "sheet", "Mirando cuánta tensión aguanta"),
    ("layout_rules_save", "sheet", "Guardando reglas del datasheet"),
    ("layout_", "check", "Comprobando la colocación"),
    ("audit_", "check", "Auditando la placa"),
    ("board_review", "check", "Revisando la placa"),
    ("board_", "read", "Leyendo la placa"),
    ("kicad_", "read", "Leyendo la placa"),
    ("fab_", "fab", "Revisando la fabricación"),
    ("firmware_", "firmware", "Trabajando con el firmware"),
    ("module_add", "draw", "Añadiendo el módulo"),
    ("module_place", "draw", "Colocando el módulo"),
    ("module_", "parts", "Trabajando con el módulo"),
    ("live_apply", "draw", "Aplicando el cambio"),
    ("live_undo", "draw", "Deshaciendo el cambio"),
    ("live_", "read", "Trabajando sobre la placa"),
)

_TITLES = {
    "calc_led_resistor": "Calculando la resistencia del LED",
    "calc_voltage_divider": "Calculando el divisor",
    "calc_trace_width": "Calculando el ancho de pista",
    "calc_microstrip": "Calculando la impedancia",
    "calc_spacing": "Calculando la separación",
    "calc_critical_length": "Calculando la longitud crítica",
    "calc_i2c_pullup": "Calculando las pull-up del I²C",
    "calc_snap_fit": "Calculando el encaje",
    "firmware_build": "Compilando el firmware",
    "firmware_read_code": "Leyendo el programa",
    "firmware_write_code": "Escribiendo el programa",
    "firmware_devices": "Buscando placas enchufadas",
    "firmware_flash": "Grabando la placa",
    "firmware_run": "Corriendo el firmware",
    "fab_check_stock": "Consultando existencias",
    "fab_find_substitutes": "Buscando un sustituto",
    "fab_export": "Preparando los archivos de fabricación",
    "datasheet_page_image": "Mirando una figura del datasheet",
}

_UNITS = (("_ohm", "Ω"), ("_mm", "mm"), ("_mw", "mW"), ("_ma", "mA"), ("_pf", "pF"), ("_nh", "nH"),
          ("_ns", "ns"), ("_ps", "ps"), ("_khz", "kHz"), ("_hz", "Hz"), ("_pct", "%"), ("_v", "V"),
          ("_a", "A"), ("_w", "W"))
_QUERY = ("query", "Query", "q", "search_query", "mpn", "family", "part", "net", "ref")
_ADDRESS = ("url", "Url", "URL")
_FILES = ("path", "pcb_path", "schematic", "project")
MAX_DETAIL = 140


def _short(text: Any) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= MAX_DETAIL else text[:MAX_DETAIL - 1].rstrip() + "…"


def _num(value: float) -> str:
    return f"{value:.4g}".replace(".", ",")


def _quantity(key: str, value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or "_per_" in key:
        return None
    unit = next((u for suffix, u in _UNITS if key.lower().endswith(suffix)), None)
    if unit is None:
        return None
    if unit == "Ω" and abs(value) >= 1000:
        return f"{_num(value / 1000)} kΩ"
    return f"{_num(value)} {unit}"


def _quantities(values: dict, skip=(), limit: int = 3) -> list[str]:
    found = [q for k, v in values.items() if k not in skip and (q := _quantity(k, v))]
    return found[:limit]


def describe(name: str, args: Any) -> dict:
    """{activity, label, detail} de una herramienta que empieza."""
    args = args if isinstance(args, dict) else {}
    kind, label = "tool", "Trabajando"
    for prefix, activity, title in _KINDS:
        if name.startswith(prefix):
            kind, label = activity, title
            break
    label = _TITLES.get(name, label)

    detail = ""
    if name.startswith("calc_"):
        detail = " · ".join(_quantities(args, limit=4))
    elif name == "sch_draw":
        steps = args.get("steps")
        if isinstance(steps, list):
            detail = "1 paso" if len(steps) == 1 else f"{len(steps)} pasos"
    elif name == "project_editor":
        detail = "Placa" if args.get("editor") == "board" else "Esquema"
    elif name == "project_blocks":
        detail = f"«{args['query']}»" if args.get("query") else ""
    elif name == "sch_reuse":
        detail = str(args.get("block") or "").rpartition("|")[2].removesuffix(".kicad_sch")
    elif name.startswith("project_"):
        detail = PurePath(str(args.get("name") or args.get("project") or "").replace("\\", "/")).name
    elif address := next((args[k] for k in _ADDRESS if args.get(k)), None):
        parsed = urlparse(str(address))
        detail = parsed.netloc.removeprefix("www.") or str(address)
    elif words := next((args[k] for k in _QUERY if isinstance(args.get(k), str) and args[k]), None):
        detail = f"«{words}»" if kind in ("web", "parts") else words
    elif file := next((args[k] for k in _FILES if isinstance(args.get(k), str) and args[k]), None):
        detail = PurePath(file.replace("\\", "/")).name
        pages = [args.get("page") or args.get("first_page"), args.get("last_page")]
        if pages[0]:
            detail += f", página {pages[0]}" if not pages[1] or pages[1] == pages[0] else \
                f", páginas {pages[0]} a {pages[1]}"
    return {"activity": kind, "label": label, "detail": _short(detail)}


_COUNTED = (("matches", "resultado", "resultados"), ("results", "resultado", "resultados"),
            ("symbols", "símbolo", "símbolos"), ("violations", "aviso", "avisos"),
            ("issues", "aviso", "avisos"), ("findings", "aviso", "avisos"),
            ("problems", "aviso", "avisos"), ("parts", "pieza", "piezas"),
            ("blocks", "bloque", "bloques"),
            ("pages", "página", "páginas"), ("substitutes", "candidato", "candidatos"))


def summarize(name: str, args: Any, result: Any) -> str:
    """Lo que salió, en pocas palabras. Vacío si no hay nada claro que contar."""
    args = args if isinstance(args, dict) else {}
    if isinstance(result, list):
        if name.startswith("kicad_list"):
            return f"{len(result)} {'redes' if 'nets' in name else 'huellas'}"
        return "sin resultados" if not result else f"{len(result)} resultados" \
            if len(result) > 1 else "1 resultado"
    if not isinstance(result, dict):
        return ""
    if error := result.get("error"):
        return _short(error)
    if result.get("board_open") is False or (name == "live_context" and result.get("placa_abierta") is False):
        return "todavía no hay placa" if "no existe" in str(result.get("why")) else "la placa no está abierta"
    if name == "project_editor":
        return {"started": "encargo pasado a su chat",
                "waiting": "su chat está ocupado: el encargo espera en su caja"}.get(
                    str(result.get("task")), "abierto")
    if _unfinished(result):                 # la pieza se hizo, pero todavía no vale
        missing = len(result.get("missing") or [])
        wrong = sum(not c.get("passed", True) for c in result.get("checks") or [] if isinstance(c, dict))
        return "aún no vale: " + (f"{missing} {'punto' if missing == 1 else 'puntos'} del datasheet sin hacer" if missing
                                  else f"{wrong} {'prueba no pasa' if wrong == 1 else 'pruebas no pasan'}")
    if name in ("project_create", "project_open", "project_add_board"):
        parts = PurePath(str(result.get("folder") or "").replace("\\", "/")).parts
        return _short("en …/" + "/".join(parts[-2:])) if parts else ""
    if name.startswith("calc_"):
        return " · ".join(_quantities(result, skip=args))
    if name == "sch_hierarchy" and isinstance(sheets := result.get("sheets"), dict):
        return ", ".join(sheets)
    if name == "sch_draw" and isinstance(done := result.get("done"), (list, int)):
        count = done if isinstance(done, int) else len(done)
        failed = len(result.get("failed") or [])
        if failed and not count:
            return "no salió" if failed == 1 else "no salió ningún paso"
        text = "1 paso hecho" if count == 1 else f"{count} pasos hechos"
        return text + (f" · {failed} sin hacer" if failed else "")
    if name == "sch_check" and "errors" in result:
        counts = [(len(result.get(k) or []), one, many) for k, one, many in
                  (("errors", "error", "errores"), ("warnings", "aviso", "avisos"))]
        return " · ".join(f"{n} {one if n == 1 else many}" for n, one, many in counts if n) or "sin errores"
    for key, one, many in _COUNTED:
        value = result.get(key)
        if isinstance(value, (list, dict)):
            count = len(value)
            return f"sin {many}" if not count else f"1 {one}" if count == 1 else f"{count} {many}"
    return ""


def _unfinished(result: Any) -> bool:
    return isinstance(result, dict) and result.get("saved") is False \
        and bool(result.get("missing") or result.get("checks"))


_WEB = {401: "esa página pide entrar con una cuenta", 403: "esa página no deja que la lea un programa",
        404: "esa página no existe", 410: "esa página ya no existe"}
_ABSENT = re.compile(r"(no encuentro|no está en la biblioteca|no existe|la placa no tiene)", re.I)


def _raised_here(error: BaseException) -> bool:
    """La herramienta rechazó algo a propósito (un `raise` nuestro), no reventó por su cuenta."""
    tb = error.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    if tb is None or not str(tb.tb_frame.f_globals.get("__name__", "")).startswith("kicad_ai"):
        return False
    return dis.opname[tb.tb_frame.f_code.co_code[tb.tb_lasti]] == "RAISE_VARARGS"


def outcome(name: str, args: Any, error: BaseException) -> str:
    """Qué clase de tropiezo es, para no enseñar todo como un fallo:

    "missing": lo que buscaba no está. "retry": la IA lo pidió mal, se le dice y ella lo corrige.
    "error": algo falló de verdad. Ante la duda, "error": un fallo no se disimula."""
    values = [v for v in args.values() if isinstance(v, str)] if isinstance(args, dict) else []
    if getattr(error, "code", None) in _WEB:
        return "missing"
    if isinstance(error, FileNotFoundError):
        # Solo si es el archivo que pidió la IA: que falte un programa sí es un fallo.
        return "missing" if any(v and (v in str(error) or PurePath(v).name in str(error)) for v in values) \
            else "error"
    if isinstance(error, ArithmeticError) and name.startswith("calc_"):
        return "retry"
    if not _raised_here(error):
        return "error"
    text = tool_error(error)
    if _ABSENT.match(text):
        return "missing"
    if isinstance(error, (ValueError, KeyError)) or type(error).__name__ in ("SchematicError", "PcbError") \
            or text.startswith("Ya existe"):
        return "retry"
    return "error"


def _about(name: str, args: Any) -> tuple | None:
    """Sobre qué trabaja la llamada, para saber si un intento posterior es el mismo."""
    if not isinstance(args, dict):
        return None
    keys = (*_QUERY, "id", "base_id", "name", *_ADDRESS, *_FILES)
    found = next((args[k] for k in keys if isinstance(args.get(k), str) and args[k]), None)
    return (name, found) if found else None


class Narrator:
    """Convierte los eventos de un proveedor en pasos numerados con su detalle y su resultado."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._summaries: dict[str, deque] = defaultdict(deque)
        self._open: list[tuple[int, str, tuple | None]] = []
        self._retries: dict[tuple, list[int]] = {}      # lo devuelto a la IA y aún sin corregir
        self._last = 0

    def finished(self, name: str, args: dict, result: Any) -> None:
        """Una herramienta de KiCad acabó (puede ser en el hilo del servidor MCP)."""
        with self._lock:
            self._summaries[name].append((summarize(name, args, result),
                                          "retry" if _unfinished(result) or (
                                              name == "firmware_write_code" and isinstance(result, dict)
                                              and result.get("error")) else ""))

    def failed(self, name: str, args: dict, error: BaseException) -> None:
        with self._lock:
            self._summaries[name].append((
                _WEB.get(getattr(error, "code", None)) or _short(tool_error(error)), outcome(name, args, error)))

    def begin(self) -> None:
        with self._lock:
            self._summaries.clear()
        self._open.clear()
        self._retries.clear()

    def next(self) -> "Narrator":
        """Otro narrador que sigue la numeración: el de una respuesta parada ya no cuenta."""
        other = Narrator()
        other._last = self._last
        return other

    @property
    def current(self) -> int | None:
        opened = list(self._open)
        return opened[-1][0] if opened else None

    def follow(self, event: dict) -> dict:
        kind, name = event.get("type"), str(event.get("name") or "")
        if kind == "tool_call":
            self._last += 1
            self._open.append((self._last, name, _about(name, event.get("input"))))
            return {"type": "tool_call", "name": name, "step": self._last,
                    **describe(name, event.get("input"))}
        if kind == "tool_result":
            found = next((i for i, (_, n, _) in enumerate(self._open) if n == name),
                         0 if self._open else None)
            step, _, about = self._open.pop(found) if found is not None else (0, "", None)
            with self._lock:
                waiting = self._summaries.get(name)
                # Sin apunte, la herramienta no llegó a correr: la IA escribió mal la llamada.
                text, how = waiting.popleft() if waiting else \
                    ("", "") if event.get("ok", True) else ("la llamada llegó mal escrita", "retry")
            out = {**event, "step": step, "summary": text}
            if how:
                out["outcome"] = how
            if about and how == "retry":
                self._retries.setdefault(about, []).append(step)
            elif about and event.get("ok", True) and (fixed := self._retries.pop(about, None)):
                out["fixes"] = fixed
            return out
        return event

    def close(self) -> Iterator[dict]:
        """Pasos que el proveedor dejó sin cerrar."""
        for step, name, _ in self._open:
            yield {"type": "tool_result", "name": name, "step": step, "ok": True, "summary": ""}
        self._open.clear()

