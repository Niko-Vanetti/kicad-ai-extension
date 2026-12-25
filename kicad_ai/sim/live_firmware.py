# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""El ESP32 del esquema dentro de la simulación viva, con el código de su proyecto.

Usa lo mismo que la pestaña Firmware: el chip y la carpeta del código guardados junto al proyecto
(<proyecto>.fw.json). El programa se compila para la PC y corre a la par del circuito.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, NamedTuple

from . import radios
from .circuit import Circuit
from .firmware_link import LiveWires
from .panel import PanelSimError


class LiveProgram(NamedTuple):
    wires: LiveWires
    mcu: object
    ref: str
    folder: Path        # carpeta de trabajo de la compilación, se borra al terminar


def _mentions_esp32(schematic: Path) -> bool:
    """¿Hay un ESP32 en el esquema o en sus hojas? Barato: sin exportar nada."""
    pending, seen = [schematic], set()
    while pending:
        path = pending.pop()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        text = path.read_text(encoding="utf-8", errors="replace")
        if "esp32" in text.lower():
            return True
        for piece in text.split('(property "Sheetfile" "')[1:]:
            pending.append(schematic.parent / piece.split('"', 1)[0])
    return False


def chip_in(schematic: Path) -> str | None:
    """Variante de ESP32 que nombra el esquema («ESP32-S3-WROOM-1» → esp32s3), si hay una."""
    from firmware.targets import all_targets
    from firmware.upload import target_from_part
    if not schematic.is_file():
        return None
    known = {t.id for t in all_targets()}
    for name in re.findall(r'"([^"]*ESP32[^"]*)"',
                           schematic.read_text(encoding="utf-8", errors="replace"), re.I):
        target = target_from_part(name, name)
        if target in known:
            return target
    return None


def _export(cli: str, schematic: Path, out: Path) -> str:
    from firmware.netlist import export_netlist_command
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = subprocess.run(export_netlist_command(cli, schematic, out), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120,
                          creationflags=flags)
    if done.returncode != 0:
        raise PanelSimError("kicad-cli no pudo leer los pines del ESP32:\n" + done.stderr[-600:])
    return out.read_text(encoding="utf-8")


def _parts(board) -> dict:
    """Las piezas de la netlist con sus pines, como las quiere `radios`."""
    from .schematic import Component, Pin
    return {ref: Component(ref, comp.get("value", ""), part=comp.get("part", ""), pins={
        n["pin"]: Pin(n["pin"], n["pinfunction"] or "", n["pintype"] or "", n["net"]) for n in board.by_ref.get(ref, [])})
        for ref, comp in board.comps.items()}


def code_folder(schematic: str | Path) -> Path | None:
    """La carpeta con el código del ESP32 de ese esquema, si tiene."""
    from .. import firmware_panel
    source = Path(schematic)
    folder = firmware_panel._folder(source, firmware_panel._load_state(source))
    return folder if firmware_panel._folder_info(folder, source)["kind"] else None


def start_program(schematic: str, source: str | None, circuit: Circuit, kicad_cli: str | None,
                  say: Callable[[str], None] = lambda text: None, mac: str = ""
                  ) -> tuple[LiveProgram | None, str]:
    """Compila y arranca el programa del ESP32 del esquema.

    Devuelve el programa y un aviso corto para la pantalla. Sin ESP32: (None, ""). Con ESP32 pero
    sin código, el circuito corre con el chip apagado y el aviso lo dice. `mac`: la dirección de radio de la placa."""
    if not _mentions_esp32(Path(schematic)):
        return None, ""
    from firmware.live_mcu import LiveMcu, LiveMcuError
    from firmware.netlist import parse_netlist
    from firmware.pin_bridge import pin_aliases, probes_from_nodes
    from firmware.targets import get_target
    from firmware.upload import Board, find_mcus, target_from_part
    from .panel import find_kicad_cli
    from .. import firmware_panel

    work = Path(tempfile.mkdtemp(prefix="kicad_ai_vivo_"))
    try:
        text = _export(find_kicad_cli(kicad_cli) or "kicad-cli", Path(schematic), work / "red.net")
        board = Board.from_text(text)
        found = find_mcus(board)
        if not found:
            return None, ""
        original = Path(source or schematic)
        state = firmware_panel._load_state(original)
        ref = state.mcu if state.mcu in found else found[0]
        comp = board.comps[ref]
        target = get_target(state.target
                            or target_from_part(comp.get("part", ""), comp.get("value", ""))
                            or "esp32")
        folder = firmware_panel._folder(original, state)
        info = firmware_panel._folder_info(folder, original)
        if not info["kind"]:
            circuit.parts = [p for p in circuit.parts if p.ref.lower() != ref.lower()]
            return None, f"{ref} está sin programa: no hay código en «{info['shown']}»"
        probes = probes_from_nodes(parse_netlist(text), ref, pin_aliases(target.program))
        if not probes:
            raise PanelSimError(f"{ref} no tiene ningún GPIO conectado en el esquema.")
        pins = {f"GPIO{p.gpio}": p.net for p in probes}
        parts = _parts(board)
        chips = radios.spi_chips(parts, pins)
        env = {k: v for k, v in (("KSIM_SPI", chips), ("KSIM_MAC", mac)) if v}
        say(f"Compilando el programa de {ref} ({info['shown']})…")
        try:
            mcu = LiveMcu.start(folder, target, work / "obra", extra_env=env)
        except LiveMcuError as err:
            raise PanelSimError(f"El programa de {ref} no arrancó.\n{err}") from err
        wires = LiveWires(ref, pins)
        wires.leave_out(radios.private_nets(parts, ref))
        program = LiveProgram(wires, mcu, ref, work)
        work = None
        return program, " · ".join([f"{ref} con el código de «{info['shown']}»", *radios.missing(parts, chips)])
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
