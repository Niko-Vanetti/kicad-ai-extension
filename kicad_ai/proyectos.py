# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Todos los proyectos de la persona y sus bloques, para organizarlos y reutilizarlos.

Un proyecto puede tener varias placas (un carro y su control). Cada una es un proyecto de KiCad completo, con su
esquema, sus hojas y su PCB; `<principal>.placas.json`, junto a la principal, dice cuáles van juntas y no mueve
ningún archivo. Es lo mismo que se prueba junto en la simulación real. Un bloque es lo que hay
dentro de un marco con título, o una hoja jerárquica entera. Sacarlo escribe en la carpeta del otro proyecto un
esquema suelto con ese bloque, sin pisar nombres ni referencias de allí, y le lleva las bibliotecas que solo
tenía el proyecto de origen."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Iterable, Iterator

from . import chats
from .modules import sexpr
from .modules.sexpr import QStr

DEPTH = 8
SKIP = ("~", ".git", ".history", ".svn", ".venv", ".vs", ".idea", ".cache", ".trash", "$")
LOOSE = ".bloque.kicad_sch"         # así acaba el archivo de un bloque de paso: el editor lo coloca y se borra
MARK = ".placas.json"
WHOLE = "Todo el esquema"
Box = tuple[float, float, float, float]
_lock = threading.Lock()
_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class ProjectError(ValueError):
    """Algo que no se puede hacer con un proyecto, con el motivo."""


# ---- la lista ----

def _file() -> Path:
    return Path(os.environ.get("KICAD_AI_HOME") or Path.home() / ".kicad-ai") / "proyectos.json"


def _read() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    return {"root": str(data.get("root") or ""), "known": list(data.get("known") or []),
            "folders": list(data.get("folders") or []), "no_root": bool(data.get("no_root")), "last": str(data.get("last") or "")}


def _write(data: dict) -> None:
    _file().parent.mkdir(parents=True, exist_ok=True)
    fresh = _file().with_suffix(".tmp")
    fresh.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    fresh.replace(_file())


def key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _hidden(name: str) -> bool:
    low = name.lower()
    # «.Github repos» es una carpeta de la persona; «.git» y «.github», no.
    return (low.startswith(SKIP) and " " not in low) or low.endswith("-backups") or low in ("node_modules", "__pycache__", "venv")


def _where(data: dict) -> list[Path]:
    """Las carpetas de la lista: la de proyectos de KiCad y las que va añadiendo la persona. Un proyecto suelto en
    una carpeta de todo, como Documentos, va por su archivo."""
    root = [] if data["no_root"] else [data["root"]]
    return list({key(f): Path(f) for f in (*root, *data["folders"]) if f and os.path.exists(f)}.values())


def _find(folder: Path, depth: int = DEPTH) -> Iterator[Path]:
    if folder.suffix == ".kicad_pro" and folder.is_file():
        yield folder
        return
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return
    for e in entries:
        try:
            if e.is_dir(follow_symlinks=False):
                if depth and not _hidden(e.name):
                    yield from _find(Path(e.path), depth - 1)
            elif e.name.endswith(".kicad_pro") and not _hidden(e.name):
                yield Path(e.path)
        except OSError:
            continue


def _changed(pro: Path) -> float:
    times = [0.0]
    for ext in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        try:
            times.append(pro.with_suffix(ext).stat().st_mtime)
        except OSError:
            pass
    return max(times)


def listing(root: str = "", recent: Iterable[str] = ()) -> dict:
    """{places, last, projects: [{path, name, folder, changed, board, boards: [ruta de cada placa]}]}, lo último primero.
    `places` son las carpetas de la lista y `last`, en la que se estaba. Los de `recent` salen aunque no estén en ninguna."""
    with _lock:
        data = _read()
        data["root"] = root or data["root"]
        found: dict[str, Path] = {}
        for path in recent:
            if os.path.isfile(path):
                found.setdefault(key(path), Path(path))
        for folder in _where(data):
            for path in _find(folder):
                if "template" not in path.parts:
                    found.setdefault(key(path), path)
        data["known"] = sorted(str(p) for p in found.values())
        if data != _read():
            _write(data)
    crews = {k: crew for k, p in found.items() if (crew := _crew(p))}
    inside = {key(b) for _name, boards in crews.values() for b in boards}
    projects = []
    for k, p in found.items():
        if k in inside:
            continue
        name, others = crews.get(k, (p.stem, []))
        every = [p, *others]
        projects.append({"path": str(p), "name": name, "folder": str(p.parent), "changed": max(map(_changed, every)),
                         "board": any(map(_has_board, every)), "boards": [str(b) for b in every],
                         "names": [label(b) for b in every] if len(every) > 1 else [p.stem]})
    projects.sort(key=lambda p: -p["changed"])
    return {"places": [str(p) for p in _where(data)], "root": data["root"], "last": data["last"], "projects": projects}


def _has_board(pro: Path) -> bool:
    try:
        return pro.with_suffix(".kicad_pcb").stat().st_size > 2000      # una placa vacía ocupa menos
    except OSError:
        return False


def organize(action: str, paths: Iterable[str] = ()) -> None:
    """add_folder y drop_folder, qué carpetas salen en la lista; enter, en cuál se está; opened, que se abrió un proyecto:
    si no está en ninguna, se añade la suya."""
    paths = list(paths)
    with _lock:
        data = _read()
        if action == "opened":
            paths = [_home_of(first) for first in {head(p) for p in paths if os.path.isfile(p)}
                     if not any(key(w) == key(first) or w in first.parents for w in _where(data))]
        if action in ("add_folder", "opened"):
            if data["root"] and key(data["root"]) in map(key, paths):
                data["no_root"] = False
            here = set(map(key, _where(data)))
            data["folders"] += [p for p in dict.fromkeys(paths) if key(p) not in here]
        elif action == "drop_folder":
            gone = {key(p) for p in paths}
            data["folders"] = [f for f in data["folders"] if key(f) not in gone]
            data["no_root"] = data["no_root"] or bool(data["root"]) and key(data["root"]) in gone
        elif action == "enter":
            data["last"] = paths[0] if paths else ""
        else:
            raise ProjectError(f"Acción desconocida: {action}")
        _write(data)


def _shared(folder: Path) -> bool:
    """Una carpeta de todo, que no se puede tomar por la de un proyecto."""
    return folder == Path.home() or folder.parent == folder or folder.name.lower() in (
        "documents", "documentos", "desktop", "escritorio", "downloads", "descargas")


def _home_of(pro: Path) -> str:
    return str(pro if _shared(pro.parent) else pro.parent)


# ---- las placas de un proyecto ----

def _mark(pro: Path) -> Path:
    return pro.with_name(pro.stem + MARK)


def _crew(pro: Path) -> tuple[str, list[Path]] | None:
    """(nombre del proyecto, las otras placas) si esta es la principal de un proyecto con varias."""
    try:
        data = json.loads(_mark(pro).read_text(encoding="utf-8"))
        files = [Path(os.path.abspath(pro.parent / str(b))) for b in data["boards"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    others = [f for f in files if f.is_file() and key(f) != key(pro)]
    return (str(data.get("name") or pro.stem), others) if others else None


def _labels(first: Path) -> dict[str, str]:
    """{key(placa): el nombre de su carpeta}, solo de las que la persona nombró. `first` es la principal."""
    try:
        names = json.loads(_mark(first).read_text(encoding="utf-8"))["names"]
        return {key(os.path.abspath(first.parent / str(f))): str(n) for f, n in names.items() if n}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def label(path: str | Path) -> str:
    """Cómo se llama la carpeta de esa placa dentro de su proyecto."""
    return _labels(head(path)).get(key(path)) or Path(path).stem


def _save_crew(pro: Path, name: str, others: Iterable[Path], labels: dict[str, str] | None = None) -> None:
    def shown(p: Path) -> str:
        try:
            return Path(os.path.relpath(p, pro.parent)).as_posix()
        except ValueError:          # en otra unidad
            return str(p)

    labels = _labels(pro) if labels is None else labels
    every = {key(p): p for p in others if key(p) != key(pro)}
    named = {shown(p): labels[key(p)] for p in [pro, *every.values()] if labels.get(key(p), p.stem) != p.stem}
    if not every and not named:
        _mark(pro).unlink(missing_ok=True)
        return
    data = {"name": name, "boards": [shown(p) for p in every.values()], **({"names": named} if named else {})}
    _mark(pro).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def head(path: str | Path) -> Path:
    """La placa principal del proyecto al que pertenece esta; ella misma si va sola."""
    pro = Path(path)
    near = [p for folder in (pro.parent, pro.parent.parent) for p in folder.glob("*.kicad_pro")]
    for other in {key(p): p for p in [*near, *map(Path, _read()["known"])]}.values():
        crew = _crew(other)
        if crew and key(pro) in map(key, [other, *crew[1]]):
            return other
    return pro


def boards(path: str | Path) -> list[Path]:
    """Los proyectos de KiCad, uno por placa, de este proyecto. La principal va primero."""
    first = head(path)
    crew = _crew(first)
    return [first, *(crew[1] if crew else [])]


def title(path: str | Path) -> str:
    first = head(path)
    crew = _crew(first)
    return crew[0] if crew else first.stem


def join(path: str, paths: Iterable[str]) -> str:
    """Mete esas placas (o proyectos enteros) en el proyecto de `path`. Devuelve la principal."""
    first, name = head(_pro(path)), title(path)
    every, labels = boards(first), _labels(first)
    for other in map(_pro, paths):
        if key(other) in map(key, every):
            continue
        every += boards(other)
        labels |= _labels(head(other))
        _mark(head(other)).unlink(missing_ok=True)
    _save_crew(first, name, every[1:], labels)
    return str(first)


def part(path: str) -> None:
    """Saca una placa de su proyecto: queda como un proyecto aparte. Vale también si ya no existe."""
    first = head(path)
    crew = _crew(first)
    if not crew:
        return
    labels = _labels(first)
    rest = [p for p in crew[1] if key(p) != key(path)]
    if key(first) == key(path):
        _mark(first).unlink(missing_ok=True)
        first, rest = rest[0], rest[1:]
    _save_crew(first, crew[0], rest, labels)


def _replace_path(old: Path, new: Path | None) -> None:
    with _lock:
        data = _read()
        swap = lambda paths: [str(new) if key(p) == key(old) else p for p in paths if new or key(p) != key(old)]  # noqa: E731
        data["known"] = swap(data["known"])
        _write(data)
    if new:
        chats.moved(old, new)


# ---- los archivos de un proyecto ----

def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _split(text: str) -> tuple[str, list[str]]:
    """(cabecera, elementos) de un esquema: cada elemento de primer nivel va en una línea con un tabulador."""
    parts = re.split(r"\n\t(?=\()", text.replace("\r\n", "\n").rstrip().removesuffix(")").rstrip())
    return parts[0], parts[1:]


def _head(item: str) -> str:
    return re.match(r"\((\w+)", item)[1]


def _sheet_file(item: str) -> str:
    m = re.search(r'\(property "Sheet ?file" "((?:[^"\\]|\\.)*)"', item, re.I)
    return sexpr._unescape(m[1]) if m else ""


def _sheet_name(item: str) -> str:
    m = re.search(r'\(property "Sheet ?name" "((?:[^"\\]|\\.)*)"', item, re.I)
    return sexpr._unescape(m[1]) if m else ""


def _tree(first: Path, seen: dict[str, Path] | None = None) -> dict[str, Path]:
    """Ese esquema y todas las hojas que cuelgan de él."""
    seen = {} if seen is None else seen
    if key(first) in seen or not first.is_file():
        return seen
    seen[key(first)] = first
    for item in _split(_text(first))[1]:
        if _head(item) == "sheet" and _sheet_file(item):
            _tree(first.parent / _sheet_file(item), seen)
    return seen


def files(path: str) -> dict:
    """{name, head, parts: [{name, path, sheets: [{name, file, depth, loose}], boards: [{name, file}]}]}: cada placa
    del proyecto con lo suyo, en su orden."""
    pro = _pro(path)
    return {"name": title(pro), "head": str(head(pro)),
            "parts": [{"name": label(p), "path": str(p), **_files(p)} for p in boards(pro)]}


def _files(pro: Path) -> dict:
    root = pro.with_suffix(".kicad_sch")
    sheets, seen = [], set()

    def walk(file: Path, name: str, depth: int, own: bool = True) -> None:
        if key(file) in seen or not file.is_file():
            return
        seen.add(key(file))
        sheets.append({"name": name, "file": str(file), "depth": depth, "loose": not own})
        for item in _split(_text(file))[1]:
            if _head(item) == "sheet" and (child := _sheet_file(item)):
                walk((file.parent / child).resolve(), _sheet_name(item) or Path(child).stem, depth + 1, own)

    def loose(ext: str) -> list[Path]:
        found = [p for p in pro.parent.glob(f"*{ext}") if not p.name.startswith(("_", "~", ".")) and not p.name.endswith(LOOSE)]
        # Lo de otro proyecto de la misma carpeta sale en el suyo.
        return sorted(p for p in found if p.stem == pro.stem or not p.with_suffix(".kicad_pro").exists())

    walk(root.resolve(), pro.stem, 0)
    for file in loose(".kicad_sch"):
        walk(file.resolve(), file.stem, 0, False)
    boards = sorted(loose(".kicad_pcb"), key=lambda p: (p.stem != pro.stem, p.stem.casefold()))
    return {"sheets": sheets, "boards": [{"name": p.stem, "file": str(p)} for p in boards]}


def _alone(pro: Path, mates: Iterable[Path] = ()) -> bool:
    """La carpeta es solo de este proyecto (y de `mates`) y se puede tratar entera."""
    ours = {key(pro), *map(key, mates)}
    home = pro.parent
    root = _read()["root"]
    if _shared(home) or root and key(home) == key(root) or (home / ".git").exists():
        return False
    return all(key(p) in ours for p in _find(home, 6))


def _own(pro: Path) -> list[Path]:
    """Los archivos que son de este proyecto en una carpeta compartida."""
    mine = {key(p): p for p in pro.parent.glob(f"{_literal(pro.stem)}.kicad_*")}
    mine.update(_tree(pro.with_suffix(".kicad_sch")))
    for other in pro.parent.glob("*.kicad_pro"):
        if key(other) != key(pro):
            for k in _tree(other.with_suffix(".kicad_sch")):
                mine.pop(k, None)
    return [p for p in mine.values() if pro.parent in p.parents]


def _literal(name: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", name)


def _pro(path: str) -> Path:
    pro = Path(path)
    if pro.suffix != ".kicad_pro" or not pro.is_file():
        raise ProjectError(f"Ese proyecto ya no está: {path}")
    return pro


def in_use(pro: Path) -> bool:
    return (pro.parent / f"~{pro.name}.lck").exists()


def removal(paths: Iterable[str], whole: bool = True) -> list[dict]:
    """Lo que iría a la papelera por cada proyecto, con todas sus placas; con whole=False, solo esa placa. No borra
    nada: eso lo hace la ventana cuando la persona dice que sí."""
    out = []
    for pro in map(_pro, paths):
        pro = head(pro) if whole else pro
        every = boards(pro) if whole else [pro]
        folder = _alone(pro, every)
        what = [pro.parent] if folder else _own(pro) + [m for m in [_mark(pro)] if whole and m.is_file()]
        entire = [folder]
        for mate in every:
            if key(mate) == key(pro) or folder and pro.parent in mate.parents:
                continue
            entire.append(_alone(mate))
            what += [mate.parent] if entire[-1] else _own(mate)
        homes = [p for p in what if p.is_dir()]
        files = [f for p in what for f in (p.rglob("*") if p.is_dir() else [p]) if f.is_file()]
        ours = {".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_prl", ".kicad_sym", ".kicad_mod", ".kicad_dru", ".kicad_wks", ".kicad_fab", ".lck"}
        other = [f for home in homes for f in home.rglob("*") if f.is_file() and f.suffix not in ours and not f.name.endswith(MARK)
                 and f.name not in ("sym-lib-table", "fp-lib-table", "fp-info-cache")
                 and not any(_hidden(p) for p in f.relative_to(home).parts)]
        out.append({"path": str(pro), "paths": [str(p) for p in every], "name": title(pro) if whole else label(pro),
                    "whole": all(entire), "items": [str(p) for p in what], "files": len(files), "other": len(other),
                    "in_use": any(map(in_use, every))})
    return out


def forget(paths: Iterable[str]) -> None:
    for path in paths:
        if not os.path.exists(path):
            part(path)
            _replace_path(Path(path), None)


def _clean(name: str) -> str:
    name = _NAME.sub("_", name).strip(" .")
    if not name:
        raise ProjectError("Ese nombre no sirve para una carpeta.")
    return name[:80]


def _retitle(folder: Path, old: str, new: str) -> None:
    """Cambia el nombre del proyecto en sus archivos."""
    for path in _tree(folder / f"{old}.kicad_sch").values():
        if folder not in path.parents:
            continue
        text = _text(path)
        fresh = text.replace(f"(project {sexpr.quote(old)}", f"(project {sexpr.quote(new)}")
        if fresh != text:
            path.write_text(fresh, encoding="utf-8", newline="\n")
    for path in folder.glob(f"{_literal(old)}.kicad_*"):
        if path.suffix in (".kicad_pro", ".kicad_prl"):
            text = _text(path).replace(json.dumps(f"{old}{path.suffix}", ensure_ascii=False), json.dumps(f"{new}{path.suffix}", ensure_ascii=False))
            path.write_text(text, encoding="utf-8", newline="\n")
        path.rename(folder / f"{new}{path.suffix}")


def rename(path: str, name: str, whole: bool = True) -> str:
    """Cambia el nombre del proyecto, sus archivos y su carpeta. Devuelve la ruta nueva. Si tiene varias placas, el
    nombre del proyecto va aparte de los suyos. Con whole=False es el de la carpeta de esa placa: solo cambia cómo se
    ve, así que vale cualquiera y no toca ningún archivo."""
    pro = _pro(path)
    first, called = head(pro), title(pro)
    crew, labels = boards(pro), _labels(first)
    if not whole:
        name = " ".join(name.split())[:80]
        if not name:
            raise ProjectError("Escribe un nombre para la carpeta.")
        if any(label(p).casefold() == name.casefold() for p in crew if key(p) != key(pro)):
            raise ProjectError(f"En este proyecto ya hay una carpeta «{name}».")
        _save_crew(first, called, crew[1:], labels | {key(pro): name})
        return str(pro)
    name = _clean(name)
    if len(crew) > 1:
        _save_crew(first, name, crew[1:])
        return str(pro)
    if name == pro.stem:
        return str(pro)
    if in_use(pro):
        raise ProjectError(f"«{pro.stem}» está abierto en KiCad: ciérralo antes de cambiarle el nombre.")
    home = pro.parent
    clash = pro.with_name(f"{name}.kicad_pro")
    if clash.exists() and key(clash) != key(pro):
        raise ProjectError(f"Ya hay un proyecto «{name}» en esa carpeta.")
    target = home.with_name(name) if home.name == pro.stem and _alone(pro) else home
    if target != home and target.exists() and key(target) != key(home):
        raise ProjectError(f"Ya existe la carpeta {target}.")
    if target != home:
        try:
            home.rename(target)         # antes que nada: si algo la tiene abierta, no queda a medias
        except OSError as err:
            raise ProjectError("Windows no deja cambiar esa carpeta: algún programa la tiene abierta.") from err
    _retitle(target, pro.stem, name)
    fresh = target / f"{name}.kicad_pro"
    _replace_path(pro, fresh)
    (target / f"{pro.stem}{MARK}").unlink(missing_ok=True)
    _save_crew(fresh, name, [], {key(fresh): labels.get(key(pro), name)})
    return str(fresh)


def _copy(pro: Path, target: Path, mates: Iterable[Path] = ()) -> Path:
    """Los archivos de esa placa, con sus bibliotecas, en otra carpeta."""
    if _alone(pro, mates):
        shutil.copytree(pro.parent, target, ignore=lambda _d, names: [n for n in names if _hidden(n) or n.endswith(".lck")])
    else:
        target.mkdir(parents=True)
        for file in [*_own(pro), *(pro.parent / t for t in ("sym-lib-table", "fp-lib-table"))]:
            if file.is_file():
                to = target / file.relative_to(pro.parent)
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, to)
        for table, kind in (("sym-lib-table", "sym_lib"), ("fp-lib-table", "fp_lib")):
            for _nick, uri in _rows(pro.parent / table):
                lib = _local(uri, pro.parent)
                if lib and lib.exists() and pro.parent in lib.parents:
                    to = target / lib.relative_to(pro.parent)
                    shutil.copytree(lib, to, dirs_exist_ok=True) if lib.is_dir() else (to.parent.mkdir(parents=True, exist_ok=True), shutil.copy2(lib, to))
    return target / pro.name


def duplicate(path: str, name: str) -> str:
    """Copia el proyecto con otro nombre, con todas sus placas, al lado del original. Devuelve la ruta de la copia."""
    pro, name = head(_pro(path)), _clean(name)
    crew, labels = boards(pro), _labels(pro)
    alone = _alone(pro, crew)
    base = pro.parent.parent if alone else Path(_read()["root"] or pro.parent.parent)
    target = base / name
    if target.exists():
        raise ProjectError(f"Ya existe la carpeta {target}.")
    _copy(pro, target, crew)
    if len(crew) > 1:
        fresh, others = target / pro.name, []
        for mate in crew[1:]:
            if alone and pro.parent in mate.parents:
                others.append(target / mate.relative_to(pro.parent))
            else:
                others.append(_copy(mate, target / mate.stem))
        _save_crew(fresh, name, others, {key(new): labels[key(old)] for old, new in zip(crew, [fresh, *others]) if key(old) in labels})
    else:
        _retitle(target, pro.stem, name)
        fresh = target / f"{name}.kicad_pro"
        (target / f"{pro.stem}{MARK}").unlink(missing_ok=True)
        _save_crew(fresh, name, [], {key(fresh): labels.get(key(pro), name)})
    with _lock:
        data = _read()
        data["known"].append(str(fresh))
        _write(data)
    return str(fresh)


# ---- los bloques ----

_cache: dict[str, tuple[float, list[dict]]] = {}


def _numbers(item: str, what: str) -> list[float]:
    m = re.search(rf"\({what} ([-\d.]+) ([-\d.]+)", item)
    return [float(m[1]), float(m[2])] if m else []


def _frames(items: list[str]) -> list[tuple[str, Box]]:
    """Los marcos con título: un rectángulo con un texto en su esquina de arriba a la izquierda."""
    rects = []
    for item in items:
        if _head(item) == "rectangle" and (a := _numbers(item, "start")) and (b := _numbers(item, "end")):
            rects.append((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
    out = []
    for item in items:
        m = re.match(r'\(text "((?:[^"\\]|\\.)*)"', item)
        at = _numbers(item, "at") if m else []
        title = sexpr._unescape(m[1]).strip().split("\n")[0] if m else ""
        near = [r for r in rects if at and -1 <= at[0] - r[0] < max(6, (r[2] - r[0]) * 0.7) and -5 < at[1] - r[1] < 6]
        if title and near:
            box = min(near, key=lambda r: abs(at[0] - r[0]) + abs(at[1] - r[1]))
            if box not in [b for _t, b in out]:
                out.append((title, box))
    return out


def _parts_in(items: list[str], box: Box | None = None) -> int:
    count = 0
    for item in items:
        if _head(item) == "symbol" and not re.search(r'\(property "Reference" "#', item):
            at = _numbers(item, "at")
            count += box is None or _within(at, box)
    return count


def _within(at: list[float], box: Box) -> bool:
    return box[0] <= at[0] <= box[2] and box[1] <= at[1] <= box[3]


def blocks(path: str) -> list[dict]:
    """[{id, title, sheet, parts}]: los marcos con título y las hojas con piezas."""
    pro = _pro(path)
    root = pro.with_suffix(".kicad_sch")
    if not root.is_file():
        return []
    files = _tree(root)
    stamp = max(f.stat().st_mtime for f in files.values()) + len(files)
    if (had := _cache.get(key(pro))) and had[0] == stamp:
        return had[1]
    names = {key(root): ""}
    out = []
    for k, file in files.items():
        items = _split(_text(file))[1]
        for item in items:
            if _head(item) == "sheet" and _sheet_file(item):
                names.setdefault(key(file.parent / _sheet_file(item)), _sheet_name(item))
        frames = [(t, b, _parts_in(items, b)) for t, b in _frames(items)]
        frames = [f for f in frames if f[2]]
        rel = os.path.relpath(file, pro.parent).replace("\\", "/")
        total = _parts_in(items)
        # Una hoja con un solo marco que lo abarca todo es ese mismo bloque.
        if (k != key(root) or len(files) == 1) and total and not (len(frames) == 1 and frames[0][2] == total):
            out.append({"id": rel, "title": names.get(k) or WHOLE, "sheet": names.get(k, ""), "parts": total, "whole": True})
        out += [{"id": f"{rel}|{t}", "title": t, "sheet": names.get(k, ""), "parts": n, "whole": False} for t, _b, n in frames]
    _cache[key(pro)] = stamp, out
    return out


def search(query: str = "", limit: int = 40) -> list[dict]:
    """Los bloques de todos los proyectos que nombran lo que se busca, por lo que dicen y por sus piezas."""
    words = [w for w in re.split(r"\W+", _bare(query)) if len(w) > 1]
    out = []
    for p in listing()["projects"]:
        try:
            for b in blocks(p["path"]):
                text = _bare(f"{b['title']} {b['sheet']} {p['name']}")
                parts = _bare(" ".join(values(p["path"], b["id"]))) if words else ""
                hits = sum(2 if w in text else 1 if w in parts else 0 for w in words)
                if not words or hits:
                    out.append((-hits, {"project": p["name"], "path": p["path"], "block": b["id"], "title": b["title"],
                                        "sheet": b["sheet"], "parts": b["parts"]}))
        except (OSError, ValueError):
            continue
    out.sort(key=lambda t: t[0])
    return [b for _n, b in out[:limit]]


def _bare(text: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c))


def values(path: str, block: str) -> list[str]:
    """Referencia y valor de las piezas de un bloque: «U3 LMR33630ADDA»."""
    _file_, items, box, _title = _open_block(_pro(path), block)
    out = []
    for item in items:
        if _head(item) == "symbol" and (box is None or _within(_numbers(item, "at"), box)):
            ref, value = (re.search(rf'\(property "{k}" "((?:[^"\\]|\\.)*)"', item) for k in ("Reference", "Value"))
            if ref and value and not ref[1].startswith("#"):
                out.append(f"{ref[1]} {sexpr._unescape(value[1])}")
    return sorted(out)


def _open_block(pro: Path, block: str) -> tuple[Path, list[str], Box | None, str]:
    rel, _, title = block.partition("|")
    file = pro.parent / rel
    if key(file) not in _tree(pro.with_suffix(".kicad_sch")):
        raise ProjectError(f"«{pro.stem}» no tiene la hoja {rel}.")
    items = _split(_text(file))[1]
    if not title:
        name = next((b["title"] for b in blocks(str(pro)) if b["id"] == rel), pro.stem)
        return file, items, None, pro.stem if name == WHOLE else name
    box = next((b for t, b in _frames(items) if t == title), None)
    if box is None:
        raise ProjectError(f"«{pro.stem}» ya no tiene el bloque «{title}».")
    return file, items, box, title


# ---- llevar un bloque a otro proyecto ----

def _points(node: list) -> list[tuple[float, float]]:
    if pts := sexpr.child(node, "pts"):
        return [(float(p[1]), float(p[2])) for p in sexpr.children(pts, "xy")]
    found = [sexpr.child(node, k) for k in ("at", "start", "end", "center", "mid")]
    return [(float(p[1]), float(p[2])) for p in found if p]


_LABELS = ("label", "global_label", "hierarchical_label")


def _names_in(files: Iterable[Path]) -> tuple[set[str], set[str]]:
    """(etiquetas locales, referencias) de esos esquemas."""
    labels, refs = set(), set()
    for file in files:
        text = _text(file)
        labels |= {sexpr._unescape(m) for m in re.findall(r'\n\t\((?:label|hierarchical_label) "((?:[^"\\]|\\.)*)"', text)}
        refs |= set(re.findall(r'\((?:property "Reference"|reference) "([^"]+)"', text))
    return labels, refs


def _free(name: str, taken: set[str]) -> str:
    n = 2
    while f"{name}_{n}" in taken:
        n += 1
    return f"{name}_{n}"


class _Refs:
    """Referencias nuevas sin repetir las que ya hay; las unidades de una misma pieza siguen juntas."""

    def __init__(self, taken: set[str]) -> None:
        self.taken, self.given = set(taken), {}

    def __call__(self, ref: str) -> str:
        if ref not in self.given:
            m = re.fullmatch(r"(.*?)(\d+)", ref)
            fresh = ref
            if m and ref in self.taken:
                n = 1
                width = len(m[2]) if m[2].startswith("0") else 0
                while (fresh := f"{m[1]}{n:0{width}d}") in self.taken:
                    n += 1
            self.taken.add(fresh)
            self.given[ref] = fresh
        return self.given[ref]


def _renew(node: list, refs: _Refs) -> None:
    """Identificadores nuevos y sin rastro del proyecto de origen."""
    if node[0] == "symbol":
        node[:] = [c for c in node if sexpr.head(c) != "instances"]
        for p in sexpr.children(node, "property"):
            if p[1] == "Reference":
                p[2] = QStr(refs(str(p[2])))
    if node[0] == "sheet":
        node[:] = [c for c in node if sexpr.head(c) != "instances"]
    for sub in sexpr.walk(node):
        if sub and sub[0] == "uuid" and len(sub) > 1:
            sub[1] = QStr(str(uuid.uuid4()))


def _write_sheet(source: Path, header: str, items: list[str], keep: list[list], to: Path) -> None:
    used = {str(sexpr.value(n, "lib_id")) for n in keep if n[0] == "symbol"} \
        | {str(sexpr.value(n, "lib_name")) for n in keep if n[0] == "symbol" and sexpr.child(n, "lib_name")}
    library = next((sexpr.parse(i) for i in items if _head(i) == "lib_symbols"), ["lib_symbols"])
    library = ["lib_symbols", *(s for s in library[1:] if str(s[1]) in used)]
    start = [sexpr.parse(i) for i in items if _head(i) in ("version", "generator", "generator_version", "paper")]
    tree = ["kicad_sch", *start, ["uuid", QStr(str(uuid.uuid4()))], library, *keep, ["embedded_fonts", "no"]]
    to.write_text(sexpr.dumps(tree) + "\n", encoding="utf-8", newline="\n")


_PLAIN = ("version", "generator", "generator_version", "uuid", "paper", "title_block", "lib_symbols", "sheet_instances",
          "symbol_instances", "embedded_fonts", "embedded_files", "group")


_STEP = 1.27


def _touches(point: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> bool:
    cross = (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])
    return abs(cross) < 0.01 and all(min(p, q) - 0.01 <= v <= max(p, q) + 0.01 for v, p, q in zip(point, a, b))


def _net_beyond(point: tuple[float, float], nodes: list[list]) -> tuple[str, str] | None:
    """(tipo, nombre) de la red que sigue por ese punto fuera del bloque: su etiqueta o su símbolo de alimentación."""
    wires = [_points(n) for n in nodes if n[0] == "wire"]
    reached, todo = [], [point]
    while todo:
        here = todo.pop()
        for w in [w for w in wires if _touches(here, *w) or any(_touches(p, here, here) for p in w)]:
            wires.remove(w)
            reached.append(w)
            todo += w
            todo += [p for other in wires for p in other if _touches(p, *w)]
    on = lambda p: p == point or any(_touches(p, *w) for w in reached)  # noqa: E731
    for n in nodes:
        if n[0] in _LABELS and on(_points(n)[0]):
            return ("global_label" if n[0] == "global_label" else "label"), str(n[1])
    for n in nodes:
        if n[0] == "symbol" and str(sexpr.value(n, "lib_id")).startswith("power:") and on(_points(n)[0]):
            name = str(sexpr.prop(n, "Value") or "")
            if name and "PWR_FLAG" not in name:
                return "global_label", name
    return None


def _cut(wire: list, box: Box, nodes: list[list]) -> list | None:
    """Acorta en el borde del marco un cable que sigue hacia otro bloque. Devuelve la etiqueta con el nombre de su red."""
    ends = list(sexpr.children(sexpr.child(wire, "pts"), "xy"))
    a, b = _points(wire)
    if len(ends) != 2 or _within(list(a), box) == _within(list(b), box):
        return None
    out, far, near = (0, a, b) if _within(list(b), box) else (1, b, a)
    axis = 0 if abs(far[1] - near[1]) < 0.01 else 1
    if axis == 1 and abs(far[0] - near[0]) > 0.01:
        return None                             # en diagonal se queda como está
    up = far[axis] > near[axis]
    edge = box[axis + 2] if up else box[axis]
    # Un paso por fuera del marco, contado desde el otro extremo para no salirse de su cuadrícula.
    steps = int(abs(edge - near[axis]) / _STEP) + 1
    at = list(near)
    at[axis] = round(near[axis] + (steps if up else -steps) * _STEP, 4)
    net = _net_beyond(far, [n for n in nodes if n is not wire])
    if abs(far[axis] - near[axis]) > steps * _STEP:
        ends[out][1:3] = at
    else:
        at = list(far)
    if net is None:
        net = "label", "SALIDA" if up else "ENTRADA"        # allí no tenía nombre
    turn = (0 if up else 180) if axis == 0 else (270 if up else 90)
    side = "left" if turn in (0, 90) else "right"
    effects = ["effects", ["font", ["size", 1.27, 1.27]], ["justify", side, *(["bottom"] if net[0] == "label" else [])]]
    shape = [["shape", "bidirectional"]] if net[0] == "global_label" else []
    return [net[0], QStr(net[1]), *shape, ["at", *at, turn], effects, ["uuid", QStr(str(uuid.uuid4()))]]


def take_out(path: str, block: str, into: str, labels: Iterable[str] = (), refs: Iterable[str] = ()) -> dict:
    """Escribe el bloque en la carpeta del proyecto `into` (su .kicad_pro) para que el editor lo coloque.

    labels y refs: nombres que ya hay allí y aún no están guardados. Devuelve {file, title, box, parts, renamed, libraries}."""
    pro, target = _pro(path), Path(into)
    if target.suffix == ".kicad_sch":
        target = target.with_suffix(".kicad_pro")
    if not target.parent.is_dir():
        raise ProjectError("Abre antes el proyecto donde lo quieres usar.")
    file, items, box, title = _open_block(pro, block)
    there = _tree(target.with_suffix(".kicad_sch")).values()
    busy, used = _names_in(there)
    busy, new_ref = busy | set(labels), _Refs(used | set(refs))

    keep, outside = [], set()
    for item in items:
        if _head(item) in _PLAIN:
            continue
        node = sexpr.parse(item)
        points = _points(node)
        if box is not None and not any(_within(list(p), box) for p in points[:1 if node[0] in ("symbol", "sheet") else None]):
            if node[0] in _LABELS:
                outside.add(str(node[1]))
            continue
        # El marco de otro bloque que solo toca a este por una esquina no entra.
        if box is not None and node[0] == "rectangle" and not all(_within(list(p), _grow(box)) for p in points):
            continue
        keep.append(node)
    if box is not None:
        every = [sexpr.parse(i) for i in items if _head(i) in ("wire", "symbol", *_LABELS)]
        named = {tuple(_points(n)[0]) for n in keep if n[0] in _LABELS}
        for node in [n for n in keep if n[0] == "wire"]:
            label = _cut(node, box, every)
            if label and tuple(_points(label)[0]) not in named:
                if (name := str(label[1])) in ("ENTRADA", "SALIDA"):
                    mine = {str(n[1]) for n in keep if n[0] in _LABELS}
                    label[1] = QStr(_free(name, mine) if name in mine else name)
                else:
                    outside.add(name)
                keep.append(label)
    if not any(n[0] in ("symbol", "sheet") for n in keep):
        raise ProjectError(f"«{title}» no tiene piezas.")

    renamed = {}
    for node in keep:
        if node[0] == "hierarchical_label":         # fuera de su hoja no tiene a qué pin unirse
            node[0] = "label"
            node[:] = [c for c in node if sexpr.head(c) != "shape"]
            outside.add(str(node[1]))
    for node in keep:
        # Un nombre interno (SW, FB) que allí ya existe uniría dos circuitos distintos.
        if node[0] == "label" and (name := str(node[1])) in busy and name not in outside:
            renamed.setdefault(name, _free(name, busy | set(renamed.values())))
            node[1] = QStr(renamed[name])

    copied: dict[str, str] = {}
    trees = [(file, keep)]
    libs: set[str] = set()
    prints: set[str] = set()

    def bring(node: list, base: Path) -> None:
        """La hoja que cuelga del bloque viaja con él, con un nombre de archivo libre."""
        for p in sexpr.children(node, "property"):
            if re.fullmatch(r"Sheet ?file", str(p[1]), re.I):
                child = base / str(p[2])
                if key(child) not in copied:
                    if not child.is_file():
                        raise ProjectError(f"A «{pro.stem}» le falta la hoja {p[2]}.")
                    name = child.name
                    n = 2
                    while (target.parent / name).exists() or name in copied.values():
                        name, n = f"{child.stem}_{n}.kicad_sch", n + 1
                    copied[key(child)] = name
                    inside = [sexpr.parse(i) for i in _split(_text(child))[1] if _head(i) not in _PLAIN]
                    trees.append((child, inside))
                    for sub in inside:
                        if sub[0] == "sheet":
                            bring(sub, child.parent)
                p[2] = QStr(copied[key(child)])

    for node in keep:
        if node[0] == "sheet":
            bring(node, file.parent)
    out = target.parent / f"{_clean(_clean(title)[:40])}{LOOSE}"
    for source, nodes in trees:
        for node in nodes:
            _renew(node, new_ref)
            if node[0] == "symbol":
                libs.add(str(sexpr.value(node, "lib_id")).partition(":")[0])
                prints.add(str(sexpr.prop(node, "Footprint") or ""))
        head, own = _split(_text(source))
        _write_sheet(source, head, own, nodes, out if source is file and nodes is keep else target.parent / copied[key(source)])
    brought = _bring_libraries(pro.parent, target.parent, libs, prints)

    points = [p for n in keep for p in _points(n)]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    if box:                         # con sitio para los nombres que asoman del marco
        for n in keep:
            if n[0] in _LABELS and not _within(list(at := _points(n)[0]), box):
                turn, reach = sexpr.child(n, "at")[3:4] or [0], 1.2 * len(str(n[1])) + 2
                dx, dy = {0: (reach, 0), 90: (0, -reach), 180: (-reach, 0)}.get(int(float(turn[0])), (0, reach))
                box = min(box[0], at[0] + dx), min(box[1], at[1] + dy), max(box[2], at[0] + dx), max(box[3], at[1] + dy)
    return {"file": str(out), "title": title, "box": list(box) if box else [min(xs) - 10, min(ys) - 10, max(xs) + 10, max(ys) + 10],
            "parts": sum(n[0] == "symbol" and not str(sexpr.prop(n, "Reference")).startswith("#") for _f, ns in trees for n in ns),
            "renamed": renamed, "libraries": brought, "sheets": list(copied.values())}


def _grow(box: Box, by: float = 0.5) -> Box:
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def _rows(table: Path) -> list[tuple[str, str]]:
    try:
        tree = sexpr.parse(_text(table))
    except (OSError, ValueError):
        return []
    return [(str(sexpr.value(r, "name")), str(sexpr.value(r, "uri"))) for r in sexpr.children(tree, "lib")]


def _local(uri: str, home: Path) -> Path | None:
    uri = re.sub(r"\$[{(]KIPRJMOD[})]", lambda _m: home.as_posix(), uri)
    return None if "${" in uri or "$(" in uri else Path(uri) if os.path.isabs(uri) else home / uri


def _add_row(table: Path, kind: str, name: str, uri: str) -> None:
    row = f'\t(lib (name {sexpr.quote(name)})(type "KiCad")(uri {sexpr.quote(uri)})(options "")(descr ""))\n'
    text = _text(table).rstrip() if table.is_file() else f"({kind}\n\t(version 7)\n)"
    table.write_text(text[:-1].rstrip() + "\n" + row + ")\n", encoding="utf-8", newline="\n")


def _bring_libraries(source: Path, target: Path, symbols: set[str], prints: set[str]) -> list[str]:
    """Copia las bibliotecas que solo conocía el proyecto de origen. Las globales ya valen en todos."""
    if key(source) == key(target):
        return []
    brought = []
    mine, theirs = dict(_rows(source / "sym-lib-table")), dict(_rows(target / "sym-lib-table"))
    for name in sorted(symbols & set(mine)):
        lib = _local(mine[name], source)
        if name in theirs or not lib or not lib.is_file():
            continue                # el símbolo viaja dentro del esquema: solo falta poder editarlo
        to = target / lib.name
        if to.exists():
            to = target / f"{_free(lib.stem, {p.stem for p in target.glob('*.kicad_sym')})}.kicad_sym"
        shutil.copy2(lib, to)
        _add_row(target / "sym-lib-table", "sym_lib_table", name, f"${{KIPRJMOD}}/{to.name}")
        brought.append(name)
    mine, theirs = dict(_rows(source / "fp-lib-table")), dict(_rows(target / "fp-lib-table"))
    for full in sorted(prints):
        name, _, footprint = full.partition(":")
        lib = _local(mine[name], source) if name in mine else None
        if not footprint or not lib or not (mod := lib / f"{footprint}.kicad_mod").is_file():
            continue
        home = _local(theirs[name], target) if name in theirs else target / lib.name
        if home is None:
            continue
        home.mkdir(parents=True, exist_ok=True)
        if not (home / mod.name).exists():
            text = _text(mod)
            for model in re.findall(r'\(model "?(\$[{(]KIPRJMOD[})]/[^"\s)]+)', text):
                shape = _local(model, source)
                to = _local(model, target)
                if shape and to and shape.is_file() and not to.exists():
                    to.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(shape, to)
            (home / mod.name).write_text(text, encoding="utf-8", newline="\n")
        if name not in theirs:
            _add_row(target / "fp-lib-table", "fp_lib_table", name, f"${{KIPRJMOD}}/{lib.name}")
            theirs[name] = f"${{KIPRJMOD}}/{lib.name}"
            brought.append(name)
    return brought


def sweep(folder: str | Path) -> None:
    """Quita los archivos de paso que quedaron de una colocación a medias."""
    for path in Path(folder).glob(f"*{LOOSE}"):
        try:
            if time.time() - path.stat().st_mtime > 600:
                path.unlink()
        except OSError:
            continue
