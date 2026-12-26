"""Lo que se ve de cada placa en la simulación real: su modelo 3D y dónde tiene los conectores, LED y pulsadores.

El modelo lo saca kicad-cli del .kicad_pcb guardado, con pistas y serigrafía, y queda en la caché hasta que la placa
cambie. Las posiciones van en milímetros de la hoja, que es también donde kicad-cli deja las piezas del modelo.
Los módulos comprados y las carcasas llegan en STEP, STL o VRML: `thing_model` los pasa al mismo formato.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import subprocess
from pathlib import Path

from ..fab.pcbfile import _child, _children, _footprint, parse_sexpr
from ..modules.sexpr import quote, without_fill
from .panel import PanelSimError, find_kicad_cli

EXPORT_S = 180
MODEL_KINDS = (".step", ".stp", ".step.gz", ".stpz", ".wrl", ".stl", ".glb")
MAX_STL_MB = 200

_COLOURS = {"red": r"red|roj[oa]", "green": r"green|verde", "blue": r"blue|azul", "yellow": r"yellow|amarill[oa]",
            "orange": r"orange|naranja|ambar|ámbar|amber", "white": r"white|blanc[oa]"}


def cache_folder() -> Path:
    folder = Path(os.environ.get("KICAD_AI_HOME") or Path.home() / ".kicad-ai") / "cache" / "mesa"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _slot(path: Path) -> tuple[Path, Path]:
    """El .glb y el .json de este archivo tal como está ahora; los de antes se borran."""
    info = path.stat()
    who = hashlib.sha1(str(path.resolve()).lower().encode()).hexdigest()[:16]
    now = f"{who}-4-{info.st_mtime_ns:x}-{info.st_size:x}"
    folder = cache_folder()
    for old in folder.glob(f"{who}-*"):
        if not old.name.startswith(now):
            old.unlink(missing_ok=True)
    return folder / f"{now}.glb", folder / f"{now}.json"


def _export(pcb: Path, out: Path, kicad_cli: str | None, *options: str) -> None:
    cli = find_kicad_cli(kicad_cli)
    if not cli:
        raise PanelSimError("No se encontró kicad-cli, que es quien hace el modelo 3D de la placa.")
    part = out.with_name(out.stem + ".parte.glb")
    try:
        done = subprocess.run([cli, "pcb", "export", "glb", "-f", *options, "-o", str(part), str(pcb)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=EXPORT_S,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as err:
        raise PanelSimError(f"KiCad tardó más de {EXPORT_S // 60} minutos en hacer el modelo 3D.") from err
    if not part.is_file():
        raise PanelSimError("KiCad no pudo hacer el modelo 3D: " + ((done.stderr or done.stdout).strip()[-300:] or "sin motivo"))
    part.replace(out)


def _drawn(glb: Path) -> set[str]:
    """Las referencias que tienen modelo dentro del .glb."""
    with glb.open("rb") as file:
        head = file.read(20)
        data = json.loads(file.read(struct.unpack_from("<I", head, 12)[0]))
    return {node["name"] for node in data.get("nodes") or [] if node.get("children") and node.get("name")}


# ---- las piezas ----
_RADIO = re.compile(r"(?i)nrf24|nrf5[23]|esp32|esp8266|esp-\d\d|lora|rfm\d|sx12\d\d|cc1101|hc-?12|xbee|si44\d\d")


def _kind(ref: str, lib_id: str, value: str = "") -> str:
    prefix = re.match(r"[A-Za-z]*", ref)[0].upper()
    if "LED" in lib_id.upper() and prefix in ("D", "LED", "LD"):
        return "led"
    if prefix in ("SW", "S", "BTN", "KEY") or re.search(r"(^|:)(SW_|Button)", lib_id):
        return "switch"
    if prefix in ("J", "P", "X", "CN", "CON", "CONN", "TB", "BT", "USB") or re.match(r"(Connector|TerminalBlock)", lib_id):
        return "connector"
    return "radio" if _RADIO.search(f"{value} {lib_id}") else ""


def _colour(words: str) -> str:
    return next((name for name, words_of in _COLOURS.items() if re.search(rf"(?i)(?<![a-z])({words_of})(?![a-z])", words)), "")


def _place(fp, x: float, y: float) -> tuple[float, float]:
    """De la huella a la hoja: KiCad gira al revés que las agujas, con la Y hacia abajo."""
    a = math.radians(fp.rotation)
    return fp.x + x * math.cos(a) + y * math.sin(a), fp.y - x * math.sin(a) + y * math.cos(a)


def _mouth(fp) -> list[int] | None:
    """Hacia qué lado de la hoja se enchufa un conector tumbado: [dx, dy]. None si se enchufa por arriba."""
    if not re.search(r"TerminalBlock|Horizontal|USB|JST.*_S\d+B|Barrel", fp.lib_id):
        return None
    # Las huellas de KiCad miran hacia abajo; las tiras de pines tumbadas y los jack, de lado.
    x, y = (1, 0) if "PinHeader" in fp.lib_id else (-1, 0) if re.search("PinSocket|Barrel", fp.lib_id) else (0, 1)
    x, y = _place(fp, x, -y if fp.bottom else y)
    return [round(x - fp.x, 3), round(y - fp.y, 3)]


def _outline(node, fp) -> list[float]:
    """Lo que ocupa la huella, por su contorno de colocación: [x0, y0, x1, y1] sin girar."""
    xs, ys = [], []
    for shape in node[1:]:
        if not (isinstance(shape, list) and shape and str(shape[0]).startswith("fp_")):
            continue
        layer = _child(shape, "layer")
        if not layer or not str(layer[1]).endswith(".CrtYd"):
            continue
        points = [p for key in ("start", "end", "center") for p in _children(shape, key)]
        points += [p for group in _children(shape, "pts") for p in _children(group, "xy")]
        xs += [float(p[1]) for p in points]
        ys += [float(p[2]) for p in points]
    for pad in () if xs else _children(node, "pad"):
        at, size = _child(pad, "at"), _child(pad, "size")
        if at and size:
            half = max(float(size[1]), float(size[2])) / 2
            xs += [float(at[1]) - half, float(at[1]) + half]
            ys += [float(at[2]) - half, float(at[2]) + half]
    return [min(xs), min(ys), max(xs), max(ys)] if xs else [-1.0, -1.0, 1.0, 1.0]


def parts_of(text: str) -> list[dict]:
    """[{ref, value, kind, x, y, turn, bottom, box, pads: [{n, net, name, x, y}], color}] de una placa."""
    out = []
    for node in _children(parse_sexpr(without_fill(text)), "footprint"):
        fp = _footprint(node)
        if fp is None:
            continue
        kind = _kind(fp.ref, fp.lib_id, fp.value)
        part = {"ref": fp.ref, "value": fp.value, "kind": kind, "x": fp.x, "y": fp.y, "turn": fp.rotation,
                "bottom": fp.bottom, "dnp": fp.dnp, "box": [round(v, 3) for v in _outline(node, fp)], "pads": []}
        if kind == "connector":
            part["mouth"] = _mouth(fp)
        if kind == "led":
            part["color"] = _colour(" ".join([fp.value, *map(str, fp.fields.values()), fp.lib_id])) or "red"
        for pad in _children(node, "pad") if kind in ("connector", "led", "switch") else ():
            at, net, func = _child(pad, "at"), _child(pad, "net"), _child(pad, "pinfunction")
            if not at or not pad[1] or any(p["n"] == pad[1] for p in part["pads"]):
                continue
            x, y = _place(fp, float(at[1]), float(at[2]))
            part["pads"].append({"n": pad[1], "net": str(net[-1]) if net and len(net) > 1 else "",
                                 "name": str(func[1]) if func and len(func) > 1 else "", "x": round(x, 3), "y": round(y, 3)})
        out.append(part)
    return out


def board_view(pcb: str | Path, kicad_cli: str | None = None) -> dict:
    """{glb, parts, missing}: el modelo y las piezas. `glb` va vacío si todavía no hay placa que dibujar."""
    path = Path(pcb).with_suffix(".kicad_pcb")
    if not path.is_file():
        return {"glb": "", "parts": [], "note": "Esta parte del proyecto todavía no tiene PCB."}
    glb, about = _slot(path)
    if glb.is_file() and about.is_file():
        try:
            return {"glb": str(glb), **json.loads(about.read_text(encoding="utf-8"))}
        except ValueError:
            pass
    text = path.read_text(encoding="utf-8")
    if "(footprint" not in text and "Edge.Cuts\"" not in re.sub(r'\(layers.*?\n\t\)', "", text, count=1, flags=re.S):
        return {"glb": "", "parts": [], "note": "La PCB todavía está vacía."}
    parts = parts_of(text)
    _export(path, glb, kicad_cli, "--subst-models", "--include-tracks", "--include-pads", "--include-silkscreen",
            "--include-soldermask", "--include-zones")
    drawn = _drawn(glb)
    for part in parts:
        part["model"] = part["ref"] in drawn
    view = {"parts": [p for p in parts if p["kind"] or not p["model"]]}
    about.write_text(json.dumps(view, ensure_ascii=False), encoding="utf-8")
    return {"glb": str(glb), **view}


# ---- lo que no es una placa: carcasas y módulos comprados ----
def _stl_triangles(data: bytes) -> bytes:
    """Los vértices de un STL, de texto o binario, seguidos y en float32."""
    if len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        return b"".join(data[at + 12:at + 48] for at in range(84, len(data), 50))
    points = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
    if not points or len(points) % 3:
        raise PanelSimError("Ese STL está vacío o dañado.")
    try:
        return struct.pack(f"<{len(points) * 3}f", *(float(v) for p in points for v in p))
    except ValueError as err:
        raise PanelSimError("Ese STL está vacío o dañado.") from err


def _stl_to_glb(source: Path, out: Path) -> None:
    """STL (milímetros, Z arriba) a glTF (metros, Y arriba), con la normal de cada cara calculada al dibujar."""
    if source.stat().st_size > MAX_STL_MB * 1e6:
        raise PanelSimError(f"Ese STL pasa de {MAX_STL_MB} MB: expórtalo con menos detalle.")
    points = _stl_triangles(source.read_bytes())
    count = len(points) // 12
    xyz = memoryview(points).cast("f")
    low = [min(xyz[k::3]) for k in range(3)]
    high = [max(xyz[k::3]) for k in range(3)]
    if not all(map(math.isfinite, low + high)):
        raise PanelSimError("Ese STL está vacío o dañado.")
    head = json.dumps({
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        # De Z arriba a Y arriba y de milímetros a metros.
        "nodes": [{"mesh": 0, "name": source.stem, "rotation": [-math.sqrt(0.5), 0, 0, math.sqrt(0.5)], "scale": [0.001] * 3}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "material": 0}]}],
        "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [0.52, 0.55, 0.60, 1.0]}}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": count, "type": "VEC3", "min": low, "max": high}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(points)}], "buffers": [{"byteLength": len(points)}],
    }).encode()
    head += b" " * (-len(head) % 4)
    out.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(head) + len(points)) + struct.pack("<I4s", len(head), b"JSON")
                    + head + struct.pack("<I4s", len(points), b"BIN\0") + points)


def thing_model(file: str | Path, kicad_cli: str | None = None) -> str:
    """El .glb de un módulo o una carcasa. Lo que no es STL lo convierte KiCad, puesto en una placa vacía."""
    source = Path(file)
    if not source.is_file():
        raise PanelSimError(f"No está el archivo {source.name}.")
    if not source.name.lower().endswith(MODEL_KINDS):
        raise PanelSimError("Se pueden poner modelos STEP, STL, WRL o GLB.")
    if source.suffix.lower() == ".glb":
        return str(source)
    glb, _about = _slot(source)
    if glb.is_file():
        return str(glb)
    if source.suffix.lower() == ".stl":
        _stl_to_glb(source, glb)
        return str(glb)
    board = glb.with_name(glb.stem + ".parte.kicad_pcb")
    board.write_text(
        '(kicad_pcb (version 20241229) (generator "kicad-ai") (general (thickness 1.6)) (paper "A4")\n'
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n(net 0 "")\n'
        '(footprint "mesa:pieza" (layer "F.Cu") (at 0 0) (property "Reference" "U1" (at 0 0 0) (layer "F.Cu"))\n'
        f'(model {quote(source.resolve().as_posix())} (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))))\n',
        encoding="utf-8")
    try:
        _export(board, glb, kicad_cli, "--no-board-body")
        if not _drawn(glb):
            glb.unlink(missing_ok=True)
            raise PanelSimError(f"KiCad no pudo leer el modelo {source.name}.")
    finally:
        board.unlink(missing_ok=True)
    return str(glb)
