"""Instrumentos virtuales sobre el resultado de una simulación.

- Multímetro: voltaje, corriente y potencia (continua, RMS, mín., máx.).
- Osciloscopio: canales, base de tiempo, disparo y medidas automáticas
  (pico a pico, frecuencia, ciclo de trabajo, subida 10-90 %, retraso
  entre canales).
- Analizador lógico: niveles 0, 1 o X (zona prohibida) con umbrales de la
  familia lógica, flancos y desfase entre señales.
- Medidor de tiempos: comprueba tiempo de preparación y de retención de un
  dato contra un reloj, para ver si un retraso desincroniza el proceso.

Sondas:  "v(net)"  ·  "v(a,b)" (diferencial)  ·  "i(ref)"  ·  "p(ref)".
La corriente es positiva cuando entra por el primer pin del componente
(sentido convencional, de + a −), como la mide ngspice.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

from .circuit import Circuit, spice_node
from .engine import SimResult


# ---------------------------------------------------------------------------
# Sondas

def probe(result: SimResult, spec: str, circuit: Circuit | None = None) -> list[float]:
    spec = spec.strip().lower().replace(" ", "")
    if spec.startswith("v(") and spec.endswith(")"):
        inner = spec[2:-1]
        if "," in inner:
            a, b = inner.split(",", 1)
            return [x - y for x, y in zip(_node(result, a), _node(result, b))]
        return _node(result, inner)
    if spec.startswith("i(") and spec.endswith(")"):
        return result.get(spec)
    if spec.startswith("p(") and spec.endswith(")"):
        if circuit is None:
            raise ValueError("Para medir potencia necesito el circuito")
        ref = spec[2:-1]
        part = circuit.part(ref)
        v = [x - y for x, y in zip(_node(result, part.nodes[0]), _node(result, part.nodes[1]))]
        return [vi * ii for vi, ii in zip(v, result.get(f"i({ref})"))]
    return _node(result, spec)


def _node(result: SimResult, net: str) -> list[float]:
    node = spice_node(net).lower()
    if node == "0":
        return [0.0] * max(1, len(result.time))
    return result.get(f"v({node})")


def unit_of(spec: str) -> str:
    return {"v": "V", "i": "A", "p": "W"}.get(spec.strip().lower()[:1], "V")


# ---------------------------------------------------------------------------
# Utilidades de señal

def _window(t: list[float], y: list[float], t0: float | None, t1: float | None):
    if not t:
        return t, y
    i0 = bisect.bisect_left(t, t0) if t0 is not None else 0
    i1 = bisect.bisect_right(t, t1) if t1 is not None else len(t)
    return t[i0:i1], y[i0:i1]


def _mean(t: list[float], y: list[float]) -> float:
    """Media ponderada por el tiempo: ngspice usa pasos de tiempo variables."""
    if len(t) < 2:
        return y[0] if y else 0.0
    area = sum((y[i] + y[i + 1]) / 2 * (t[i + 1] - t[i]) for i in range(len(t) - 1))
    return area / (t[-1] - t[0])


def _rms(t: list[float], y: list[float]) -> float:
    if len(t) < 2:
        return abs(y[0]) if y else 0.0
    area = sum((y[i] ** 2 + y[i + 1] ** 2) / 2 * (t[i + 1] - t[i]) for i in range(len(t) - 1))
    return math.sqrt(area / (t[-1] - t[0]))


def crossings(t: list[float], y: list[float], level: float, edge: str = "both") -> list[float]:
    """Instantes (interpolados) en los que la señal cruza `level`."""
    out = []
    for i in range(len(y) - 1):
        a, b = y[i] - level, y[i + 1] - level
        rising = a < 0 <= b
        falling = a > 0 >= b
        if (rising and edge in ("rise", "both")) or (falling and edge in ("fall", "both")):
            if b == a:
                out.append(t[i])
            else:
                out.append(t[i] + (t[i + 1] - t[i]) * (-a) / (b - a))
    return out


def value_at(t: list[float], y: list[float], when: float) -> float:
    if not t:
        return 0.0
    i = bisect.bisect_left(t, when)
    if i <= 0:
        return y[0]
    if i >= len(t):
        return y[-1]
    t0, t1 = t[i - 1], t[i]
    return y[i - 1] + (y[i] - y[i - 1]) * (when - t0) / (t1 - t0 or 1)


def resample(t: list[float], y: list[float], points: int, t0: float, t1: float):
    if points < 2 or t1 <= t0:
        return [t0], [value_at(t, y, t0)]
    step = (t1 - t0) / (points - 1)
    times = [t0 + k * step for k in range(points)]
    return times, [value_at(t, y, x) for x in times]


def fmt_si(value: float, unit: str) -> str:
    if value == 0 or not math.isfinite(value):
        return f"{value:g} {unit}"
    prefixes = [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"),
                (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")]
    for scale, prefix in prefixes:
        if abs(value) >= scale:
            return f"{value / scale:.4g} {prefix}{unit}"
    return f"{value:.3g} {unit}"


# ---------------------------------------------------------------------------
# Multímetro

MULTIMETER_MODES = ("dc", "rms", "ac_rms", "min", "max", "pp", "freq", "period", "duty")


def multimeter(result: SimResult, spec: str, mode: str = "dc",
               circuit: Circuit | None = None, t0: float | None = None,
               t1: float | None = None) -> dict:
    """Lectura del multímetro. En un punto de operación (.op) devuelve el
    único valor; en un transitorio, la medida en la ventana [t0, t1]."""
    y = probe(result, spec, circuit)
    unit = unit_of(spec)
    t = result.time
    if not t:  # punto de operación
        value = y[0]
    else:
        tw, yw = _window(t, y, t0, t1)
        if not yw:
            raise ValueError("No hay datos en esa ventana de tiempo")
        if mode == "dc":
            value = _mean(tw, yw)
        elif mode == "rms":
            value = _rms(tw, yw)
        elif mode == "ac_rms":
            m = _mean(tw, yw)
            value = _rms(tw, [v - m for v in yw])
        elif mode == "min":
            value = min(yw)
        elif mode == "max":
            value = max(yw)
        elif mode == "pp":
            value = max(yw) - min(yw)
        elif mode in ("freq", "period", "duty"):
            # frecuencímetro: cruces por la mitad de la excursión
            meas = _measure_channel(tw, yw)
            value = meas.get(mode)
            if value is None:
                raise ValueError("La señal no cambia lo suficiente para medir "
                                 f"{'su frecuencia' if mode == 'freq' else mode} en esa ventana")
            unit = {"freq": "Hz", "period": "s", "duty": "%"}[mode]
            if mode == "duty":
                value *= 100
        else:
            raise ValueError(f"Modo de multímetro desconocido: {mode}")
    return {"probe": spec, "mode": mode, "value": value, "unit": unit,
            "display": fmt_si(value, unit)}


# ---------------------------------------------------------------------------
# Osciloscopio

@dataclass
class Trigger:
    source: str
    level: float
    edge: str = "rise"        # "rise", "fall"
    position: float = 0.1     # fracción de la pantalla antes del disparo


def _measure_channel(t: list[float], y: list[float]) -> dict:
    vmax, vmin = max(y), min(y)
    mid = (vmax + vmin) / 2
    rises = crossings(t, y, mid, "rise")
    falls = crossings(t, y, mid, "fall")
    out = {"vmax": vmax, "vmin": vmin, "vpp": vmax - vmin, "mean": _mean(t, y),
           "rms": _rms(t, y)}
    if len(rises) >= 2:
        period = (rises[-1] - rises[0]) / (len(rises) - 1)
        out["period"] = period
        out["freq"] = 1 / period if period else None
        later_falls = [f for f in falls if f > rises[0]]
        if later_falls and period:
            out["duty"] = ((later_falls[0] - rises[0]) % period) / period
    span = vmax - vmin
    if span > 0:
        lo = crossings(t, y, vmin + 0.1 * span, "rise")
        hi = crossings(t, y, vmin + 0.9 * span, "rise")
        if lo and hi:
            after = [h for h in hi if h >= lo[0]]
            if after:
                out["rise_time"] = after[0] - lo[0]
    return out


def oscilloscope(result: SimResult, channels: list[str], time_per_div: float | None = None,
                 trigger: Trigger | None = None, divisions: int = 10, points: int = 600,
                 circuit: Circuit | None = None) -> dict:
    t = result.time
    if not t:
        raise ValueError("El osciloscopio necesita un análisis transitorio")
    span = time_per_div * divisions if time_per_div else t[-1] - t[0]
    start = t[0]
    triggered = False
    if trigger:
        src = probe(result, trigger.source, circuit)
        hits = crossings(t, src, trigger.level, trigger.edge)
        if hits:
            start = max(t[0], hits[0] - trigger.position * span)
            triggered = True
    end = min(t[-1], start + span)
    data = []
    for ch in channels:
        y = probe(result, ch, circuit)
        tw, yw = _window(t, y, start, end)
        times, values = resample(t, y, points, start, end)
        data.append({"probe": ch, "unit": unit_of(ch), "t": times, "y": values,
                     "measure": _measure_channel(tw, yw) if len(tw) > 1 else {}})
    skew = []
    for i in range(1, len(channels)):
        a = data[0]["measure"]
        b = data[i]["measure"]
        if a and b:
            ya, yb = probe(result, channels[0], circuit), probe(result, channels[i], circuit)
            ca = crossings(t, ya, (a["vmax"] + a["vmin"]) / 2, "rise")
            cb = crossings(t, yb, (b["vmax"] + b["vmin"]) / 2, "rise")
            if ca and cb:
                skew.append({"from": channels[0], "to": channels[i], "delay_s": cb[0] - ca[0],
                             "display": fmt_si(cb[0] - ca[0], "s")})
    return {"start": start, "end": end, "time_per_div": (end - start) / divisions,
            "triggered": triggered, "channels": data, "delays": skew}


# ---------------------------------------------------------------------------
# Analizador lógico

LOGIC_FAMILIES = {
    # umbrales de entrada como fracción de VDD (CMOS típico, por ejemplo ESP32)
    "cmos": (0.25, 0.75),
    "ttl": (0.8 / 5, 2.0 / 5),
}


def logic_levels(t: list[float], y: list[float], vdd: float, family: str = "cmos"):
    lo_frac, hi_frac = LOGIC_FAMILIES[family]
    vil, vih = lo_frac * vdd, hi_frac * vdd
    states, changes = [], []
    last = None
    for ti, v in zip(t, y):
        s = "0" if v <= vil else "1" if v >= vih else "X"
        states.append(s)
        if s != last:
            changes.append({"t": ti, "level": s})
            last = s
    return {"vil": vil, "vih": vih, "changes": changes}


def logic_analyzer(result: SimResult, nets: list[str], vdd: float = 3.3,
                   family: str = "cmos") -> dict:
    t = result.time
    out = []
    for net in nets:
        y = probe(result, f"v({net})")
        out.append({"net": net, **logic_levels(t, y, vdd, family)})
    return {"vdd": vdd, "family": family, "signals": out}


def setup_hold(result: SimResult, data_net: str, clock_net: str, setup_s: float,
               hold_s: float, vdd: float = 3.3, edge: str = "rise") -> dict:
    """Comprueba, en cada flanco del reloj en el receptor, que el dato llegó
    al menos `setup_s` antes y no cambió hasta `hold_s` después."""
    t = result.time
    clk = probe(result, f"v({clock_net})")
    dat = probe(result, f"v({data_net})")
    clock_edges = crossings(t, clk, vdd / 2, edge)
    data_edges = crossings(t, dat, vdd / 2, "both")
    checks = []
    for ce in clock_edges:
        before = [d for d in data_edges if d <= ce]
        after = [d for d in data_edges if d > ce]
        # None = el dato no cambió en esa ventana (sin límite que medir).
        setup_margin = ce - before[-1] - setup_s if before else None
        hold_margin = after[0] - ce - hold_s if after else None
        ok = (setup_margin is None or setup_margin >= 0) and \
             (hold_margin is None or hold_margin >= 0)
        checks.append({"clock_edge_s": ce, "setup_margin_s": setup_margin,
                       "hold_margin_s": hold_margin, "ok": ok})
    return {"data": data_net, "clock": clock_net, "setup_s": setup_s, "hold_s": hold_s,
            "edges": checks, "violations": sum(1 for c in checks if not c["ok"])}
