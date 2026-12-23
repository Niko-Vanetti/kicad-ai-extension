"""Junta cada biblioteca de huellas en un archivo para que KiCad AI abra rápido.

Escribe el formato que lee kicad/ai_dock/ai_fp_pack.h.
Uso: python empaquetar_huellas.py <carpeta share/kicad/footprints>

SPDX-License-Identifier: GPL-3.0-or-later
"""
import sys
from pathlib import Path


def pack(library: Path, target: Path) -> int:
    """Devuelve cuántas huellas empaquetó."""
    files = sorted((p for p in library.iterdir() if p.suffix == ".kicad_mod"), key=lambda p: p.name)
    texts = [p.read_bytes() for p in files]
    lines = [f"KAIFP1 1 {len(files)}"]
    lines += [f"{len(text)} 0 {path.name}" for path, text in zip(files, texts)]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(("\n".join(lines) + "\n").encode("utf-8") + b"".join(texts))
    return len(files)


def main(root: Path) -> None:
    out = root.parent / f"{root.name}-pack"
    libraries = sorted(root.glob("*.pretty"))
    if not libraries:
        raise SystemExit(f"No hay bibliotecas en {root}")
    total = sum(pack(lib, out / f"{lib.name}.pack") for lib in libraries)
    print(f"{total} huellas de {len(libraries)} bibliotecas en {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
