"""Herramientas del chat para crear, buscar, vincular y compartir componentes
simulados. Se registran desde kicad_ai/tools.py."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .builder import build_component, derive_component
from .community import CommunityIndex, SharePolicy, ShareQueue, offer_share
from .datasheet import read_pdf_text
from .families import FAMILIES, get_family
from .kicad_link import sim_fields
from .library import LocalLibrary, rank_equivalents
from .record import ComponentRecord, sha256_file
from .runner import find_runner

# Una sola cola por proceso: el chat pide subidas y la ventana las aprueba.
SHARE_QUEUE = ShareQueue()
SHARE_POLICY = SharePolicy()

_FAMILY = {"type": "string", "enum": sorted(FAMILIES),
           "description": "Familia del componente"}
_VALUES = {"type": "object",
           "description": "Valores leídos del datasheet, en unidades SI, con los nombres "
                          "que da component_family_schema"}
_SOURCES = {"type": "object",
            "description": "Para cada valor, de dónde sale: {'rds_on': 'p. 2, tabla "
                           "Electrical Characteristics'}"}
_PIN_MAP = {"type": "object",
            "description": "Pinout del encapsulado según el datasheet: número de pin -> pin "
                           "del modelo, por ejemplo {'1': 'G', '2': 'D', '3': 'S'}"}
_LINKS = {"type": "object",
          "description": "Símbolos y footprints que YA existen en las bibliotecas de KiCad, "
                         "de extensiones o del usuario y que encajan con la pieza: "
                         "{'symbols': ['Device:Q_NMOS'], 'footprints': [...]}. No se "
                         "crean símbolos ni footprints nuevos."}
_PROPIO = {"type": "boolean",
           "description": "true si es una pieza propia (un semiconductor inventado, un "
                          "diseño interno) sin número de parte público: se queda solo en "
                          "el equipo. false (por defecto) para piezas de fabricante, que "
                          "se comparten con la base comunitaria."}


def _summary(rec: ComponentRecord, path: Path | None = None) -> dict:
    v = rec.validation
    out = {"id": rec.id, "version": rec.version, "model_name": rec.model["name"],
           "params": rec.model["params"], "estimates": rec.model.get("estimates", []),
           "validated": bool(v.get("passed")), "checks": v.get("checks", []),
           "simulator": v.get("simulator"), "derived_from": rec.derived_from}
    if v.get("skipped"):
        out["warning"] = v["skipped"]
    if path:
        out["saved_in_local_library"] = path.name
    return out


def register_component_tools(tool: Callable, library: LocalLibrary | None = None,
                             index: CommunityIndex | None = None,
                             queue: ShareQueue | None = None,
                             runner_factory: Callable = find_runner,
                             policy: SharePolicy | None = None,
                             backend_factory: Callable | None = None) -> None:
    library = library or LocalLibrary()
    index = index or CommunityIndex()
    queue = queue or SHARE_QUEUE
    policy = policy or SHARE_POLICY

    def _save_and_share(rec: ComponentRecord) -> dict:
        out = _summary(rec, library.save(rec))
        out["community"] = offer_share(rec, queue, policy, backend_factory)
        return out

    @tool("component_families",
          "Familias de modelos generales disponibles. Cada familia comparte las "
          "matemáticas: dos piezas equivalentes solo cambian sus valores del datasheet.")
    def _(args):
        return [{"family": f.id, "title": f.title, "sim_device": f.sim_device,
                 "sim_type": f.sim_type, "model_pins": f.pins} for f in FAMILIES.values()]

    @tool("component_family_schema",
          "Qué valores hay que leer del datasheet para una familia, con unidades y reglas. "
          "Úsalo antes de leer el datasheet.",
          {"family": _FAMILY}, ["family"])
    def _(args):
        return get_family(args["family"]).schema()

    @tool("datasheet_read",
          "Extrae el texto de un datasheet en PDF por páginas, con su huella SHA-256. "
          "Lee las tablas de características; las curvas y los dibujos se miran con datasheet_page_image.",
          {"path": {"type": "string", "description": "Ruta del PDF en el equipo"},
           "first_page": {"type": "integer", "description": "Primera página (1 por defecto)"},
           "last_page": {"type": "integer", "description": "Última página"}},
          ["path"])
    def _(args):
        return read_pdf_text(args["path"], int(args.get("first_page", 1)),
                             args.get("last_page"))

    @tool("datasheet_page_image",
          "Te enseña una página de un datasheet (PDF) como imagen, para mirar un ejemplo de "
          "layout, un patrón de vías, un plano o una curva. Con region amplías una parte. Usa "
          "antes datasheet_read o datasheet_layout_pages para saber qué página pedir.",
          {"path": {"type": "string", "description": "Ruta del PDF en el equipo"},
           "page": {"type": "integer", "description": "Número de página"},
           "region": {"type": "array", "items": {"type": "number"},
                      "description": "[x0, y0, x1, y1] de 0 a 1, desde arriba a la izquierda"}},
          ["path", "page"])
    def _(args):
        from .pdf_image import page_image
        return page_image(args["path"], args["page"], args.get("region"))

    @tool("component_search",
          "Busca un componente simulado antes de crearlo: primero en la biblioteca local, "
          "luego en la base comunitaria. Con family y specs propone equivalentes cuyo "
          "modelo se puede reutilizar cambiando solo los valores que difieren.",
          {"mpn": {"type": "string", "description": "Número de parte del fabricante"},
           "family": _FAMILY,
           "specs": {"type": "object", "description": "Valores clave de la pieza buscada"},
           "polarity": {"type": "string", "description": "'n' o 'p' para MOSFET"}})
    def _(args):
        result: dict[str, Any] = {"community_configured": index.configured}
        if args.get("mpn"):
            result["local"] = library.find_mpn(args["mpn"])
            try:
                result["community"] = index.find_mpn(args["mpn"]) if index.configured else []
            except Exception as exc:  # sin red no se corta la búsqueda local
                result["community_error"] = str(exc)
        if args.get("family") and args.get("specs"):
            fam, specs = args["family"], args["specs"]
            pol = args.get("polarity")
            result["local_equivalents"] = rank_equivalents(fam, specs, library.entries(), 5, pol)
            if index.configured:
                try:
                    result["community_equivalents"] = index.equivalents(fam, specs, 5, pol)
                except Exception as exc:
                    result["community_error"] = str(exc)
        result["hint"] = ("distance < 0.1: casi igual, usa component_derive con los valores "
                          "que cambian. Si no hay nada parecido, crea uno con component_build.")
        return result

    @tool("component_build",
          "Crea el componente simulado desde los valores del datasheet: calcula los "
          "parámetros SPICE de la familia, los afina con ngspice y comprueba cada valor "
          "contra el datasheet. Lo guarda en la biblioteca local del usuario. Si es una "
          "pieza de fabricante se comparte con la base comunitaria según lo que la "
          "persona eligió en la ventana Componentes; las piezas propias nunca salen.",
          {"family": _FAMILY, "mpn": {"type": "string"},
           "manufacturer": {"type": "string"},
           "package": {"type": "string", "description": "Encapsulado, por ejemplo TO-220AB"},
           "values": _VALUES, "sources": _SOURCES, "pin_map": _PIN_MAP, "links": _LINKS,
           "datasheet_path": {"type": "string", "description": "PDF usado (para su huella)"},
           "datasheet_url": {"type": "string", "description": "Enlace oficial del datasheet"},
           "propio": _PROPIO},
          ["family", "mpn", "manufacturer", "values", "sources", "pin_map"])
    def _(args):
        ds = {}
        if args.get("datasheet_url"):
            ds["url"] = args["datasheet_url"]
        if args.get("datasheet_path"):
            ds["sha256"] = sha256_file(Path(args["datasheet_path"]).expanduser())
        rec = build_component(args["family"], args["mpn"], args["manufacturer"],
                              args["values"], args["pin_map"], args["sources"],
                              runner_factory(), args.get("package", ""), ds,
                              args.get("links"),
                              origin="propio" if args.get("propio") else "fabricante")
        return _save_and_share(rec)

    @tool("component_derive",
          "Crea una pieza equivalente a partir de otra ya existente cambiando solo los "
          "valores que su datasheet da distintos (por ejemplo rds_on de un MOSFET). "
          "Las matemáticas de la familia se reutilizan.",
          {"base_id": {"type": "string", "description": "id del componente base"},
           "mpn": {"type": "string"}, "manufacturer": {"type": "string"},
           "changes": _VALUES, "sources": _SOURCES, "pin_map": _PIN_MAP,
           "package": {"type": "string"},
           "datasheet_url": {"type": "string"}, "propio": _PROPIO},
          ["base_id", "mpn", "manufacturer", "changes", "sources"])
    def _(args):
        base = library.get(args["base_id"])
        if base is None and index.configured:
            base = index.fetch(args["base_id"])
        if base is None:
            raise KeyError(f"No encuentro {args['base_id']}")
        ds = {"url": args["datasheet_url"]} if args.get("datasheet_url") else None
        rec = derive_component(base, args["mpn"], args["manufacturer"], args["changes"],
                               args["sources"], runner_factory(), args.get("pin_map"),
                               args.get("package"), ds,
                               "propio" if args.get("propio") else "fabricante")
        return _save_and_share(rec)

    @tool("component_use_community",
          "Descarga un componente de la base comunitaria a la biblioteca local.",
          {"id": {"type": "string"}}, ["id"])
    def _(args):
        if not index.configured:
            raise RuntimeError("La base comunitaria todavía no está configurada")
        rec = index.fetch(args["id"])
        return _summary(rec, library.save(rec))

    @tool("component_sim_fields",
          "Campos de simulación de KiCad 10 (Sim.Device, Sim.Type, Sim.Params, Sim.Pins y, "
          "para subcircuitos, Sim.Library y Sim.Name) para asignar el modelo a un símbolo "
          "que ya está en el esquemático. symbol_pin_map: número de pin del símbolo -> pin "
          "del modelo, si el símbolo numera distinto que el encapsulado.",
          {"id": {"type": "string"},
           "symbol_pin_map": {"type": "object"}},
          ["id"])
    def _(args):
        rec = library.get(args["id"])
        if rec is None:
            raise KeyError(f"No está en la biblioteca local: {args['id']}")
        fields = sim_fields(rec, args.get("symbol_pin_map"))
        out = {"fields": fields, "existing_symbols": rec.kicad.get("symbols", []),
               "existing_footprints": rec.kicad.get("footprints", [])}
        if "Sim.Library" in fields:
            out["note"] = ("Este modelo es un subcircuito: KiCad lo lee del archivo "
                           f"{fields['Sim.Library']} en la carpeta del proyecto.")
        return out

    @tool("component_share_request",
          "Vuelve a pedir la subida de un componente de fabricante de la biblioteca local "
          "(por ejemplo, tras corregirlo). NO decide: la subida sigue lo que la persona "
          "eligió en la ventana Componentes. Las piezas propias nunca se suben.",
          {"id": {"type": "string"}}, ["id"])
    def _(args):
        rec = library.get(args["id"])
        if rec is None:
            raise KeyError(f"No está en la biblioteca local: {args['id']}")
        return offer_share(rec, queue, policy, backend_factory)
