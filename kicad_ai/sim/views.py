"""Modos de vista del simulador, al estilo de Circuit Wizard: se cambia de
modo para ver una cosa a la vez sobre el mismo resultado.

Cada modo devuelve un diccionario listo para la ventana (JSON) y para el
agente de IA. El instante `at` elige qué momento del transitorio se pinta;
sin él, el último.
"""

from __future__ import annotations

from .circuit import Circuit
from .engine import SimResult
from .instruments import (Trigger, fmt_si, logic_analyzer, multimeter, oscilloscope,
                          probe, value_at)

MODES = {
    "voltaje": "Cada net coloreado según su voltaje en el instante elegido.",
    "corriente": "Corriente de cada componente con su signo y sentido: convencional "
                 "(de + a −) o de electrones (al revés).",
    "logica": "Nivel lógico 0, 1 o X (zona prohibida) de cada net.",
    "osciloscopio": "Formas de onda con base de tiempo, disparo y medidas automáticas.",
    "multimetro": "Lectura de voltaje, corriente o potencia en continua o RMS.",
    "tiempos": "Retraso de cada net y comprobación de preparación y retención.",
    "esd": "Descarga electrostática en cada entrada y dónde colocar el diodo TVS.",
    "placa": "La PCB real: voltaje y corriente por pista, avisos en rojo con la pieza "
             "recomendada, y puntas del osciloscopio y el multímetro en pads, pistas "
             "y vías de cualquier capa.",
}


def _instant(result: SimResult, at: float | None):
    t = result.time
    if not t:
        return None
    return t[-1] if at is None else min(max(at, t[0]), t[-1])


def _sample(result: SimResult, spec: str, at: float | None, circuit=None) -> float:
    y = probe(result, spec, circuit)
    t = result.time
    return y[0] if not t else value_at(t, y, at)


def voltage_view(result: SimResult, circuit: Circuit, at: float | None = None) -> dict:
    at = _instant(result, at)
    nets = []
    for net in circuit.nets():
        try:
            nets.append({"net": net, "v": _sample(result, f"v({net})", at)})
        except KeyError:
            continue
    values = [n["v"] for n in nets] or [0.0]
    lo, hi = min(values + [0.0]), max(values)
    for n in nets:
        n["display"] = fmt_si(n["v"], "V")
        n["scale"] = 0.0 if hi == lo else (n["v"] - lo) / (hi - lo)  # 0 azul … 1 rojo
    return {"mode": "voltaje", "at": at, "min": lo, "max": hi, "nets": nets}


def current_view(result: SimResult, circuit: Circuit, at: float | None = None,
                 flow: str = "convencional") -> dict:
    at = _instant(result, at)
    parts = []
    for part in circuit.parts:
        if len(part.nodes) < 2:
            continue
        try:
            i = _sample(result, f"i({part.ref})", at)
        except KeyError:
            continue
        a, b = part.nodes[0], part.nodes[1]
        positive = i >= 0
        if flow == "electrones":
            positive = not positive
        parts.append({"ref": part.ref, "i": i, "display": fmt_si(i, "A"),
                      "sign": "+" if i >= 0 else "−",
                      "from": a if positive else b, "to": b if positive else a})
    peak = max((abs(p["i"]) for p in parts), default=0.0)
    for p in parts:
        p["scale"] = abs(p["i"]) / peak if peak else 0.0
    return {"mode": "corriente", "at": at, "flow": flow, "parts": parts}


def logic_view(result: SimResult, circuit: Circuit, at: float | None = None,
               vdd: float = 3.3, family: str = "cmos") -> dict:
    at = _instant(result, at)
    analyzer = logic_analyzer(result, [n for n in circuit.nets()
                                       if f"v({n.lower()})" in result.vectors], vdd, family)
    nets = []
    for sig in analyzer["signals"]:
        level = "X"
        for change in sig["changes"]:
            if at is None or change["t"] <= at:
                level = change["level"]
        nets.append({"net": sig["net"], "level": level, "changes": sig["changes"]})
    return {"mode": "logica", "at": at, "vdd": vdd, "family": family,
            "vil": analyzer["signals"][0]["vil"] if analyzer["signals"] else None,
            "vih": analyzer["signals"][0]["vih"] if analyzer["signals"] else None,
            "nets": nets}


def render(mode: str, result: SimResult, circuit: Circuit, **opts) -> dict:
    if mode == "voltaje":
        return voltage_view(result, circuit, opts.get("at"))
    if mode == "corriente":
        return current_view(result, circuit, opts.get("at"), opts.get("flow", "convencional"))
    if mode == "logica":
        return logic_view(result, circuit, opts.get("at"), opts.get("vdd", 3.3),
                          opts.get("family", "cmos"))
    if mode == "osciloscopio":
        trig = opts.get("trigger")
        trigger = Trigger(**trig) if isinstance(trig, dict) else None
        return {"mode": mode, **oscilloscope(result, opts.get("channels") or [],
                                              opts.get("time_per_div"), trigger,
                                              circuit=circuit)}
    if mode == "multimetro":
        reading = multimeter(result, opts["probe"], opts.get("meter", "dc"),
                             circuit, opts.get("t0"), opts.get("t1"))
        reading["meter"] = reading.pop("mode")
        return {"mode": mode, **reading}
    raise ValueError(f"Modo desconocido: {mode}. Modos: {', '.join(MODES)}")
