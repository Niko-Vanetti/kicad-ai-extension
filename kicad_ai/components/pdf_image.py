"""Dibuja una página de un datasheet para que la IA la mire: el ejemplo de layout, las
vías térmicas o una curva no salen como texto.

Usa pypdfium2 (el visor de PDF de Chrome, BSD-3-Clause/Apache-2.0).
"""

from __future__ import annotations

import base64
import platform
import struct
import sys
import threading
import zlib
from pathlib import Path

from ..downloads import ensure_zip, tools_home

VERSION = "5.16.0"
_HOST = "https://files.pythonhosted.org/packages/"
_X64, _ARM = ("amd64", "x86_64"), ("arm64", "aarch64")
WHEELS = {
    ("win32", _X64): ("9d/52/65bdecbc4f7114ec841e10d919226f2e159aee0437ca8f0453d3292389ab/"
                      "pypdfium2-5.16.0-py3-none-win_amd64.whl",
                      "20b6c37a2e88c2f8a446f4c64fa782fb55851202026bff743583be7ea7be47dc"),
    ("linux", _X64): ("20/28/d021e6719da9ebceb75703cf14f7a497aca52e6540061cee6c3194108fd5/"
                      "pypdfium2-5.16.0-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
                      "0e3db86fab2a61f32fee081bad893fd7935bf2ff48f1dadd4d38d53d27058e75"),
    ("linux", _ARM): ("40/26/c1983631a34b24cef15ac1176300e0d2fad4f4de18501c6396e80fdf57fe/"
                      "pypdfium2-5.16.0-py3-none-manylinux_2_17_aarch64.manylinux2014_aarch64.whl",
                      "eed3dcd8ca89a4333ba55900ff3ffa69489a09baf36a508828754b1f913134a9"),
    ("darwin", _ARM): ("34/56/8e55c332025b3eff83ed8807157aea0a0e7c5c19ead960abbdc9229f757a/"
                       "pypdfium2-5.16.0-py3-none-macosx_13_0_arm64.whl",
                       "c5da8b7dda11331208dc5678f06184ed87444078dd3cdc9830aa56c4f9c427cc"),
    ("darwin", _X64): ("dd/6d/9420e5bbb72d1caf0335a6419be9c72cedc2e51fb53990bed034a97b5009/"
                       "pypdfium2-5.16.0-py3-none-macosx_13_0_x86_64.whl",
                       "65aeda7bb1baa9b445b4a5e0312ad2e753f0d0b54f3a44628f7fdbf7c2b1cdd1"),
}
LONG_SIDE_PX = 1500
_lock = threading.Lock()          # PDFium no admite llamadas a la vez desde varios hilos


def ensure_pdfium() -> Path:
    """La carpeta con pypdfium2 para este sistema."""
    machine = platform.machine().lower()
    wheel = next((w for (system, cpus), w in WHEELS.items()
                  if sys.platform.startswith(system) and machine in cpus), None)
    if wheel is None:
        raise RuntimeError(f"No hay visor de PDF para este sistema ({sys.platform} {machine}). "
                           "Instala pypdfium2 en el Python del plugin.")
    return ensure_zip("el visor de PDF pypdfium2", tools_home() / "pypdfium2" / VERSION,
                      "pypdfium2/__init__.py", _HOST + wheel[0], wheel[1]).parent.parent


def _pdfium():
    try:
        import pypdfium2
        return pypdfium2
    except ImportError:
        pass
    dest = ensure_pdfium()
    if str(dest) not in sys.path:
        sys.path.append(str(dest))
    import pypdfium2
    return pypdfium2


def _png(width: int, height: int, stride: int, rgb: bytes) -> bytes:
    rows = b"".join(b"\0" + rgb[y * stride:y * stride + 3 * width] for y in range(height))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def page_image(path: str | Path, page: int, region: list[float] | None = None) -> dict:
    """Una página como PNG. region = [x0, y0, x1, y1] en fracciones, desde arriba a la
    izquierda, para ampliar una figura."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"No encuentro el archivo: {path}")
    x0, y0, x1, y1 = region or (0.0, 0.0, 1.0, 1.0)
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("«region» va de 0 a 1: [x0, y0, x1, y1], con x0 < x1 e y0 < y1.")
    pdfium = _pdfium()
    with _lock:
        doc = pdfium.PdfDocument(str(path))
        try:
            total = len(doc)
            if not 1 <= page <= total:
                raise ValueError(f"El PDF tiene {total} páginas; no existe la {page}.")
            sheet = doc[page - 1]
            w, h = sheet.get_size()
            scale = LONG_SIDE_PX / max(w * (x1 - x0), h * (y1 - y0))
            bitmap = sheet.render(scale=scale, rev_byteorder=True, no_smoothtext=False,
                                  crop=(w * x0, h * (1 - y1), w * (1 - x1), h * y0))
            if bitmap.n_channels != 3:
                raise RuntimeError("La página salió en un formato de color inesperado.")
            png = _png(bitmap.width, bitmap.height, bitmap.stride, bytes(bitmap.buffer))
        finally:
            doc.close()
    return {"file": path.name, "page": page, "page_count": total,
            "region": [x0, y0, x1, y1],
            "_images": [{"media_type": "image/png", "data": base64.b64encode(png).decode()}]}
