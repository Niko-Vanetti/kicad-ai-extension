# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Que los programas auxiliares no abran ventanas.

En Windows, un programa de consola (kicad-cli, el compilador, git) lanzado desde un motor
que no tiene consola abre una ventana negra. Aquí se pide lo contrario para todos los del
proceso, así ninguno se olvida."""

from __future__ import annotations

import functools
import os
import subprocess


def no_windows() -> None:
    if os.name != "nt" or getattr(subprocess.Popen, "kicad_ai_quiet", False):
        return
    original = subprocess.Popen.__init__
    own_console = subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS

    @functools.wraps(original)
    def quiet(self, *args, **kwargs):
        flags = kwargs.get("creationflags", 0)
        if not flags & own_console:
            kwargs["creationflags"] = flags | subprocess.CREATE_NO_WINDOW
        original(self, *args, **kwargs)

    subprocess.Popen.__init__ = quiet
    subprocess.Popen.kicad_ai_quiet = True
