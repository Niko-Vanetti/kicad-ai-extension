# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""La huella de una pieza corriente que no la trae puesta: resistencias, condensadores, borneras...

Un símbolo genérico (Device:R) no dice de qué tamaño es la pieza. Aquí se elige una corriente por su valor, su tensión
y su potencia, con margen, para que haya placa desde el principio. Es una suposición y así se cuenta: cuando se elija la
pieza de verdad, manda su datasheet. Un integrado nunca se supone.
"""

from __future__ import annotations

import re

_UNIT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6}
_R, _C = "Resistor_SMD:R_{}Metric", "Capacitor_SMD:C_{}Metric"

# (de microfaradios, hasta voltios) → tamaño corriente de un electrolítico SMD de aluminio.
_CAN = [(10, 35, "4x5.4"), (22, 25, "5x5.4"), (47, 25, "6.3x5.8"), (100, 25, "6.3x7.7"), (100, 50, "8x10.5"),
        (220, 25, "8x10.5"), (330, 25, "10x10.5"), (470, 25, "10x10.5"), (470, 50, "16x17.5"), (1000, 25, "12.5"),
        (2200, 25, "16x17.5"), (4700, 50, "18x22")]
_DIODE = [(r"SMC[JG]?\d|B[35]60C|SS5\d|SK5\d|MBRS3", "D_SMC"), (r"SMB[JG]?\d|SS[23]\dB|P6SMB", "D_SMB"),
          (r"SMA[JF]?\d|SS[123]\d|M[1-7]\b|S1[A-M]|B[1-3][2-6]0A?\b|US1", "D_SMA"), (r"1N4148W?S|BAT54W", "D_SOD-323"),
          (r"1N4148|1N58\d\d|MBR0\d|B0\d|BZT|BAT", "D_SOD-123")]


def number(text: str, unit: str) -> float | None:
    """El valor con esa unidad que hay en un texto: «47uF 25V», «V» → 25."""
    m = re.search(rf"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*([pnuµμmkM]?)\s*{unit}(?![a-z])", text)
    return float(m[1].replace(",", ".")) * _UNIT[m[2]] if m else None


def _resistor(value: str) -> str:
    watts = number(value, "W") or 0
    if m := re.search(r"\b1/(\d+)\s*W", value):
        watts = 1 / int(m[1])
    return _R.format("0603_1608" if watts <= 0.1 else "0805_2012" if watts <= 0.125 else "1206_3216" if watts <= 0.25
                     else "1210_3225" if watts <= 0.5 else "2512_6332")


def _ceramic(value: str) -> str:
    farads, volts = number(value, "F") or 1e-7, number(value, "V") or 16
    micro = farads * 1e6
    size = "0603_1608" if micro <= 1.01 and volts <= 50 or micro <= 0.1 else \
           "0805_2012" if micro <= 10.1 and volts <= 16 or micro <= 1.01 else \
           "1206_3216" if micro <= 22.1 and volts <= 25 or micro <= 47.1 and volts <= 10 else "1210_3225"
    return _C.format(size)


def _can(value: str) -> str:
    micro, volts = (number(value, "F") or 1e-4) * 1e6, number(value, "V") or 25
    size = next((s for c, v, s in _CAN if micro <= c * 1.01 and volts <= v), "18x22")
    return f"Capacitor_SMD:CP_Elec_{'16x17.5' if size == '12.5' else size}"


def _coil(value: str, lib: str) -> str:
    amps = number(value, "A") or 0
    if "ferrite" in lib.lower() or re.search(r"\b\d+R?@", value):
        return "Inductor_SMD:L_0805_2012Metric"
    return "Inductor_SMD:L_" + ("1210_3225Metric" if amps <= 1 else "6.3x6.3_H3" if amps <= 2.5
                                else "7.3x7.3_H4.5" if amps <= 5 else "12x12mm_H6mm")


def _connector(name: str, value: str, pins: int) -> str:
    if "USB_C" in name:
        return "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal" if "16P" in name else ""
    row = re.search(r"_01x(\d+)", name)
    two = re.search(r"_02x(\d+)", name)
    count = int(row[1]) if row else pins
    if two:
        return f"Connector_PinHeader_2.54mm:PinHeader_2x{int(two[1]):02d}_P2.54mm_Vertical"
    if not row:
        return ""
    # Por una bornera pasa la potencia: batería, motores y alimentación.
    power = "Screw" in name or re.search(r"(?i)bater|batt|motor|\d\s*V\b|alimenta|power|entrada|carga|rel[eé]", value)
    if power and 2 <= count <= 16:
        return f"TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-{count}-5.08_1x{count:02d}_P5.08mm_Horizontal"
    return f"Connector_PinHeader_2.54mm:PinHeader_1x{count:02d}_P2.54mm_Vertical"


def pick(lib_id: str, value: str = "", pins: int = 2) -> str:
    """La huella corriente de una pieza genérica, o «» si hay que mirarla en su datasheet."""
    lib, _, name = lib_id.partition(":")
    value = value or ""
    if lib == "Device":
        if re.match(r"R(_Small|_US|_Small_US)?$", name):
            return _resistor(value)
        if re.match(r"C(_Small)?$", name):
            return _ceramic(value)
        if re.match(r"C_Polarized|CP", name):
            return _can(value)
        if re.match(r"(L|FerriteBead)(_|$)", name):
            return _coil(value, name)
        if name.startswith("LED") and pins == 2:
            return "LED_SMD:LED_0603_1608Metric"
        if re.match(r"D(_|$)", name) and pins == 2:
            return "Diode_SMD:" + next((f for words, f in _DIODE if re.search(words, value)), "D_SMA")
        if name.startswith("Polyfuse"):
            return "Fuse:Fuse_1812_4532Metric"
        if name.startswith("Fuse"):
            return "Fuse:Fuse_Littelfuse-NANO2-451_453"
        if name.startswith("Crystal"):
            return "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm" if "GND24" in name else ""
        return ""
    if lib == "Switch" and re.match(r"SW_Push(_|$)", name) and pins == 2:
        return "Button_Switch_SMD:SW_SPST_PTS810"
    if lib in ("Connector", "Connector_Generic"):
        return _connector(name, value, pins)
    return ""
