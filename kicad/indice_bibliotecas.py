"""Escribe el índice de las bibliotecas oficiales, que es lo que se instala en su lugar.

KiCad AI no trae las bibliotecas: trae este índice (qué hay en cada una) y las baja
cuando se usan. Lo leen include/libraries/online_libraries.h y kicad_ai/bibliotecas.py.

Uso: python indice_bibliotecas.py <carpeta share/kicad con las bibliotecas> <carpeta de salida> <versión>

Cada biblioteca empieza por «@nombre<tab>cuántos<tab>bytes<tab>descripción». Después, una línea por:
- símbolo: nombre, descripción, palabras, huella, pines, p (alimentación) y d (derivado), unidades,
  valor, hoja de datos, filtros de huella, base, y los cuatro campos de simulación;
- huella: nombre, descripción, palabras, pines;
- modelo 3D: archivo, bytes.

SPDX-License-Identifier: GPL-3.0-or-later
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kicad_ai.components.catalog import _read_lib, _unescape  # noqa: E402
from kicad_ai.modules import sexpr  # noqa: E402

_TOP = re.compile(r'^(?:\t|  )\(symbol "((?:[^"\\]|\\.)*)"', re.M)
_UNIT = re.compile(r'\(symbol "(?:[^"\\]|\\.)*_(\d+)_(\d+)"')
_UNIT_NAME = re.compile(r'\(unit_name "((?:[^"\\]|\\.)*)"')
_NUMBER = re.compile(r'\(number "((?:[^"\\]|\\.)*)"')
_PAD = re.compile(r'\(pad "((?:[^"\\]|\\.)*)" (\w+)')
_TEXT = r'\({} "((?:[^"\\]|\\.)*)"'
_REST = ("value", "datasheet", "fp_filters", "extends", "sim_device", "sim_library", "sim_name", "sim_type")


def cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _stacked(number: str) -> int:
    """«[1,3-5]» es un solo pin dibujado que vale por cuatro."""
    if not (number.startswith("[") and number.endswith("]")):
        return 1
    total = 0
    for piece in number[1:-1].split(","):
        ends = re.findall(r"\d+", piece)
        total += int(ends[1]) - int(ends[0]) + 1 if len(ends) == 2 else 1
    return total


def bodies(text: str) -> dict[str, tuple[int, list[str]]]:
    """Pines y nombres de las unidades de cada símbolo que tiene dibujo propio."""
    starts = [(m.start(), _unescape(m.group(1))) for m in _TOP.finditer(text)]
    out = {}
    for i, (pos, name) in enumerate(starts):
        chunk = text[pos:starts[i + 1][0] if i + 1 < len(starts) else len(text)]
        units = list(_UNIT.finditer(chunk, 1))
        pins, names = 0, {}
        for j, unit in enumerate(units):
            piece = chunk[unit.start():units[j + 1].start() if j + 1 < len(units) else len(chunk)]
            number, style = int(unit.group(1)), int(unit.group(2))
            if number:
                named = _UNIT_NAME.search(piece)
                names[number] = names.get(number) or (_unescape(named.group(1)) if named else "")
            if style < 2:
                pins += sum(_stacked(n) for n in _NUMBER.findall(piece))
        out[name] = (pins, [names.get(n, "") for n in range(1, max(names, default=1) + 1)])
    return out


def symbols(library: Path) -> list[str]:
    text = library.read_text(encoding="utf-8")
    drawn, found = bodies(text), _read_lib(library)
    parents = {e["name"]: e.get("extends", "") for e in found}
    rows = []
    for e in sorted(found, key=lambda e: e["name"]):
        root = e["name"]
        while parents.get(root):
            root = parents[root]
        pins, units = drawn[root]
        flags = ("p" if e.get("power") else "") + ("d" if e.get("extends") else "")
        rest = {**e, "value": "" if e.get("value") == e["name"] else e.get("value", "")}
        rows.append("\t".join(cell(c) for c in (
            e["name"], e.get("description", ""), e.get("keywords", ""), e.get("footprint", ""), str(pins), flags,
            "|".join(units) if len(units) > 1 else "", *(rest.get(k, "") for k in _REST))))
    return rows


def footprints(library: Path) -> list[str]:
    rows = []
    for file in sorted(library.glob("*.kicad_mod")):
        text = file.read_text(encoding="utf-8")
        about = [_unescape(m.group(1)) if (m := re.search(_TEXT.format(k), text)) else "" for k in ("descr", "tags")]
        pads = {number for number, kind in _PAD.findall(text) if number and kind != "np_thru_hole"}
        rows.append("\t".join((file.stem, *map(cell, about), str(len(pads)))))
    return rows


def models(library: Path) -> list[str]:
    return [f"{file.name}\t{file.stat().st_size}" for file in sorted(library.glob("*.step"))]


def descriptions(table: Path) -> dict[str, str]:
    return {str(sexpr.value(lib, "name")): cell(str(sexpr.value(lib, "descr") or ""))
            for lib in sexpr.children(sexpr.parse(table.read_text(encoding="utf-8")), "lib")}


def size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.iterdir()) if path.is_dir() else path.stat().st_size


def main(share: Path, out: Path, version: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    template = share / "template"
    for name, folder, ending, read, table in (
            ("simbolos", "symbols", ".kicad_sym", symbols, "sym-lib-table"),
            ("huellas", "footprints", ".pretty", footprints, "fp-lib-table"),
            ("modelos", "3dmodels", ".3dshapes", models, "fp-lib-table")):
        about, text, total = descriptions(template / table), [], 0
        for library in sorted((share / folder).glob(f"*{ending}")):
            rows = read(library)
            if rows:
                text += [f"@{library.stem}\t{len(rows)}\t{size(library)}\t{about.get(library.stem, '')}", *rows]
                total += len(rows)
        if not total:
            raise SystemExit(f"No hay bibliotecas en {share / folder}")
        (out / f"{name}.txt").write_text("\n".join(text) + "\n", encoding="utf-8", newline="\n")
        print(f"{name}: {total}")
    (out / "version").write_text(version, encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
