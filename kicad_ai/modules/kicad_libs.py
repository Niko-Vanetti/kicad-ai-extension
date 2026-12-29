"""Acceso de solo lectura a las bibliotecas de KiCad 10 que ya tiene el
usuario: las oficiales, las de extensiones y las suyas, según sus tablas
sym-lib-table y fp-lib-table. No crea bibliotecas nuevas.

En KiCad 10 las bibliotecas oficiales de símbolos son carpetas
<nombre>.kicad_symdir con un archivo .kicad_sym por símbolo; las de
footprints siguen siendo carpetas .pretty con un .kicad_mod por footprint.
"""

from __future__ import annotations

import copy
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .. import bibliotecas
from ..install import own_share
from . import sexpr

KICAD_MAJOR = "10.0"


def _platform_share() -> list[Path]:
    own = own_share()      # las del propio KiCad AI van primero
    return ([own] if own else []) + _installed_share()


def _installed_share() -> list[Path]:
    if sys.platform.startswith("win"):
        bases = [Path(os.environ.get("ProgramFiles", r"C:\Program Files"))]
        if local := os.environ.get("LOCALAPPDATA"):      # instalado solo para el usuario
            bases.append(Path(local) / "Programs")
        return [base / "KiCad" / KICAD_MAJOR / "share" / "kicad" for base in bases]
    if sys.platform == "darwin":
        return [Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport")]
    return [Path("/usr/share/kicad"), Path("/usr/local/share/kicad")]


def config_dir() -> Path:
    if os.environ.get("KICAD_CONFIG_HOME"):
        return Path(os.environ["KICAD_CONFIG_HOME"]) / KICAD_MAJOR
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA", Path.home())) / "kicad" / KICAD_MAJOR
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Preferences" / "kicad" / KICAD_MAJOR
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kicad" / KICAD_MAJOR


def default_vars(project_dir: Path | None = None) -> dict[str, str]:
    env: dict[str, str] = {}
    if bibliotecas.active():                    # no vienen instaladas: se bajan al usarlas
        env = {"KICAD10_SYMBOL_DIR": str(bibliotecas.folder("symbols")),
               "KICAD10_FOOTPRINT_DIR": str(bibliotecas.folder("footprints")),
               "KICAD10_3DMODEL_DIR": str(bibliotecas.folder("models"))}
    for share in _platform_share():
        if share.exists():
            env.setdefault("KICAD10_SYMBOL_DIR", str(share / "symbols"))
            env.setdefault("KICAD10_FOOTPRINT_DIR", str(share / "footprints"))
            env.setdefault("KICAD10_3DMODEL_DIR", str(share / "3dmodels"))
    for key in ("KICAD10_SYMBOL_DIR", "KICAD10_FOOTPRINT_DIR", "KICAD10_3DMODEL_DIR",
                "KICAD10_3RD_PARTY", "KICAD_USER_TEMPLATE_DIR"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    if project_dir is not None:
        env["KIPRJMOD"] = str(project_dir)
    return env


_VAR = re.compile(r"\$\{([^}]+)\}|\$\(([^)]+)\)")


def expand(uri: str, variables: dict[str, str]) -> str:
    return _VAR.sub(lambda m: variables.get(m.group(1) or m.group(2), m.group(0)), uri)


def parse_lib_table(path: Path, variables: dict[str, str],
                    _seen: frozenset = frozenset()) -> dict[str, Path]:
    """Bibliotecas de una tabla sym-lib-table o fp-lib-table. En KiCad 10 una
    entrada de tipo "Table" apunta a otra tabla (la global suele traer así las
    bibliotecas oficiales): se leen sus bibliotecas también."""
    if not path.exists() or path.resolve() in _seen or len(_seen) > 8:
        return {}
    seen = _seen | {path.resolve()}
    tree = sexpr.parse(path.read_text(encoding="utf-8"))
    out: dict[str, Path] = {}
    for lib in sexpr.children(tree, "lib"):
        if sexpr.child(lib, "disabled") is not None or "disabled" in lib:
            continue
        name = sexpr.value(lib, "name")
        uri = sexpr.value(lib, "uri")
        if not (name and uri):
            continue
        target = Path(expand(str(uri), variables))
        if str(sexpr.value(lib, "type") or "").lower() == "table":
            if not target.is_absolute():
                target = path.parent / target
            for nick, lib_path in parse_lib_table(target, variables, seen).items():
                out.setdefault(nick, lib_path)
            continue
        out[str(name)] = target
    return out


_STOCK = {"symbols": "KICAD10_SYMBOL_DIR", "footprints": "KICAD10_FOOTPRINT_DIR"}


@dataclass
class FootprintInfo:
    lib_id: str
    path: Path
    pads: list[dict]
    models: list[str]
    smd: bool
    node: list = field(repr=False, default_factory=list)


@dataclass
class SymbolInfo:
    lib_id: str
    node: list = field(repr=False, default_factory=list)
    pins: list[dict] = field(default_factory=list)


class LibIndex:
    """Bibliotecas visibles para un proyecto: primero las del proyecto, luego
    las globales del usuario y, si no hay tabla global, las oficiales."""

    def __init__(self, project_dir: str | Path | None = None,
                 variables: dict[str, str] | None = None, use_global: bool = True):
        self.project_dir = Path(project_dir) if project_dir else None
        self.vars = default_vars(self.project_dir)
        if variables:
            self.vars.update(variables)
        self.sym: dict[str, Path] = {}
        self.fp: dict[str, Path] = {}
        if use_global:
            cfg = config_dir()
            self.sym.update(parse_lib_table(cfg / "sym-lib-table", self.vars))
            self.fp.update(parse_lib_table(cfg / "fp-lib-table", self.vars))
        self._scan_stock()
        from ..parts import shelf               # lo que creó la IA, aunque KiCad aún no lo liste
        if shelf.symbols_file().is_file():
            self.sym.setdefault(shelf.NICK, shelf.symbols_file())
        if shelf.footprints_dir().is_dir():
            self.fp.setdefault(shelf.NICK, shelf.footprints_dir())
        if self.project_dir:
            self.sym.update(parse_lib_table(self.project_dir / "sym-lib-table", self.vars))
            self.fp.update(parse_lib_table(self.project_dir / "fp-lib-table", self.vars))

    def _scan_stock(self) -> None:
        for kind, table in (("symbols", self.sym), ("footprints", self.fp)):
            if bibliotecas.active() and self.vars.get(_STOCK[kind]) == str(bibliotecas.folder(kind)):
                for name in bibliotecas.libraries(kind):
                    table.setdefault(name, bibliotecas.path_of(kind, name))
        sdir = self.vars.get("KICAD10_SYMBOL_DIR")
        if sdir and Path(sdir).is_dir():
            for p in Path(sdir).iterdir():
                if p.suffix in (".kicad_symdir", ".kicad_sym"):
                    self.sym.setdefault(p.stem, p)
        fdir = self.vars.get("KICAD10_FOOTPRINT_DIR")
        if fdir and Path(fdir).is_dir():
            for p in Path(fdir).iterdir():
                if p.suffix == ".pretty":
                    self.fp.setdefault(p.stem, p)

    # ------------------------------------------------------- footprints --
    def footprint_names(self, lib: str) -> list[str]:
        d = self.fp.get(lib)
        if d and not d.is_dir() and bibliotecas.locate(d):
            return sorted(bibliotecas.names("footprints", lib))
        if not d or not d.is_dir():
            return []
        return sorted(p.stem for p in d.glob("*.kicad_mod"))

    def footprint_path(self, lib_id: str) -> Path | None:
        lib, _, name = lib_id.partition(":")
        d = self.fp.get(lib)
        if not d:
            return None
        if bibliotecas.locate(d):
            if name not in bibliotecas.names("footprints", d.stem):
                return None
            bibliotecas.use(d)
        p = d / f"{name}.kicad_mod"
        return p if p.exists() else None

    def footprint(self, lib_id: str) -> FootprintInfo | None:
        p = self.footprint_path(lib_id)
        if not p:
            return None
        return load_footprint(p, lib_id)

    # ---------------------------------------------------------- símbolos --
    def symbol(self, lib_id: str) -> SymbolInfo | None:
        lib, _, name = lib_id.partition(":")
        p = self.sym.get(lib)
        if p and bibliotecas.locate(p):
            if name not in bibliotecas.names("symbols", p.stem):
                return None
            bibliotecas.use(p)
        if not p or not p.exists():
            return None
        node = load_symbol(p, name)
        if node is None:
            return None
        return SymbolInfo(lib_id, node, symbol_pins(node))


def load_footprint(path: Path, lib_id: str = "") -> FootprintInfo:
    tree = sexpr.parse(path.read_text(encoding="utf-8"))
    pads = []
    for pad in sexpr.children(tree, "pad"):
        at = sexpr.child(pad, "at")
        drill = sexpr.child(pad, "drill")
        d = None
        if drill:
            nums = [a for a in drill[1:] if not isinstance(a, list) and a != "oval"]
            d = float(nums[0]) if nums else None
        pads.append({"number": str(pad[1]), "type": str(pad[2]),
                     "x": float(at[1]), "y": float(at[2]),
                     "angle": float(at[3]) if len(at) > 3 else 0.0, "drill": d})
    models = [str(m[1]) for m in sexpr.children(tree, "model")]
    attr = sexpr.child(tree, "attr")
    return FootprintInfo(lib_id, path, pads, models, bool(attr and "smd" in attr), tree)


def _symbols_in(path: Path) -> dict[str, list]:
    tree = sexpr.parse(path.read_text(encoding="utf-8"))
    return {str(s[1]): s for s in sexpr.children(tree, "symbol")}


def load_symbol(lib_path: Path, name: str) -> list | None:
    """Devuelve el símbolo ya aplanado (sin extends), listo para copiar en
    lib_symbols de un esquema."""
    if lib_path.is_dir():
        f = lib_path / f"{name}.kicad_sym"
        if not f.exists():
            return None
        table = _symbols_in(f)
        sym = table.get(name)
        if sym is None:
            return None
        parent = sexpr.value(sym, "extends")
        if parent:
            pf = lib_path / f"{parent}.kicad_sym"
            ptable = _symbols_in(pf) if pf.exists() else {}
            table.update(ptable)
    else:
        table = _symbols_in(lib_path)
        sym = table.get(name)
        if sym is None:
            return None
    return _flatten(sym, table)


def _flatten(sym: list, table: dict[str, list]) -> list:
    parent_name = sexpr.value(sym, "extends")
    if not parent_name:
        return copy.deepcopy(sym)
    parent = table.get(str(parent_name))
    if parent is None:
        raise KeyError(f"no encuentro el símbolo base {parent_name}")
    base = _flatten(parent, table)
    name = str(sym[1])
    out = [base[0], sexpr.QStr(name)]
    child_props = {str(p[1]): p for p in sexpr.children(sym, "property")}
    for item in base[2:]:
        if isinstance(item, list) and item and item[0] == "property" and str(item[1]) in child_props:
            out.append(copy.deepcopy(child_props.pop(str(item[1]))))
        elif isinstance(item, list) and item and item[0] == "symbol":
            sub = copy.deepcopy(item)
            sub[1] = sexpr.QStr(str(sub[1]).replace(str(parent_name), name, 1))
            out.append(sub)
        else:
            out.append(copy.deepcopy(item))
    # propiedades nuevas del derivado, antes de las unidades
    extra = [copy.deepcopy(p) for p in child_props.values()]
    idx = next((i for i, it in enumerate(out) if isinstance(it, list) and it and it[0] == "symbol"),
               len(out))
    out[idx:idx] = extra
    return out


def symbol_pins(sym: list) -> list[dict]:
    pins = []
    for unit in sexpr.children(sym, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", str(unit[1]))
        u = int(m.group(1)) if m else 1
        for pin in sexpr.children(unit, "pin"):
            at = sexpr.child(pin, "at")
            num = sexpr.child(pin, "number")
            nm = sexpr.child(pin, "name")
            length = sexpr.value(pin, "length", 0)
            pins.append({"number": str(num[1]), "name": str(nm[1]) if nm else "",
                         "x": float(at[1]), "y": float(at[2]), "angle": float(at[3]),
                         "length": float(length), "unit": u, "type": str(pin[1])})
    return pins


def pin_tip(pin: dict) -> tuple[float, float]:
    """Punto de conexión del pin en coordenadas del símbolo (y hacia arriba,
    como en la biblioteca): es la posición del pin, no el final de su línea."""
    return pin["x"], pin["y"]
