"""Netlists de prueba con los nombres de pines reales de los símbolos de KiCad.

Los nombres salen de las bibliotecas oficiales de KiCad (MCU_Espressif:ESP32-C3,
RF_Module:ESP32-C6-MINI-1, Interface_USB:CH340C, Connector:USB_C_Receptacle...).
Las pruebas no crean símbolos: solo arman la netlist que kicad-cli exportaría.
"""

from __future__ import annotations


def netlist(comps: dict[str, tuple[str, str, str]],
            nets: dict[str, list[tuple[str, str, str, str]]]) -> str:
    """comps: ref -> (lib, part, value). nets: nombre -> [(ref, pin, pinfunction, pintype)]."""
    out = ['(export (version "E")', "  (components"]
    for ref, (lib, part, value) in comps.items():
        out.append(f'    (comp (ref "{ref}") (value "{value}") '
                   f'(libsource (lib "{lib}") (part "{part}") (description "")))')
    out.append("  )")
    out.append("  (nets")
    for code, (name, nodes) in enumerate(nets.items(), 1):
        out.append(f'    (net (code "{code}") (name "{name}") (class "Default")')
        for ref, pin, func, ptype in nodes:
            fn = f' (pinfunction "{func}")' if func else ""
            out.append(f'      (node (ref "{ref}") (pin "{pin}"){fn} (pintype "{ptype}"))')
        out.append("    )")
    out.append("  ))")
    return "\n".join(out) + "\n"


def c3_board(*, usb=True, swap_usb=False, crystal=True, flash=True, value="ESP32-C3",
             bridge=False, swap_uart=False, gpio8="up", boot_button=True, jtag_header=False,
             cc_pulldowns=True, en_pullup=True) -> str:
    """ESP32-C3 suelto (MCU_Espressif:ESP32-C3) con lo que se pida."""
    comps = {
        "U1": ("MCU_Espressif", "ESP32-C3", value),
        "J1": ("Connector", "USB_C_Receptacle_USB2.0_16P", "USB_C_Receptacle_USB2.0_16P"),
        "R1": ("Device", "R", "10k"), "C1": ("Device", "C", "1u"),
        "R7": ("Device", "R", "330"), "D1": ("Device", "LED", "LED"),
    }
    p = "power_in"
    nets: dict[str, list] = {
        "+3V3": [("U1", "1", "VDDA", p), ("U1", "11", "VDD3P3_RTC", p), ("U1", "17", "VDD3P3_CPU", p),
                 ("U1", "31", "VDD3P3", p)],
        "GND": [("U1", "33", "GND", p), ("C1", "2", "", "passive"), ("J1", "A1", "GND", "passive"),
                ("D1", "1", "K", "passive")],
        "/EN": [("U1", "7", "CHIP_EN", "input"), ("C1", "1", "", "passive")],
        "/LED": [("U1", "4", "GPIO2", "bidirectional"), ("R7", "1", "", "passive")],
        "Net-(D1-A)": [("R7", "2", "", "passive"), ("D1", "2", "A", "passive")],
        "/GPIO8": [("U1", "14", "GPIO8", "bidirectional")],
        "/BOOT": [("U1", "15", "GPIO9", "bidirectional")],
        "/VBUS": [("J1", "A4", "VBUS", "passive")],
    }
    if en_pullup:
        nets["+3V3"].append(("R1", "1", "", "passive"))
        nets["/EN"].append(("R1", "2", "", "passive"))
    if gpio8 in ("up", "down"):
        comps["R2"] = ("Device", "R", "10k")
        nets["/GPIO8"].append(("R2", "2", "", "passive"))
        nets["+3V3" if gpio8 == "up" else "GND"].append(("R2", "1", "", "passive"))
    if boot_button:
        comps["SW1"] = ("Switch", "SW_Push", "BOOT")
        nets["/BOOT"].append(("SW1", "1", "1", "passive"))
        nets["GND"].append(("SW1", "2", "2", "passive"))
    if crystal:
        comps["Y1"] = ("Device", "Crystal_GND24", "40MHz")
        nets["/XP"] = [("U1", "30", "XTAL_P", "passive"), ("Y1", "1", "1", "passive")]
        nets["/XN"] = [("U1", "29", "XTAL_N", "passive"), ("Y1", "3", "3", "passive")]
        nets["GND"] += [("Y1", "2", "2", "passive"), ("Y1", "4", "4", "passive")]
    else:
        nets["unconnected-(U1-XTAL_P-Pad30)"] = [("U1", "30", "XTAL_P", "passive")]
        nets["unconnected-(U1-XTAL_N-Pad29)"] = [("U1", "29", "XTAL_N", "passive")]
    spi = [("SPICS0", "CS", "1"), ("SPICLK", "CLK", "6"), ("SPID", "DI", "5"), ("SPIQ", "DO", "2")]
    if flash:
        comps["U2"] = ("Memory_Flash", "W25Q32JVSS", "W25Q32JVSS")
        nets["+3V3"].append(("U2", "8", "VCC", p))
        nets["GND"].append(("U2", "4", "GND", p))
    for i, (chip_pin, flash_pin, num) in enumerate(spi):
        nodes = [("U1", str(21 + i), chip_pin, "bidirectional")]
        if flash:
            nodes.append(("U2", num, flash_pin, "bidirectional"))
            nets[f"/{chip_pin}"] = nodes
        else:
            nets[f"unconnected-(U1-{chip_pin}-Pad{21 + i})"] = nodes
    dm, dp = ("D+", "D-") if swap_usb else ("D-", "D+")
    if usb:
        nets["/USB_D-"] = [("U1", "25", "GPIO18", "bidirectional"),
                           ("J1", "A7", dm, "bidirectional"), ("J1", "B7", dm, "bidirectional")]
        nets["/USB_D+"] = [("U1", "26", "GPIO19", "bidirectional"),
                           ("J1", "A6", dp, "bidirectional"), ("J1", "B6", dp, "bidirectional")]
    if cc_pulldowns:
        comps["R3"] = ("Device", "R", "5.1k")
        comps["R4"] = ("Device", "R", "5.1k")
        nets["/CC1"] = [("J1", "A5", "CC1", "bidirectional"), ("R3", "1", "", "passive")]
        nets["/CC2"] = [("J1", "B5", "CC2", "bidirectional"), ("R4", "1", "", "passive")]
        nets["GND"] += [("R3", "2", "", "passive"), ("R4", "2", "", "passive")]
    if bridge:
        comps["U3"] = ("Interface_USB", "CH340C", "CH340C")
        tx_to, rx_to = ("TXD", "RXD") if swap_uart else ("RXD", "TXD")
        nets["/TX0"] = [("U1", "28", "U0TXD", "bidirectional"), ("U3", "3", tx_to, "input")]
        nets["/RX0"] = [("U1", "27", "U0RXD", "bidirectional"), ("U3", "2", rx_to, "output")]
        nets["/BR_D-"] = [("U3", "6", "UD-", "bidirectional")]
        nets["/BR_D+"] = [("U3", "5", "UD+", "bidirectional")]
        if not usb:
            nets["/BR_D-"] += [("J1", "A7", "D-", "bidirectional")]
            nets["/BR_D+"] += [("J1", "A6", "D+", "bidirectional")]
    if jtag_header:
        comps["J2"] = ("Connector_Generic", "Conn_02x05_Odd_Even", "JTAG")
        for i, (name, pin) in enumerate((("MTMS", "9"), ("MTDI", "10"), ("MTCK", "12"),
                                         ("MTDO", "13"))):
            nets[f"/{name}"] = [("U1", pin, name, "bidirectional"),
                                ("J2", str(2 + 2 * i), f"Pin_{2 + 2 * i}", "passive")]
    return netlist(comps, nets)


def c6_module() -> str:
    """Módulo RF_Module:ESP32-C6-MINI-1 sin circuito de subida."""
    comps = {"U1": ("RF_Module", "ESP32-C6-MINI-1", "ESP32-C6-MINI-1"),
             "R1": ("Device", "R", "330")}
    nets = {
        "+3V3": [("U1", "3", "3V3", "power_in")],
        "GND": [("U1", "1", "GND", "power_in")],
        "/EN": [("U1", "8", "EN", "input")],
        "/LED": [("U1", "9", "IO8", "bidirectional"), ("R1", "1", "", "passive")],
    }
    return netlist(comps, nets)


def c3_devkit() -> str:
    comps = {"A1": ("RF_Module", "ESP32-C3-DevKitM-1", "ESP32-C3-DevKitM-1")}
    nets = {"/LED": [("A1", "5", "IO2", "bidirectional")],
            "GND": [("A1", "1", "GND", "power_in")]}
    return netlist(comps, nets)
