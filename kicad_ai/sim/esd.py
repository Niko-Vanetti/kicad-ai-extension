"""Descargas electrostáticas (ESD) y dónde colocar los diodos TVS.

Qué simula: el dedo o la mano cargada que toca un conector, un botón o un
punto de prueba. Se modela con el generador de la norma IEC 61000-4-2
(condensador de 150 pF cargado a 2-8 kV por contacto o 2-15 kV por aire,
que se descarga por 330 Ω) conectado al pad expuesto. Desde ese pad la
descarga recorre la pista hasta el pin del circuito integrado que se quiere
proteger; la pista se parte en tramos con su inductancia. La inductancia
del generador se elige para que la corriente suba en 0,8 ns (10 % a 90 %),
el tiempo de subida que fija la norma.

Para cada entrada se prueba el TVS en varias posiciones de la pista (cada
milímetro o en N tramos) y se mide cuánta corriente y cuánto voltaje
llegan al pin del integrado. La posición recomendada es la primera, contando
desde el conector, que deja la corriente por debajo del límite del pin.

Lo que este modelo NO hace: campos electrostáticos en 3D (la mano que pasa
cerca sin tocar), la forma exacta de los dos picos del generador real, ni la
radiación hacia pistas vecinas. Para eso hace falta un simulador de campos;
queda anotado en el plan.
"""

from __future__ import annotations

import functools
import math
from dataclasses import dataclass, field

from .engine import SimResult, simulate

# Niveles de la norma IEC 61000-4-2: nivel -> (contacto kV, aire kV)
IEC_LEVELS = {1: (2, 2), 2: (4, 4), 3: (6, 8), 4: (8, 15)}

# Prefijos de referencia que suelen quedar al alcance de la mano
# Subida de la corriente de descarga según la norma (10 % a 90 %)
IEC_RISE_S = 0.8e-9
IEC_R_OHM = 330.0

EXPOSED_PREFIXES = ("J", "P", "CN", "USB", "SW", "BTN", "TP", "H")


@dataclass
class Tvs:
    """Diodo TVS genérico. Para un modelo exacto se usa el del fabricante."""

    name: str = "TVS genérico 3,3 V"
    vrwm_v: float = 3.3       # voltaje de trabajo: debe ser ≥ el máximo de la señal
    vbr_v: float = 5.0        # voltaje de ruptura
    rdyn_ohm: float = 0.25    # resistencia dinámica de cada unión en la conducción
    cj_pf: float = 0.5        # capacidad: baja para señales rápidas (USB, cámara)
    bidirectional: bool = True

    def spice(self, name: str, node: str, gnd: str) -> list[str]:
        model = f"DTVS_{name}"
        lines = [f".model {model} D(IS=1e-12 N=1 RS={self.rdyn_ohm:g} "
                 f"BV={self.vbr_v:g} IBV=1m CJO={self.cj_pf * 1e-12:g})"]
        if self.bidirectional:
            mid = f"{name}_mid"
            lines += [f"D{name}a {node} {mid} {model}", f"D{name}b {gnd} {mid} {model}"]
        else:
            lines += [f"D{name} {gnd} {node} {model}"]
        return lines


@dataclass
class EsdPath:
    """Camino de la descarga: del pad expuesto al pin que se protege."""

    entry_ref: str              # J1, SW2...
    entry_net: str              # net del pad que se toca
    victim_ref: str             # el integrado, p. ej. U1
    trace_mm: float             # longitud de pista del pad al pin
    victim_vdd: float = 3.3
    victim_hbm_v: float = 2000  # resistencia ESD del pin según su datasheet (HBM)
    nh_per_mm: float = 0.8      # inductancia típica de una pista sobre plano
    gnd_via_nh: float = 1.0     # pista corta + vía a tierra del TVS
    victim_clamp_ohm: float = 5.0  # resistencia de los diodos internos del pin (estimación)
    max_series_ohm: float = 220.0  # mayor resistencia en serie que admite la señal
    series_ohm: float = 0.0     # resistencia que ya está en serie hacia el pin (p. ej. 33 Ω en USB)
    series_at_mm: float | None = None  # dónde está esa resistencia; None = junto al pin
    pin_cap_nf: float = 0.0     # condensador que ya está junto al pin (filtro de botón)
    pin_cap_esl_nh: float = 1.0  # inductancia propia de ese condensador y su vía
    tvs_ok_from_mm: float = 0.0  # el TVS solo cabe desde aquí (p. ej. después de una resistencia)
    polyline_mm: list[tuple[float, float]] = field(default_factory=list)

    @property
    def victim_imax_a(self) -> float:
        # el ensayo HBM descarga 100 pF por 1,5 kΩ: el pin aguanta V/1500 A
        return self.victim_hbm_v / 1500


def _deck(path: EsdPath, kv: float, tvs: Tvs | None, tvs_at_segment: int | None,
          segments: int, stop_s: float, series_ohm: float = 0.0) -> str:
    seg_nh = path.trace_mm / segments * path.nh_per_mm
    lines = [f"* ESD {path.entry_ref}/{path.entry_net} -> {path.victim_ref}",
             f"CESD gun 0 150p IC={kv * 1000:g}",
             f"RESD gun tip {IEC_R_OHM:g}",
             # subida de primer orden L/R: t(10-90 %) = 2,2·L/R
             f"LESD tip n0 {IEC_RISE_S * IEC_R_OHM / 2.2 * 1e9:.4g}n",
             "* pista troceada"]
    at_seg = None
    if path.series_ohm and path.series_at_mm is not None and path.trace_mm:
        at_seg = min(segments - 1, int(path.series_at_mm / path.trace_mm * segments))
    for k in range(segments):
        if k == at_seg:
            lines.append(f"LTR{k} n{k} n{k}r {max(seg_nh, 1e-3):g}n")
            lines.append(f"RBRD{k} n{k}r n{k + 1} {path.series_ohm:g}")
        else:
            lines.append(f"LTR{k} n{k} n{k + 1} {max(seg_nh, 1e-3):g}n")
        lines.append(f"CTR{k} n{k + 1} 0 0.1p")
    victim = f"n{segments}"
    lines += [
        "* pin del integrado: diodos de protección internos hacia VDD y GND",
        f"RSER {victim} pinr {max(series_ohm + (path.series_ohm if at_seg is None else 0), 1e-3):g}",
        "VSENSE pinr pin 0",
        f".model DCLAMP D(IS=1e-14 RS={path.victim_clamp_ohm:g} CJO=2p)",
        "DUP pin vdd DCLAMP",
        "DDN 0 pin DCLAMP",
        "CPIN pin 0 3p",
        f"VVDD vsrc 0 {path.victim_vdd:g}",
        "RVDD vsrc vdd 1",
        "CDEC vdd 0 100n",
    ]
    if path.pin_cap_nf > 0:
        # el condensador está antes del sensor: la corriente medida es la que entra al integrado
        lines += [f"LCPIN pinr cpin {path.pin_cap_esl_nh:g}n",
                  f"CCPIN cpin 0 {path.pin_cap_nf:g}n"]
    if tvs is not None and tvs_at_segment is not None:
        node = f"n{tvs_at_segment}"
        lines.append(f"LGND tvsg 0 {path.gnd_via_nh:g}n")
        lines += tvs.spice("tvs", node, "tvsg")
    lines += [".save i(vsense) v(pin)", f".tran 20p {stop_s:g} UIC", ".end"]
    return "\n".join(lines) + "\n"


def _peaks(result: SimResult) -> dict:
    i = result.get("i(vsense)")
    v = result.get("v(pin)")
    t = result.time
    k = max(range(len(i)), key=lambda n: abs(i[n]))
    return {"pin_peak_a": abs(i[k]), "pin_peak_v": max(v, key=abs),
            "pin_peak_t_s": t[k]}


# La descarga cae con 150 pF por 330 ohm = 50 ns, así que sin un condensador
# junto al pin el pico llega al principio y no hace falta simular los 200 ns.
FAST_STOP_S = 60e-9


@functools.lru_cache(maxsize=4096)
def _deck_peaks(deck: str, prefer: str) -> tuple:
    # al volver a revisar la placa, los caminos que no cambiaron no se repiten
    return tuple(_peaks(simulate(deck, prefer=prefer)).items())


def _run(path: EsdPath, kv: float, tvs: Tvs | None, k: int | None, segments: int,
         stop_s: float, prefer: str, series_ohm: float = 0.0) -> dict:
    if not path.pin_cap_nf and stop_s > FAST_STOP_S:
        peaks = dict(_deck_peaks(_deck(path, kv, tvs, k, segments, FAST_STOP_S, series_ohm),
                                 prefer))
        if peaks["pin_peak_t_s"] < FAST_STOP_S * 0.7:
            return peaks
    return dict(_deck_peaks(_deck(path, kv, tvs, k, segments, stop_s, series_ohm), prefer))


def point_along(polyline: list[tuple[float, float]], dist_mm: float):
    """Punto de la pista a `dist_mm` del primer punto (el pad del conector)."""
    if not polyline:
        return None
    left = dist_mm
    for (x0, y0), (x1, y1) in zip(polyline, polyline[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        if left <= seg and seg > 0:
            f = left / seg
            return (round(x0 + (x1 - x0) * f, 3), round(y0 + (y1 - y0) * f, 3))
        left -= seg
    return polyline[-1]


def analyze_path(path: EsdPath, kv: float = 8.0, tvs: Tvs | None = None,
                 segments: int = 10, stop_s: float = 200e-9,
                 prefer: str = "auto") -> dict:
    """Simula la descarga sin TVS y con el TVS en cada punto de la pista."""
    tvs = tvs or Tvs()
    base = _run(path, kv, None, None, segments, stop_s, prefer)
    sweep = []
    for k in range(segments + 1):
        pos = round(path.trace_mm * k / segments, 3)
        if pos + 1e-9 < path.tvs_ok_from_mm:
            continue
        peaks = _run(path, kv, tvs, k, segments, stop_s, prefer)
        sweep.append({"position_mm": pos, **peaks,
                      "ok": peaks["pin_peak_a"] <= path.victim_imax_a,
                      "xy_mm": point_along(path.polyline_mm, pos)})
    passing = [s for s in sweep if s["ok"]]
    best = passing[0] if passing else min(sweep, key=lambda s: s["pin_peak_a"])
    series = 0.0
    if not passing:
        # El TVS solo no basta: probar una resistencia en serie junto al integrado,
        # después del TVS (habitual en botones y entradas lentas).
        k = round(best["position_mm"] / path.trace_mm * segments) if path.trace_mm else 0
        for r in (22, 47, 100, 220, 470, 1000):
            if r > path.max_series_ohm:
                break
            peaks = _run(path, kv, tvs, k, segments, stop_s, prefer, r)
            best = {**best, **peaks, "ok": peaks["pin_peak_a"] <= path.victim_imax_a}
            series = r
            if best["ok"]:
                break
    return {
        "entry": f"{path.entry_ref} ({path.entry_net})",
        "victim": path.victim_ref,
        "kv": kv,
        "victim_limit_a": round(path.victim_imax_a, 3),
        "without_tvs": {**base, "ok": base["pin_peak_a"] <= path.victim_imax_a},
        "already_on_board": {"series_ohm": path.series_ohm or None,
                             "pin_cap_nf": path.pin_cap_nf or None},
        "sweep": sweep,
        "recommendation": {
            "position_mm_from_entry": best["position_mm"],
            "xy_mm": best["xy_mm"],
            "series_resistor_ohm": series or None,
            "pin_peak_a": best["pin_peak_a"],
            "protected": best["ok"],
            "tvs": tvs.name,
            "part": ("El modelo del TVS es solo para la simulación. En el esquemático "
                     "va un TVS que ya esté en tus bibliotecas, con voltaje de trabajo "
                     f"de al menos {tvs.vrwm_v:g} V y capacidad de {tvs.cj_pf:g} pF o menos."),
            "layout": ("TVS entre el pad expuesto y el integrado, antes de cualquier "
                       "ramal, con su vía a tierra pegada al pad del TVS y sin vías "
                       "en el camino de la señal hasta él."),
        },
    }


def exposed_nets(pads: list[dict], prefixes=EXPOSED_PREFIXES,
                 ignore=("GND", "GNDA", "GNDD", "")) -> list[dict]:
    """Pads que quedan al alcance de la mano: conectores, botones, puntos de
    prueba. `pads` viene del puente de KiCad: {ref, pad, net, x_mm, y_mm}."""
    out = []
    for pad in pads:
        ref = pad["ref"].upper()
        prefix = ref.rstrip("0123456789")
        if prefix in prefixes and pad.get("net", "").split("/")[-1].upper() not in ignore:
            out.append(pad)
    return out
