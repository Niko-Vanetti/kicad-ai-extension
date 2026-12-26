# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""Elige en la tienda la pieza más barata que cumple, antes de hacer la placa.

El coste es el de la tirada entera: precio por cantidad más el cargo de la fábrica por cada pieza distinta que
no tiene ya en sus máquinas. Lo que no se puede comprobar con los datos de la tienda no se elige solo: se dan
candidatas y decide quien puede leer el datasheet."""

from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from ..pcb import huellas
from ..sim.stimulus import is_ground, supply_volts
from ..sim.values import quantity
from .stock import PartInfo, StockSource, valid_part_number
from .substitutes import parse_specs

SPARE = 1.1                     # merma al montar
METRIC = {"0402": "0402_1005", "0603": "0603_1608", "0805": "0805_2012", "1206": "1206_3216", "1210": "1210_3225",
          "1812": "1812_4532", "2010": "2010_5025", "2512": "2512_6332", "2410": "2410_6125"}
SIZES = list(METRIC)
# Lo que aguanta como mucho cada tamaño: hay fichas de la tienda con la potencia mal puesta.
_WATTS = {"0402": 0.1, "0603": 0.25, "0805": 0.5, "1206": 0.75, "1210": 1.0, "1812": 1.0, "2010": 1.5, "2512": 3.0}
_CASES = {"SMA": "Diode_SMD:D_SMA", "SMB": "Diode_SMD:D_SMB", "SMC": "Diode_SMD:D_SMC", "SOD-123": "Diode_SMD:D_SOD-123",
          "SOD-123F": "Diode_SMD:D_SOD-123F", "SOD-123FL": "Diode_SMD:D_SOD-123F", "SOD-323": "Diode_SMD:D_SOD-323",
          "SOD-523": "Diode_SMD:D_SOD-523"}
_CANS = [(d, h) for d in ("4", "5", "6.3") for h in ("5.4",)] + [("6.3", "7.7"), ("8", "10.2"), ("8", "10.5"), ("8", "10"), ("10", "10.2"),
                                                               ("10", "10.5"), ("10", "10"), ("12.5", "13.5"), ("16", "16.5")]
# Lo que un fabricante añade al número para decir cómo viene embalado. Cualquier otra cola es otra pieza.
_REEL = re.compile(r"(?i)(R|T|TR|RL|RLG|RG4|G4|E4|TRPBF|PBF|TRG|-?REEL7?|-?TR|/TR\d*|-13-F|-7-F|-13|-7|#PBF|#TRPBF|\+|\+T)?")
_MAKERS = {"ti": "texas", "st": "stmicro", "nxp": "nxp", "onsemi": "onsemi", "analog": "analogdevices", "infineon": "infineon"}


class CannotShop(ValueError):
    pass


@dataclass
class Need:
    """Lo que el esquema pide a una pieza."""
    ref: str
    lib: str
    value: str
    pins: list[tuple[str, str]]             # (número, red)
    footprint: str = ""
    datasheet: str = ""
    part: str = ""                          # número de la tienda que ya lleva
    volts: float | None = None              # lo más que ve entre patillas
    volts_known: bool = False
    watts: float = 0.0
    amps: float = 0.0

    @property
    def name(self) -> str:
        return self.lib.partition(":")[2]

    @property
    def kind(self) -> str:
        lib, _, name = self.lib.partition(":")
        if lib == "Device":
            for kind, words in (("R", r"R(_Small|_US|_Small_US)?$"), ("CP", r"(C_Polarized|CP)"), ("C", r"C(_Small)?$"),
                                ("L", r"L(_|$)"), ("F", r"Fuse"), ("D", r"D(_|$)"), ("LED", r"LED")):
                if re.match(words, name):
                    return kind
        if lib == "Switch" and name.startswith("SW_Push"):
            return "SW"
        if lib.startswith("Connector"):
            return "J"
        return "U"

    @property
    def key(self) -> tuple:
        # El texto de un botón o de un conector dice para qué es, no qué pieza es.
        what = "" if self.kind == "SW" else huellas.pick(self.lib, self.value, len(self.pins)) if self.kind == "J" else self.value.strip()
        return self.kind, self.lib, what, self.footprint, self.volts, round(self.watts, 3), len(self.pins)


@dataclass
class Pick:
    info: PartInfo
    footprint: str
    why: str = ""
    maker: str = ""


@dataclass
class Shopping:
    chosen: dict[str, Pick] = field(default_factory=dict)
    ask: list[dict] = field(default_factory=list)
    notes: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------- lo que ve cada pieza

def volts_of(net: str, said: dict[str, float]) -> float | None:
    leaf = net.rsplit("/", 1)[-1]
    for name in (net.lower(), leaf.lower()):
        if name in said:
            return said[name]
    return 0.0 if is_ground(net) else supply_volts(net)


def needs_of(parts: list[dict], volts: dict[str, float] | None = None, amps: dict[str, float] | None = None) -> list[Need]:
    said = {k.lower(): float(v) for k, v in (volts or {}).items()}
    flow = {k.lower(): float(v) for k, v in (amps or {}).items()}
    nets = {n for p in parts for _, n in p["nets"] if n}
    for p in parts:                         # una batería de 3 celdas llega a 12,6 V, aunque la llamen de 12
        if (m := re.search(r"(?i)(?:^|[^A-Z0-9])(\d{1,2})S(?:[^A-Z0-9]|$)", p["value"])) and p["lib"].startswith("Connector"):
            for _, n in p["nets"]:
                if n and not is_ground(n) and volts_of(n, {}) != 0:
                    said.setdefault(n.lower(), int(m[1]) * 4.2)
    top = max([abs(v) for n in nets if (v := volts_of(n, said)) is not None] or [0]) or None
    out = []
    for p in parts:
        fields = {k.lower(): v for k, v in (p.get("fields") or {}).items()}
        pins = [(str(a), b) for a, b in p["nets"]]
        need = Need(p["ref"], p["lib"], p["value"], pins, p.get("footprint", ""), fields.get("datasheet", ""))
        need.part = next((v.strip().upper() for k in ("lcsc", "jlcpcb part #", "lcsc part #", "lcsc part") if (v := fields.get(k)) and valid_part_number(v)), "")
        seen = [volts_of(n, said) for _, n in pins if n]
        known = [v for v in seen if v is not None]
        need.volts_known = bool(seen) and len(known) == len(seen)
        need.volts = max(known) - min(known) if need.volts_known else top
        need.amps = max([flow.get(n.lower(), flow.get(n.rsplit("/", 1)[-1].lower(), 0)) for _, n in pins if n] or [0])
        if need.kind == "R" and need.volts_known and need.volts:
            ohms = quantity(need.value)
            need.watts = need.volts ** 2 / ohms if ohms else 0.0
        out.append(need)
    return out


# ---------------------------------------------------------------- qué cumple

def cost(info: PartInfo, count: int, fee: float, free: set[str] = frozenset()) -> float:
    each = info.unit_price(count)
    if each is None:
        return math.inf
    return each * count + (fee if info.library_type == "extended" and info.lcsc not in free else 0)


def _size(package: str) -> str:
    return next((s for s in SIZES if re.fullmatch(rf"{s}([ (].*)?", package.strip())), "")


def _said_watts(text: str) -> float:
    if m := re.search(r"\b1/(\d+)\s*W", text):
        return 1 / int(m[1])
    return huellas.number(text, "W") or 0.0


def _tolerance(text: str) -> float | None:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", text)
    return float(m[1].replace(",", ".")) if m else None


def _resistors(need: Need, src, smallest: str) -> list[tuple[PartInfo, str]]:
    ohms = quantity(need.value)
    if ohms is None:
        raise CannotShop(f"no entiendo el valor «{need.value}»")
    asked, tol = _said_watts(need.value), min(_tolerance(need.value) or 1.0, 5.0)
    watts = max(asked, need.watts * 2, 0.05)            # el doble de lo que disipa
    out = []
    for item, info in src.table("resistors", resistance=f"{ohms:.12g}"):
        size, specs = _size(info.package), parse_specs(info.description)
        if not size or SIZES.index(size) < SIZES.index(smallest) or item.get("is_potentiometer") or item.get("is_multi_resistor_chip"):
            continue
        rated = specs.get("power")
        if rated is None and (w := item.get("power_watts")):
            rated = w if w <= 10 else w / 1000           # la tabla mezcla vatios y milivatios
        most = item.get("tolerance_fraction")
        if rated is None or min(rated, _WATTS[size]) < watts * 0.99 or most is None or most * 100 > tol * 1.001:
            continue
        if ohms and "resistance" in specs and abs(specs["resistance"] / ohms - 1) > 0.002:
            continue
        limit = item.get("max_overload_voltage") or specs.get("voltage")
        if need.volts_known and need.volts and limit and limit < need.volts:
            continue
        out.append((info, f"Resistor_SMD:R_{METRIC[size]}Metric"))
    return out


def _ceramics(need: Need, src, smallest: str) -> list[tuple[PartInfo, str]]:
    farads = quantity(need.value)
    if not farads or farads > 1e-3:
        raise CannotShop(f"no entiendo el valor «{need.value}»")
    asked, real = huellas.number(need.value, "V") or 0, need.volts or 0
    # Un cerámico X5R o X7R grande pierde media capacidad cerca de su tensión: se compra al doble.
    volts = max(asked, real * (2.0 if farads >= 0.99e-6 else 1.5), 0 if asked or real else 25)
    wants = re.search(r"\b(C0G|NP0|X7R|X7S|X5R|X6S|X8R)\b", need.value.upper())
    fine = {"C0G", "NP0"} if (wants and wants[1] in ("C0G", "NP0")) or farads < 1e-9 else {"C0G", "NP0", "X7R", "X7S", "X8R"} \
        if wants and wants[1] != "X5R" else {"C0G", "NP0", "X7R", "X7S", "X8R", "X5R", "X6S"}
    usual = _size(huellas.pick("Device:C", need.value).partition(":C_")[2][:4])
    least = max(SIZES.index(smallest), SIZES.index(usual) if farads >= 0.99e-6 and usual else 0)
    out = []
    for item, info in src.table("capacitors", capacitance=f"{farads:.12g}"):
        size, specs = _size(info.package), parse_specs(info.description)
        kind = str(item.get("temperature_coefficient") or specs.get("dielectric") or "").upper()
        rated = specs.get("voltage") or item.get("voltage_rating")
        if not size or SIZES.index(size) < least or kind not in fine or not rated or rated < volts * 0.999:
            continue
        # El nombre del dieléctrico tiene que ser creíble: no hay C0G de microfaradios en estos tamaños.
        if kind in ("C0G", "NP0") and farads > 1.1e-7 or "capacitance" in specs and abs(specs["capacitance"] / farads - 1) > 0.01:
            continue
        if (item.get("tolerance_fraction") or 0.2) > (_tolerance(need.value) or 20) / 100 + 1e-6:
            continue
        out.append((info, f"Capacitor_SMD:C_{METRIC[size]}Metric"))
    return out


def _cans(need: Need, src, smallest: str) -> list[tuple[PartInfo, str]]:
    farads = quantity(need.value)
    if not farads:
        raise CannotShop(f"no entiendo el valor «{need.value}»")
    volts = max(huellas.number(need.value, "V") or 0, (need.volts or 0) * 1.25)
    if not volts:
        raise CannotShop("no sé qué tensión aguanta: dila en volts")
    out = []
    asks = [{"capacitance": f"{farads:.12g}", "package": f"SMD,D{d}xL{h}mm"} for d, h in _CANS]
    for item, info in (row for rows in src.tables("capacitors", asks) for row in rows):
        m = re.fullmatch(r"SMD,D([\d.]+)xL([\d.]+)mm", info.package)
        rated = parse_specs(info.description).get("voltage") or item.get("voltage_rating")
        if not m or not rated or rated < volts * 0.999 or str(item.get("capacitor_type")) == "ceramic":
            continue
        name = src.like("Capacitor_SMD", rf"CP_Elec_{re.escape(m[1])}x([\d.]+)", float(m[2]))
        if name:
            out.append((info, name))
    return out


def _coils(need: Need, src, smallest: str) -> list[tuple[PartInfo, str]]:
    henries, amps = quantity(need.value), max(huellas.number(need.value, "A") or 0, need.amps)
    if not henries or not amps or "errite" in need.name:
        raise CannotShop("di qué corriente aguanta en su valor (p. ej. «10uH 5A») o elige una")
    text = f"{henries * 1e6:g}uH"
    out = []
    for info in src.search(text, limit=100) + src.search(f"{text} {amps:g}A", limit=100):
        if "ower" not in info.subcategory and "olding" not in info.subcategory:
            continue
        flows = [float(a) / (1000 if m else 1) for a, m in re.findall(r"(?<![\w.@])(\d+(?:\.\d+)?)(m?)A\b", info.description)]
        # La ficha da dos corrientes, la de calentamiento y la de saturación: manda la menor.
        if abs(parse_specs(info.description).get("inductance", 0) / henries - 1) < 0.01 and flows and min(flows) >= amps:
            out.append((info, ""))
    return list({i.lcsc: (i, f) for i, f in out}.values())


def _fuses(need: Need, src, smallest: str) -> list[tuple[PartInfo, str]]:
    amps = huellas.number(need.value, "A")
    if not amps or not need.volts:
        raise CannotShop("hace falta su corriente en el valor y la tensión de su red en volts")
    resettable = "oly" in need.name or "PTC" in need.value.upper()
    out = []
    for item, info in (row for rows in src.tables("fuses", [{"current_rating": f"{amps:g}", "package": s} for s in ("1206", "1812", "2410", "")])
                       for row in rows):
        size = _size(info.package)
        if size not in ("1206", "1812", "2410") or bool(item.get("is_resettable")) != resettable or item.get("current_rating") != amps \
                or (item.get("voltage_rating") or 0) < need.volts * 1.2:
            continue
        out.append((info, "Fuse:Fuse_Littelfuse-NANO2-451_453" if size == "2410" else f"Fuse:Fuse_{METRIC[size]}Metric"))
    return out


def _buttons(need: Need, src, smallest: str) -> list[tuple[PartInfo, str]]:
    return [(info, "") for item, info in src.table("switches") if info.subcategory in ("", "Tactile Switches")
            and "Tactile" in str(item.get("switch_type")) and info.package.startswith("SMD") and item.get("pin_count") in (2, None)]


def _connectors(need: Need, src, smallest: str) -> list[tuple[PartInfo, str]]:
    if "USB_C" in need.name:            # KiCad trae la huella oficial de unas cuantas; sus pads se llaman como los pines
        ways = 16 if "16P" in need.name else 6 if "6P" in need.name else 24
        return [(info, name) for item, info in src.table("usb_c_connectors")
                if item.get("number_of_contacts") == ways and item.get("gender") != "Male" and (name := src.named(info.mfr))]
    usual = need.footprint or huellas.pick(need.lib, need.value, len(need.pins))
    m = re.search(r"_1x(\d+)_P([\d.]+)mm", usual)
    if not m:
        raise CannotShop("busca el conector que quieres y ponlo en picks")
    ways, pitch = int(m[1]), float(m[2])
    screw = "TerminalBlock" in usual
    kind = ("Screw Terminal Blocks",) if screw else ("Pin Headers",)
    found = src.search(f"{pitch:g}mm {ways}P", limit=100) if screw else [i for _, i in src.table("headers", num_pins=ways)]
    out = []
    for info in found:
        text = f"{info.description} {info.package}"
        flows = [float(a) for a in re.findall(r"(?<![\w.])(\d+(?:\.\d+)?)A\b", info.description)]
        if info.subcategory and info.subcategory not in kind or screw and not info.subcategory or f"{pitch:g}mm" not in text or not re.search(rf"\b1x{ways}P\b", text) \
                or need.amps and (not flows or min(flows) < need.amps):
            continue
        out.append((info, usual))
    return out


def _case(package: str) -> str:
    """«DO-214AA(SMB)» y «SMB(DO-214AA)» son la misma: SMB."""
    words = re.split(r"[()\s,]+", package.strip().upper())
    return next((w for w in words if w in _CASES), "")


def _exact(need: Need, src, smallest: str) -> list[tuple[PartInfo, str]]:
    """La misma pieza por su número: solo cambia cómo viene embalada."""
    mpn = need.value.strip().split()[0] if need.value.strip() else ""
    if not re.fullmatch(r"(?i)(?=.*\d)(?=.*[A-Z])[A-Z0-9][\w./#+-]{4,}", mpn):
        raise CannotShop("su valor no es un número de pieza")
    out = []
    for info in src.search(mpn, limit=60):
        if info.mfr.upper().startswith(mpn.upper()) and _REEL.fullmatch(info.mfr[len(mpn):]):
            out.append((info, need.footprint or _CASES.get(_case(info.package), "")))
    return out


_WAYS = {"R": _resistors, "C": _ceramics, "CP": _cans, "L": _coils, "F": _fuses, "SW": _buttons, "J": _connectors}


# ---------------------------------------------------------------- la tienda y las huellas

class Store:
    """La fuente de piezas, más las huellas que hay en este equipo."""

    def __init__(self, source: StockSource, libs=None) -> None:
        self.source, self._libs = source, libs
        self._official: dict[str, str] = {}
        self.trouble = ""

    @property
    def libs(self):
        if self._libs is None:
            from ..modules.kicad_libs import LibIndex
            self._libs = LibIndex()
        return self._libs

    def search(self, text: str, limit: int = 60) -> list[PartInfo]:
        find = getattr(self.source, "find", None)
        return find(text) if find else self.source.search(text, limit=limit)

    def table(self, name: str, **filters) -> list[tuple[dict, PartInfo]]:
        table = getattr(self.source, "table", None)
        if table is None:
            raise CannotShop("esta tienda no deja buscar por valor")
        rows = table(name, **filters)
        if name in ("resistors", "capacitors"):         # las básicas no siempre salen entre las primeras
            rows = rows + table(name, **filters, is_basic="true") + table(name, **filters, is_preferred="true")
        return list({info.lcsc: (item, info) for item, info in rows}.values())

    def tables(self, name: str, asks: list[dict]) -> list[list[tuple[dict, PartInfo]]]:
        table = getattr(self.source, "table", None)
        if table is None:
            raise CannotShop("esta tienda no deja buscar por valor")
        with ThreadPoolExecutor(4) as pool:
            return list(pool.map(lambda a: table(name, **a), asks))

    def like(self, lib: str, pattern: str, height: float) -> str:
        """La huella de ese diámetro con la altura más parecida: los pads dependen del diámetro."""
        found = [(abs(float(m[1]) - height), n) for n in self.libs.footprint_names(lib) if (m := re.fullmatch(pattern, n))]
        best = min(found, default=(9, ""))
        return f"{lib}:{best[1]}" if best[0] <= 3 else ""

    def numbers(self, footprint: str) -> set[str] | None:
        info = self.libs.footprint(footprint)
        return {p["number"] for p in info.pads if p["number"]} if info else None

    def named(self, mpn: str) -> str:
        """La huella oficial de KiCad que lleva el número de esta pieza en su nombre."""
        want = re.sub(r"[^A-Z0-9]", "", mpn.upper())
        if len(want) < 6:
            return ""
        if not self._official:
            self._official = {re.sub(r"[^A-Z0-9]", "", name.upper()): f"{lib}:{name}" for lib in list(self.libs.fp)
                              if lib.startswith(("Connector_USB", "Button_Switch", "Inductor_SMD", "Connector_JST", "Crystal", "RF_Module"))
                              for name in self.libs.footprint_names(lib)}
        return next((full for name, full in self._official.items() if want in name), "")

    def from_shop(self, info: PartInfo, pins: set[str]) -> tuple[str, str]:
        """(huella, por qué no). La que publica la tienda para ese número, si sus pads son los pines del símbolo."""
        from ..parts import easyeda, shelf
        try:
            got = easyeda.fetch(info.lcsc)
        except (ValueError, KeyError, IndexError) as err:
            return "", str(err)
        pads = {p["num"] for p in got["pads"] if p["num"]}
        if not pins <= pads or pads - pins - {"EP", "0"}:
            return "", f"los pads de su huella ({', '.join(sorted(pads)[:8])}) no son los pines del símbolo"
        return shelf.keep_footprint(info.mfr, got, info.description), ""

    def maker(self, info: PartInfo) -> str:
        from ..parts import easyeda
        try:
            return easyeda.maker(info.lcsc)
        except ValueError as err:
            self.trouble = str(err)             # sin contestar no se sabe: se dice y se repite
        except KeyError:
            pass
        return ""


def fits(need: Need, footprint: str, store: Store) -> bool:
    """Todos los pines conectados del símbolo tienen su pad."""
    pads = store.numbers(footprint)
    return pads is not None and {n for n, net in need.pins if net and not net.startswith("unconnected-")} <= pads


def _footprint(need: Need, info: PartInfo, given: str, store: Store) -> tuple[str, str]:
    for one in (given, _CASES.get(_case(info.package), "") if need.kind in ("D", "U") else "", store.named(info.mfr)):
        if one and fits(need, one, store):
            return one, ""
    return store.from_shop(info, {n for n, _ in need.pins})


def _same_maker(need: Need, maker: str) -> bool | None:
    """¿La hace la marca del datasheet del esquema? None: no se sabe."""
    m = re.search(r"https?://(?:[\w-]+\.)*?([\w-]+)\.(?:com|net|org|cn|io)(?:\.\w+)?/", need.datasheet)
    if not m or not maker:
        return None
    site, name = m[1].lower(), re.sub(r"[^a-z0-9]", "", maker.lower())
    short = re.sub(r"[^a-z0-9]", "", maker.split("(")[0].lower())
    if site in ("lcsc", "szlcsc", "mouser", "digikey", "alldatasheet", "jlcpcb"):
        return None
    return short == site or _MAKERS.get(site, site) in name or len(short) >= 4 and site.startswith(short[:6])


def _show(info: PartInfo, count: int, fee: float) -> dict:
    return {"lcsc": info.lcsc, "mpn": info.mfr, "encapsulado": info.package, "stock": info.stock, "tipo": info.library_type,
            "cuesta_usd": round(cost(info, count, fee), 2), "datos": info.description[:160]}


def shop(needs: list[Need], source: StockSource, boards: int = 5, fee: float = 3.07, picks: dict[str, str] | None = None,
         searches: dict[str, str] | None = None, skip: list[str] = (), smallest: str = "0603", libs=None, say=lambda text: None) -> Shopping:
    """picks: {ref: número de la tienda} que ya decidió la IA. searches: {ref: texto} para buscar otra cosa."""
    store, out = Store(source, libs), Shopping()
    picks = {k: v.strip().upper() for k, v in (picks or {}).items()}
    groups: dict[tuple, list[Need]] = {}
    for need in needs:
        if need.ref not in skip:
            groups.setdefault((need.key, picks.get(need.ref) or need.part, (searches or {}).get(need.ref, "")), []).append(need)

    def ask(same: list[Need], count: int, why: str, options: list[PartInfo] = ()) -> dict:
        need = same[0]
        options = list({i.lcsc: i for i in options if (i.stock or 0) >= count and i.prices}.values())
        options.sort(key=lambda i: cost(i, count, fee))
        makers = {i.lcsc: store.maker(i) for i in options[:3]} if need.kind == "U" else {}
        return {"refs": sorted(n.ref for n in same), "valor": need.value, "simbolo": need.lib, "por_que": why,
                **({"tension_V": round(need.volts, 2)} if need.volts else {}),
                "candidatas": [_show(i, count, fee) | ({"marca": m} if (m := makers.get(i.lcsc)) else {}) for i in options[:6]]}

    def seek(item) -> tuple[list[Need], int, list[tuple[PartInfo, str]], dict | None]:
        (_, wanted, text), same = item
        need, count = same[0], math.ceil(len(same) * boards * SPARE)
        try:
            if wanted:
                info = source.get(wanted)
                if info is None:
                    return same, count, [], ask(same, count, f"{wanted} no está en la tienda")
                if (info.stock or 0) < count:
                    return same, count, [], ask(same, count, f"de {wanted} quedan {info.stock or 0} y hacen falta {count}", store.search(text or info.mfr))
                return same, count, [(info, need.footprint)], None
            if text:
                return same, count, [], ask(same, count, "elige una y ponla en picks", store.search(text))
            options = [(i, f) for i, f in _WAYS.get(need.kind, _exact)(need, store, smallest) if i.description]
        except CannotShop as err:
            return same, count, [], ask(same, count, str(err), store.search(need.value) if need.value and need.kind != "J" else [])
        ready = [(i, f) for i, f in options if (i.stock or 0) >= count * 3 and i.prices]      # al triple, para que no se agote antes de pedirla
        if ready:
            return same, count, ready, None
        why, near = ("la que cumple está casi agotada", [i for i, _ in options]) if options else ("ninguna con existencias cumple lo que pide", [])
        if not options and need.kind == "U":
            near = [i for i in store.search(need.value.split()[0]) if i.mfr.upper().startswith(need.value.split()[0].upper()[:8])]
            why = "ese número no está tal cual: elige la variante que usa el diseño, o ponla en skip si no se compra aquí"
        return same, count, [], ask(same, count, why, near)

    say(f"Buscando {len(groups)} piezas distintas en la tienda")
    with ThreadPoolExecutor(6) as pool:                 # espera a la red, no gasta procesador
        sought = list(pool.map(seek, groups.items()))
    out.ask += [question for *_, question in sought if question]
    found = [(same, count, options) for same, count, options, question in sought if not question]

    # Dos vueltas: en la segunda ya se sabe qué piezas hay que cargar de todos modos, y repetirlas no tiene cargo.
    used: dict[int, str] = {}
    for _turn in range(2):
        for k, (_, count, options) in enumerate(found):
            others = {c for j, c in used.items() if j != k}
            options.sort(key=lambda o: (cost(o[0], count, fee, others), SIZES.index(s) if (s := _size(o[0].package)) else 0))
            used[k] = options[0][0].lcsc

    def settle(item) -> tuple[list[Need], Pick | None, dict | None]:
        same, count, options = item
        need = same[0]
        exact = need.kind == "U" and not (need.part or picks.get(need.ref))
        why, seen = "", []
        for info, given in options[:8 if exact else 6]:
            seen.append(info)
            maker = store.maker(info) if need.kind == "U" else ""
            if exact and _same_maker(need, maker) is not True:      # otra marca con el mismo número no es la misma pieza
                why = f"no pude comprobar su marca. {store.trouble}" if not maker and store.trouble else why or "no consta que sea de la marca del datasheet del esquema: compáralos y elige"
                continue
            footprint, bad = _footprint(need, info, given, store)
            if footprint:
                return same, Pick(info, footprint, maker=maker), None
            why = f"{info.lcsc}: {bad}"
        return same, None, ask(same, count, why or "ninguna tiene huella", seen)

    say("Comprobando marcas y huellas")
    with ThreadPoolExecutor(4) as pool:
        for same, pick, question in pool.map(settle, found):
            if question:
                out.ask.append(question)
            else:
                out.chosen.update({n.ref: pick for n in same})
    out.notes = _cheaper(out, needs, store, boards, fee)
    return out


def _cheaper(out: Shopping, needs: list[Need], store: Store, boards: int, fee: float) -> list[dict]:
    """Resistencias que pagan cargo teniendo valores básicos al lado: si el cálculo lo admite, se cambia el valor."""
    slow: dict[str, list[Need]] = {}
    for need in needs:
        pick = out.chosen.get(need.ref)
        if need.kind == "R" and pick and pick.info.library_type == "extended" and _said_watts(need.value) <= 0.1 and need.watts < 0.05:
            slow.setdefault(need.value, []).append(need)
    if not slow:
        return []
    basic = sorted({r for key in ("is_basic", "is_preferred") for item, info in store.source.table("resistors", package="0603", **{key: "true"})
                    if (r := item.get("resistance")) and (item.get("tolerance_fraction") or 1) <= 0.01})
    rows = []
    for value, same in slow.items():
        ohms = quantity(value)
        near = sorted(basic, key=lambda r: abs(math.log(r / ohms)))[:4] if ohms else []
        if near:
            rows.append({"refs": sorted(n.ref for n in same), "valor": value, "sin_cargo_cerca_ohm": sorted(near)})
    return rows


def bill(out: Shopping, boards: int, fee: float) -> dict:
    """La cuenta: piezas iguales juntas, y lo que cuesta la tirada."""
    lines: dict[str, dict] = {}
    for ref, pick in out.chosen.items():
        lines.setdefault(pick.info.lcsc, {"pick": pick, "refs": []})["refs"].append(ref)
    rows, total, extra = [], 0.0, 0
    for code, line in lines.items():
        info, count = line["pick"].info, math.ceil(len(line["refs"]) * boards * SPARE)
        price = cost(info, count, 0)
        total += price
        extra += info.library_type == "extended"
        rows.append({"refs": sorted(line["refs"]), "lcsc": code, "mpn": info.mfr, "encapsulado": info.package, "huella": line["pick"].footprint,
                     "tipo": info.library_type, "usd": round(price, 3), **({"marca": line["pick"].maker} if line["pick"].maker else {})})
    rows.sort(key=lambda r: -r["usd"])
    return {"placas": boards, "piezas_usd": round(total, 2), "cargos_usd": round(extra * fee, 2), "extendidas": extra,
            "por_placa_usd": round((total + extra * fee) / boards, 2), "lista": rows}
