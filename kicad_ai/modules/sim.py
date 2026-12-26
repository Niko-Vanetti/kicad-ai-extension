"""Modelo de comportamiento del módulo para ngspice.

No se modela el interior del módulo; los motores que van en sus bornes son
de la simulación real (sim/real.py). Se modela lo que nuestra placa ve en
cada pin, con los números del datasheet:

- power_in: condensador de entrada con su ESR, consumo en reposo con su
  umbral de arranque (UVLO) y la potencia que piden sus salidas reguladas.
- power_out (BEC): tensión de salida limitada por la entrada menos la caída
  mínima, resistencia de salida y límite de corriente.
- digital_in / analog_in / bidir: resistencia y capacidad de entrada y su
  resistencia de pull.
- digital_out: nivel alto o bajo con su resistencia de salida (o drenador
  abierto).
- analog_out: sensor de corriente (gain V/A sobre la corriente que entra
  por la entrada indicada) más offset.

Si falta un dato se usa el elemento ideal y se dice qué faltó; no se
inventan valores. Cada pin además tiene 1 TΩ a tierra para que ngspice no
vea nodos sueltos.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .schematic import MODELS_LIB, model_name
from .spec import ModuleSpec, parse_spec

FORBIDDEN = re.compile(r"^\s*\.(include|lib|control|endc|shell|exec)\b", re.I | re.M)


def _n(sig: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", sig)


def _v(x: Any) -> str:
    return f"{float(x):.6g}"


def subckt_pins(part: dict, spec: ModuleSpec) -> list[str]:
    """Pines del subcircuito: una señal por nombre, en orden de pad."""
    seen: dict[str, None] = {}
    for sig in part["pad_signal"].values():
        if spec.signals.get(sig, {}).get("role") != "nc":
            seen.setdefault(sig, None)
    return list(seen)


def build_subckt(spec: ModuleSpec, part: dict) -> tuple[str, list[str], list[str]]:
    """Devuelve (texto .subckt, pines, datos que faltaron)."""
    pins = subckt_pins(part, spec)
    name = model_name(spec, part["key"])
    gnds = [p for p in pins if spec.signals[p].get("role") == "gnd"]
    ref = _n(gnds[0]) if gnds else "0"
    lines = [f"* {spec.name} ({spec.manufacturer} {spec.mpn}), conector {part['key']}",
             f"* Modelo de comportamiento generado por KiCad AI desde el datasheet",
             f".subckt {name} {' '.join(_n(p) for p in pins)}"]
    missing: list[str] = []
    for g in gnds[1:]:
        lines.append(f"R_{_n(g)}_tie {_n(g)} {ref} 1m")
    present = set(pins)
    # salidas reguladas alimentadas desde entradas de este mismo conector
    loads: dict[str, list[str]] = {}
    for p in pins:
        s = spec.signals[p]
        if s.get("role") == "power_out" and s.get("from") in present:
            loads.setdefault(s["from"], []).append(p)
    for p in pins:
        s = spec.signals[p]
        role = s.get("role")
        n = _n(p)
        if role == "gnd":
            continue
        lines.append(f"R_{n}_leak {n} {ref} 1T")
        if role == "power_in":
            lines.append(f"V_{n}_sense {n} {n}_i 0")
            if "c_in" in s:
                esr = s.get("esr_in")
                if esr:
                    lines += [f"C_{n} {n}_i {n}_c {_v(s['c_in'])}", f"R_{n}_esr {n}_c {ref} {_v(esr)}"]
                else:
                    lines.append(f"C_{n} {n}_i {ref} {_v(s['c_in'])}")
                    missing.append(f"{p}: ESR del condensador de entrada")
            else:
                missing.append(f"{p}: capacidad de entrada")
            on = "1"
            if "v_min" in s:
                on = f"(0.5*(1+tanh((V({n}_i,{ref})-{_v(s['v_min'])})/0.05)))"
            else:
                missing.append(f"{p}: tensión mínima de arranque")
            if "i_idle" in s:
                lines.append(f"B_{n}_idle {n}_i {ref} I={_v(s['i_idle'])}*{on}")
            else:
                missing.append(f"{p}: consumo en reposo")
            for out in loads.get(p, []):
                o = _n(out)
                eff = spec.signals[out].get("efficiency")
                if eff is None:
                    missing.append(f"{out}: rendimiento del regulador (uso 100 %)")
                    eff = 1.0
                lines.append(f"B_{n}_{o}_draw {n}_i {ref} I=V({o}_o,{ref})*I(V_{o}_sense)/"
                             f"({_v(eff)}*max(V({n}_i,{ref}),0.1))*{on}")
        elif role == "power_out":
            src = s.get("from")
            vout = _v(s["vout"])
            drop = _v(s.get("dropout", 0))
            if src in present:
                vin = f"V({_n(src)}_i,{ref})"
                on = (f"(0.5*(1+tanh(({vin}-{_v(spec.signals[src]['v_min'])})/0.05)))"
                      if "v_min" in spec.signals[src] else "1")
                expr = f"min({vout},max({vin}-{drop},0))*{on}"
            else:
                expr = vout
                missing.append(f"{p}: su entrada {src} está en otro conector; la salida va fija")
            if "dropout" not in s and src in present:
                missing.append(f"{p}: caída mínima del regulador")
            r_out = s.get("r_out")
            if r_out is None:
                missing.append(f"{p}: resistencia de salida (uso 1 mΩ)")
                r_out = 1e-3
            lines.append(f"B_{n} {n}_o {ref} V={expr}")
            if s.get("i_max"):
                # límite de corriente: la caída extra crece de golpe pasado i_max
                lines.append(f"V_{n}_sense {n}_o {n}_l 0")
                lines.append(f"B_{n}_lim {n}_l {n}_r V=I(V_{n}_sense)*{_v(r_out)}+"
                             f"max(I(V_{n}_sense)-{_v(s['i_max'])},0)*1k")
                lines.append(f"R_{n}_link {n}_r {n} 1u")
            else:
                lines.append(f"V_{n}_sense {n}_o {n}_l 0")
                lines.append(f"R_{n}_out {n}_l {n} {_v(r_out)}")
                missing.append(f"{p}: corriente máxima")
        elif role in ("digital_in", "analog_in", "bidir"):
            if "r_in" in s:
                pull = s.get("pull", "down" if role == "digital_in" else "none")
                if pull == "up":
                    vp = s.get("pull_v")
                    if vp is None:
                        missing.append(f"{p}: tensión del pull-up")
                    else:
                        lines.append(f"V_{n}_pull {n}_pu {ref} {_v(vp)}")
                        lines.append(f"R_{n}_in {n} {n}_pu {_v(s['r_in'])}")
                else:
                    lines.append(f"R_{n}_in {n} {ref} {_v(s['r_in'])}")
            else:
                missing.append(f"{p}: resistencia de entrada")
            if "c_in" in s:
                lines.append(f"C_{n}_in {n} {ref} {_v(s['c_in'])}")
        elif role == "digital_out":
            r_out = s.get("r_out")
            if r_out is None:
                missing.append(f"{p}: resistencia de salida (uso 1 mΩ)")
                r_out = 1e-3
            level = s.get("idle", "high")
            if s.get("open_drain"):
                if level == "low":
                    lines.append(f"R_{n}_od {n} {ref} {_v(r_out)}")
            else:
                v = s.get("voh") if level == "high" else s.get("vol", 0)
                if v is None:
                    missing.append(f"{p}: tensión de salida en alto")
                    v = 0
                lines.append(f"V_{n}_drv {n}_d {ref} {_v(v)}")
                lines.append(f"R_{n}_out {n}_d {n} {_v(r_out)}")
        elif role == "analog_out":
            sense = s.get("sense")
            gain = s.get("gain")
            expr = _v(s.get("offset", 0))
            if sense and gain is not None and sense in present:
                expr = f"{expr}+{_v(gain)}*I(V_{_n(sense)}_sense)"
            elif sense and sense not in present:
                missing.append(f"{p}: mide {sense}, que está en otro conector; queda en su offset")
            lines.append(f"B_{n}_a {n}_a {ref} V={expr}")
            lines.append(f"R_{n}_out {n}_a {n} {_v(s.get('r_out', 1e-3))}")
    lines.append(f".ends {name}")
    text = "\n".join(lines) + "\n"
    if FORBIDDEN.search(text):
        raise ValueError("el modelo tiene una directiva no permitida")
    return text, pins, missing


def models_for_record(record: dict) -> list[dict]:
    spec, errors, _ = parse_spec(record["spec"])
    if errors:
        raise ValueError("; ".join(errors))
    out = []
    for part in record["plan"]["parts"]:
        if part["kind"] != "connector" or part["key"] not in record["sheet"].get("models", {}):
            continue
        text, pins, missing = build_subckt(spec, part)
        out.append({"part": part["key"], "name": model_name(spec, part["key"]), "text": text,
                    "pins": pins, "missing": missing,
                    "ref": record["sheet"]["refs"].get(part["key"])})
    return out


def write_project_models(project_dir: str | Path, records: list[dict]) -> Path:
    """Escribe kicad-ai-modulos.lib en el proyecto con todos los módulos.
    Es un archivo de modelos SPICE del proyecto, no una biblioteca de KiCad."""
    path = Path(project_dir) / MODELS_LIB
    chunks = ["* Modelos de comportamiento de módulos acoplados (KiCad AI).\n"
              "* Se rehace cada vez que se añade o cambia un módulo.\n"]
    for rec in records:
        for m in models_for_record(rec):
            chunks.append(m["text"])
    path.write_text("\n".join(chunks), encoding="utf-8")
    return path


def add_to_circuit(circuit, record: dict, nets: dict[str, str] | None = None) -> list[str]:
    """Mete el módulo en un Circuit del simulador (PR de instrumentos) sin
    importarlo: basta con que tenga .add(ref, nodos, resto, owner) y la lista
    .directives. nets dice a qué net de la placa va cada señal; por defecto
    la señal se llama igual que el net."""
    nets = nets or {}
    added = []
    for m in models_for_record(record):
        if m["text"] not in circuit.directives:
            circuit.directives.extend(m["text"].strip().splitlines())
        ref = m["ref"] or m["part"]
        nodes = [nets.get(p, "0" if p.upper() == "GND" else p) for p in m["pins"]]
        circuit.add(f"X{ref}", nodes, m["name"], owner=ref)
        added.append(f"X{ref}")
    return added


def logic_check(spec: ModuleSpec, signal: str, v_high: float, v_low: float = 0.0) -> dict:
    """¿Entiende el módulo los niveles que le manda nuestra placa?"""
    s = spec.signals.get(signal)
    if s is None:
        raise KeyError(signal)
    out: dict[str, Any] = {"signal": signal, "missing": []}
    for key in ("vih", "vil", "v_max"):
        if key not in s:
            out["missing"].append(key)
    out["high_ok"] = None if "vih" not in s else v_high >= s["vih"]
    out["low_ok"] = None if "vil" not in s else v_low <= s["vil"]
    out["safe"] = None if "v_max" not in s else v_high <= s["v_max"]
    out["ok"] = all(out[k] is not False for k in ("high_ok", "low_ok", "safe")) and not out["missing"]
    return out


def supply_check(spec: ModuleSpec, signal: str, voltage: float) -> dict:
    s = spec.signals[signal]
    lo, hi = s.get("v_min"), s.get("v_max")
    return {"signal": signal, "voltage": voltage, "v_min": lo, "v_max": hi,
            "ok": (lo is None or voltage >= lo) and (hi is None or voltage <= hi),
            "missing": [k for k in ("v_min", "v_max") if s.get(k) is None]}
