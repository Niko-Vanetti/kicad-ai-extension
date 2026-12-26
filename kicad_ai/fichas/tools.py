"""Herramientas del chat para las fichas de funcionamiento de los chips."""

from __future__ import annotations

from ..components.agent_tools import shared_already
from ..components.community import CommunityIndex
from . import KINDS, download, find, load, save, share

_SOURCE = {"type": "object", "required": ["page", "quote"], "properties": {
    "page": {"type": "integer", "description": "Página del PDF, contando desde 1"},
    "quote": {"type": "string", "description": "Texto literal de esa página donde está el número, "
              "copiado de datasheet_read"}}}


def register_ficha_tools(tool) -> None:
    @tool("chip_limits",
          "Con cuánta tensión trabaja y cuánta aguanta un chip o módulo, por sus pines de "
          "alimentación. Sale de fichas comprobadas contra la hoja de datos oficial.",
          {"part": {"type": "string", "description": "Nombre de la pieza, p. ej. ESP32-S3-WROOM-1"}},
          ["part"])
    def _(args):
        ficha = find([args["part"]], load())
        if ficha is None:
            return {"found": False, "next": "No hay ficha. Baja la hoja oficial con "
                    "datasheet_download, léela y guárdala con chip_limits_save."}
        return {"found": True, "name": ficha.name, "maker": ficha.maker, "validated": ficha.validated,
                "datasheet": ficha.url, "note": ficha.note,
                "supplies": [{"pins": list(r.pins), "max_v": r.max_v, "min_v": r.min_v,
                              "typ_v": r.typ_v, "top_v": r.top_v} for r in ficha.rails]}

    @tool("datasheet_download",
          "Encuentra y baja sola la hoja de datos de una pieza y devuelve su ruta, lista para datasheet_read, y "
          "su enlace. Basta con part: prueba al fabricante, las bibliotecas de KiCad, el catálogo de LCSC y "
          "la copia archivada del mismo PDF. Con url prueba antes ese enlace. El PDF se borra "
          "solo al día siguiente. Nunca le pidas a la persona que descargue nada.",
          {"part": {"type": "string", "description": "Número de pieza, p. ej. PRTR5V0U2X"},
           "url": {"type": "string", "description": "Enlace, si ya lo tienes"}})
    def _(args):
        from .hojas import obtain
        got = obtain(args.get("part") or "", args.get("url") or "")
        if args.get("part") and (done := shared_already(CommunityIndex(), args["part"])):
            got["note"] = " ".join(filter(None, (got["note"], "Ojo: " + done["next"])))
        return {"path": str(got["path"]), "url": got["url"],
                **({"note": got["note"]} if got["note"] else {})}

    @tool("chip_limits_save",
          "Guarda la ficha de tensiones de un chip leída de su hoja de datos. Cada número lleva su "
          "página y su cita literal; se comprueba que la cita esté en el PDF y que el número esté "
          "en la cita, y si no, se rechaza. max_v es el máximo absoluto; min_v, typ_v y top_v, el "
          "rango con el que trabaja.",
          {"id": {"type": "string", "description": "En minúsculas con guiones: esp32-s3"},
           "name": {"type": "string"}, "maker": {"type": "string"},
           "kind": {"type": "string", "enum": list(KINDS)},
           "parts": {"type": "array", "items": {"type": "string"},
                     "description": "Cómo empieza el nombre de las piezas a las que vale"},
           "rails": {"type": "array", "items": {
               "type": "object", "required": ["pins", "max_v", "max_source"], "properties": {
                   "pins": {"type": "array", "items": {"type": "string"},
                            "description": "Nombres de los pines en el símbolo; * al final para "
                                           "los que empiezan igual: VDD*"},
                   "max_v": {"type": "number"}, "min_v": {"type": "number"},
                   "typ_v": {"type": "number"}, "top_v": {"type": "number"},
                   "max_source": _SOURCE, "work_source": _SOURCE}}},
           "datasheet_url": {"type": "string", "description": "Enlace oficial del PDF"},
           "note": {"type": "string"}},
          ["id", "name", "maker", "kind", "parts", "rails", "datasheet_url"])
    def _(args):
        data = {k: args[k] for k in ("id", "name", "maker", "kind", "parts", "rails", "note")
                if args.get(k)}
        data["datasheet"] = {"url": args["datasheet_url"]}
        out = save(data, download(args["datasheet_url"]))
        return {**out, **share(out["saved"])}
