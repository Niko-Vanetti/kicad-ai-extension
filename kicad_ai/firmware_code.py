# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""La IA lee y escribe el programa del ESP32 del proyecto abierto, y enciende la simulación viva.

Solo escribe en la carpeta de firmware del proyecto (la de la pestaña Firmware). Un archivo que la
persona cambió después de que la IA lo leyera no se pisa: hay que volver a leerlo."""

from __future__ import annotations

import hashlib
import re
import tempfile
from pathlib import Path
from typing import Any, Callable

NAMES = re.compile(r"(?:[\w-]+/)*[\w-]+\.(?:ino|c|cc|cpp|h|hpp|txt|defaults|yml)")
MAX_FILE = 200_000
SKIP = {"build", "managed_components", ".git", ".pio"}


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FirmwareCode:
    def __init__(self, source: Callable[[], str]) -> None:
        """`source` da la ruta del esquema (o la placa) abierto, o ""."""
        self._source = source
        self._known: dict[Path, str] = {}

    def folder(self) -> tuple[Path, Path]:
        from . import firmware_panel
        source = self._source()
        if not source:
            raise ValueError("El proyecto no está guardado todavía: hace falta para saber dónde "
                             "va el código.")
        path = Path(source)
        return path, firmware_panel._folder(path, firmware_panel._load_state(path))

    def _files(self, folder: Path) -> list[Path]:
        if not folder.is_dir():
            return []
        return sorted(p for p in folder.rglob("*") if p.is_file()
                      and not SKIP & set(p.relative_to(folder).parts)
                      and NAMES.fullmatch(p.relative_to(folder).as_posix()))

    def read(self) -> dict:
        _source, folder = self.folder()
        files = []
        for path in self._files(folder)[:40]:
            data = path.read_bytes()
            self._known[path] = _digest(data)
            files.append({"name": path.relative_to(folder).as_posix(),
                          "content": data[:MAX_FILE].decode("utf-8", "replace")})
        return {"folder": str(folder), "exists": folder.is_dir(), "files": files}

    def write(self, files: list[dict]) -> dict:
        source, folder = self.folder()
        if not files:
            raise ValueError("Falta decir qué archivos escribir.")
        ready: list[tuple[Path, bytes]] = []
        for item in files:
            name, text = str(item.get("name", "")), str(item.get("content", ""))
            if not NAMES.fullmatch(name) or ".." in name:
                raise ValueError(f"«{name}» no sirve como archivo de firmware: usa rutas como "
                                 "main/main.c o firmware.ino.")
            data = text.encode("utf-8")
            if len(data) > MAX_FILE:
                raise ValueError(f"{name} es demasiado grande.")
            path = folder / name
            if path.is_file() and self._known.get(path) != _digest(path.read_bytes()):
                raise ValueError(f"{name} ya existe o cambió desde que lo leíste: usa "
                                 "firmware_read_code y vuelve a escribirlo con esos cambios.")
            ready.append((path, data))
        has_code = [p for p in self._files(folder)] + [p for p, _ in ready]
        sketches = {p.suffix for p in has_code if p.parent == folder}
        if ".ino" not in sketches and not any(p == folder / "CMakeLists.txt" for p in has_code):
            raise ValueError("Un proyecto necesita un .ino (Arduino) o un CMakeLists.txt con "
                             "main/ (ESP-IDF).")
        for path, data in ready:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            self._known[path] = _digest(data)
        return {"folder": str(folder), "written": [p.relative_to(folder).as_posix()
                                                   for p, _ in ready], **self.check(source, folder)}

    def check(self, source: Path, folder: Path) -> dict:
        """Compila y arranca el programa en el simulador propio, sin circuito."""
        from firmware.live_mcu import LiveMcu, LiveMcuError
        from firmware.targets import get_target
        from . import firmware_panel
        from .sim.live_firmware import chip_in
        state = firmware_panel._load_state(source)
        target = get_target(state.target or chip_in(source) or "esp32")
        with tempfile.TemporaryDirectory(prefix="kicad_ai_fw_", ignore_cleanup_errors=True) as work:
            try:
                mcu = LiveMcu.start(folder, target, Path(work))
            except LiveMcuError as err:
                return {"compiles": False, "target": target.id, "error": str(err)[-3000:]}
            try:
                return {"compiles": True, "target": target.id, "first_lines": mcu.serial()[:10],
                        "warnings": mcu.warnings()}
            finally:
                mcu.stop()


def register_firmware_code_tools(tool: Callable, source: Callable[[], str], editor=None) -> None:
    code = FirmwareCode(source)

    @tool("firmware_read_code",
          "Lee el programa del ESP32 del proyecto abierto: su carpeta y sus archivos.")
    def _(args: dict) -> Any:
        return code.read()

    @tool("firmware_write_code",
          "Escribe el programa del ESP32 en la carpeta de firmware del proyecto abierto y lo "
          "compila y arranca en el simulador para comprobarlo. Arduino: un solo «firmware.ino». "
          "ESP-IDF: «CMakeLists.txt», «main/CMakeLists.txt» y «main/main.c». Si ya hay código, "
          "léelo antes con firmware_read_code. Si no compila, corrígelo y vuelve a escribirlo.",
          {"files": {"type": "array", "items": {
              "type": "object", "properties": {"name": {"type": "string"},
                                               "content": {"type": "string"}},
              "required": ["name", "content"]}}}, ["files"])
    def _(args: dict) -> Any:
        return code.write(args["files"])

    @tool("sim_show",
          "Enciende la simulación viva en el panel de abajo: la persona ve las señales moverse, "
          "puede pausar y tocar fuentes, interruptores y botones. Simula lo que hay en pantalla y, "
          "si hay un ESP32 con código en el proyecto, su programa corre a la vez que el circuito. "
          "Úsala al terminar un circuito o cuando pida verlo funcionar.",
          {"probes": {"type": "array", "items": {"type": "string"},
                      "description": "Lo que se ve: redes para su voltaje (\"SALIDA\") y corrientes como "
                                     "\"i(R1)\" o, en piezas de más de dos patas, \"i(U1|SALIDA)\", la que "
                                     "entra en U1 por esa red"}})
    def _(args: dict) -> Any:
        if editor is None or not editor.ready:
            raise ValueError("Abre el esquema en KiCad AI para ver la simulación.")
        state = editor.do("state")
        nets = {p["net"] for s in state["symbols"] for p in s["pins"] if p["net"]}
        if not nets:
            raise ValueError("La hoja no tiene ningún circuito que simular todavía.")
        known = {n.rsplit("/", 1)[-1].lower(): n for n in sorted(nets)}
        asked = [str(p) for p in args.get("probes") or []]
        legs = {s["ref"].lower(): (s["ref"], {p["net"] for p in s["pins"] if p["net"]})
                for s in state["symbols"]}

        def probe(name: str) -> str | None:
            current = re.fullmatch(r"i\(([^|]+)(?:\|(.+))?\)", name.strip(), re.I)
            if not current:
                return name if name.rsplit("/", 1)[-1].lower() in known else None
            ref, own = legs.get(current[1].strip().lower(), ("", set()))
            if len(own) <= 2:
                return f"i({ref})" if own else None
            net = known.get((current[2] or "").rsplit("/", 1)[-1].strip().lower())
            return f"i({ref}|{net})" if net in own else None
        found = {p: probe(p) for p in asked}
        shown = [p for p in found.values() if p]
        editor.do("simulate", probes=shown)
        out = {"started": True, "where": "panel Herramientas, pestaña Simulador"}
        if missing := [p for p in asked if not found[p]]:
            out["no_existen"] = missing
            out["redes"] = sorted(known.values())[:40]
        return out
