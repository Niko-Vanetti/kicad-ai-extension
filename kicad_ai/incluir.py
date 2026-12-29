# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Deja en una carpeta todas las herramientas externas, para que vayan dentro del instalador:

    python -m kicad_ai.incluir "C:/k/KiCad AI/herramientas"

Son las mismas que el motor bajaría solo (versión fija y huella SHA-256): el compilador del
simulador, el enrutador, el visor de PDF y las bibliotecas de Arduino conocidas."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def slim(zig: Path) -> None:
    """Quita del compilador lo que solo sirve para otros sistemas."""
    if os.name != "nt":
        return
    libc = zig.parent / "lib" / "libc"
    keep = {"any-windows-any"}
    for folder in (libc / "include").iterdir():
        if folder.is_dir() and folder.name not in keep:
            shutil.rmtree(folder)
    for name in ("musl", "wasi", "glibc", "openbsd", "netbsd", "freebsd", "darwin"):
        shutil.rmtree(libc / name, ignore_errors=True)


def fill(dest: Path) -> list[str]:
    from firmware import arduino_libs, zigcc
    from . import downloads
    from .components import pdf_image
    from .route import engine
    dest.mkdir(parents=True, exist_ok=True)
    downloads.tools_home = engine.tools_home = pdf_image.tools_home = lambda: dest
    done = [str(zigcc.install_zig(dest)), str(engine.ensure_router()), str(pdf_image.ensure_pdfium())]
    slim(Path(done[0]))
    done += [str(arduino_libs._download(header)) for header in arduino_libs.KNOWN]
    return done


if __name__ == "__main__":
    print("\n".join(fill(Path(sys.argv[1]))))
