# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Simulación para el panel «Herramientas» de KiCad AI.

Lee el esquemático del proyecto con kicad-cli (con todas sus hojas), usa el
análisis que pide el esquemático o el que se elija en el panel, lo corre con
el ngspice de KiCad y devuelve las curvas ya reducidas para dibujarlas. Si al
lado del esquemático hay un banco `<proyecto>.sim.json`, se usan sus líneas,
generadores y sondas.

No crea componentes ni bibliotecas: el circuito es el del esquemático.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from ..install import own_cli
from .circuit import Circuit, models_from, spice_node
from .engine import SimResult, SimulationError
from .instruments import fmt_si
from .session import SimSession
from .stimulus import apply_chosen, fill_stimulus, said_once

# Análisis que ofrece el panel. "auto" usa el del esquemático (o el del banco).
KINDS = ("auto", "tran", "op", "ac")

MAX_POINTS = 600      # puntos por curva que se mandan al panel
LIMIT_S = 60          # cálculo máximo: luego se muestra lo que haya
MAX_TRACES = 6        # curvas que se muestran si no se piden sondas

_ANALYSIS_RE = re.compile(r"^\s*\.(tran|op|ac|dc)\b", re.IGNORECASE)


class PanelSimError(RuntimeError):
    """Un error que se puede mostrar tal cual en el panel."""


# ---------------------------------------------------------------------------
# kicad-cli y netlist

def find_kicad_cli(hint: str | None = None) -> str | None:
    """kicad-cli de la misma instalación que el motor, o el del PATH."""
    candidates = []
    if hint:
        candidates.append(hint)
    if own := own_cli():
        candidates.append(own)
    exe_dir = Path(sys.executable).resolve().parent
    for folder in (exe_dir, exe_dir.parent, exe_dir.parent / "bin"):
        candidates += [str(folder / "kicad-cli"), str(folder / "kicad-cli.exe")]
    candidates.append("kicad-cli")
    for cand in candidates:
        found = shutil.which(cand) if not Path(cand).is_file() else cand
        if found:
            return found
    return None


def load_error(detail: str) -> str:
    """Lo que dijo kicad-cli al no poder sacar el circuito, con qué hacer."""
    missing = re.search(r"could not find (?:base )?model '([^']*)' in library '([^']*)'", detail)
    if missing:
        return (f"Falta el modelo de simulación «{missing[1]}»: no está en «{missing[2]}». Pon ese "
                "archivo en la carpeta del proyecto o cambia el modelo en las propiedades de la pieza.")
    if "Failed to load schematic" in detail or "cargar el esquema" in detail:
        return "No pude abrir el esquema: el archivo está vacío o dañado."
    return f"No pude leer el esquemático para simularlo. {detail}"


def export_netlist(schematic: Path, kicad_cli: str | None) -> str:
    exe = find_kicad_cli(kicad_cli)
    if not exe:
        raise PanelSimError("No encontré kicad-cli; viene con KiCad AI.")
    with tempfile.TemporaryDirectory(prefix="kicad_ai_") as tmp:
        out = Path(tmp) / "circuito.cir"
        proc = subprocess.run([exe, "sch", "export", "netlist", "--format", "spice",
                               "--output", str(out), str(schematic)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if proc.returncode != 0 or not out.exists():
            detail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or [""]
            raise PanelSimError(load_error(detail[0]))
        return out.read_text(encoding="utf-8", errors="replace")


# Cómo lee ngspice los modelos según el proyecto («model_mode» de KiCad, en el
# mismo orden que NGSPICE_COMPATIBILITY_MODE). KiCad usa LTspice + PSpice si
# el proyecto no dice otra cosa.
_MODEL_MODES = ("", "", "psa", "lta", "ltpsa", "hsa")
_DEFAULT_MODE = 4


def _sim_settings(schematic: Path) -> dict:
    try:
        data = json.loads(schematic.with_suffix(".kicad_pro").read_text(encoding="utf-8"))
        found = data["schematic"]["ngspice"]
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def workbook_analysis(schematic: Path) -> str | None:
    """El análisis de la primera pestaña del simulador de KiCad, con sus
    opciones, si el proyecto tiene un libro de simulación guardado."""
    name = _sim_settings(schematic).get("workbook_filename")
    try:
        if not name:
            return None
        book = json.loads((schematic.parent / str(name)).read_text(encoding="utf-8"))
        lines = str(book["tabs"][0]["commands"][0]).strip().splitlines()
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None
    options = [ln.strip() for ln in lines[1:] if re.match(r"\s*\.opt", ln, re.IGNORECASE)]
    return "\n".join([lines[0].strip(), *options]) if analysis_in(lines[0]) else None


def model_mode(schematic: Path) -> str:
    """El valor de `ngbehavior` que usaría KiCad con este proyecto."""
    try:
        mode = int(_sim_settings(schematic).get("model_mode", _DEFAULT_MODE))
    except (TypeError, ValueError):
        mode = _DEFAULT_MODE
    return _MODEL_MODES[mode if 0 <= mode < len(_MODEL_MODES) else _DEFAULT_MODE]


def analysis_in(netlist: str) -> str | None:
    """La primera línea de análisis (.tran, .op, .ac, .dc) del esquemático."""
    for line in netlist.splitlines():
        if _ANALYSIS_RE.match(line):
            return line.strip()
    return None


# ---------------------------------------------------------------------------
# Qué análisis correr

_SI = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3,
       "meg": 1e6, "g": 1e9, "t": 1e12}


def spice_number(text: str) -> float | None:
    m = re.match(r"^\s*([-+]?\d*\.?\d+(?:e[-+]?\d+)?)(meg|[fpnumkgt])?", text.lower())
    if not m:
        return None
    return float(m.group(1)) * _SI.get(m.group(2) or "", 1.0)


def slowest_period(circuit: Circuit) -> float | None:
    """El periodo más largo de las fuentes SIN y PULSE del circuito."""
    best = None
    for part in circuit.parts:
        value = str(getattr(part, "rest", "")).lower()
        period = None
        m = re.search(r"sin\s*\(([^)]*)\)", value)
        if m:
            args = m.group(1).replace(",", " ").split()
            freq = spice_number(args[2]) if len(args) > 2 else None
            if freq and freq > 0:
                period = 1.0 / freq
        m = re.search(r"pulse\s*\(([^)]*)\)", value)
        if m:
            args = m.group(1).replace(",", " ").split()
            per = spice_number(args[6]) if len(args) > 6 else None
            if per and per > 0:
                period = per
        if period and (best is None or period > best):
            best = period
    return best


def _fmt(seconds: float) -> str:
    return f"{seconds:.4g}"


def default_tran(circuit: Circuit) -> str:
    """Cinco periodos de la fuente más lenta, o 5 ms si no hay ninguna."""
    period = slowest_period(circuit)
    stop = 5 * period if period else 5e-3
    return f".tran {_fmt(stop / 1000)} {_fmt(stop)}"


def choose_analysis(kind: str, from_schematic: str | None, from_bench: str | None,
                    circuit: Circuit) -> str:
    kind = (kind or "auto").lower()
    if kind not in KINDS:
        raise PanelSimError(f"No conozco el análisis «{kind}».")
    asked = from_bench or from_schematic
    if kind == "auto":
        if asked and not asked.lower().startswith(".dc"):
            return asked
        return default_tran(circuit)
    if asked and asked.lower().startswith("." + kind):
        return asked
    if kind == "tran":
        return default_tran(circuit)
    if kind == "op":
        return ".op"
    return ".ac dec 20 1 1meg"


# ---------------------------------------------------------------------------
# Resultado para el panel

def reduce(xs: list[float], ys: list[float], limit: int = MAX_POINTS
           ) -> tuple[list[float], list[float]]:
    """Reduce una curva a `limit` puntos guardando el mínimo y el máximo de
    cada tramo, para que no se pierdan picos."""
    n = min(len(xs), len(ys))
    if n <= limit:
        return list(xs[:n]), list(ys[:n])
    buckets = max(1, limit // 2)
    out_x: list[float] = []
    out_y: list[float] = []
    for b in range(buckets):
        lo = b * n // buckets
        hi = max(lo + 1, (b + 1) * n // buckets)
        seg = range(lo, hi)
        i_min = min(seg, key=lambda i: ys[i])
        i_max = max(seg, key=lambda i: ys[i])
        for i in sorted({i_min, i_max}):
            out_x.append(xs[i])
            out_y.append(ys[i])
    return out_x, out_y


def _label(key: str, names: dict[str, str] | None = None) -> tuple[str, str]:
    """('v(/out)' → ('/out', 'V')). `names` devuelve las mayúsculas del
    esquemático, que ngspice pierde."""
    names = names or {}
    if key.startswith("v(") and key.endswith(")"):
        inner = key[2:-1]
        return names.get(inner, inner), "V"
    if key.startswith("i(") and key.endswith(")"):
        ref, bar, net = key[2:-1].partition("|")
        return ref.upper() + bar + ("GND" if net == "0" else names.get(net, net)), "A"
    return key, ""


def node_names(circuit: Circuit) -> dict[str, str]:
    return {node.lower(): node for part in circuit.parts for node in part.nodes}


def _is_ground(net: str) -> bool:
    return net.lower() in ("0", "gnd", "/gnd", "gnda", "gndd")


# Nodos de dentro de un subcircuito («xu1.10», «d.xu1.d1») o de un dispositivo («q1#base»).
_INNER_RE = re.compile(r"^(?:[a-z]\.)?x\w*\.|#|^kaisense_|_mando(?:_\w+)?$", re.I)


def default_probes(result: SimResult) -> list[str]:
    """Voltajes de las redes con nombre primero, luego las demás; sin tierra.

    Los nodos internos de los modelos no están en el esquemático, y en alterna una red
    sin señal sale a -600 dB y aplasta la escala: ninguno de los dos se enseña de entrada."""
    volts = [k for k in result.vectors if k.startswith("v(")
             and not _is_ground(k[2:-1])]
    volts = [k for k in volts if not _INNER_RE.search(k[2:-1])] or volts
    if "frequency" in result.vectors:
        volts = [k for k in volts if max(map(abs, result.vectors[k]), default=0) > 1e-9] or volts
    named = [k for k in volts if not k[2:].lower().startswith("net-")]
    others = [k for k in volts if k not in named]
    return (sorted(named) + sorted(others))[:MAX_TRACES]


def _spice_name(net: str) -> str:
    """El nombre que KiCad le da a la red al exportar: «Net-(U1-EN)» pasa a «net-_u1-en_»."""
    return re.sub(r"[%(),\[\]<>~ ]", "_", re.sub(r"[{}]", "", net.lower()))


def _probe_key(result: SimResult, probe: str) -> str | None:
    probe = probe.strip()
    low = probe.lower()
    if low.startswith("i(") and low.endswith(")") and low not in result.vectors:
        return _current_key(result, low[2:-1])
    for cand in (low, f"v({low})", f"i({low})", f"v(/{low})"):
        if cand in result.vectors:
            return cand
    plain = _spice_name(low)
    return next((k for k in result.vectors if k.startswith("v(")
                 and _spice_name(k[2:-1]) in (plain, "/" + plain)), None)


def _current_key(result: SimResult, wanted: str) -> str | None:
    """La corriente de una pieza, `r1`, o la que le entra por una red, `u1|/out`."""
    ref, _, net = wanted.partition("|")
    plain = _spice_name(net)
    for key in result.vectors:
        if key.startswith(f"i({ref}|"):
            own = key[2:-1].partition("|")[2]
            # Sin red vale la primera: en una pieza de dos patas es la única que hay.
            if not net or _spice_name(own) in (plain, "/" + plain) or _is_ground(net) and _is_ground(own):
                return key
    return f"i({ref})" if f"i({ref})" in result.vectors else None


def panel_result(result: SimResult, analysis: str, probes: list[str] | None = None,
                 names: dict[str, str] | None = None, auto: bool = True) -> dict:
    """Con `auto`, si no se pide ninguna sonda se enseñan las redes con nombre."""
    kind = analysis.split()[0][1:].lower()
    out: dict = {"analysis": analysis, "kind": kind}
    if kind == "op":
        values = []
        # Primero los voltajes, luego las corrientes.
        for key in sorted(result.vectors, key=lambda k: (not k.startswith("v("), k)):
            name, unit = _label(key, names)
            if unit == "V" and _is_ground(name):
                continue
            series = result.vectors[key]
            if series:
                values.append({"name": name, "unit": unit, "value": series[-1]})
        out["values"] = values
        return out
    x_key = "frequency" if kind == "ac" else "time"
    xs = result.vectors.get(x_key)
    if not xs:
        raise PanelSimError("La simulación no devolvió el eje de " +
                            ("frecuencia." if kind == "ac" else "tiempo."))
    keys: list[str] = []
    missing: list[str] = []
    for probe in probes or []:
        key = _probe_key(result, probe)
        if key:
            keys.append(key)
        else:
            missing.append(probe)
    if not keys and auto:
        keys = default_probes(result)
    traces = []
    for key in keys:
        name, unit = _label(key, names)
        ys = result.vectors[key]
        if kind == "ac":
            ys = [20 * math.log10(max(abs(v), 1e-30)) for v in ys]
            unit = "dB"
        rx, ry = reduce(xs, ys)
        traces.append({"name": name, "unit": unit, "x": rx, "y": ry})
    out["x"] = {"name": "frecuencia" if kind == "ac" else "tiempo",
                "unit": "Hz" if kind == "ac" else "s", "log": kind == "ac"}
    out["traces"] = traces
    out["nets"] = [_label(k, names)[0] for k in sorted(result.vectors)
                   if k.startswith(("v(", "i("))
                   and not (k.startswith("v(") and _is_ground(k[2:-1]))]
    out["currents"] = [_label(k, names)[0] for k in sorted(result.vectors)
                       if k.startswith("i(")]
    if missing:
        out["missing"] = missing
    return out


# ---------------------------------------------------------------------------
# Entrada del panel

# KiCad exporta «U8 __U8», sin nodos, cuando el símbolo no tiene modelo de simulación.
NO_MODEL_RE = re.compile(r"^[ \t]*(\S+)[ \t]+__\1[ \t]*$", re.M)


_MECHANICAL = re.compile(r"(?:TP|MH|H|FID|J|P|CN)\d+")


def parts_without_model(netlist: str) -> list[str]:
    """Piezas del esquemático que ngspice no puede simular, sin contar puntos de prueba."""
    refs = {m.group(1) for m in NO_MODEL_RE.finditer(netlist)}
    refs = {ref for ref in refs if not re.fullmatch(r"(TP|MH|H|FID)\d+", ref)}
    # Integrados y transistores primero: dicen más que un conector.
    return sorted(refs, key=lambda ref: (ref[0] not in "UQ", ref[0] in "JP", ref[0],
                                         int(re.sub(r"\D", "", ref) or 0)))


def no_model_message(refs: list[str]) -> str:
    some = ", ".join(refs[:4]) + (f" y {len(refs) - 4} más" if len(refs) > 4 else "")
    lead = ("Falta el modelo de simulación de 1 pieza: " if len(refs) == 1 else
            f"Faltan los modelos de simulación de {len(refs)} piezas: ")
    return lead + some + ". Pide a la IA que los cree, o que simule solo un bloque."


@dataclass
class Ready:
    """El esquemático leído y listo para simular."""
    session: SimSession
    netlist: str
    analysis: str | None      # el que pide el esquemático o su banco
    from_bench: str | None
    assumed: list[str]        # lo que se puso para poder simular
    probes: list[str]
    bench: str
    switches: list
    relays: list = field(default_factory=list)
    motion: dict = field(default_factory=dict)      # {ref: {unidad: dibujo que se mueve}}
    components: dict = field(default_factory=dict)  # {ref: pieza del esquema con sus pines}


def components_of(schematic: str, kicad_cli: str | None) -> dict:
    """Las piezas del esquema con sus pines, o nada si no se pueden leer."""
    from .schematic import Schematic
    try:
        return Schematic.from_file(schematic, find_kicad_cli(kicad_cli) or "kicad-cli").components
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {}


class NothingToSimulate(PanelSimError):
    """Un esquema todavía vacío."""


def prepare(schematic: str, probes: list[str] | None = None, kicad_cli: str | None = None,
            source: str | None = None) -> Ready:
    """Lee el esquemático con su banco. `source` es el original cuando `schematic` es una
    copia de lo que hay en pantalla: de su carpeta salen el proyecto y los modelos.
    Las sondas del banco solo cuentan si `probes` es None."""
    if not schematic or not Path(schematic).is_file():
        raise PanelSimError("No hay esquemático que simular: guarda el proyecto primero.")
    path = Path(source or schematic)
    if source:
        copy_companions(path, Path(schematic))
    with ThreadPoolExecutor(1) as pool:         # las dos lecturas a la vez
        reading = pool.submit(components_of, schematic, kicad_cli)
        netlist = export_netlist(Path(schematic), kicad_cli)
        components = reading.result()
    if source:
        netlist = models_from(netlist, schematic, source)
    circuit = Circuit.from_spice(netlist)
    if not circuit.parts:
        raise NothingToSimulate("El esquemático no tiene piezas que se puedan simular.")
    from .values import NO_GROUND, tidy_values, without_ground, wrong_values
    tidied, wrong = tidy_values(circuit, components)
    if wrong:
        raise PanelSimError(wrong_values(wrong))
    if without_ground(circuit):
        raise PanelSimError(NO_GROUND)
    from .radios import add_radios
    radios = add_radios(circuit, components, {m.group(1) for m in NO_MODEL_RE.finditer(netlist)})
    if radios:
        netlist = NO_MODEL_RE.sub(lambda m: "" if m.group(1) in radios else m.group(0), netlist)
    switches, relays, motion = add_switches(circuit, netlist, schematic, kicad_cli, components)

    bench_path = path.with_suffix(".sim.json")
    from_bench = None
    assumed: list[str] = []
    if bench_path.is_file():
        from .bench import Bench, BenchError, analysis_line
        try:
            bench = Bench.load(bench_path)
        except (BenchError, OSError) as err:
            raise PanelSimError(f"{bench_path.name}: {err}") from err
        session = bench.session(path.parent, circuit=circuit)
        if "analysis" in json.loads(bench_path.read_text(encoding="utf-8")):
            from_bench = analysis_line(bench.analysis)
        if probes is None:
            probes = [p if isinstance(p, str) else str(p.get("net", ""))
                      for p in bench.probes]
    else:
        # Sin banco propio, lo que falte por alimentar o excitar se deduce del dibujo.
        from .damage import feeds
        powered = [f.net for f in feeds(components.values())]
        assumed = fill_stimulus(circuit, [spice_node(n) for n in
                                          [*(n for s in switches for n in s.nets), *powered]])
        assumed = said_once(assumed + apply_chosen(circuit, path))
        session = SimSession(circuit=circuit)
    assumed = tidied + assumed
    session.limit_s = LIMIT_S
    session.compat = model_mode(path)
    session.folder = str(path.parent)
    session.refs = list(components)
    return Ready(session, netlist, workbook_analysis(path) or analysis_in(netlist), from_bench,
                 assumed, [p for p in probes or [] if p],
                 bench_path.name if bench_path.is_file() else "", switches, relays, motion,
                 components)


def copy_companions(source: Path, copy: Path) -> None:
    """Lleva junto a la copia del esquemático lo que kicad-cli lee a su lado."""
    pairs = [(source.with_suffix(ext), copy.with_suffix(ext)) for ext in (".kicad_pro", ".wbk")]
    pairs += [(source.parent / name, copy.parent / name)
              for name in ("sym-lib-table", "fp-lib-table")]
    for old, new in pairs:
        if old.is_file() and old.resolve() != new.resolve():
            shutil.copyfile(old, new)
    copy_models(source.parent, copy.parent)


# Archivos de modelos que un esquema nombra por su ruta relativa al proyecto.
MODEL_FILES = {".mod", ".lib", ".sub", ".cir", ".inc", ".sp", ".spice", ".ibs", ".va"}


def copy_models(project: Path, folder: Path) -> None:
    """Lleva a la copia los modelos sueltos del proyecto, que kicad-cli busca a su lado."""
    if project.resolve() == folder.resolve():
        return
    for side in project.iterdir():
        if side.suffix.lower() in MODEL_FILES and side.is_file() and side.stat().st_size < 5_000_000:
            shutil.copyfile(side, folder / side.name)


def add_switches(circuit: Circuit, netlist: str, schematic: str, kicad_cli: str | None,
                 components: dict | None = None) -> tuple[list, list, dict]:
    """Quita lo que no conduce (puntos de prueba, conectores al aire) y entiende los
    interruptores y los relés, que KiCad exporta sin modelo. Devuelve los interruptores, los
    relés (ya puestos en el circuito) y cómo se mueve el dibujo de cada uno."""
    empty = {m.group(1) for m in NO_MODEL_RE.finditer(netlist)}
    if not empty:
        return [], [], {}
    from .contacts import drawings
    from .controls import RELAY_REF, SWITCH_REF, Relay, Switch
    circuit.parts = [p for p in circuit.parts if p.ref not in empty or not (
        _MECHANICAL.fullmatch(p.ref) or SWITCH_REF.fullmatch(p.ref) or RELAY_REF.fullmatch(p.ref))]
    refs = {ref for ref in empty if SWITCH_REF.fullmatch(ref) or RELAY_REF.fullmatch(ref)}
    if not refs:
        return [], [], {}
    if not components:
        from .schematic import Schematic
        components = Schematic.from_file(schematic, find_kicad_cli(kicad_cli) or "kicad-cli"
                                         ).components
    drawn = drawings(schematic, refs)
    found = [components[ref] for ref in sorted(refs) if ref in components]
    switches = [Switch.from_component(c, drawn.get(c.ref)) for c in found
                if SWITCH_REF.fullmatch(c.ref)]
    relays = [Relay.from_component(c, drawn.get(c.ref)) for c in found
              if RELAY_REF.fullmatch(c.ref)]
    for relay in relays:
        relay.add_to(circuit)
    motion = {ref: {str(unit): d.to_dict() for unit, d in units.items()
                    if any(s.to for s in d.strokes)} for ref, units in drawn.items()}
    return switches, relays, {ref: units for ref, units in motion.items() if units}


def explain(err: Exception, netlist: str) -> PanelSimError:
    without = parts_without_model(netlist)
    if without:
        return PanelSimError(no_model_message(without))
    lines = [line for line in str(err).splitlines() if line.strip()]
    return PanelSimError("ngspice no pudo simular el circuito. " + (lines[-1] if lines else ""))


def simulate_schematic(schematic: str, kind: str = "auto", probes: list[str] | None = None,
                       kicad_cli: str | None = None, prefer: str = "auto",
                       source: str | None = None, auto: bool = True) -> dict:
    ready = prepare(schematic, probes, kicad_cli, source)
    session, circuit, assumed = ready.session, ready.session.circuit, ready.assumed
    from_bench, from_schematic = ready.from_bench, ready.analysis
    for switch in ready.switches:
        switch.add_to(circuit, live=False)
    if prefer != "auto":
        session.prefer = prefer
    session.analysis = choose_analysis(kind, from_schematic, from_bench, circuit)
    try:
        result = session.run()
    except SimulationError as err:
        raise explain(err, ready.netlist) from err
    shown = session.analysis.splitlines()[0]
    out = panel_result(result, shown, ready.probes, node_names(circuit), auto)
    out["title"] = Path(source or schematic).stem
    out["assumed"] = assumed
    if not (from_bench or from_schematic) and shown.startswith(".tran"):
        shown = fmt_si(spice_number(shown.split()[2]) or 0.0, "s")
    if assumed:
        more = f" y {len(assumed) - 3} más" if len(assumed) > 3 else ""
        shown = f"{shown} · puse {', '.join(assumed[:3])}{more}"
    out["analysis"] = shown
    if result.partial:
        out["partial"] = True
        reached = result.time[-1] if result.time else 0.0
        out["analysis"] = (f"{shown} · detenido a los {LIMIT_S} s de cálculo; "
                           f"llegó a {fmt_si(reached, 's')}")
    out["bench"] = ready.bench
    from .damage import static_faults
    out["damage"] = [f.to_dict() for f in static_faults(ready.components.values())]
    return out
