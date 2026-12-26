# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fichas de funcionamiento: con cuánta tensión trabaja y cuánta aguanta cada chip.

Una persona (o su IA) lee la hoja de datos una vez y todas las demás cargan el resultado. Cada
ficha es un JSON de `kicad_ai/fichas/datos/` en el repositorio público. El programa trae las que
había al compilarlo y una vez al día baja las nuevas.

Cada número lleva la cita literal del PDF oficial y su página. Una ficha no se acepta si la cita
no está en esa página o si el número no está en la cita (ver `check_against_pdf`). Las que la
persona crea en su equipo se usan ahí y solo salen si ella las publica.

Las fichas llegan de internet: son datos, sin código ni expresiones regulares, y cada una se
valida entera antes de usarla.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REPO = "Niko-Vanetti/kicad-ai-extension"
FOLDER = "kicad_ai/fichas/datos"
BUNDLED = Path(__file__).with_name("datos")
KINDS = ("micro", "regulador", "logica", "analogico")
DAY_S = 86400
MAX_BYTES = 20_000

# De dónde se aceptan las hojas de datos: las páginas de los propios fabricantes.
MAKERS = ("espressif.com", "raspberrypi.com", "raspberrypi.org", "st.com", "ti.com",
          "microchip.com", "analog.com", "onsemi.com", "nxp.com", "infineon.com", "nordicsemi.com",
          "renesas.com", "diodes.com", "advanced-monolithic.com", "wch-ic.com", "nexperia.com",
          "rohm.com", "vishay.com", "silabs.com", "monolithicpower.com", "gigadevice.com",
          "allegromicro.com", "melexis.com", "bosch-sensortec.com", "invensense.tdk.com",
          "maximintegrated.com", "toshiba.semicon-storage.com", "holtek.com", "wiznet.io")

# Distribuidores que guardan el PDF original del fabricante.
SELLERS = ("sparkfun.com", "adafruit.com", "mouser.com", "digikey.com", "lcsc.com", "farnell.com",
           "seeedstudio.com", "pololu.com", "waveshare.com", "arrow.com")


class FichaError(ValueError):
    """Una ficha que no se puede aceptar, con el motivo."""


def plain(text: str) -> str:
    """«ESP32-S3-WROOM-1» → «ESP32S3WROOM1»."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def pin_name(function: str) -> str:
    """KiCad añade el número al nombre del pin cuando se repite: «VDD_2» → «VDD»."""
    return re.sub(r"_\d+$", "", function.strip()).upper()


def _pin_matches(name: str, wanted: str) -> bool:
    wanted = wanted.upper()
    return name.startswith(wanted[:-1]) if wanted.endswith("*") else name == wanted


@dataclass(frozen=True)
class Rail:
    """Una entrada de alimentación: qué pines son y qué tensiones admite."""
    pins: tuple[str, ...]
    max_v: float
    min_v: float | None = None
    typ_v: float | None = None
    top_v: float | None = None        # lo más alto con lo que trabaja bien

    def has(self, function: str) -> bool:
        name = pin_name(function)
        return any(_pin_matches(name, p) for p in self.pins)


@dataclass(frozen=True)
class Ficha:
    id: str
    name: str
    maker: str
    kind: str
    parts: tuple[str, ...]            # cómo empieza el nombre de las piezas
    exclude: tuple[str, ...]
    rails: tuple[Rail, ...]
    url: str
    validated: bool = True            # publicada; False: solo está en este equipo
    note: str = ""

    def fits(self, text: str) -> int:
        """Cuántas letras del nombre reconoce; 0 si no es esta pieza."""
        name = plain(text)
        if any(name.startswith(plain(e)) for e in self.exclude):
            return 0
        best = 0
        for part in map(plain, self.parts):
            rest = name[len(part):]
            # ESP32-C61 no es un ESP32-C6.
            if name.startswith(part) and not (part[-1].isdigit() and rest[:1].isdigit()):
                best = max(best, len(part))
        return best


# ------------------------------------------------------------------ validar

_TOP = {"schema", "id", "name", "maker", "kind", "parts", "exclude", "rails", "datasheet", "note"}
_RAIL = {"pins", "max_v", "min_v", "typ_v", "top_v", "max_source", "work_source"}


def _number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 1000:
        raise FichaError(f"«{name}» tiene que ser una tensión entre 0 y 1000 V")
    return float(value)


def _texts(data: dict, key: str, pattern: str, least: int = 1) -> tuple[str, ...]:
    found = data.get(key) or []
    if not isinstance(found, list) or not least <= len(found) <= 60 or not all(
            isinstance(t, str) and re.fullmatch(pattern, t) for t in found):
        raise FichaError(f"«{key}» no es válido")
    return tuple(found)


def _host_in(url: str, hosts: tuple[str, ...]) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme in ("https", "http") and parts.port is None and not parts.username \
        and any(host == m or host.endswith("." + m) for m in hosts)


def official(url: str) -> bool:
    return _host_in(url, MAKERS)


def known(url: str) -> bool:
    """Del fabricante o de un distribuidor que publica sus PDF tal cual."""
    return _host_in(url, MAKERS + SELLERS)


def _numbers_in(quote: str) -> set[float]:
    return {float(n) for n in re.findall(r"(?<![\d.])\d+(?:\.\d+)?(?![\d])", quote)}


def _source(rail: dict, key: str, values: list[float]) -> None:
    source = rail.get(key)
    if not isinstance(source, dict) or not isinstance(source.get("page"), int) \
            or not isinstance(source.get("quote"), str) or not 12 <= len(source["quote"]) <= 600:
        raise FichaError(f"«{key}» necesita la página («page») y la cita literal («quote»)")
    missing = [v for v in values if v not in _numbers_in(source["quote"])]
    if missing:
        raise FichaError(f"La cita de «{key}» no dice {missing[0]:g} V: «{source['quote'][:90]}»")


def parse(data: dict, validated: bool = True) -> Ficha:
    """La ficha, si está completa y es coherente. Si no, FichaError con el motivo."""
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise FichaError("No es una ficha de la versión 1")
    if extra := set(data) - _TOP:
        raise FichaError("Campos que no existen: " + ", ".join(sorted(extra)))
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", str(data.get("id") or "")):
        raise FichaError("«id» va en minúsculas, con números y guiones")
    for key in ("name", "maker"):
        if not isinstance(data.get(key), str) or not 1 < len(data[key]) <= 60:
            raise FichaError(f"Falta «{key}»")
    if data.get("kind") not in KINDS:
        raise FichaError("«kind» puede ser " + ", ".join(KINDS))
    parts = _texts(data, "parts", r"[\w .+/-]{4,40}")
    if any(len(plain(p)) < 4 for p in parts):
        raise FichaError("Un nombre de pieza tan corto coincidiría con otras")
    sheet = data.get("datasheet")
    if not isinstance(sheet, dict) or not known(str(sheet.get("url") or "")):
        raise FichaError("La hoja de datos tiene que venir del fabricante o de un distribuidor conocido")
    if not re.fullmatch(r"[0-9a-f]{64}", str(sheet.get("sha256") or "")):
        raise FichaError("Falta la huella SHA-256 del PDF")
    rails = []
    if not isinstance(data.get("rails"), list) or not 1 <= len(data["rails"]) <= 12:
        raise FichaError("Falta al menos una alimentación en «rails»")
    for rail in data["rails"]:
        if not isinstance(rail, dict) or set(rail) - _RAIL:
            raise FichaError("Hay una alimentación con campos que no existen")
        pins = _texts(rail, "pins", r"[\w+./~-]{1,30}\*?")
        top = _number(rail.get("max_v"), "max_v")
        _source(rail, "max_source", [top])
        work = {k: _number(rail[k], k) for k in ("min_v", "typ_v", "top_v") if k in rail}
        if work:
            _source(rail, "work_source", list(work.values()))
        order = [work[k] for k in ("min_v", "typ_v", "top_v") if k in work] + [top]
        if order != sorted(order):
            raise FichaError("Las tensiones no están en orden: mínima, normal, de trabajo y máxima")
        rails.append(Rail(pins, top, work.get("min_v"), work.get("typ_v"), work.get("top_v")))
    note = data.get("note") or ""
    if not isinstance(note, str) or len(note) > 300:
        raise FichaError("«note» es demasiado larga")
    return Ficha(data["id"], data["name"], data["maker"], data["kind"], parts,
                 _texts(data, "exclude", r"[\w .+/-]{2,40}", 0), tuple(rails), sheet["url"],
                 validated, note)


def check_against_pdf(data: dict, pdf: str | Path) -> Ficha:
    """Comprueba cada cita contra el PDF. Es lo que impide que entre un número inventado."""
    from ..components.record import sha256_file
    from ..layout.rules import quote_in_pdf
    ficha = parse(data)
    if sha256_file(pdf) != data["datasheet"]["sha256"]:
        raise FichaError("El PDF no es el mismo del que salió la ficha: el fabricante lo cambió o "
                         "la huella está mal")
    for rail in data["rails"]:
        for key in ("max_source", "work_source"):
            source = rail.get(key)
            if source and not quote_in_pdf(str(pdf), source["page"], source["quote"]):
                raise FichaError(f"La página {source['page']} no dice «{source['quote'][:90]}»")
    return ficha


def download(url: str) -> Path:
    """El PDF de ese enlace en este equipo. Si el fabricante no lo da a un programa, su copia archivada."""
    from .hojas import obtain
    return obtain(url=url)["path"]


# ------------------------------------------------------------------ cargar

def _home() -> Path:
    from ..components.library import default_root
    return default_root().parent


def cache_dir() -> Path:
    return _home() / "fichas"


def own_dir() -> Path:
    return _home() / "fichas-propias"


def _read(folder: Path, validated: bool) -> dict[str, Ficha]:
    out = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            ficha = parse(json.loads(path.read_text(encoding="utf-8")), validated)
            if ficha.id == path.stem:
                out[ficha.id] = ficha
        except (OSError, ValueError):
            continue                    # una ficha rota no estropea las demás
    return out


def load() -> list[Ficha]:
    """Todas: las propias solo cuentan si nadie ha publicado esa pieza."""
    return list({**_read(own_dir(), False), **_read(BUNDLED, True), **_read(cache_dir(), True)}
                .values())


def find(names: list[str], fichas: list[Ficha]) -> Ficha | None:
    """La que mejor reconoce la pieza por su símbolo o su valor."""
    best = max(((max((f.fits(n) for n in names if n), default=0), f.validated, f.id, f)
                for f in fichas), default=None, key=lambda t: t[:3])
    return best[3] if best and best[0] else None


# ------------------------------------------------------------------ compartir

def _get(url: str, limit: int) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "kicad-ai-extension"})
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 (https fijo)
        data = response.read(limit + 1)
    if len(data) > limit:
        raise FichaError("La respuesta es demasiado grande")
    return data


def refresh(get=_get, force: bool = False) -> int:
    """Baja las fichas nuevas o corregidas, una vez al día. Solo lee: no envía nada."""
    if os.environ.get("KICAD_AI_NO_UPDATES"):
        return 0
    folder = cache_dir()
    stamp = folder / "revisado"
    if not force and stamp.is_file() and time.time() - stamp.stat().st_mtime < DAY_S:
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    listing = json.loads(get(f"https://api.github.com/repos/{REPO}/contents/{FOLDER}?ref=main",
                             2_000_000))
    count, names = 0, set()
    for item in listing:
        name = str(item.get("name") or "")
        if not re.fullmatch(r"[a-z0-9-]+\.json", name):
            continue
        names.add(name)
        path = folder / name
        if path.is_file() and _blob(path.read_bytes()) == item.get("sha"):
            continue
        data = get(f"https://raw.githubusercontent.com/{REPO}/main/{FOLDER}/{name}", MAX_BYTES)
        try:
            if parse(json.loads(data)).id != path.stem:
                continue
        except ValueError:
            continue
        path.write_bytes(data)
        count += 1
    for path in folder.glob("*.json"):
        if path.name not in names:      # la retiraron por estar mal
            path.unlink()
    stamp.touch()
    return count


def _blob(data: bytes) -> str:
    """La huella con la que git nombra un archivo."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def to_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def publish_link(data: dict) -> str:
    """La página de GitHub con la ficha ya escrita. La persona la revisa y la propone con su
    propia cuenta; aquí no se usa ningún token."""
    query = urllib.parse.urlencode({"filename": f"{data['id']}.json", "value": to_json(data)})
    return f"https://github.com/{REPO}/new/main/{FOLDER}?{query}"


def share(saved: str | Path, policy=None, backend_factory=None) -> dict:
    """Envía una ficha propia a la base si la persona eligió compartir siempre y hay servicio de
    subidas. Devuelve lo que hay que contarle; vacío si se queda el enlace de siempre."""
    from ..components.community import RelayBackend, SharePolicy, TryLater, backend_from_env
    path = Path(saved)
    done = path.with_suffix(".enviada")
    data = path.read_bytes()
    if done.is_file() and done.read_text(encoding="utf-8") == _blob(data):
        return {}
    if (policy or SharePolicy()).get() != "auto":
        return {}
    backend = (backend_factory or (lambda: relay_for(backend_from_env())))()
    if not isinstance(backend, RelayBackend):
        return {}
    try:
        backend.send({f"{FOLDER}/{path.name}": data})
    except TryLater as err:
        return {"shared": "later", "publish": "", "tell_user": f"La ficha ya funciona en este equipo. {str(err).capitalize()}: "
                "sale sola más tarde."}
    except ValueError as err:
        return {"shared": "no", "publish": "", "tell_user": f"La ficha ya funciona en este equipo. La base no la aceptó: {err}."}
    done.write_text(_blob(data), encoding="utf-8")
    return {"shared": "sent", "publish": "", "tell_user": "La ficha ya funciona en este equipo y la envié a la base "
            "compartida, donde se vuelve a comprobar contra el PDF."}


def relay_for(backend):
    """Las fichas van siempre por el servicio, también las de quien mantiene la base de piezas."""
    from ..components.community import SERVICE, RelayBackend
    url = SERVICE.url()
    return backend if isinstance(backend, RelayBackend) or not url else RelayBackend(url)


def save(data: dict, pdf: str | Path) -> dict:
    """Guarda en este equipo una ficha recién leída, después de comprobarla contra su PDF."""
    from ..components.record import sha256_file
    data = {"schema": 1, **data}
    data["datasheet"] = {"url": str((data.get("datasheet") or {}).get("url") or ""),
                         "sha256": sha256_file(pdf)}
    ficha = check_against_pdf(data, pdf)
    path = own_dir() / f"{ficha.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_json(data), encoding="utf-8", newline="\n")
    return {"saved": str(path), "publish": publish_link(data),
            "tell_user": f"Guardé la ficha de {ficha.name} y ya la uso en este equipo. Si quieres "
                         "que la tengan los demás, abre el enlace y pulsa «Propose new file»: "
                         "antes de entrar se vuelve a comprobar contra el PDF."}
