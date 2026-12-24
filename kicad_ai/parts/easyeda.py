"""Huella, pines y modelo 3D de EasyEDA/LCSC, para usarlos en este equipo.

Son dibujos de terceros: se bajan para la persona que los pide y no se vuelven a publicar. En
el registro que se comparte solo queda el número de LCSC."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from .footprint import clean_pads

API = "https://easyeda.com/api/products/{}/components?version=6.4.19.5"
STEP = "https://modules.easyeda.com/qAxj6KHrDKw4blvCG8QJPs7Y/{}"
MM = 0.254                        # EasyEDA mide en décimas de pulgada partidas por cien
_SHAPES = {"RECT": "rect", "ELLIPSE": "circle", "OVAL": "oval", "POLYGON": "polygon"}


def _get(url: str, limit: int = 20_000_000) -> bytes:
    for turn in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "kicad-ai-extension"})
            with urllib.request.urlopen(req, timeout=25) as resp:  # noqa: S310 (https fijo)
                return resp.read(limit)
        except urllib.error.HTTPError as err:
            if err.code not in (403, 429, 502, 503) or turn == 2:
                raise ValueError(f"EasyEDA respondió {err.code}") from err
            time.sleep(1.5 * (turn + 1))
        except OSError as err:
            raise ValueError(f"No pude conectar con EasyEDA: {err}") from err
    raise ValueError("EasyEDA no respondió")


def parse(data: dict) -> dict:
    """{title, package, pins: [{num, name}], pads, body, model}."""
    result = data.get("result")
    if not isinstance(result, dict) or not result.get("packageDetail"):
        raise ValueError("EasyEDA no tiene dibujo de esa pieza")
    pins = []
    for shape in result["dataStr"]["shape"]:
        if shape.startswith("P~"):
            blocks = shape.split("^^")
            pins.append({"num": blocks[4].split("~")[4], "name": blocks[3].split("~")[4]})
    pack = result["packageDetail"]["dataStr"]
    ox, oy = float(pack["head"]["x"]), float(pack["head"]["y"])
    pads, body, model = [], None, None
    for shape in pack["shape"]:
        f = shape.split("~")
        if f[0] == "PAD":
            kind = _SHAPES.get(f[1], "rect")
            pad = {"num": f[8], "shape": kind, "x": (float(f[2]) - ox) * MM,
                   "y": (float(f[3]) - oy) * MM, "w": float(f[4]) * MM, "h": float(f[5]) * MM,
                   "rot": float(f[11] or 0)}
            if kind == "polygon":
                nums = [float(v) for v in f[10].split()]
                pad["points"] = [((x - ox) * MM, (y - oy) * MM) for x, y in zip(nums[::2], nums[1::2])]
            if float(f[9] or 0) > 0:
                pad["drill"] = 2 * float(f[9]) * MM
            pads.append(pad)
        elif f[0] == "SOLIDREGION" and f[1] == "99":       # capa del cuerpo
            nums = [float(v) for v in re.findall(r"-?\d+\.?\d*", f[3])]
            xs, ys = nums[::2], nums[1::2]
            body = {"w": round((max(xs) - min(xs)) * MM, 3), "l": round((max(ys) - min(ys)) * MM, 3)}
        elif f[0] == "SVGNODE":
            attrs = json.loads(shape.split("~", 1)[1]).get("attrs", {})
            if attrs.get("uuid"):
                cx, cy = (float(v) for v in str(attrs.get("c_origin", f"{ox},{oy}")).split(","))
                turn = [float(v or 0) for v in str(attrs.get("c_rotation", "0,0,0")).split(",")]
                model = {"uuid": attrs["uuid"], "name": attrs.get("title", ""),
                         "offset": [round((cx - ox) * MM, 4), round(-(cy - oy) * MM, 4),
                                    round(float(attrs.get("z") or 0) * MM, 4)],
                         "rotate": [(360 - t) % 360 for t in turn]}
    return {"title": result.get("title", ""), "package": result["packageDetail"].get("title", ""),
            "pins": pins, "pads": clean_pads(pads), "body": body, "model": model}


def fetch(lcsc: str) -> dict:
    code = "C" + re.sub(r"\D", "", str(lcsc))
    return {"lcsc": code, **parse(json.loads(_get(API.format(code))))}


def fetch_step(uuid: str, path: Path) -> Path:
    if not re.fullmatch(r"[0-9a-fA-F-]{16,64}", uuid):
        raise ValueError("Identificador de modelo 3D no válido")
    data = _get(STEP.format(uuid), 60_000_000)
    if not data.lstrip().startswith(b"ISO-10303-21"):
        raise ValueError("Lo que devolvió EasyEDA no es un modelo STEP")
    path.write_bytes(data)
    return path
