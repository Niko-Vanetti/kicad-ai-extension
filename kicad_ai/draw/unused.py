# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Los pines al aire de todo el esquema y la X de «no conectado» en los que sobran sin duda.

Un GPIO libre, un NC o los SBU de un USB-C se quedan al aire en cualquier diseño: se marcan solos. Los demás (una
entrada, un habilitador, la señal de un sensor) pueden ser un olvido, así que solo se listan."""

from __future__ import annotations

import re

from .link import EditorBusy, EditorError, EditorLink, EditorStopped
from .sheet import LiveSheet, SheetError

_SPARE = re.compile(r"(?:NC|N\.C\.?|DNC|RFU|SBU[12])$")
# GPIO4, IO4, GP4, PA4, y con su otra función al lado: «IO4/ADC1_CH4».
_GPIO = re.compile(r"(?:GPIO|IO|GP|P[A-K])\d+(?:[/_].*)?$")


def loose_pins(components: dict) -> list[tuple[str, str, str, bool]]:
    """(hoja, «U3.9», nombre, si sobra sin duda) de cada pin al aire y sin su X."""
    out = []
    for c in components.values():
        for p in c.pins.values():
            if not p.net.startswith("unconnected-") or "no_connect" in p.type:
                continue
            name = p.name or p.number
            gpio = c.ref[:1] in "UA" and "protection" not in c.lib.lower() and p.type.startswith("bidirectional") and bool(_GPIO.match(name))
            out.append((c.sheet, f"{c.ref}.{p.number}", name, gpio or bool(_SPARE.match(name))))
    return out


def mark(link: EditorLink, components: dict) -> list[str]:
    """Pone la X en los que sobran sin duda, solo en piezas que puso la IA. Vuelve a la hoja que se veía."""
    by_sheet: dict[str, list[str]] = {}
    for path, pin, _name, spare in loose_pins(components):
        if spare:
            by_sheet.setdefault(path, []).append(pin)
    done: list[str] = []
    if not by_sheet:
        return done
    try:
        sheet = LiveSheet(link)
        back = sheet.state["sheet"]
        for path, pins in by_sheet.items():
            if sheet.state["sheet"] != path:
                sheet.open(path.strip("/").split("/")[-1] or "/")
            if (sheet.state.get("person") or {}).get("here"):
                continue                    # la está usando la persona
            for pin in pins:
                try:
                    if sheet._is_ours(sheet.pin(pin)[0]):
                        sheet.unused([pin])
                        done.append(pin)
                except SheetError:
                    pass                    # con un cable a medias no es un pin que sobre
        if sheet.state["sheet"] != back:
            sheet.open(back.strip("/").split("/")[-1] or "/")
        sheet.finish()
    except EditorStopped:
        raise
    except (EditorBusy, EditorError):
        pass                                # quedan en la lista de sueltos
    return done
