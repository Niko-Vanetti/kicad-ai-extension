# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""El KiCad que trae este motor dentro.

KiCad AI se instala completo: `bin/kicad-cli`, `bin/ngspice.dll`, las
bibliotecas y este motor van en la misma carpeta. Se usan esos antes que los
de otro KiCad que haya en la computadora, que puede ser de otra versión o no
existir."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

_CLI = ("kicad-cli.exe", "kicad-cli")


def find_bin(start: Path) -> Path | None:
    """La carpeta con kicad-cli más cercana hacia arriba desde `start`."""
    for folder in start.parents:
        for candidate in (folder, folder / "bin"):
            if any((candidate / name).is_file() for name in _CLI):
                return candidate
    return None


@lru_cache(maxsize=1)
def own_bin() -> Path | None:
    return find_bin(Path(__file__).resolve())


def own_cli() -> str | None:
    folder = own_bin()
    if folder is None:
        return None
    return next(str(folder / name) for name in _CLI if (folder / name).is_file())


def own_share() -> Path | None:
    folder = own_bin()
    share = folder.parent / "share" / "kicad" if folder else None
    return share if share is not None and share.is_dir() else None
