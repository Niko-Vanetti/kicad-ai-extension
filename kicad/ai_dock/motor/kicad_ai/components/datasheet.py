"""Lectura del datasheet (PDF) para que la IA saque los valores.

Aquí solo se extrae el texto por páginas. Las tablas de "Electrical
Characteristics" suelen salir bien como texto; las curvas no. Para las curvas
el camino recomendado es mandar el PDF entero a un modelo que lea páginas
como imagen (la API de Claude acepta PDF) y pedir puntos [x, y] de la curva.
"""

from __future__ import annotations

from pathlib import Path

from .record import sha256_file

MAX_CHARS = 60_000


def read_pdf_text(path: str | Path, first_page: int = 1, last_page: int | None = None,
                  max_chars: int = MAX_CHARS) -> dict:
    path = Path(path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"No encuentro el archivo: {path}")
    if path.suffix.lower() != ".pdf":
        raise ValueError("El datasheet debe ser un PDF")
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pypdf va en requirements.txt
        raise RuntimeError("Falta la librería pypdf (pip install pypdf)") from exc
    reader = PdfReader(str(path))
    total = len(reader.pages)
    first = max(1, int(first_page))
    last = min(total, int(last_page or total))
    pages, used, truncated = [], 0, False
    for n in range(first, last + 1):
        text = reader.pages[n - 1].extract_text() or ""
        if used + len(text) > max_chars:
            text = text[: max(0, max_chars - used)]
            truncated = True
        pages.append({"page": n, "text": text})
        used += len(text)
        if truncated:
            break
    return {
        "file": path.name,
        "sha256": sha256_file(path),
        "page_count": total,
        "pages": pages,
        "truncated": truncated,
        "hint": ("Si una página sale vacía o las curvas importan, pide al usuario el PDF "
                 "como adjunto para leerlo como imagen."),
    }
