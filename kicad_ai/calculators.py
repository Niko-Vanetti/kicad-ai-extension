"""Calculadoras de electrónica sin dependencias, para que el agente no haga
cuentas de memoria. Cada función devuelve el resultado y la fórmula usada."""

from __future__ import annotations

import math

E24 = [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
       3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1]


def nearest_e24(value: float) -> float:
    if value <= 0:
        raise ValueError("El valor debe ser positivo")
    decade = 10 ** math.floor(math.log10(value))
    candidates = [m * decade for m in E24] + [10 * decade]
    return min(candidates, key=lambda c: abs(c - value))


def led_resistor(supply_v: float, led_vf: float, led_ma: float) -> dict:
    if supply_v <= led_vf:
        raise ValueError("La tensión de alimentación debe superar la del LED")
    current = led_ma / 1000
    ideal = (supply_v - led_vf) / current
    chosen = nearest_e24(ideal)
    actual_ma = (supply_v - led_vf) / chosen * 1000
    return {
        "ideal_ohm": round(ideal, 2),
        "e24_ohm": chosen,
        "actual_current_ma": round(actual_ma, 2),
        "resistor_power_mw": round((supply_v - led_vf) * actual_ma, 2),
        "formula": "R = (Vcc - Vf) / I",
    }


def voltage_divider(vin: float, r_top: float, r_bottom: float) -> dict:
    vout = vin * r_bottom / (r_top + r_bottom)
    return {
        "vout_v": round(vout, 4),
        "current_ma": round(vin / (r_top + r_bottom) * 1000, 4),
        "formula": "Vout = Vin * Rb / (Rt + Rb)",
    }


def ipc2221_trace_width(current_a: float, temp_rise_c: float = 10.0,
                        copper_oz: float = 1.0, external: bool = True) -> dict:
    """Ancho mínimo de pista según IPC-2221 (estimación conservadora).

    IPC-2152 es más exacta; la fase de cálculos la añade con sus curvas.
    """
    k = 0.048 if external else 0.024
    area_mils2 = (current_a / (k * temp_rise_c ** 0.44)) ** (1 / 0.725)
    thickness_mils = 1.378 * copper_oz
    width_mils = area_mils2 / thickness_mils
    return {
        "width_mm": round(width_mils * 0.0254, 3),
        "width_mils": round(width_mils, 2),
        "formula": "I = k * dT^0.44 * A^0.725 (IPC-2221)",
    }


def microstrip_impedance(width_mm: float, height_mm: float,
                         er: float = 4.3, thickness_mm: float = 0.035) -> dict:
    """Impedancia de una microcinta (fórmula IPC-2141, válida para 0.1 < w/h < 2)."""
    z0 = 87 / math.sqrt(er + 1.41) * math.log(
        5.98 * height_mm / (0.8 * width_mm + thickness_mm)
    )
    eeff = (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 * height_mm / width_mm)
    delay_ps_per_mm = math.sqrt(eeff) / 0.299792458
    return {
        "z0_ohm": round(z0, 2),
        "effective_er": round(eeff, 3),
        "delay_ps_per_mm": round(delay_ps_per_mm, 3),
        "formula": "Z0 = 87/sqrt(er+1.41) * ln(5.98h/(0.8w+t)) (IPC-2141)",
    }
