"""Lee la netlist de KiCad para saber qué GPIO del ESP32 va a qué red.

La netlist sale del esquemático sin abrir KiCad:
    kicad-cli sch export netlist --format kicadsexpr -o proyecto.net proyecto.kicad_sch

Cada nodo trae (ref, pin, pinfunction), y pinfunction es el nombre del pin en
el símbolo ("IO4", "GPIO4/ADC1_CH4"...), de donde se saca el número de GPIO.
"""

from __future__ import annotations

import re
from pathlib import Path


# Una pieza por coincidencia: paréntesis, cadena (también sin cerrar al final) o símbolo.
_TOKEN = re.compile(r'[()]|"((?:[^"\\]|\\.)*\\?)(?:"|\Z)|[^\s()"]+', re.S)
_ESCAPE = re.compile(r"\\(.)", re.S)


def parse_sexpr(text: str) -> list:
    """Los árboles del archivo, como listas y cadenas. Una barra invertida en una cadena deja
    pasar el carácter siguiente tal cual. Va con una expresión regular y no carácter a carácter:
    una placa de varios megas se lee en una fracción del tiempo."""
    stack: list[list] = [[]]
    top = stack[0]
    for m in _TOKEN.finditer(text):
        tok = m.group(0)
        first = tok[0]
        if first == "(":
            top = []
            stack.append(top)
        elif first == ")":
            done = stack.pop()
            top = stack[-1]
            top.append(done)
        elif first == '"':
            value = m.group(1)
            top.append(_ESCAPE.sub(r"\1", value) if "\\" in value else value)
        else:
            top.append(tok)
    return stack[0]


def _field(node: list, key: str) -> str | None:
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == key and len(item) > 1:
            return item[1]
    return None


def _pin_name(function: str | None, pin: str | None) -> str | None:
    """El nombre del pin tal como está en el símbolo.

    Cuando un símbolo repite nombres de pin, KiCad 10 escribe en la netlist el nombre
    con el número detrás ("DN1_A7", "IO12_13", "EN_3"); ese número sobra para
    reconocer el pin y rompe la búsqueda por nombre.
    """
    if function and pin and function.endswith("_" + pin) and len(function) > len(pin) + 1:
        return function[: -len(pin) - 1]
    return function


def parse_netlist(text: str) -> list[dict]:
    """Devuelve un dict por nodo: ref, pin, pinfunction, pintype, net."""
    tree = parse_sexpr(text)
    nodes: list[dict] = []

    def walk(item):
        if not isinstance(item, list) or not item:
            return
        if item[0] == "net":
            net = _field(item, "name") or ""
            for child in item[1:]:
                if isinstance(child, list) and child and child[0] == "node":
                    nodes.append({
                        "net": net,
                        "ref": _field(child, "ref"),
                        "pin": _field(child, "pin"),
                        "pinfunction": _pin_name(_field(child, "pinfunction"),
                                                 _field(child, "pin")),
                        "pintype": _field(child, "pintype"),
                    })
            return
        for child in item[1:]:
            walk(child)

    for top in tree:
        walk(top)
    return nodes


def export_netlist_command(kicad_cli: str, schematic: Path, out: Path) -> list[str]:
    return [kicad_cli, "sch", "export", "netlist", "--format", "kicadsexpr",
            "-o", str(out), str(schematic)]


def find_esp32_refs(nodes: list[dict]) -> list[str]:
    """Referencias con al menos dos pines llamados IOx/GPIOx: candidatas a ser el ESP32."""
    from .pin_bridge import gpio_from_pin_name

    counts: dict[str, int] = {}
    for node in nodes:
        if node.get("ref") and gpio_from_pin_name(node.get("pinfunction")) is not None:
            counts[node["ref"]] = counts.get(node["ref"], 0) + 1
    return sorted((r for r, c in counts.items() if c >= 2), key=lambda r: -counts[r])


def parse_components(text: str) -> dict[str, dict]:
    """Componentes de la netlist: ref -> value, lib, part, footprint, description.

    lib y part son la biblioteca y el símbolo de KiCad tal como están en el
    esquema (por ejemplo "MCU_Espressif" y "ESP32-C3"): no se inventa nada."""
    tree = parse_sexpr(text)
    comps: dict[str, dict] = {}

    def walk(item):
        if not isinstance(item, list) or not item:
            return
        if item[0] == "comp":
            ref = _field(item, "ref")
            if ref:
                src = next((c for c in item[1:] if isinstance(c, list) and c and c[0] == "libsource"), None)
                comps[ref] = {
                    "value": _field(item, "value") or "",
                    "footprint": _field(item, "footprint") or "",
                    "lib": (_field(src, "lib") if src else None) or "",
                    "part": (_field(src, "part") if src else None) or "",
                    "description": (_field(src, "description") if src else None) or "",
                }
            return
        if item[0] == "nets":
            return
        for child in item[1:]:
            walk(child)

    for top in tree:
        walk(top)
    return comps
