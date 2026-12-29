"""La biblioteca «KiCad_AI» de cada equipo: ~/.kicad-ai/biblioteca. Las de KiCad no se tocan."""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..modules import sexpr
from . import easyeda
from .body import body_wrl
from .footprint import add_vias, check, clean_pads, footprint_text, pads_of
from .symbol import clean_pins, symbol_text

NICK = "KiCad_AI"
_HEAD = '(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "kicad_ai")\n\t(generator_version "10.0")\n'


def home() -> Path:
    from ..components.library import default_root
    return default_root().parent / "biblioteca"


def symbols_file() -> Path:
    return home() / f"{NICK}.kicad_sym"


def footprints_dir() -> Path:
    return home() / f"{NICK}.pretty"


def models_dir() -> Path:
    return home() / f"{NICK}.3dshapes"


def safe_name(text: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._+-]+", "_", text).strip("_.")
    if not name:
        raise ValueError("La pieza necesita un nombre")
    return name[:80]


def save_symbol(name: str, text: str) -> None:
    """Añade o cambia un símbolo sin tocar los demás."""
    path = symbols_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    others = []
    if path.is_file():
        tree = sexpr.parse(path.read_text(encoding="utf-8"))
        others = [sexpr.dumps(s) for s in sexpr.children(tree, "symbol") if str(s[1]) != name]
    sexpr.parse(text)                           # si no se lee, no se guarda
    temp = path.with_suffix(".tmp")
    temp.write_text(_HEAD + "\n".join([*others, text]) + ")\n", encoding="utf-8", newline="\n")
    temp.replace(path)


def _cad_file(mpn: str) -> Path:
    return home() / "piezas" / f"{safe_name(mpn)}.json"


def save_cad(mpn: str, cad: dict) -> None:
    """Con qué se hizo la pieza: viaja en su registro cuando se comparte."""
    path = _cad_file(mpn)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cad, ensure_ascii=False, indent=1), encoding="utf-8")


def load_cad(mpn: str) -> dict | None:
    try:
        return json.loads(_cad_file(mpn).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def model_pins(pins: list[dict]) -> dict[str, str]:
    """Número de pin -> nombre que vale como nodo de SPICE: ~{SLEEP} es nSLEEP, IN+ es INp."""
    out, used = {}, {}
    for pin in clean_pins(pins):
        name = re.sub(r"~\{([^}]*)\}", r"n\1", pin["name"]).replace("+", "p")
        name = re.sub(r"[^A-Za-z0-9]+", "_", re.sub(r"-$", "n", name)).strip("_") or "P"
        name = name if name[0].isalpha() else "P" + name
        used[name.lower()] = used.get(name.lower(), 0) + 1
        if used[name.lower()] > 1:
            name += f"_{used[name.lower()]}"
        out.update({n: name[:31] for n in pin["num"]})
    return out


def set_fields(name: str, fields: dict[str, str]) -> bool:
    """Escribe campos (los de simulación) en un símbolo de esta biblioteca."""
    path = symbols_file()
    if not path.is_file():
        return False
    tree = sexpr.parse(path.read_text(encoding="utf-8"))
    symbol = next((s for s in sexpr.children(tree, "symbol") if str(s[1]) == name), None)
    if symbol is None:
        return False
    symbol[:] = [n for n in symbol if not (isinstance(n, list) and n and n[0] == "property"
                                           and str(n[1]) in fields)]
    at = next(i for i, n in enumerate(symbol) if isinstance(n, list) and n and n[0] == "symbol")
    for key, value in reversed(list(fields.items())):
        symbol.insert(at, sexpr.parse(f"(property {sexpr.quote(key)} {sexpr.quote(value)} (at 0 0 0) "
                                      "(hide yes) (effects (font (size 1.27 1.27))))"))
    save_symbol(name, sexpr.dumps(symbol))
    return True


def make(mpn: str, cad: dict, libs, datasheet: str = "", fields: dict | None = None) -> dict:
    """Crea (o vuelve a crear) símbolo, huella y 3D. cad es lo que viaja en el registro:

    {description, prefix, package, pins, measures, body: {w, l, h, standoff},
     footprint: {kicad: "Lib:Nombre"} | {lcsc: "C123"} | {pads: [...]}}
    libs: LibIndex, para mirar las huellas que ya trae KiCad."""
    name = safe_name(mpn)
    pins = clean_pins(cad.get("pins"))
    numbers = [n for p in pins for n in p["num"]]
    source, measures = cad.get("footprint") or {}, cad.get("measures") or []
    body = dict(cad.get("body") or {})
    notes: list[str] = []
    model = None
    if source.get("kicad"):
        path = libs.footprint_path(source["kicad"])
        if path is None:
            raise ValueError(f"KiCad no trae la huella {source['kicad']}")
        pads, fp_id = pads_of(path), source["kicad"]
        info = libs.footprint(source["kicad"])
        real = [m for m in info.models if _exists(m, libs)]
        model = "el de KiCad" if real else None
    elif source.get("lcsc"):
        got = easyeda.fetch(source["lcsc"])
        pads, model = got["pads"], got["model"]
        body = {**(got["body"] or {}), **body}
        fp_id = f"{NICK}:{name}"
    elif source.get("pads"):
        pads, fp_id = clean_pads(source["pads"]), f"{NICK}:{name}"
    else:
        raise ValueError("footprint lleva «kicad», «lcsc» o «pads»")
    if source.get("vias"):
        if source.get("kicad"):
            raise ValueError("Una huella de KiCad no se cambia: usa su variante ThermalVias, o copia los pads y las vías")
        pads = add_vias(pads, source["vias"])
    if not (body.get("w") and body.get("l")):
        raise ValueError("Faltan las medidas del cuerpo (body.w y body.l) del datasheet")

    report = check(pads, numbers, measures)
    if not source.get("kicad") and len(report["measured"]) < 3:
        report["errors"].append(
            "hacen falta al menos tres medidas (measures) del plano del datasheet que cuadren con "
            "la huella: el paso, la distancia entre filas y el tamaño de un pad")
    if report["errors"]:
        return {"ok": False, "errors": report["errors"], "pads": pads, "body": body}

    where = "KiCad"
    if fp_id.startswith(NICK + ":"):
        footprints_dir().mkdir(parents=True, exist_ok=True)
        models_dir().mkdir(parents=True, exist_ok=True)
        offset, turn, shape = (0, 0, 0), (0, 0, 0), None
        if isinstance(model, dict):
            try:
                shape = easyeda.fetch_step(model["uuid"], models_dir() / f"{name}.step")
                offset, turn, where = model["offset"], model["rotate"], "EasyEDA/LCSC"
            except ValueError as err:
                notes.append(f"{err}; creo yo el cuerpo 3D.")
        if shape is None:
            if not body.get("h"):
                raise ValueError("No hay modelo 3D publicado: da la altura del cuerpo (body.h) del "
                                 "plano mecánico y lo creo")
            shape = models_dir() / f"{name}.wrl"
            shape.write_text(body_wrl(pads, body), encoding="utf-8", newline="\n")
            where = "creado con las medidas del datasheet"
        text = footprint_text(name, pads, body, cad.get("description", ""), shape.as_posix(), offset, turn)
        sexpr.parse(text)
        (footprints_dir() / f"{name}.kicad_mod").write_text(text, encoding="utf-8", newline="\n")
    elif model is None:
        where = "KiCad no trae el 3D de esta huella"
    save_symbol(name, symbol_text(name, pins, cad.get("prefix") or "U", fp_id, datasheet,
                                  cad.get("description", ""), fields))
    return {"ok": True, "symbol": f"{NICK}:{name}", "footprint": fp_id, "model3d": where,
            "checked": report["measured"], "min_gap_mm": report["min_gap_mm"],
            "pads": pads, "body": body, "notes": notes}


def keep_footprint(mpn: str, got: dict, description: str = "") -> str:
    """Guarda la huella que publica la tienda para una pieza (easyeda.fetch), con su 3D si lo tiene."""
    name = safe_name(mpn)
    pads = got["pads"]
    xs, ys = [p["x"] for p in pads], [p["y"] for p in pads]
    body = got.get("body") or {"w": max(max(xs) - min(xs), 0.5), "l": max(max(ys) - min(ys), 0.5)}
    footprints_dir().mkdir(parents=True, exist_ok=True)
    models_dir().mkdir(parents=True, exist_ok=True)
    model, offset, turn = "", (0, 0, 0), (0, 0, 0)
    if got.get("model"):
        try:
            model = easyeda.fetch_step(got["model"]["uuid"], models_dir() / f"{name}.step").as_posix()
            offset, turn = got["model"]["offset"], got["model"]["rotate"]
        except ValueError:
            pass                                # sin 3D la huella sirve igual
    text = footprint_text(name, pads, body, description[:200], model, offset, turn)
    sexpr.parse(text)
    (footprints_dir() / f"{name}.kicad_mod").write_text(text, encoding="utf-8", newline="\n")
    return f"{NICK}:{name}"


def _exists(model: str, libs) -> bool:
    from .. import bibliotecas
    from ..modules.kicad_libs import expand
    path = Path(expand(model, libs.vars))
    if bibliotecas.locate(path.with_suffix(".step")):
        return True
    return any(path.with_suffix(ext).is_file() for ext in (path.suffix, ".step", ".wrl", ".stp"))


__all__ = ["NICK", "make", "set_fields"]
