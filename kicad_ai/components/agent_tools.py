"""Herramientas del chat para crear, buscar, vincular y compartir componentes
simulados. Se registran desde kicad_ai/tools.py."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..parts import shelf
from . import chip, coverage
from .builder import build_chip, build_component, derive_component
from .community import CommunityIndex, SharePolicy, ShareQueue, offer_share
from .datasheet import read_pdf_text
from .families import FAMILIES, get_family
from .kicad_link import MODELS_FILE, sim_fields, update_model
from .library import LocalLibrary, default_root, rank_equivalents
from .record import ComponentRecord, sha256_file, version_key
from .runner import find_runner

# Una sola cola por proceso: el chat pide subidas y la ventana las aprueba.
SHARE_QUEUE = ShareQueue(lambda: default_root().parent / "por-compartir")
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
                         "{'symbols': ['Device:Q_NMOS'], 'footprints': [...]}. Si KiCad no los "
                         "trae, se crean antes con part_make."}
_CHIP = {
    "function": {"type": "string", "description": "chip: qué hace, en pocas palabras y en genérico: "
                 "«medio puente con medida de corriente»"},
    "body": {"type": "array", "items": {"type": "string"},
             "description": "chip: líneas SPICE del modelo (ver component_family_schema)"},
    "tests": {"type": "array", "items": {"type": "object"},
              "description": "chip: pruebas contra el datasheet, con cases para los niveles (ver component_family_schema)"},
    "assumed": {"type": "object", "description": "chip: valores que el datasheet no da"},
    "estimates": {"type": "array", "items": {"type": "string"},
                  "description": "chip: qué se supuso y qué no hace el modelo"},
    "coverage": {"type": "array", "description": "chip: una fila por cada tema tipo sim de datasheet_topics: {topic, "
                 "value: el valor que manda en él, tests: [las pruebas que lo comprueban]}, o {topic, skip, quote}. topic "
                 "también puede ser el símbolo de una fila de parameters",
                 "items": {"type": "object", "required": ["topic"], "properties": {
                     "topic": {"type": "string"}, "value": {"type": "string"},
                     "tests": {"type": "array", "items": {"type": "string"}},
                     "skip": {"type": "string", "enum": sorted(coverage.REASONS)}, "quote": {"type": "string"}}}},
    "base_id": {"type": "string", "description": "chip: id de una pieza que funciona igual. Se "
                "reutilizan su body y sus tests, y solo das los values del nuevo datasheet"}}
_PROPIO = {"type": "boolean",
           "description": "true si es una pieza propia (un semiconductor inventado, un "
                          "diseño interno) sin número de parte público: se queda solo en "
                          "el equipo. false (por defecto) para piezas de fabricante, que "
                          "se comparten con la base comunitaria."}


_AGAIN = {"type": "string",
          "description": "Solo si la pieza ya está en la base compartida y hay que hacerla de nuevo: qué "
                         "está mal en la que hay"}


def shared_already(index: CommunityIndex, mpn: str, whole: bool = False) -> dict | None:
    """Lo que contestan las herramientas que crean, si otra persona ya hizo esa pieza. `whole`: solo
    cuenta si trae también su símbolo y su huella. Sin red no se frena el trabajo."""
    try:
        found = [e for e in index.find_mpn(mpn) if e.get("validated")] if index.configured else []
        if whole:
            found = [e for e in found if index.fetch(e["id"]).cad]
    except (OSError, ValueError, KeyError):
        return None
    if not found:
        return None
    return {"ok": False, "saved": False, "already_shared": [e["id"] for e in found],
            "next": f"Esa pieza ya está hecha y comprobada en la base compartida. Tráela con "
                    f"component_use_community(id=\"{found[0]['id']}\"). Hazla de nuevo solo si tiene un error: "
                    "repite con rehacer y di cuál."}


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
                             backend_factory: Callable | None = None,
                             refresh: Callable[[], str] | None = None,
                             project: Callable[[], str] | None = None) -> None:
    """refresh: hace que el editor abierto vea la biblioteca de piezas creadas."""
    library = library or LocalLibrary()
    index = index or CommunityIndex()
    queue = queue or SHARE_QUEUE
    policy = policy or SHARE_POLICY

    def _dress(rec: ComponentRecord, out: dict) -> dict:
        """El símbolo creado en este equipo lleva ya su simulación, y el proyecto, el modelo."""
        fields = sim_fields(rec)
        if shelf.set_fields(shelf.safe_name(rec.mpn), fields):
            out["symbol"] = f"{shelf.NICK}:{shelf.safe_name(rec.mpn)}"
            note = refresh() if refresh else ""
            out["use"] = note or ("Ponlo con sch_draw: ese símbolo ya trae su huella, su 3D y su "
                                  "simulación.")
        else:
            out["fields"] = fields
        opened = project() if project else ""
        if opened and (Path(opened).parent / MODELS_FILE).is_file():
            update_model(Path(opened).parent, rec)
        return out

    def _base(rec_id: str) -> ComponentRecord:
        rec = library.get(rec_id)
        if rec is None and index.configured:
            rec = index.fetch(rec_id)
        if rec is None:
            raise KeyError(f"No encuentro {rec_id}")
        return rec

    def _save_and_share(rec: ComponentRecord) -> dict:
        try:                    # una corrección lleva una versión mayor que la que ya hay
            there = [e for e in index.entries() if e["id"] == rec.id] if index.configured else []
        except (OSError, ValueError):
            there = []
        before = library.get(rec.id)
        known = [e["version"] for e in there] + ([before.version] if before and queue.knows(before) else [])
        if known and (top := max(map(version_key, known))) >= version_key(rec.version):
            rec.version = f"{top[0]}.{top[1]}.{top[2] + 1}"
        out = _dress(rec, _summary(rec, library.save(rec)))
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
        if args["family"] == chip.FAMILY:
            return chip.GUIDE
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
          "modelo se puede reutilizar cambiando solo los valores que difieren. Para un integrado "
          "(family chip) da function y pins: devuelve los que funcionan parecido, para no "
          "escribir otro modelo desde cero.",
          {"mpn": {"type": "string", "description": "Número de parte del fabricante"},
           "family": _FAMILY,
           "specs": {"type": "object", "description": "Valores clave de la pieza buscada"},
           "polarity": {"type": "string", "description": "'n' o 'p' para MOSFET"},
           "function": {"type": "string", "description": "chip: qué hace, en pocas palabras"},
           "pins": {"type": "array", "items": {"type": "string"},
                    "description": "chip: nombres de sus pines"}})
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
        if args.get("function"):
            pool = {e["id"]: e for e in library.entries()}
            try:
                pool = {**{e["id"]: e for e in index.entries()}, **pool}
            except Exception as exc:
                result["community_error"] = str(exc)
            result["similar"] = chip.similar(args["function"], args.get("pins") or [], pool.values())
            result["hint"] = ("Si alguno funciona igual, míralo con component_get y usa component_build "
                              "con base_id: solo das los valores de la pieza nueva. Si no, escribe el "
                              "modelo con component_family_schema(chip).")
            return result
        result["hint"] = ("distance < 0.1: casi igual, usa component_derive con los valores "
                          "que cambian. Si no hay nada parecido, crea uno con component_build.")
        return result

    @tool("component_get",
          "El modelo completo de una pieza, de este equipo o de la base compartida: valores, cuerpo "
          "SPICE, pruebas, suposiciones y, en board, el circuito que el datasheet pide alrededor, ya "
          "calculado y con su página. Para reutilizarlo en otra que funciona parecido.",
          {"id": {"type": "string"}}, ["id"])
    def _(args):
        rec = _base(args["id"])
        return {"id": rec.id, "values": rec.values, "sources": rec.sources, "package": rec.package,
                "pin_map": rec.kicad["pin_map"], "datasheet": rec.datasheet.get("url", ""),
                **({"board": rec.cad["board"]} if (rec.cad or {}).get("board") else {}),
                "model": rec.model, "derived_from": rec.derived_from}

    @tool("component_build",
          "Crea el componente simulado desde los valores del datasheet: calcula los "
          "parámetros SPICE de la familia, los afina con ngspice y comprueba cada valor "
          "contra el datasheet. Lo guarda en la biblioteca local del usuario. Si es una "
          "pieza de fabricante se comparte con la base comunitaria según lo que la "
          "persona eligió en «Colocar símbolos», botón «Compartir modelos»; las piezas propias nunca salen. Para un "
          "integrado cualquiera usa family chip: escribes su comportamiento y sus pruebas, y se "
          "guarda solo si todas pasan.",
          {"family": _FAMILY, "mpn": {"type": "string"},
           "manufacturer": {"type": "string"},
           "package": {"type": "string", "description": "Encapsulado, por ejemplo TO-220AB"},
           "values": _VALUES, "sources": _SOURCES, "pin_map": _PIN_MAP, "links": _LINKS, **_CHIP,
           "datasheet_path": {"type": "string", "description": "PDF usado (para su huella)"},
           "datasheet_url": {"type": "string", "description": "Enlace oficial del datasheet"},
           "propio": _PROPIO, "rehacer": _AGAIN},
          ["family", "mpn", "manufacturer", "values", "sources"])
    def _(args):
        if not args.get("propio") and not args.get("rehacer") and (done := shared_already(index, args["mpn"])):
            return done
        ds = {}
        if args.get("datasheet_url"):
            ds["url"] = args["datasheet_url"]
        if args.get("datasheet_path"):
            ds["sha256"] = sha256_file(Path(args["datasheet_path"]).expanduser())
        origin = "propio" if args.get("propio") else "fabricante"
        cad = shelf.load_cad(args["mpn"])
        if args["family"] == chip.FAMILY:
            pin_map = args.get("pin_map") or (shelf.model_pins(cad["pins"]) if cad else None)
            if not pin_map:
                raise ValueError("Falta pin_map (número de pin -> nombre), o crea antes la pieza con "
                                 "part_make y el mismo mpn")
            pdf = args.get("datasheet_path")
            if origin == "fabricante" and not pdf:
                raise ValueError("Falta datasheet_path: con el PDF se comprueba que no quede nada fuera")
            rec = build_chip(args["mpn"], args["manufacturer"], args["values"], pin_map,
                             args["sources"], args.get("function", ""), args.get("body"),
                             args.get("tests"), args.get("package", ""), ds, args.get("assumed"),
                             args.get("estimates"),
                             _base(args["base_id"]) if args.get("base_id") else None, cad, origin,
                             args.get("coverage"))
            if not rec.validation["passed"]:
                return {"saved": False, "checks": rec.validation["checks"],
                        "next": "Corrige el cuerpo del modelo (o el valor mal leído) y repite. No "
                                "cambies lo que el datasheet dice que debe salir."}
            nc = {pin_map[n] for p in (cad or {}).get("pins", []) if p["type"] == "no_connect"
                  for n in str(p["num"]).split(",") if n in pin_map}
            left = coverage.gaps(pdf, rec.model, rec.values, pin_map, nc, rec.sources)
            if not left:
                left = chip.unproven(rec.model, rec.values)
            if left:
                return {"saved": False, "missing": left, "checks": rec.validation["checks"],
                        "next": "Las pruebas pasan, pero el modelo no hace todo lo que dice el datasheet. Añade al "
                                "cuerpo y a las pruebas cada punto de missing (component_family_schema trae recetas "
                                "probadas) y repite con todo."}
            return _save_and_share(rec)
        if not args.get("pin_map"):
            raise ValueError("Falta pin_map: número de pin -> pin del modelo")
        rec = build_component(args["family"], args["mpn"], args["manufacturer"],
                              args["values"], args["pin_map"], args["sources"],
                              runner_factory(), args.get("package", ""), ds,
                              args.get("links"), origin=origin)
        rec.cad = cad
        return _save_and_share(rec)

    @tool("component_derive",
          "Crea una pieza equivalente a partir de otra ya existente cambiando solo los "
          "valores que su datasheet da distintos (por ejemplo rds_on de un MOSFET). "
          "Las matemáticas de la familia se reutilizan.",
          {"base_id": {"type": "string", "description": "id del componente base"},
           "mpn": {"type": "string"}, "manufacturer": {"type": "string"},
           "changes": _VALUES, "sources": _SOURCES, "pin_map": _PIN_MAP,
           "package": {"type": "string"},
           "datasheet_url": {"type": "string"}, "propio": _PROPIO, "rehacer": _AGAIN},
          ["base_id", "mpn", "manufacturer", "changes", "sources"])
    def _(args):
        if not args.get("propio") and not args.get("rehacer") and (done := shared_already(index, args["mpn"])):
            return done
        base = _base(args["base_id"])
        if base.family == chip.FAMILY:
            raise ValueError("Para un chip usa component_build con base_id")
        ds = {"url": args["datasheet_url"]} if args.get("datasheet_url") else None
        rec = derive_component(base, args["mpn"], args["manufacturer"], args["changes"],
                               args["sources"], runner_factory(), args.get("pin_map"),
                               args.get("package"), ds,
                               "propio" if args.get("propio") else "fabricante")
        rec.cad = shelf.load_cad(args["mpn"])
        return _save_and_share(rec)

    @tool("component_use_community",
          "Trae un componente de la base comunitaria a este equipo: su modelo de simulación y, si "
          "KiCad no los trae, su símbolo, su huella y su 3D.",
          {"id": {"type": "string"}}, ["id"])
    def _(args):
        if not index.configured:
            raise RuntimeError("La base comunitaria todavía no está configurada")
        rec = index.fetch(args["id"])
        out = _summary(rec, library.save(rec))
        if rec.cad:
            from ..modules.kicad_libs import LibIndex
            made = shelf.make(rec.mpn, rec.cad, LibIndex(), rec.datasheet.get("url", ""))
            if not made["ok"]:
                return {**out, "error": "No pude crear su huella: " + "; ".join(made["errors"])}
            shelf.save_cad(rec.mpn, rec.cad)
            out.update({k: made[k] for k in ("footprint", "model3d")})
        return _dress(rec, out)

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
          "eligió en «Colocar símbolos», botón «Compartir modelos». Las piezas propias nunca se suben.",
          {"id": {"type": "string"}}, ["id"])
    def _(args):
        rec = library.get(args["id"])
        if rec is None:
            raise KeyError(f"No está en la biblioteca local: {args['id']}")
        return offer_share(rec, queue, policy, backend_factory)
