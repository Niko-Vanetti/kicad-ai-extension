"""Herramientas part_*: la IA busca una pieza que KiCad no trae y crea lo que le falte."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

from ..components import coverage
from ..components.agent_tools import _AGAIN, shared_already
from . import board, easyeda, shelf
from .footprint import picture
from .symbol import TYPES, clean_pins

_XY = {"type": "number"}
_PINS = {"type": "array", "description": "Todos los pines, de la tabla de pines del datasheet",
         "items": {"type": "object", "required": ["num", "name", "type"], "properties": {
             "num": {"type": "string", "description": "Número, o varios del mismo nombre: 5,6,8,9"},
             "name": {"type": "string", "description": "Como en el datasheet; negado: ~{SLEEP}"},
             "type": {"type": "string", "enum": list(TYPES)},
             "side": {"type": "string", "enum": ["left", "right", "top", "bottom"],
                      "description": "Solo si no te vale el reparto normal: entradas a la izquierda, "
                                     "salidas a la derecha, alimentación arriba, masa abajo"}}}}
_FOOTPRINT = {
    "type": "object",
    "description": "Una de tres, en este orden: {kicad: 'Package_SO:SOIC-8_3.9x4.9mm_P1.27mm'} si "
                   "KiCad ya la trae; {lcsc: 'C6183902'} si está dibujada en internet; {pads: [...]} "
                   "si no, copiada del dibujo «land pattern» del datasheet",
    "properties": {
        "kicad": {"type": "string"}, "lcsc": {"type": "string"},
        "pads": {"type": "array", "items": {"type": "object", "properties": {
            "num": {"type": "string"},
            "shape": {"type": "string", "enum": ["rect", "roundrect", "oval", "circle", "polygon"]},
            "x": _XY, "y": {"type": "number", "description": "mm desde el centro; crece hacia abajo"},
            "w": _XY, "h": _XY, "rot": _XY, "drill": _XY,
            "zone": {"type": "string", "enum": ["solid", "relief"], "description": "solid en los pads de calor o de "
                     "mucha corriente; relief donde el datasheet pide alivio térmico"},
            "paste": {"type": "object", "description": "Pasta por ventanas, del plano «solder paste»: {grid: [3, 2], "
                      "cover: 0.7} o {windows: [[x, y, w, h], ...]} con el centro medido desde el de la huella"},
            "mask": {"type": "object", "description": "Solo si el plano marca «metal under solder mask»: el pad lleva las "
                     "medidas del cobre (línea a trazos) y aquí van las aberturas de la máscara, {windows: [[x, y, w, h], "
                     "...]}. Una abertura con forma se hace con varias ventanas que se tocan"},
            "points": {"type": "array", "description": "polygon: [[x, y], ...] en mm",
                       "items": {"type": "array", "items": {"type": "number"}}},
            "row": {"type": "object", "description": "Una fila de pads iguales (w, h y shape van en el pad): el "
                    "número y el centro del primero, cuántos son y lo que avanza cada uno",
                    "properties": {"first": {"type": "integer"}, "count": {"type": "integer"},
                                   "step": {"type": "integer"}, "x": _XY, "y": _XY,
                                   "dx": _XY, "dy": _XY}}}}},
        "vias": {"type": "array", "description": "Vías térmicas y de potencia dentro de la huella (con pads o lcsc)",
                 "items": {"type": "object", "required": ["pad", "drill"], "properties": {
                     "pad": {"type": "string"}, "drill": _XY, "size": _XY,
                     "points": {"type": "array", "description": "Los sitios que marca el plano: [[x, y], ...]",
                                "items": {"type": "array", "items": {"type": "number"}}},
                     "pitch": {"type": "number", "description": "Si el datasheet solo da la separación, llena el pad"}}}}}}
_CITE = {"covers": {"type": "array", "items": {"type": "string", "enum": sorted(coverage.BOARD_TOPICS)}},
         "quote": {"type": "string", "description": "Frase o rótulo literal del datasheet"}, "page": {"type": "integer"}}
_PADS = {"type": "array", "items": {"type": "string"}, "description": "Números de pad"}
_BOARD = {
    "type": "object",
    "description": "Todo lo que el datasheet exige alrededor de la pieza. Viaja con ella: el esquema avisa si falta una "
                   "pieza externa y la placa se comprueba sola contra estas reglas.",
    "properties": {
        "external": {"type": "array", "description": "Una fila por pieza externa", "items": {
            "type": "object", "required": ["part", "pins", "covers", "quote", "page"], "properties": {
                "part": {"type": "string", "enum": sorted(board.PARTS)},
                "value": {"type": "number", "description": "F, Ω o H. Si lo decide el diseño, usa depends"},
                "depends": {"type": "string", "description": "Cómo se calcula su valor"},
                "pins": {**_PADS, "description": "Los pads que une. Uno solo si el otro lado depende del diseño; pon "
                                                 "primero el pad al que tiene que quedar pegada"},
                "rating_v": {"type": "number"}, "max_mm": {"type": "number", "description": "Solo si el datasheet da "
                                                           "la distancia; «lo más cerca posible» va sin número"},
                "optional": {"type": "boolean"}, **_CITE}}},
        "rules": {"type": "array", "items": {"type": "object", "required": ["kind", "pins", "value", "covers", "quote",
                                                                            "page"], "properties": {
            "kind": {"type": "string", "enum": sorted(board.KINDS), "description": "; ".join(
                f"{k}: {v}" for k, v in board.KINDS.items())},
            "pins": _PADS, "value": {"type": "number"}, "layers": {"type": "array", "items": {"type": "string"}}, **_CITE}}},
        "notes": {"type": "array", "description": "Solo para " + ", ".join(sorted(board.NOTES_OK)), "items": {
            "type": "object", "properties": {"text": {"type": "string"}, **_CITE}}},
        "skip": {"type": "array", "description": "Lo que el datasheet nombra pero esta pieza no lleva, con la frase "
                 "literal que lo dice", "items": {"type": "object", "required": ["topic", "skip", "quote"], "properties": {
                     "topic": {"type": "string"}, "quote": {"type": "string"},
                     "skip": {"type": "string", "enum": sorted(coverage.REASONS)}}}}}}
_MEASURES = {"type": "array",
             "description": "Medidas del plano del datasheet con las que se comprueba la huella, al "
                            "menos tres: el paso {pads: ['1','2'], dx: 0, dy: 0.5, source: 'p. 60'}, la "
                            "distancia entre filas {pads: ['1','12'], dx: 3.25, source} y el tamaño de un "
                            "pad {pad: '1', w: 0.65, h: 0.25, source}. Se copian del plano, no de la "
                            "huella: si no cuadran, la huella está mal.",
             "items": {"type": "object", "required": ["source"], "properties": {
                 "pads": {"type": "array", "items": {"type": "string"}}, "pad": {"type": "string"},
                 "dx": _XY, "dy": _XY, "w": _XY, "h": _XY, "source": {"type": "string"}}}}
_BODY = {"type": "object", "description": "Cuerpo en mm, del plano mecánico: w en x, l en y, h la "
         "altura, standoff lo que se separa de la placa", "properties": {
             "w": _XY, "l": _XY, "h": _XY, "standoff": _XY}}


def refresh(link, project: Callable[[], str] | None = None) -> str:
    """Que el editor abierto y el buscador vean lo que se acaba de crear. '' si fue bien."""
    from ..components import panel
    from ..draw.link import EditorError, EditorStopped
    opened = project() if project else ""
    folder = str(Path(opened).parent) if opened else None
    panel.catalog(folder, refresh=True)
    if link is None or not link.ready:
        return "Se verá en KiCad al abrir el esquema y pedir la pieza."
    try:
        link.do("library", name=shelf.NICK, symbols=str(shelf.symbols_file()),
                footprints=str(shelf.footprints_dir()))
    except EditorStopped:
        raise
    except EditorError as err:
        return f"KiCad todavía no ve la biblioteca {shelf.NICK}: {err}"
    return ""


def kicad_footprints(libs, words: str, limit: int = 12) -> list[str]:
    terms = [t for t in re.split(r"[\s,]+", words.lower()) if t]
    found = []
    for lib, folder in libs.fp.items():
        if lib == shelf.NICK or not folder.is_dir():
            continue
        for path in folder.glob("*.kicad_mod"):
            if all(t in path.stem.lower() for t in terms):
                found.append(f"{lib}:{path.stem}")
    return sorted(found, key=len)[:limit]


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def shops(mpn: str, source=None) -> list[dict]:
    """La pieza en LCSC; de la primera con dibujo se cuenta qué trae."""
    from ..fab.stock import JlcSearchSource
    want = _plain(mpn)
    found = [p for p in (source or JlcSearchSource()).search(mpn, limit=20)
             if want in _plain(p.mfr) or _plain(p.mfr) in want][:6]
    out, drawn = [], False
    for p in found:
        row: dict[str, Any] = {"lcsc": p.lcsc, "mpn": p.mfr, "package": p.package, "stock": p.stock,
                               "description": p.description[:160]}
        if not drawn:
            try:
                got = easyeda.fetch(p.lcsc)
                drawn = True
                row["drawing"] = {"package": got["package"], "pads": len(got["pads"]),
                                  "pins": {x["num"]: x["name"] for x in got["pins"]},
                                  "body_mm": got["body"], "model3d": bool(got["model"])}
            except (ValueError, KeyError, IndexError, TypeError) as err:
                row["drawing"] = f"no hay: {err}"
        out.append(row)
    return out


def register_part_tools(tool: Callable, link=None, project: Callable[[], str] | None = None) -> None:
    def folder() -> str | None:
        opened = project() if project else ""
        return str(Path(opened).parent) if opened else None

    @tool("part_find",
          "Busca una pieza por su número: el símbolo en las bibliotecas de KiCad, su modelo de "
          "simulación en este equipo y en la base compartida, y su huella y su 3D en internet "
          "(LCSC/EasyEDA). Es lo primero cuando la persona quiere usar una pieza concreta. Con "
          "package busca además huellas de KiCad por las palabras de su nombre.",
          {"mpn": {"type": "string", "description": "Número de pieza, p. ej. DRV8145-Q1"},
           "package": {"type": "string", "description": "p. ej. HTSSOP-28 EP o VQFN 16 3.5x5.5"}},
          ["mpn"])
    def _(args):
        from ..components.community import CommunityIndex
        from ..components.library import LocalLibrary
        from ..components.panel import search
        from ..modules.kicad_libs import LibIndex
        mpn, out = args["mpn"], {}
        hits = search(mpn, folder(), limit=8)["hits"]
        out["kicad_symbols"] = [{k: h[k] for k in ("lib_id", "description", "footprint", "sim")
                                 if h.get(k)} for h in hits]
        out["models_here"] = [e["id"] for e in LocalLibrary().find_mpn(mpn)]
        for key, look in (("models_shared", lambda: [e["id"] for e in CommunityIndex().find_mpn(mpn)]),
                          ("internet", lambda: shops(mpn))):
            try:
                out[key] = look()
            except Exception as err:  # noqa: BLE001  (sin red se sigue con lo demás)
                out[key] = f"no respondió: {err}"
        if args.get("package"):
            out["kicad_footprints"] = kicad_footprints(LibIndex(folder()), args["package"])
        out["next"] = ("Con modelo compartido: component_use_community lo trae con su símbolo y su huella. "
                       "Sin símbolo en KiCad: baja el datasheet, lee la tabla de pines y el plano, y "
                       "créalo con part_make. Sin modelo de simulación: component_build.")
        return out

    @tool("datasheet_topics",
          "Todo lo que un datasheet dice que hace o necesita la pieza, con sus páginas: umbrales, límites, protecciones, "
          "tiempos, piezas externas, vías, cobre, pasta. Es la lista que part_make (tipo board) y component_build (tipo "
          "sim) te exigen completa. Pídela antes de crear una pieza.", {"path": {"type": "string"}}, ["path"])
    def _(args):
        return {"topics": coverage.topics(args["path"]),
                "parameters": [f"p. {p['page']} {p['symbol']}: {p['title']} [{len(p['rows'])}]"
                               for p in coverage.parameters(args["path"])],
                "parameters_note": "Cada fila de las tablas eléctricas, con cuántas líneas de valores tiene. Todas van "
                                   "en el modelo o en coverage con skip.",
                "skip": coverage.REASONS,
                "never_skip": sorted(coverage.HARD)}

    @tool("part_make",
          "Crea para una pieza de fabricante lo que KiCad no trae: símbolo, huella y modelo 3D, en la "
          f"biblioteca {shelf.NICK} de este equipo (las de KiCad no se tocan). Todo sale del datasheet, "
          "nunca de memoria. La huella se comprueba con las medidas del plano y te la enseño para "
          "que la compares con él (datasheet_page_image): el pin 1, el orden y los pads grandes. Si "
          "no hay 3D publicado, lo creo con las medidas del cuerpo. No da la pieza por hecha si falta algo de "
          "lo que su datasheet pide para la placa (board y vias). Repetirla corrige la pieza.",
          {"mpn": {"type": "string", "description": "Número de pieza completo, con el encapsulado"},
           "description": {"type": "string", "description": "Qué es, en una línea"},
           "prefix": {"type": "string", "description": "Letra de la referencia: U, Q, J..."},
           "package": {"type": "string"}, "pins": _PINS, "footprint": _FOOTPRINT,
           "measures": _MEASURES, "body": _BODY, "board": _BOARD,
           "datasheet_path": {"type": "string", "description": "El PDF descargado: con él se comprueba cada cita"},
           "datasheet_url": {"type": "string", "description": "Enlace oficial del PDF"},
           "rehacer": _AGAIN},
          ["mpn", "description", "pins", "footprint", "measures", "body", "board", "datasheet_path",
           "datasheet_url"])
    def _(args):
        from ..components.community import CommunityIndex
        from ..modules.kicad_libs import LibIndex
        if not args.get("rehacer") and (done := shared_already(CommunityIndex(), args["mpn"], whole=True)):
            return done
        cad = {k: args[k] for k in ("description", "prefix", "package", "pins", "footprint", "measures",
                                    "body") if args.get(k)}
        pdf = args.get("datasheet_path")
        if not pdf:
            raise ValueError("Falta datasheet_path: el PDF oficial (datasheet_download)")
        if not cad.get("pins"):
            raise ValueError("Faltan los pines: lista vacía")
        numbers = [n for p in clean_pins(cad["pins"]) for n in p["num"]]
        cad["board"] = board.clean(args.get("board"), numbers, pdf)
        out = shelf.make(args["mpn"], cad, LibIndex(folder()), args["datasheet_url"])
        pads, body = out.pop("pads"), out.pop("body")
        out["missing"] = board.gaps(pdf, cad, pads, bool(cad["footprint"].get("kicad")))
        if out["ok"] and out["missing"]:
            out.update(ok=False, next="La pieza no está hecha: el datasheet pide lo de missing. Lee esas páginas (los "
                                      "dibujos, con datasheet_page_image) y repite part_make con todo puesto.")
        elif out["ok"]:
            shelf.save_cad(args["mpn"], cad)
            out["model_pins"] = shelf.model_pins(cad["pins"])
            if note := refresh(link, project):
                out["notes"].append(note)
            out["next"] = ("Compara la imagen con el plano del datasheet. Si algo no es igual, repite "
                           "part_make corregido. Después dale su simulación con component_build "
                           "(family chip, el mismo mpn): usa los nombres de model_pins.")
        out["_images"] = [picture(pads, body)]
        return out


__all__ = ["register_part_tools", "refresh"]
