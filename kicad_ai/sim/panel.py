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
from pathlib import Path

from .circuit import Circuit
from .engine import SimResult, SimulationError
from .session import SimSession

# Análisis que ofrece el panel. "auto" usa el del esquemático (o el del banco).
KINDS = ("auto", "tran", "op", "ac")

MAX_POINTS = 600      # puntos por curva que se mandan al panel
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
    exe_dir = Path(sys.executable).resolve().parent
    for folder in (exe_dir, exe_dir.parent, exe_dir.parent / "bin"):
        candidates += [str(folder / "kicad-cli"), str(folder / "kicad-cli.exe")]
    candidates.append("kicad-cli")
    for cand in candidates:
        found = shutil.which(cand) if not Path(cand).is_file() else cand
        if found:
            return found
    return None


def export_netlist(schematic: Path, kicad_cli: str | None) -> str:
    exe = find_kicad_cli(kicad_cli)
    if not exe:
        raise PanelSimError("No encontré kicad-cli; viene con KiCad AI.")
    with tempfile.TemporaryDirectory(prefix="kicad_ai_") as tmp:
        out = Path(tmp) / "circuito.cir"
        proc = subprocess.run([exe, "sch", "export", "netlist", "--format", "spice",
                               "--output", str(out), str(schematic)],
                              capture_output=True, text=True, timeout=120)
        if proc.returncode != 0 or not out.exists():
            detail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or [""]
            raise PanelSimError(f"No pude leer el esquemático para simularlo. {detail[0]}")
        return out.read_text(errors="replace")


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
        return key[2:-1].upper(), "A"
    return key, ""


def node_names(circuit: Circuit) -> dict[str, str]:
    return {node.lower(): node for part in circuit.parts for node in part.nodes}


def _is_ground(net: str) -> bool:
    return net.lower() in ("0", "gnd", "/gnd", "gnda", "gndd")


def default_probes(result: SimResult) -> list[str]:
    """Voltajes de las redes con nombre primero, luego las demás; sin tierra."""
    volts = [k for k in result.vectors if k.startswith("v(")
             and not _is_ground(k[2:-1])]
    named = [k for k in volts if not k[2:].lower().startswith("net-")]
    others = [k for k in volts if k not in named]
    return (sorted(named) + sorted(others))[:MAX_TRACES]


def _probe_key(result: SimResult, probe: str) -> str | None:
    probe = probe.strip()
    low = probe.lower()
    for cand in (low, f"v({low})", f"i({low})", f"v(/{low})"):
        if cand in result.vectors:
            return cand
    return None


def panel_result(result: SimResult, analysis: str, probes: list[str] | None = None,
                 names: dict[str, str] | None = None) -> dict:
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
    if not keys:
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

def simulate_schematic(schematic: str, kind: str = "auto", probes: list[str] | None = None,
                       kicad_cli: str | None = None, prefer: str = "auto") -> dict:
    path = Path(schematic)
    if not schematic or not path.is_file():
        raise PanelSimError("No hay esquemático que simular: guarda el proyecto primero.")
    netlist = export_netlist(path, kicad_cli)
    circuit = Circuit.from_spice(netlist)
    if not circuit.parts:
        raise PanelSimError("El esquemático no tiene piezas que se puedan simular.")

    bench_path = path.with_suffix(".sim.json")
    from_bench = None
    if bench_path.is_file():
        from .bench import Bench, BenchError, analysis_line
        try:
            bench = Bench.load(bench_path)
        except (BenchError, OSError) as err:
            raise PanelSimError(f"{bench_path.name}: {err}") from err
        session = bench.session(path.parent, circuit=circuit)
        if "analysis" in json.loads(bench_path.read_text(encoding="utf-8")):
            from_bench = analysis_line(bench.analysis)
        if not probes:
            probes = [p if isinstance(p, str) else str(p.get("net", ""))
                      for p in bench.probes]
    else:
        session = SimSession(circuit=circuit)
    if prefer != "auto":
        session.prefer = prefer

    session.analysis = choose_analysis(kind, analysis_in(netlist), from_bench, circuit)
    try:
        result = session.run()
    except SimulationError as err:
        lines = [line for line in str(err).splitlines() if line.strip()]
        raise PanelSimError("ngspice no pudo simular el circuito. " +
                            (lines[-1] if lines else "")) from err
    out = panel_result(result, session.analysis, [p for p in (probes or []) if p],
                       node_names(circuit))
    out["title"] = path.stem
    out["bench"] = bench_path.name if bench_path.is_file() else ""
    return out
