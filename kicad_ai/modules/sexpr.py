"""Lectura y escritura de los archivos de KiCad 10 (expresiones S).

Sirve para .kicad_sch, .kicad_sym, .kicad_mod y las tablas de bibliotecas.
La lectura no pierde información: números y palabras se guardan tal como
están escritos y los textos entre comillas se marcan (QStr), así un archivo
del usuario se puede leer, cambiar en un punto y volver a escribir con el
mismo contenido en todo lo demás.
"""

from __future__ import annotations

from typing import Iterator, Union


class QStr(str):
    """Texto que en el archivo va entre comillas."""


Node = Union[str, QStr, list]


def _unescape(raw: str) -> str:
    out, i = [], 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and i + 1 < len(raw):
            nxt = raw[i + 1]
            out.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def parse(text: str) -> list:
    """Devuelve el primer nodo del archivo como listas anidadas."""
    stack: list[list] = []
    root: list | None = None
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
        elif ch == "(":
            node: list = []
            if stack:
                stack[-1].append(node)
            stack.append(node)
            i += 1
        elif ch == ")":
            if not stack:
                raise ValueError(f"Paréntesis de más en la posición {i}")
            done = stack.pop()
            if not stack and root is None:
                root = done
            i += 1
        elif ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                raise ValueError("Texto entre comillas sin cerrar")
            if not stack:
                raise ValueError("Texto fuera de una lista")
            stack[-1].append(QStr(_unescape(text[i + 1:j])))
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n()"':
                j += 1
            if not stack:
                raise ValueError("Átomo fuera de una lista")
            stack[-1].append(text[i:j])
            i = j
    if stack:
        raise ValueError("Faltan paréntesis de cierre")
    if root is None:
        raise ValueError("Archivo vacío")
    return root


def _atom(value) -> str:
    if isinstance(value, QStr):
        return quote(value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return fmt_mm(value)
    return str(value)


def fmt_mm(value: float) -> str:
    """Número como lo escribe KiCad: sin ceros sobrantes y sin -0."""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def dumps(node: Node, indent: int = 0) -> str:
    """Escribe con tabulaciones como KiCad 10. Las listas cortas sin
    sublistas van en una sola línea."""
    if not isinstance(node, list):
        return _atom(node)
    if not any(isinstance(c, list) for c in node):
        return "(" + " ".join(_atom(c) for c in node) + ")"
    pad = "\t" * (indent + 1)
    head: list[str] = []
    rest: list[str] = []
    for child in node:
        if isinstance(child, list) or rest:
            rest.append(pad + dumps(child, indent + 1))
        else:
            head.append(_atom(child))
    return "(" + " ".join(head) + "\n" + "\n".join(rest) + "\n" + "\t" * indent + ")"


# ---- ayudas de búsqueda ---------------------------------------------------

def head(node: Node) -> str | None:
    return node[0] if isinstance(node, list) and node and isinstance(node[0], str) else None


def children(node: list, key: str) -> Iterator[list]:
    for child in node:
        if isinstance(child, list) and child and child[0] == key:
            yield child


def child(node: list, key: str) -> list | None:
    return next(children(node, key), None)


def value(node: list, key: str, default=None):
    found = child(node, key)
    return found[1] if found and len(found) > 1 else default


def prop(node: list, name: str) -> str | None:
    for p in children(node, "property"):
        args = [a for a in p[1:] if not isinstance(a, list) and a != "private"]
        if args and args[0] == name:
            return str(args[1]) if len(args) > 1 else ""
    return None


def walk(node: Node) -> Iterator[list]:
    if isinstance(node, list):
        yield node
        for c in node:
            yield from walk(c)
