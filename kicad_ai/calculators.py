"""Calculadoras de electrónica sin dependencias, para que el agente no haga
cuentas de memoria. Cada función devuelve el resultado y la fórmula usada."""

from __future__ import annotations

import math

E24 = [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
       3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1]


def _positive(**values: float) -> None:
    """Falla nombrando la magnitud que no puede ser cero ni negativa."""
    for name, value in values.items():
        if not value > 0:
            raise ValueError(f"{name.replace('_', ' ')} debe ser mayor que cero (llegó {value:g})")


def nearest_e24(value: float) -> float:
    if value <= 0:
        raise ValueError("El valor debe ser positivo")
    decade = 10 ** math.floor(math.log10(value))
    candidates = [m * decade for m in E24] + [10 * decade]
    return min(candidates, key=lambda c: abs(c - value))


def led_resistor(supply_v: float, led_vf: float, led_ma: float) -> dict:
    if supply_v <= led_vf:
        raise ValueError("La tensión de alimentación debe superar la del LED")
    _positive(la_corriente_del_LED=led_ma, la_tensión_del_LED=led_vf)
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
    _positive(la_resistencia_superior=r_top, la_resistencia_inferior=r_bottom)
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
    _positive(la_corriente=current_a, el_aumento_de_temperatura=temp_rise_c,
              el_espesor_de_cobre=copper_oz)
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
    _positive(el_ancho=width_mm, la_altura=height_mm, el_espesor=thickness_mm)
    if er < 1:
        raise ValueError(f"La permitividad relativa no puede bajar de 1 (llegó {er:g})")
    ratio = width_mm / height_mm
    if 5.98 * height_mm <= 0.8 * width_mm + thickness_mm:
        raise ValueError(f"Con ancho/altura = {ratio:.3g} esta fórmula no vale (0,1 a 2): la "
                         "pista es demasiado ancha para esa altura")
    z0 = 87 / math.sqrt(er + 1.41) * math.log(
        5.98 * height_mm / (0.8 * width_mm + thickness_mm)
    )
    eeff = (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 * height_mm / width_mm)
    delay_ps_per_mm = math.sqrt(eeff) / 0.299792458
    out = {
        "z0_ohm": round(z0, 2),
        "effective_er": round(eeff, 3),
        "delay_ps_per_mm": round(delay_ps_per_mm, 3),
        "formula": "Z0 = 87/sqrt(er+1.41) * ln(5.98h/(0.8w+t)) (IPC-2141)",
    }
    if not 0.1 <= ratio <= 2:
        out["warning"] = (f"Ancho/altura = {ratio:.3g}: la fórmula solo es fiable entre 0,1 y 2. "
                          "Pide la impedancia al fabricante o usa la calculadora de KiCad.")
    return out


# IPC-2221, tabla 6-1: separación mínima en mm por tensión de pico entre conductores.
# Mismos valores que la calculadora de KiCad (panel_electrical_spacing_ipc2221.cpp).
IPC2221_SPACING = [   # (hasta V, B1 interna, B2 externa sin recubrir, B4 externa bajo máscara,
    (15, 0.05, 0.1, 0.05, 0.13),        # A6 terminal de componente sin recubrir)
    (30, 0.05, 0.1, 0.05, 0.25),
    (50, 0.1, 0.6, 0.13, 0.4),
    (100, 0.1, 0.6, 0.13, 0.5),
    (150, 0.2, 0.6, 0.4, 0.8),
    (170, 0.2, 1.25, 0.4, 0.8),
    (250, 0.2, 1.25, 0.4, 0.8),
    (300, 0.2, 1.25, 0.4, 0.8),
    (500, 0.25, 2.5, 0.8, 1.5),
]
_IPC2221_PER_VOLT = (0.0025, 0.005, 0.00305, 0.00305)
_IPC2221_CASES = ("B1", "B2", "B4", "A6")


def ipc2221_spacing(voltage_v: float, case: str = "B4") -> dict:
    """Separación mínima entre conductores (IPC-2221, tabla 6-1). `voltage_v` es la
    tensión de pico ENTRE los dos conductores. No sirve para aislar de la red
    eléctrica: ahí manda la norma de seguridad del producto (IEC 62368-1...)."""
    if case not in _IPC2221_CASES:
        raise ValueError(f"Caso desconocido: {case}. Usa {', '.join(_IPC2221_CASES)}")
    col = _IPC2221_CASES.index(case)
    v = abs(voltage_v)
    row = next((r for r in IPC2221_SPACING if v <= r[0]), None)
    if row is not None:
        mm = row[col + 1]
    else:
        mm = IPC2221_SPACING[-1][col + 1] + (v - 500) * _IPC2221_PER_VOLT[col]
    out = {"spacing_mm": round(mm, 3), "case": case, "formula": "IPC-2221, tabla 6-1"}
    if v > 60:
        out["warning"] = ("Por encima de 60 V CC (o si toca la red eléctrica) comprueba también "
                          "la norma de seguridad del producto; esta tabla no da aislamiento de "
                          "seguridad.")
    return out


def critical_length(rise_ns: float, delay_ps_per_mm: float = 6.0) -> dict:
    """Longitud a partir de la cual una pista se trata como línea de transmisión:
    el retardo de ida llega al 20 % (aviso) o a la mitad (límite) de la subida."""
    if rise_ns <= 0 or delay_ps_per_mm <= 0:
        raise ValueError("La subida y el retardo deben ser positivos")
    full = rise_ns * 1000 / delay_ps_per_mm
    return {
        "caution_mm": round(full * 0.2, 1),
        "limit_mm": round(full * 0.5, 1),
        "formula": "aviso: retardo = 0,2·tr; límite: ida y vuelta = tr (l = tr / 2·tpd)",
        "note": "Manda el tiempo de subida del driver, no la frecuencia del reloj.",
    }


def i2c_pullup(vdd: float, bus_pf: float, rise_ns: float = 300.0, vol: float = 0.4,
               iol_ma: float = 3.0) -> dict:
    """Intervalo de pull-up para I2C (NXP UM10204 y TI SLVA689)."""
    _positive(la_capacidad_del_bus=bus_pf, la_corriente_IOL=iol_ma, el_tiempo_de_subida=rise_ns)
    if vdd <= vol:
        raise ValueError(f"La tensión del bus debe superar los {vol:g} V del nivel bajo")
    r_min = (vdd - vol) / (iol_ma / 1000)
    r_max = rise_ns * 1e-9 / (0.8473 * bus_pf * 1e-12)
    return {"r_min_ohm": round(r_min), "r_max_ohm": round(r_max), "possible": r_min <= r_max,
            "formula": "Rmin = (VDD - VOL)/IOL; Rmax = tr/(0,8473·Cb)"}


def snap_fit(length_mm: float, root_thickness_mm: float, deflection_mm: float,
             allowable_strain_pct: float, tapered: bool = False,
             repeated: bool = False) -> dict:
    """Deformación en la raíz de un gancho en voladizo (guía de encajes de Bayer).

    `allowable_strain_pct` es la del material YA IMPRESO en esa orientación (ficha o
    probeta). Con uso repetido se toma el 60 %."""
    if min(length_mm, root_thickness_mm, allowable_strain_pct) <= 0:
        raise ValueError("Largo, espesor y deformación admisible deben ser positivos")
    if deflection_mm < 0:
        raise ValueError("La flexión no puede ser negativa")
    k = 1.09 if tapered else 0.67
    strain = deflection_mm * root_thickness_mm / (k * length_mm ** 2) * 100
    limit = allowable_strain_pct * (0.6 if repeated else 1.0)
    return {"strain_pct": round(strain, 2), "limit_pct": round(limit, 2), "ok": strain <= limit,
            "max_deflection_mm": round(k * limit / 100 * length_mm ** 2 / root_thickness_mm, 2),
            "formula": f"y = {k}·e·l²/h" + (" (espesor h en la raíz y h/2 en la punta)"
                                             if tapered else " (sección constante)")}
