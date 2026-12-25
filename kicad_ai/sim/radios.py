# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Las radios de una placa: a qué pines del ESP32 llegan, cuánto consumen y qué dirección usa cada placa.

El módulo nRF24 vive en el simulador del programa (`firmware/simhost/src/ksim_nrf24.c`), que lo ve por SPI. Aquí se
saca del esquema por dónde está conectado: con un hilo cambiado, el programa no lo encuentra, igual que en la mesa."""

from __future__ import annotations

import re
from pathlib import Path

from .circuit import Circuit, spice_node

NRF24 = re.compile(r"NRF24L01", re.I)
SIGNALS = ("CE", "CSN", "IRQ", "SCK", "MOSI", "MISO")
NRF24_OHM = 244.0           # 3,3 V y 13,5 mA escuchando a 2 Mbps (hoja de datos de Nordic, 5.1)
SERIES_OHM = 1000.0         # una resistencia en serie hasta aquí sigue siendo el mismo hilo
MAC_BYTES = re.compile(r"(?:0x([0-9a-f]{2})\s*,\s*){5}0x([0-9a-f]{2})(?!\s*,\s*0x)", re.I)
MAC_TEXT = re.compile(r"\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b", re.I)
OWN_MAC = re.compile(r"esp_wifi_set_mac|esp_base_mac_addr_set|esp_iface_mac_addr_set")
CODE = {".c", ".cpp", ".h", ".hpp", ".ino"}


def _name(function: str) -> str:
    return re.sub(r"[~{}/\s]", "", function or "").upper()


def nrf24_in(components: dict) -> list:
    return [c for c in components.values() if NRF24.search(c.part) or NRF24.search(c.value)]


def _links(components: dict) -> dict[str, set[str]]:
    """Redes unidas por una resistencia pequeña en serie."""
    from .panel import spice_number
    out: dict[str, set[str]] = {}
    for c in components.values():
        nets = [spice_node(p.net) for p in c.pins.values() if p.net]
        if not re.match(r"R\d", c.ref) or len(nets) != 2:
            continue
        ohms = spice_number(c.value.lower().replace("ω", "").replace("ohm", "").replace("r", ""))
        if ohms is not None and ohms <= SERIES_OHM and "0" not in nets:
            out.setdefault(nets[0], set()).add(nets[1])
            out.setdefault(nets[1], set()).add(nets[0])
    return out


def spi_chips(components: dict, pins: dict[str, str]) -> str:
    """KSIM_SPI para `LiveMcu`: cada nRF24 y los GPIO a los que llega. `pins`: {"GPIO4": red}."""
    by_net = {spice_node(net): int(gpio[4:]) for gpio, net in pins.items()}
    links = _links(components)
    out = []
    for c in nrf24_in(components):
        found = dict.fromkeys(SIGNALS, -1)
        for pin in c.pins.values():
            name = _name(pin.function)
            if name not in found or not pin.net:
                continue
            net = spice_node(pin.net)
            reach = [net, *sorted(links.get(net, ()))]
            found[name] = next((by_net[n] for n in reach if n in by_net), -1)
        out.append("nrf24:" + ",".join(f"{k.lower()}={v}" for k, v in found.items()))
    return ";".join(out)


def private_nets(components: dict, mcu: str) -> set[str]:
    """Las redes que solo unen el ESP32 con las señales de un nRF24."""
    radios = {c.ref for c in nrf24_in(components)}
    reach: dict[str, set[str]] = {}
    for c in components.values():
        for pin in c.pins.values():
            if pin.net:
                signal = c.ref == mcu or c.ref in radios and _name(pin.function) in SIGNALS
                reach.setdefault(spice_node(pin.net), set()).add(c.ref if signal else "")
    return {net for net, who in reach.items() if mcu in who and who & radios and who <= radios | {mcu}}


def missing(components: dict, chips: str) -> list[str]:
    """Lo que le falta por conectar a cada nRF24, dicho para la persona."""
    out = []
    for c, spec in zip(nrf24_in(components), chips.split(";") if chips else []):
        pins = dict(p.split("=") for p in spec.split(":", 1)[1].split(","))
        loose = [k.upper() for k, v in pins.items() if v == "-1" and k != "irq"]
        if loose:
            out.append(f"{c.ref}: {', '.join(loose)} no {'llega' if len(loose) == 1 else 'llegan'} al ESP32; la radio no va a responder.")
    return out


def add_radios(circuit: Circuit, components: dict, empty: set[str]) -> set[str]:
    """La radio como carga de su alimentación: para el circuito es lo único que cuenta. Solo las que no traen modelo
    (`empty`). Devuelve las que puso."""
    done = set()
    for c in nrf24_in(components):
        if c.ref not in empty:
            continue
        done.add(c.ref)
        nets: dict[str, str] = {}
        for pin in c.pins.values():
            if pin.net:
                nets.setdefault(_name(pin.function), spice_node(pin.net))
        plus, minus = nets.get("VCC") or nets.get("VDD"), nets.get("GND") or nets.get("VSS")
        circuit.parts = [p for p in circuit.parts if p.ref.lower() != c.ref.lower()]
        if plus and minus and plus != minus:
            circuit.add(f"R{c.ref}_radio", [plus, minus], f"{NRF24_OHM:g}", owner=c.ref)
    return done


# ---- direcciones de cada placa (MAC) ----

def _text(folder: Path) -> str:
    files = [p for place in (folder, folder / "main") if place.is_dir() for p in sorted(place.iterdir())
             if p.suffix.lower() in CODE and p.is_file() and p.stat().st_size < 1_000_000]
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in files)


def macs_in(text: str) -> list[str]:
    """Las direcciones de otras placas que aparecen escritas en un programa."""
    found = [":".join(re.findall(r"0x([0-9a-f]{2})", m.group(0), re.I)) for m in MAC_BYTES.finditer(text)]
    found += [m.group(0) for m in MAC_TEXT.finditer(text)]
    out: list[str] = []
    for mac in (m.lower() for m in found):
        if int(mac[:2], 16) & 1 or mac == "00:00:00:00:00:00" or mac in out:
            continue                        # de grupo (ff:ff:…) o sin rellenar
        out.append(mac)
    return out


def addresses(folders: dict[str, Path | None], given: dict[str, str] | None = None) -> dict[str, str]:
    """La MAC de cada placa. Si el programa de una lleva escrita la de otra, esa es la de la otra: así el código sale
    hablando en la mesa con las mismas direcciones que en los chips de verdad."""
    texts = {name: _text(folder) if folder else "" for name, folder in folders.items()}
    out = {name: mac.lower() for name, mac in (given or {}).items() if name in folders and mac}
    for name, text in texts.items():
        if OWN_MAC.search(text):
            continue                        # las que escribe pueden ser la suya
        for mac in macs_in(text):
            if mac in out.values():
                continue
            other = next((o for o in folders if o != name and o not in out and mac not in macs_in(texts[o])), None)
            if other:
                out[other] = mac
    for i, name in enumerate(folders, 1):
        out.setdefault(name, f"24:6f:28:00:{i:02x}:10")
    return out
