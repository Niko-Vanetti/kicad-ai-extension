"""Hoja jerárquica del módulo en el esquema del proyecto (KiCad 10).

Se crea una hoja hija "modulo-<mpn>.kicad_sch" con los conectores y agujeros
que nuestra placa pone para recibir el módulo, cada pin con su etiqueta
jerárquica y la tierra con su símbolo. La hoja padre recibe el bloque de la
hoja con un pin por señal. Los símbolos se copian de las bibliotecas de
KiCad del usuario: no se crea ninguna biblioteca.

KiCad no tiene en la versión 10 una API para editar el esquema, así que se
escribe el archivo con el formato de KiCad 10 (versión 20260306). Antes se
comprueba que el esquema no esté abierto (archivo de bloqueo) y se guarda
una copia de respaldo.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import sexpr
from .kicad_libs import LibIndex
from .mating import Plan
from .spec import ModuleSpec

Q = sexpr.QStr
SCH_VERSION = "20260306"
GRID = 1.27
FIELD_MODULE = "KAI.Module"
FIELD_PART = "KAI.Part"
MODELS_LIB = "kicad-ai-modulos.lib"
SHAPE = {"power_in": "input", "digital_in": "input", "analog_in": "input",
         "power_out": "output", "digital_out": "output", "analog_out": "output",
         "bidir": "bidirectional"}


class SchematicError(Exception):
    pass


def _uid() -> str:
    return str(uuid.uuid4())


def _g(v: float) -> float:
    """A la rejilla de 1,27 mm."""
    return round(round(v / GRID) * GRID, 4)


def _font(size=1.27) -> list:
    return ["effects", ["font", ["size", size, size]]]


@dataclass
class Project:
    dir: Path
    name: str

    @property
    def root(self) -> Path:
        return self.dir / f"{self.name}.kicad_sch"

    @classmethod
    def find(cls, path: str | Path) -> "Project":
        p = Path(path)
        if p.is_file():
            p = p.parent
        pros = sorted(p.glob("*.kicad_pro"))
        if not pros:
            raise SchematicError(f"No hay ningún proyecto de KiCad (.kicad_pro) en {p}")
        if len(pros) > 1:
            raise SchematicError("Hay varios proyectos en la carpeta: " + ", ".join(x.name for x in pros))
        proj = cls(p, pros[0].stem)
        if not proj.root.exists():
            raise SchematicError(f"Falta el esquema raíz {proj.root.name}")
        return proj

    def sheets(self) -> list[Path]:
        return sorted(self.dir.rglob("*.kicad_sch"))


def lock_file(path: Path) -> Path:
    return path.with_name(f"~{path.name}.lck")


def check_unlocked(paths: list[Path]) -> None:
    open_ = [p.name for p in paths if lock_file(p).exists()]
    if open_:
        raise SchematicError("KiCad tiene abierto " + ", ".join(open_) +
                             ". Cierra el editor de esquemas y vuelve a pedirlo; "
                             "si lo escribo con el archivo abierto, KiCad lo pisaría al guardar.")


def backup(proj: Project, files: list[Path]) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = proj.dir / ".kicad-ai" / "respaldo" / stamp
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        if f.exists():
            shutil.copy2(f, dest / f.name)
    return dest


# ------------------------------------------------------------ lectura ----

def _instance_paths(proj: Project) -> dict[str, list[str]]:
    """Ruta de instancia (cadena de uuids) de cada archivo de hoja."""
    root_tree = sexpr.parse(proj.root.read_text(encoding="utf-8"))
    root_uuid = str(sexpr.value(root_tree, "uuid"))
    out: dict[str, list[str]] = {proj.root.name: [f"/{root_uuid}"]}

    def visit(tree: list, base: str, folder: Path, depth: int) -> None:
        if depth > 20:
            return
        for sh in sexpr.children(tree, "sheet"):
            f = sexpr.prop(sh, "Sheetfile")
            su = sexpr.value(sh, "uuid")
            if not f or not su:
                continue
            path = f"{base}/{su}"
            target = (folder / f).resolve()
            try:
                rel = str(target.relative_to(proj.dir.resolve()))
            except ValueError:
                rel = f
            out.setdefault(rel, []).append(path)
            if target.exists():
                visit(sexpr.parse(target.read_text(encoding="utf-8")), path, target.parent, depth + 1)

    visit(root_tree, f"/{root_uuid}", proj.dir, 0)
    return out


def _used(proj: Project) -> tuple[set[str], int, set[str]]:
    """Referencias ya usadas, página más alta y valores KAI.Module existentes."""
    refs: set[str] = set()
    pages = 1
    modules: set[str] = set()
    for f in proj.sheets():
        text = f.read_text(encoding="utf-8", errors="replace")
        refs.update(re.findall(r'\(reference "([^"]+)"', text))
        refs.update(re.findall(r'\(property "Reference" "([^"]+)"', text))
        for p in re.findall(r'\(page "(\d+)"\)', text):
            pages = max(pages, int(p))
        modules.update(re.findall(rf'\(property "{re.escape(FIELD_MODULE)}" "([^"]+)"', text))
    return refs, pages, modules


def _next_ref(prefix: str, used: set[str]) -> str:
    n = 1
    while f"{prefix}{n}" in used:
        n += 1
    ref = f"{prefix}{n}"
    used.add(ref)
    return ref


# ------------------------------------------------------- construcción ----

class _Sheet:
    def __init__(self, project: str, inst_path: str):
        self.project = project
        self.inst_path = inst_path
        self.lib: dict[str, list] = {}
        self.items: list[list] = []

    def add_lib(self, lib_id: str, node: list) -> list:
        if lib_id not in self.lib:
            n = copy.deepcopy(node)
            n[1] = Q(lib_id)
            self.lib[lib_id] = n
        return self.lib[lib_id]

    def symbol(self, lib_id: str, node: list, x: float, y: float, ref: str, value: str,
               fields: dict[str, str], hidden: set[str], unit_pins: list[str],
               exclude_sim: bool = False) -> list:
        libnode = self.add_lib(lib_id, node)
        flags = {k: sexpr.value(libnode, k, "no") for k in
                 ("exclude_from_sim", "in_bom", "on_board", "in_pos_files")}
        if exclude_sim:
            flags["exclude_from_sim"] = "yes"
        s: list = ["symbol", ["lib_id", Q(lib_id)], ["at", x, y, 0], ["unit", 1],
                   ["body_style", 1], ["exclude_from_sim", flags["exclude_from_sim"]],
                   ["in_bom", flags["in_bom"]], ["on_board", flags["on_board"]],
                   ["in_pos_files", flags["in_pos_files"]], ["dnp", "no"], ["uuid", Q(_uid())]]
        lib_props = {str(p[1]): p for p in sexpr.children(libnode, "property")}
        values = {"Reference": ref, "Value": value, **fields}
        for name in [k for k in lib_props if not k.startswith("ki_")] + [k for k in values if k not in lib_props]:
            lp = lib_props.get(name)
            val = values[name] if name in values else (str(lp[2]) if lp is not None else "")
            at = sexpr.child(lp, "at") if lp is not None else None
            px = x + (float(at[1]) if at else 0)
            py = y - (float(at[2]) if at else 0)
            lib_hidden = lp is not None and sexpr.value(lp, "hide") == "yes"
            hide = name in hidden or lib_hidden or name not in ("Reference", "Value")
            prop: list = ["property", Q(name), Q(val), ["at", round(px, 4), round(py, 4), 0]]
            if hide:
                prop.append(["hide", "yes"])
            prop += [["show_name", "no"], ["do_not_autoplace", "no"], _font()]
            s.append(prop)
        for num in unit_pins:
            s.append(["pin", Q(num), ["uuid", Q(_uid())]])
        s.append(["instances", ["project", Q(self.project),
                                ["path", Q(self.inst_path), ["reference", Q(ref)], ["unit", 1]]]])
        self.items.append(s)
        return s

    def wire(self, a, b):
        self.items.append(["wire", ["pts", ["xy", a[0], a[1]], ["xy", b[0], b[1]]],
                           ["stroke", ["width", 0], ["type", "default"]], ["uuid", Q(_uid())]])

    def hlabel(self, name: str, shape: str, at, angle: int):
        just = "right" if angle == 180 else "left"
        self.items.append(["hierarchical_label", Q(name), ["shape", shape],
                           ["at", at[0], at[1], angle],
                           ["effects", ["font", ["size", 1.27, 1.27]], ["justify", just]],
                           ["uuid", Q(_uid())]])

    def no_connect(self, at):
        self.items.append(["no_connect", ["at", at[0], at[1]], ["uuid", Q(_uid())]])

    def text(self, body: str, at):
        self.items.append(["text", Q(body), ["exclude_from_sim", "no"], ["at", at[0], at[1], 0],
                           ["effects", ["font", ["size", 1.27, 1.27]], ["justify", "left", "top"]],
                           ["uuid", Q(_uid())]])


_OUT = {0: (-1, 0), 180: (1, 0), 90: (0, 1), 270: (0, -1)}


def _pin_end(sx: float, sy: float, pin: dict) -> tuple[float, float]:
    return (round(sx + pin["x"], 4), round(sy - pin["y"], 4))


def sim_pins_field(pad_signal: dict[str, str], signals: list[str]) -> str:
    """Sim.Pins de KiCad: cada pin del subcircuito va a un solo pin del
    símbolo (el primero que lleva esa señal); los demás pines de la misma
    señal ya están unidos por su net."""
    seen: set[str] = set()
    pairs = []
    for pad, sig in pad_signal.items():
        if sig in signals and sig not in seen:
            seen.add(sig)
            pairs.append(f"{pad}={_spice_pin(sig)}")
    return " ".join(pairs)


def _spice_pin(sig: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", sig)


def model_name(spec: ModuleSpec, part_key: str) -> str:
    return "KAI_MOD_" + re.sub(r"[^A-Za-z0-9]", "_", f"{spec.short}_{part_key}").upper()


@dataclass
class SheetResult:
    file: str
    sheet_uuid: str
    instance: str
    refs: dict[str, str]
    pins: list[str]
    connected: dict[str, str]
    unconnected: list[str]
    backup: str
    page: str
    models: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def add_module_sheet(project_path: str | Path, spec: ModuleSpec, plan: Plan, index: LibIndex,
                     parent: str | None = None, at: tuple[float, float] = (25.4, 25.4),
                     connections: dict[str, str] | None = None,
                     sheet_name: str | None = None) -> SheetResult:
    """Crea la hoja del módulo y su bloque en la hoja padre."""
    proj = Project.find(project_path)
    parent_file = proj.dir / (parent or proj.root.name)
    if not parent_file.exists():
        raise SchematicError(f"No existe la hoja {parent_file.name}")
    if any(not p.footprint_found for p in plan.parts):
        raise SchematicError("Faltan footprints en tus bibliotecas: " +
                             "; ".join(plan.problems))
    paths = _instance_paths(proj)
    rel_parent = str(parent_file.resolve().relative_to(proj.dir.resolve()))
    parent_paths = paths.get(rel_parent, [])
    if len(parent_paths) != 1:
        raise SchematicError(f"La hoja {rel_parent} no está en la jerarquía o se usa "
                             f"{len(parent_paths)} veces; elige una hoja que aparezca una sola vez")
    child_name = f"modulo-{spec.short}.kicad_sch"
    child_file = parent_file.parent / child_name
    if child_file.exists():
        raise SchematicError(f"Ya existe {child_name}. Si quieres otra copia del módulo, "
                             "bórrala o elige otro nombre.")
    check_unlocked([proj.root, parent_file])
    used_refs, max_page, modules = _used(proj)
    sheet_uuid = _uid()
    instance = f"{spec.short}@{sheet_uuid[:8]}"
    inst_path = f"{parent_paths[0]}/{sheet_uuid}"
    page = str(max_page + 1)
    bk = backup(proj, [parent_file, proj.root])

    signals = spec.used_signals()
    gnd_signals = {s for s, v in spec.signals.items() if v.get("role") == "gnd"}
    hier = [s for s in signals if s not in gnd_signals]
    sh = _Sheet(proj.name, inst_path)
    refs: dict[str, str] = {}
    models: dict[str, str] = {}
    ds_url = spec.datasheet.get("url", "")
    x0, y = 76.2, 50.8
    gnd_node = index.symbol("power:GND")
    if gnd_node is None:
        raise SchematicError("No encuentro power:GND en tus bibliotecas de símbolos")

    def gnd_at(pt, rot=0):
        ref = _next_ref("#PWR", used_refs)
        s = sh.symbol("power:GND", gnd_node.node, pt[0], pt[1], ref, "GND", {}, set(), ["1"])
        s[2][3] = rot

    holes = [p for p in plan.parts if p.kind == "hole"]
    for part in plan.parts:
        if part.kind != "connector":
            continue
        sym = index.symbol(part.symbol)
        if sym is None:
            raise SchematicError(f"No encuentro el símbolo {part.symbol} en tus bibliotecas")
        ref = _next_ref("J", used_refs)
        refs[part.key] = ref
        sx = x0
        top = max(p["y"] for p in sym.pins)
        sy = _g(y + top)
        fields = {"Footprint": part.footprint, "Datasheet": ds_url,
                  "Description": f"Conector para {part.key} de {spec.name} ({spec.mpn})",
                  FIELD_MODULE: instance, FIELD_PART: part.key}
        conn_sigs = [s for s in part.pad_signal.values()]
        model_sigs = [s for s in dict.fromkeys(conn_sigs) if spec.signals[s].get("role") != "nc"]
        if model_sigs:
            mname = model_name(spec, part.key)
            models[part.key] = mname
            fields.update({"Sim.Library": MODELS_LIB, "Sim.Name": mname,
                           "Sim.Pins": sim_pins_field(part.pad_signal, model_sigs)})
        hidden = {"Footprint", "Datasheet", "Description", FIELD_MODULE, FIELD_PART,
                  "Sim.Library", "Sim.Name", "Sim.Pins"}
        sh.symbol(part.symbol, sym.node, sx, sy, ref, f"{spec.mpn} {part.key}", fields, hidden,
                  [p["number"] for p in sym.pins])
        for pin in sym.pins:
            end = _pin_end(sx, sy, pin)
            sig = part.pad_signal.get(pin["number"])
            if not sig or spec.signals.get(sig, {}).get("role") == "nc":
                sh.no_connect(end)
                continue
            ox, oy = _OUT[int(pin["angle"]) % 360]
            far = (round(end[0] + ox * 5.08, 4), round(end[1] + oy * 5.08, 4))
            sh.wire(end, far)
            if sig in gnd_signals:
                gnd_at(far)
            else:
                role = spec.signals[sig].get("role")
                angle = {(-1, 0): 180, (1, 0): 0, (0, 1): 270, (0, -1): 90}[(ox, oy)]
                sh.hlabel(sig, SHAPE.get(role, "passive"), far, angle)
        y = _g(sy + (top - min(p["y"] for p in sym.pins)) + 15.24)

    hx = x0
    for part in holes:
        sym = index.symbol(part.symbol)
        if sym is None:
            raise SchematicError(f"No encuentro el símbolo {part.symbol} en tus bibliotecas")
        ref = _next_ref("H", used_refs)
        refs[part.key] = ref
        screw = part.checks.get("screw_name", "")
        fields = {"Footprint": part.footprint, "Datasheet": ds_url,
                  "Description": f"Agujero {part.key} de {spec.name}, tornillo {screw}",
                  FIELD_MODULE: instance, FIELD_PART: part.key}
        sh.symbol(part.symbol, sym.node, _g(hx), _g(y), ref, f"{screw} {spec.mpn}", fields,
                  {"Footprint", "Datasheet", "Description", FIELD_MODULE, FIELD_PART},
                  [p["number"] for p in sym.pins], exclude_sim=True)
        for pin in sym.pins:
            end = _pin_end(_g(hx), _g(y), pin)
            sig = part.pad_signal.get(pin["number"])
            if sig in gnd_signals:
                gnd_at(end)
            elif sig:
                sh.hlabel(sig, SHAPE.get(spec.signals[sig].get("role"), "passive"), end, 270)
        hx += 12.7

    note = [f"{spec.name}", f"Fabricante: {spec.manufacturer}   Referencia: {spec.mpn}"]
    if ds_url:
        note.append(f"Datasheet: {ds_url}" + (f" (rev. {spec.datasheet['revision']})"
                                              if spec.datasheet.get("revision") else ""))
    note.append(f"Medidas y tolerancias revisadas con {plan.fab.upper()}.")
    for n in plan.notes:
        note.append(n)
    note.append("Módulo acoplado por KiCad AI. La colocación en la PCB la hace el asistente.")
    sh.text("\n".join(note), (25.4, 25.4))

    child: list = ["kicad_sch", ["version", SCH_VERSION], ["generator", Q("eeschema")],
                   ["generator_version", Q("10.0")], ["uuid", Q(_uid())], ["paper", Q("A4")],
                   ["title_block", ["title", Q(f"Módulo {spec.name}")],
                    ["rev", Q(spec.datasheet.get("revision", ""))],
                    ["comment", 1, Q(f"{spec.manufacturer} {spec.mpn}")]],
                   ["lib_symbols", *sh.lib.values()], *sh.items]

    # ---- bloque en la hoja padre ----
    connections = connections or {}
    sx, sy = _g(at[0]), _g(at[1])
    h = _g(max(10.16, (len(hier) + 1) * 2.54))
    longest = max([len(s) for s in hier] + [len(sheet_name or spec.name)])
    w = _g(max(25.4, longest * 1.27 + 10.16))
    blk: list = ["sheet", ["at", sx, sy], ["size", w, h], ["exclude_from_sim", "no"],
                 ["in_bom", "yes"], ["on_board", "yes"], ["dnp", "no"],
                 ["fields_autoplaced", "yes"],
                 ["stroke", ["width", 0.1524], ["type", "solid"]],
                 ["fill", ["color", 0, 0, 0, 0.0]], ["uuid", Q(sheet_uuid)],
                 ["property", Q("Sheetname"), Q(sheet_name or spec.name), ["at", sx, round(sy - 0.7116, 4), 0],
                  ["show_name", "no"], ["do_not_autoplace", "no"],
                  ["effects", ["font", ["size", 1.27, 1.27]], ["justify", "left", "bottom"]]],
                 ["property", Q("Sheetfile"), Q(child_name), ["at", sx, round(sy + h + 0.5949, 4), 0],
                  ["show_name", "no"], ["do_not_autoplace", "no"],
                  ["effects", ["font", ["size", 1.27, 1.27]], ["justify", "left", "top"]]]]
    extra: list[list] = []
    connected: dict[str, str] = {}
    unconnected: list[str] = []
    for i, sig in enumerate(hier):
        py = _g(sy + 2.54 * (i + 1))
        blk.append(["pin", Q(sig), SHAPE.get(spec.signals[sig].get("role"), "passive"),
                    ["at", sx, py, 180], ["uuid", Q(_uid())],
                    ["effects", ["font", ["size", 1.27, 1.27]], ["justify", "left"]]])
        net = connections.get(sig)
        if net:
            end = (round(sx - 7.62, 4), py)
            extra.append(["wire", ["pts", ["xy", sx, py], ["xy", end[0], end[1]]],
                          ["stroke", ["width", 0], ["type", "default"]], ["uuid", Q(_uid())]])
            extra.append(["label", Q(net), ["at", end[0], end[1], 180],
                          ["effects", ["font", ["size", 1.27, 1.27]], ["justify", "right", "bottom"]],
                          ["uuid", Q(_uid())]])
            connected[sig] = net
        else:
            unconnected.append(sig)
    blk.append(["instances", ["project", Q(proj.name),
                              ["path", Q(parent_paths[0]), ["page", Q(page)]]]])

    child_file.write_text(sexpr.dumps(child) + "\n", encoding="utf-8")
    text = parent_file.read_text(encoding="utf-8")
    insert = "".join("\t" + sexpr.dumps(n, 1) + "\n" for n in extra + [blk])
    text = _insert_before_tail(text, insert)
    parent_file.write_text(text, encoding="utf-8")

    result = SheetResult(file=str(child_file.relative_to(proj.dir)), sheet_uuid=sheet_uuid,
                         instance=instance, refs=refs, pins=hier, connected=connected,
                         unconnected=unconnected, backup=str(bk.relative_to(proj.dir)),
                         page=page, models=models)
    save_record(proj, spec, plan, result)
    return result


def _insert_before_tail(text: str, insert: str) -> str:
    """Mete los nodos nuevos antes de sheet_instances/embedded_fonts o del
    paréntesis final, sin tocar nada más del archivo."""
    for marker in ("\n\t(sheet_instances", "\n\t(embedded_fonts"):
        i = text.find(marker)
        if i >= 0:
            return text[:i + 1] + insert + text[i + 1:]
    j = text.rstrip().rfind(")")
    return text[:j] + insert + text[j:]


def records_dir(proj_dir: Path) -> Path:
    return proj_dir / "kicad-ai" / "modulos"


def save_record(proj: Project, spec: ModuleSpec, plan: Plan, result: SheetResult) -> Path:
    d = records_dir(proj.dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{result.instance.replace('@', '_')}.json"
    path.write_text(json.dumps({"schema": 1, "id": spec.id, "spec": spec.to_dict(),
                                "plan": plan.to_dict(), "sheet": result.to_dict()},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_records(proj_dir: str | Path) -> list[dict]:
    d = records_dir(Path(proj_dir))
    if not d.exists():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))]
