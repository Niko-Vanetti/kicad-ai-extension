"""¿Se puede subir el firmware a este ESP32 tal como está cableado?

En la placa real el código entra por un camino eléctrico: el USB-Serial/JTAG
del chip (D-/D+), la UART0 con un puente USB-serie y los pines de arranque, el
USB OTG del ESP32-S2, o una sonda JTAG. Si ese camino falta o está mal
cableado, la subida falla. El simulador hace lo mismo: lee la netlist que
KiCad exporta del esquema, o el cobre de la PCB terminada (pcb.py), y solo
"sube" el firmware si el camino existe.

En la PCB cuenta el cobre real: si a D+ le falta la pista entre el conector y
el chip, esa red queda partida en dos islas y la subida falla, aunque el
esquema esté bien. Los pads de prueba (TP) y los conectores de la placa sirven
como entrada de programación.

Solo se leen los símbolos que ya están en el esquema (bibliotecas de KiCad,
de extensiones o del usuario) por el nombre de sus pines. No se crea ningún
símbolo ni biblioteca.

Qué se revisa:
- chip suelto: cristal, flash, alimentación, EN, y al menos un camino de
  programación completo;
- módulo (WROOM, WROVER, MINI...): ya trae cristal y flash; si falta el
  camino de programación se avisa, sin bloquear (así lo pidió Niko);
- placa de desarrollo (DevKit y similares): ya trae todo.

Con un cable enchufado (`plug`) solo cuenta el camino de ese conector, y un fallo suyo no
deja subir, tampoco en un módulo: es lo que pasaría al enchufarlo de verdad.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .netlist import parse_components, parse_netlist
from .pcb import PcbData, is_island, is_pcb_text, read_pcb
from .pin_bridge import gpio_from_pin_name, pin_aliases
from .targets import Target, all_targets, get_target

_BOARD_RE = re.compile(r"DEVKIT|DEV_KIT|NODEMCU|XIAO|FEATHER|LOLIN|WEMOS|SUPERMINI|_BOARD\b|\bBOARD\b",
                       re.IGNORECASE)
_MODULE_RE = re.compile(r"WROOM|WROVER|MINI-\d|SOLO|-MINI\b|MODULE", re.IGNORECASE)
_CONNECTOR_RE = re.compile(r"CONN|PIN_?(HEADER|SOCKET)|JST|MOLEX|TERMINAL", re.IGNORECASE)
_SIP_RE = re.compile(r"PICO", re.IGNORECASE)
_TARGET_RE = re.compile(r"ESP32[-_ ]?(S31|S3|S2|C61|C6|C5|C3|C2|H21|H2|H4|P4)?", re.IGNORECASE)
_BRIDGE_RE = re.compile(r"CH34\d|CH910\d|CP21\d\d|FT23\d|FT2232|FT231|PL2303", re.IGNORECASE)
_EMBEDDED_FLASH_RE = re.compile(r"ESP32[-_]?[A-Z]\d{1,2}F[HN]\d", re.IGNORECASE)  # p. ej. ESP32-C3FH4

_GND_RE = re.compile(r"^/?(?:[ADP]?GND\w*|VSS\w*|0V)$", re.IGNORECASE)
_PWR_RE = re.compile(r"3V3|3\.3V|VCC|VDD|\+5V|^/?5V|VBUS|VIN|VSYS|\+3V", re.IGNORECASE)

# Protecciones que dejan pasar la línea: sus dos patillas del mismo nombre son el mismo punto.
_ESD_RE = re.compile(r"USBLC6|SRV05|PRTR5V0|TPD\d+[ES]|ESDA?\d|SP05\d|IP4\d{3}|ECMF|D[FM][NF]?\d*USB", re.IGNORECASE)
_VALUE_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([pnuµmkKMR]?)(\d*)")
_SCALE = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0, "R": 1.0, "k": 1e3, "K": 1e3, "M": 1e6}
CABLES = {"usb": "Cable USB", "serial": "Adaptador USB-serie"}

_EN_NAMES = ("EN", "CHIP_EN", "CHIP_PU", "RST", "RESET", "EN/CHIP_PU")
_SPI_FLASH = ("SPICS0", "SPICLK", "SPID", "SPIQ")


def _norm(name: str | None) -> str:
    return (name or "").strip().upper().replace(" ", "")


def amount(value: str) -> float | None:
    """El número de un valor: 5.1k -> 5100, 4k7 -> 4700, 22pF -> 2.2e-11."""
    m = _VALUE_RE.match(value or "")
    if not m:
        return None
    number = float(m[1].replace(",", ".")) + (float("0." + m[3]) if m[3] and m[2] else 0.0)
    return number * _SCALE[m[2]]


def _is_unconnected(net: str) -> bool:
    return not net or net.lower().startswith("unconnected-")


def is_gnd(net: str) -> bool:
    if is_island(net):
        return False
    return bool(_GND_RE.match(net.split("/")[-1] or net))


def is_power(net: str) -> bool:
    if is_island(net):
        return False
    return not is_gnd(net) and bool(_PWR_RE.search(net.split("/")[-1] or net))


def target_from_part(*texts: str) -> str | None:
    for text in texts:
        m = _TARGET_RE.search(text or "")
        if m:
            return "esp32" + (m.group(1) or "").lower()
    return None


@dataclass
class Board:
    """La netlist como grafo: redes, pines y componentes."""
    comps: dict[str, dict]
    nodes: list[dict]
    by_net: dict[str, list[dict]] = field(default_factory=dict)
    by_ref: dict[str, list[dict]] = field(default_factory=dict)

    @classmethod
    def from_nodes(cls, comps: dict[str, dict], nodes: list[dict]) -> "Board":
        board = cls(dict(comps), list(nodes))
        for node in board.nodes:
            board.by_net.setdefault(node["net"], []).append(node)
            board.by_ref.setdefault(node["ref"], []).append(node)
        return board

    @classmethod
    def from_text(cls, text: str) -> "Board":
        """Netlist del esquema (kicad-cli sch export netlist)."""
        return cls.from_nodes(parse_components(text), parse_netlist(text))

    @classmethod
    def from_pcb(cls, text: str) -> tuple["Board", PcbData]:
        """PCB terminada: las redes son el cobre que une los pads de verdad."""
        data = read_pcb(text)
        return cls.from_nodes(data.comps, data.nodes), data

    def label(self, ref: str) -> str:
        c = self.comps.get(ref, {})
        lib, part, value = c.get("lib", ""), c.get("part", ""), c.get("value", "")
        name = f"{lib}:{part}" if lib and part else part or lib
        return name if not value or value == part else f"{name} ({value})"

    def others(self, net: str, ref: str | None = None) -> list[dict]:
        if _is_unconnected(net):
            return []
        return [n for n in self.by_net.get(net, []) if n["ref"] != ref]

    def two_terminal_other(self, ref: str, net: str) -> str | None:
        pins = self.by_ref.get(ref, [])
        if len(pins) != 2:
            return None
        a, b = pins
        if a["net"] == net:
            return b["net"]
        if b["net"] == net:
            return a["net"]
        return None

    def series_nets(self, net: str, prefixes=("R", "FB", "L")) -> set[str]:
        """La red y las que quedan a un componente en serie (resistencia, ferrita, bobina)."""
        out = {net}
        for node in self.others(net):
            if _prefix(node["ref"]) in prefixes:
                other = self.two_terminal_other(node["ref"], net)
                if other and not _is_unconnected(other) and not is_gnd(other) and not is_power(other):
                    out.add(other)
        return out

    def through(self, net: str) -> set[str]:
        """La red y las que siguen por dentro de una protección ESD (USBLC6: 1 y 6, 3 y 4)."""
        out = {net}
        for node in self.others(net):
            if not _ESD_RE.search(self.label(node["ref"])):
                continue
            name = self._pin_name(node)
            if name and not re.match(r"GND|V|NC", name):
                out |= {p["net"] for p in self.by_ref[node["ref"]]
                        if self._pin_name(p) == name and not _is_unconnected(p["net"])}
        return out

    @staticmethod
    def _pin_name(node: dict) -> str:
        return re.sub(rf"_{re.escape(str(node.get('pin') or ''))}$", "", _norm(node.get("pinfunction")))

    def line(self, net: str) -> set[str]:
        """Todo el camino de una línea de datos: resistencias en serie y protecciones."""
        out = {net}
        for _hop in range(4):
            more = {n for one in out for step in self.series_nets(one) for n in self.through(step)}
            if more <= out:
                break
            out |= more
        return out

    def pulled(self, net: str) -> str | None:
        """"up", "down", "both" o None según las resistencias o conexiones directas."""
        if _is_unconnected(net):
            return None
        if is_gnd(net):
            return "down"
        if is_power(net):
            return "up"
        up = down = False
        for node in self.others(net):
            if _prefix(node["ref"]) == "R":
                other = self.two_terminal_other(node["ref"], net) or ""
                up |= is_power(other)
                down |= is_gnd(other)
        if up and down:
            return "both"
        return "up" if up else "down" if down else None

    def switch_to_gnd(self, net: str) -> str | None:
        """Ref de un pulsador o interruptor que lleva la red a GND (directo o con resistencia)."""
        for candidate in self.series_nets(net, ("R",)):
            for node in self.others(candidate):
                if _prefix(node["ref"]) in ("SW", "S", "BTN", "K"):
                    for pin in self.by_ref.get(node["ref"], []):
                        if pin is not node and is_gnd(pin["net"]):
                            return node["ref"]
        return None

    def cap_to_gnd(self, net: str) -> bool:
        for node in self.others(net):
            if _prefix(node["ref"]) == "C":
                if is_gnd(self.two_terminal_other(node["ref"], net) or ""):
                    return True
        return False

    def on_connector(self, net: str, only: str | None = None) -> str | None:
        for candidate in self.series_nets(net):
            for node in self.others(candidate):
                if _prefix(node["ref"]) in _CONNECTORS and not self.is_usb(node["ref"]) \
                        and only in (None, node["ref"]):
                    return node["ref"]
        return None

    def is_usb(self, ref: str) -> bool:
        return "USB" in self.label(ref).upper()

    def driven_by(self, net: str, signals: tuple[str, ...]) -> str | None:
        """Ref de un transistor que mueve la red y cuya entrada viene de DTR o RTS."""
        for node in self.others(net):
            if _prefix(node["ref"]) != "Q":
                continue
            for pin in self.by_ref.get(node["ref"], []):
                if pin is node:
                    continue
                for n2 in self.series_nets(pin["net"], ("R",)):
                    for other in self.others(n2, node["ref"]):
                        if any(s in _norm(other.get("pinfunction")) for s in signals):
                            return node["ref"]
        return None


# Conectores y pads de prueba (TP) por donde entra una sonda o un adaptador.
_CONNECTORS = ("J", "P", "CN", "X", "CON", "TP")


def _prefix(ref: str) -> str:
    m = re.match(r"[A-Za-z]+", ref or "")
    return m.group(0).upper() if m else ""


@dataclass
class PathCheck:
    name: str
    ok: bool
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    how: str = ""

    def to_dict(self) -> dict:
        return {"path": self.name, "ok": self.ok, "problems": self.problems,
                "warnings": self.warnings, "how": self.how}


@dataclass
class UploadReport:
    mcu_ref: str
    mcu_symbol: str
    target: str
    kind: str                    # "board", "module", "sip" o "chip"
    ok: bool
    via: str | None              # camino con el que se sube
    problems: list[str]
    warnings: list[str]
    paths: list[PathCheck]
    source: str = "schematic"    # "schematic" (netlist del esquema) o "pcb" (cobre real)
    unrouted: list[str] = field(default_factory=list)   # redes partidas en la PCB

    def to_dict(self) -> dict:
        return {"mcu": self.mcu_ref, "symbol": self.mcu_symbol, "target": self.target,
                "kind": self.kind, "ok": self.ok, "via": self.via, "source": self.source,
                "problems": self.problems, "warnings": self.warnings,
                "unrouted": self.unrouted, "paths": [p.to_dict() for p in self.paths]}

    def summary(self) -> str:
        if self.ok:
            return f"Se puede subir a {self.mcu_ref} ({self.mcu_symbol}) por {self.via}."
        return (f"No se puede subir a {self.mcu_ref} ({self.mcu_symbol}): "
                + " ".join(self.problems))


PATH_NAMES = {
    "usb_serial_jtag": "USB-Serial/JTAG del chip",
    "uart0": "UART0 con pines de arranque",
    "usb_otg": "USB OTG",
    "jtag": "JTAG",
}


class UploadChecker:
    def __init__(self, board: Board, mcu_ref: str, target: Target, plug: dict | None = None) -> None:
        self.b = board
        self.plug = plug or {}      # {"kind": "usb" | "serial", "ref": "J1"}: el cable enchufado
        self.ref = mcu_ref
        self.t = target
        self.aliases = pin_aliases(target.program)
        self.gpio_net: dict[int, str] = {}
        self.name_net: dict[str, str] = {}
        for node in board.by_ref.get(mcu_ref, []):
            name = _norm(node.get("pinfunction"))
            net = node["net"]
            for part in re.split(r"/", name):
                self.name_net.setdefault(part, net)
            self.name_net.setdefault(name, net)
            gpio = gpio_from_pin_name(node.get("pinfunction"), self.aliases)
            if gpio is not None and not _is_unconnected(net):
                self.gpio_net.setdefault(gpio, net)

    def net(self, gpio: int) -> str | None:
        return self.gpio_net.get(gpio)

    def en_net(self) -> str | None:
        for name in _EN_NAMES:
            if name in self.name_net:
                return self.name_net[name]
        return None

    # ---- lo que necesita un chip suelto ------------------------------------

    def essentials(self, kind: str) -> tuple[list[str], list[str]]:
        problems: list[str] = []
        warnings: list[str] = []
        pins = self.b.by_ref.get(self.ref, [])
        power = [n for n in pins if n.get("pintype") == "power_in"
                 and not _norm(n.get("pinfunction")).startswith("GND")]
        dead = sorted({n.get("pinfunction") or n.get("pin") for n in power
                       if _is_unconnected(n["net"]) or is_gnd(n["net"])})
        if dead:
            problems.append("Pines de alimentación sin conectar a 3,3 V: " + ", ".join(dead) + ".")
        cut = sorted({n.get("pinfunction") or n.get("pin") for n in power if is_island(n["net"])})
        if cut:
            problems.append("En la PCB, estos pines de alimentación no tienen pista hasta 3,3 V: "
                            + ", ".join(cut) + ".")
        gnd = [n for n in pins if _norm(n.get("pinfunction")).startswith("GND")]
        if gnd and all(_is_unconnected(n["net"]) for n in gnd):
            problems.append("El pin GND del chip no está conectado.")
        elif gnd and all(_is_unconnected(n["net"]) or is_island(n["net"]) for n in gnd):
            problems.append("En la PCB, el GND del chip no llega a la tierra de la placa "
                            "(falta una pista, una vía o rellenar la zona).")
        en = self.en_net()
        if en is None or _is_unconnected(en):
            problems.append("EN (CHIP_EN/CHIP_PU) está al aire: el chip queda en reset o se "
                            "reinicia solo. Lleva EN a 3,3 V con una resistencia (unos 10 kΩ).")
        else:
            pull = self.b.pulled(en)
            if pull not in ("up",):
                problems.append("EN no tiene resistencia a 3,3 V: el chip no sale de reset.")
            elif not self.b.cap_to_gnd(en):
                warnings.append("EN no tiene capacitor a GND (unos 1 µF): el arranque puede fallar "
                                "al encender.")
        if kind != "chip":
            return problems, warnings
        xp, xn = self.name_net.get("XTAL_P"), self.name_net.get("XTAL_N")
        if xp or xn:
            ok = False
            for node in self.b.others(xp or "", self.ref):
                if _prefix(node["ref"]) in ("Y", "X", "XTAL") and any(
                        p["net"] == xn for p in self.b.by_ref.get(node["ref"], [])):
                    ok = True
            if not ok:
                problems.append("Falta el cristal entre XTAL_P y XTAL_N (40 MHz en la mayoría): "
                                "sin reloj el chip no arranca ni recibe la subida.")
        spi = [self.name_net.get(n) for n in _SPI_FLASH]
        has_spi_pins = any(spi)
        symbol = " ".join((self.b.comps.get(self.ref, {}).get("value", ""),
                           self.b.comps.get(self.ref, {}).get("part", "")))
        if has_spi_pins and not _EMBEDDED_FLASH_RE.search(symbol):
            refs = None
            for net in spi:
                here = {n["ref"] for n in self.b.others(net or "", self.ref)}
                refs = here if refs is None else refs & here
            if not refs:
                problems.append(
                    "No hay memoria flash en SPICS0, SPICLK, SPID y SPIQ: el firmware no tiene "
                    "dónde guardarse. Si usas la versión con flash interna (por ejemplo "
                    "ESP32-C3FH4), escribe ese nombre en el valor del símbolo.")
        return problems, warnings

    # ---- caminos de programación ----------------------------------------

    def _usb_pins(self, conn: str) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {"dp": set(), "dm": set(), "cc": set()}
        for pin in self.b.by_ref.get(conn, []):
            name = _norm(pin.get("pinfunction"))
            # D+, DP, DP1 y DP2 (los dos lados de un USB-C), D_P, USB_DP...
            if re.search(r"D\+|DP\d?\b|D_P\d?\b|USB_?DP", name):
                out["dp"].add(pin["net"])
            elif re.search(r"D-|DN\d?\b|DM\d?\b|D_N\d?\b|USB_?DM", name):
                out["dm"].add(pin["net"])
            elif name.startswith("CC"):
                out["cc"].add(pin["net"])
        return out

    def _usb_reach(self, dm_net: str, dp_net: str) -> tuple[str | None, bool]:
        """(conector USB alcanzado con D-/D+ bien puestos, True si están cruzados)."""
        dm_side, dp_side = self.b.line(dm_net), self.b.line(dp_net)
        for ref in ([self.plug["ref"]] if self.plug else self.b.comps):
            if not self.b.is_usb(ref) or _prefix(ref) not in ("J", "P", "CN", "USB", "X"):
                continue
            pins = self._usb_pins(ref)
            if pins["dm"] & dm_side and pins["dp"] & dp_side:
                return ref, False
            if pins["dm"] & dp_side and pins["dp"] & dm_side:
                return ref, True
        return None, False

    def usb_problems(self) -> list[str]:
        """Lo que impide que la computadora vea el conector donde está el cable: energía, masa,
        resistencias CC del USB-C y lo que haya en serie o a masa en D+ y D-."""
        ref = self.plug["ref"]
        out, pins = [], self.b.by_ref.get(ref, [])
        gnd = [p for p in pins if _norm(p.get("pinfunction")).startswith("GND")]
        if gnd and not any(is_gnd(p["net"]) for p in gnd):
            out.append(f"El GND de {ref} no llega a la masa de la placa.")
        vbus = [p for p in pins if _norm(p.get("pinfunction")).startswith(("VBUS", "VCC", "+5V", "5V"))]
        name = self.b.label(ref).upper().replace("-", "_")
        socket_c = "USB_C" in name and "PLUG" not in name       # sus patas se saben aunque nadie las cablee
        if (vbus or socket_c) and all(_is_unconnected(p["net"]) or is_gnd(p["net"]) for p in vbus):
            out.append(f"El VBUS de {ref} no está conectado: la placa no recibe los 5 V del cable.")
        usb = self._usb_pins(ref)
        if socket_c or usb["cc"]:
            alone = {n for n in usb["cc"] if not _is_unconnected(n)}
            wanted = {_norm(p.get("pinfunction"))[:3] for p in pins if _norm(p.get("pinfunction")).startswith("CC")}
            wanted = wanted or {"CC1", "CC2"}
            if len(alone) < len(wanted):
                shared = 0 < len(usb["cc"]) < len(wanted)
                out.append(f"CC1 y CC2 de {ref} " + ("comparten la misma resistencia: cada uno necesita la suya."
                                                     if shared else "no están conectados los dos.")
                           + " Va una de 5,1 kΩ a GND en cada uno; si no, un cargador o una computadora USB-C no da energía.")
            for net in sorted(alone):
                ohms = [amount(self.b.comps[n["ref"]].get("value", "")) for n in self.b.others(net, ref)
                        if _prefix(n["ref"]) == "R" and is_gnd(self.b.two_terminal_other(n["ref"], net) or "")]
                if len(alone) >= len(wanted) and not any(v and 4080 <= v <= 6120 for v in ohms):
                    has = f"{ohms[0] / 1000:g} kΩ".replace(".", ",") if ohms and ohms[0] else ""
                    line = re.search(r"CC\d", net)
                    out.append(f"La línea {line[0] if line else net.split('/')[-1]} de {ref} necesita 5,1 kΩ a GND"
                               + (f" y tiene {has}." if has else "."))
        for name, nets in (("D+", usb["dp"]), ("D-", usb["dm"])):
            for net in sorted({n for one in nets if not _is_unconnected(one) for n in self.b.line(one)}):
                for node in self.b.others(net):
                    kind, value = _prefix(node["ref"]), amount(self.b.comps[node["ref"]].get("value", ""))
                    other = self.b.two_terminal_other(node["ref"], net) or ""
                    if value is None or not other:
                        continue
                    if kind == "R" and value > 100 and not is_gnd(other) and not is_power(other):
                        out.append(f"{node['ref']} pone {value:g} Ω en serie en {name}: van 22 o 33 Ω, o un cable; "
                                   "con tanto, la señal no llega.")
                    if kind == "C" and value >= 1e-9 and is_gnd(other):
                        out.append(f"{node['ref']} pone {value * 1e9:g} nF de {name} a GND: aplasta la señal "
                                   "(12 Mbit/s); quítalo o usa unos pocos pF.")
        return list(dict.fromkeys(out))

    def _usb_c_warning(self, conn: str) -> list[str]:
        if "USB_C" not in self.b.label(conn).upper().replace("-", "_"):
            return []
        cc = self._usb_pins(conn)["cc"]
        if not cc or not all(self.b.pulled(n) == "down" for n in cc):
            return [f"{conn} es USB-C: pon una resistencia de 5,1 kΩ de CC1 a GND y otra de CC2 "
                    "a GND, o muchos cargadores y computadoras no darán energía."]
        return []

    def check_usj(self) -> PathCheck | None:
        usj = self.t.program.get("usb_serial_jtag")
        if not usj:
            return None
        check = PathCheck("usb_serial_jtag", False)
        dm, dp = self.net(usj["dm"]), self.net(usj["dp"])
        if not dm or not dp:
            check.problems.append(f"GPIO{usj['dm']} (D-) y GPIO{usj['dp']} (D+) no están conectados.")
            return check
        conn, swapped = self._usb_reach(dm, dp)
        if conn is None:
            check.problems.append(f"D- (GPIO{usj['dm']}) y D+ (GPIO{usj['dp']}) no llegan a un "
                                  "conector USB.")
            return check
        if swapped:
            check.problems.append(f"D- y D+ están cruzados hacia {conn}: la computadora no verá el "
                                  "chip.")
            return check
        check.ok = True
        check.warnings += self._usb_c_warning(conn)
        check.how = (f"Conecta {conn} a la computadora: el USB-Serial/JTAG pone el chip en modo "
                     "descarga solo y esptool sube el firmware.")
        return check

    def check_otg(self) -> PathCheck | None:
        otg = self.t.program.get("usb_otg")
        if not otg or self.t.program.get("usb_serial_jtag"):
            return None
        check = PathCheck("usb_otg", False)
        dm, dp = self.net(otg["dm"]), self.net(otg["dp"])
        conn, swapped = self._usb_reach(dm, dp) if dm and dp else (None, False)
        if conn is None or swapped:
            check.problems.append("D-/D+ del USB OTG no llegan bien a un conector USB.")
            return check
        boot = (self.t.program.get("download") or {}).get("select", [])
        missing = [s["gpio"] for s in boot if not self._can_pull_low(s["gpio"])]
        if missing:
            check.problems.append(f"Por USB OTG la primera subida necesita poner GPIO{missing[0]} "
                                  "a GND con un botón BOOT, y no hay forma de hacerlo.")
            return check
        check.ok = True
        check.how = "Mantén BOOT, pulsa reset y conecta el USB; sube con esptool por USB OTG."
        return check

    def _can_pull_low(self, gpio: int) -> str | None:
        net = self.net(gpio)
        if not net:
            return None
        return (self.b.switch_to_gnd(net) or self.b.driven_by(net, ("DTR", "RTS"))
                or self.b.on_connector(net) or ("GND" if is_gnd(net) else None))

    def _bridge(self) -> str | None:
        for ref in self.b.comps:
            if _BRIDGE_RE.search(self.b.label(ref)):
                return ref
        return None

    def check_uart(self) -> PathCheck:
        check = PathCheck("uart0", False)
        uart = self.t.program["uart0"]
        tx, rx = self.net(uart["tx"]), self.net(uart["rx"])
        if not tx or not rx:
            check.problems.append(f"TX0 (GPIO{uart['tx']}) o RX0 (GPIO{uart['rx']}) no están "
                                  "conectados.")
            return check
        bridge = self._bridge()
        link = None
        if bridge:
            pins = {_norm(p.get("pinfunction")).rstrip("#"): p["net"]
                    for p in self.b.by_ref.get(bridge, [])}
            b_rx = next((n for k, n in pins.items() if k in ("RXD", "RX")), None)
            b_tx = next((n for k, n in pins.items() if k in ("TXD", "TX")), None)
            tx_side, rx_side = self.b.series_nets(tx), self.b.series_nets(rx)
            if b_rx in tx_side and b_tx in rx_side:
                link = bridge
            elif b_tx in tx_side and b_rx in rx_side:
                check.problems.append(f"TX y RX van directo a TX y RX de {bridge}: hay que "
                                      "cruzarlos (TX del ESP32 a RXD del puente).")
                return check
            if link:
                dm = next((n for k, n in pins.items() if k in ("UD-", "D-", "USBDM", "DM")), None)
                dp = next((n for k, n in pins.items() if k in ("UD+", "D+", "USBDP", "DP")), None)
                conn = None
                if dm and dp:
                    conn, swapped = self._usb_reach(dm, dp)
                    if swapped:
                        check.problems.append(f"D-/D+ de {bridge} están cruzados hacia el USB.")
                        return check
                if conn is None:
                    check.problems.append(f"{bridge} no llega a un conector USB.")
                    return check
                check.warnings += self._usb_c_warning(conn)
        if link is None:
            only = self.plug.get("ref")
            header, header_rx = self.b.on_connector(tx, only), self.b.on_connector(rx, only)
            if header and header_rx:
                link = header if header == header_rx else f"{header} y {header_rx}"
                header = link
                check.warnings.append(f"La UART sale por {header}: hace falta un adaptador "
                                      "USB-serie de 3,3 V fuera de la placa.")
            else:
                check.problems.append("TX0 y RX0 no llegan a un puente USB-serie (CH340, CP210x, "
                                      "FT232...) ni a un conector.")
                return check
        auto = False
        download = self.t.program.get("download") or {}
        for sel in download.get("select", []):
            g = sel["gpio"]
            how = self._can_pull_low(g)
            if how is None:
                check.problems.append(f"No hay forma de poner GPIO{g} a GND para entrar en modo "
                                      "descarga: falta un botón BOOT o el circuito DTR/RTS.")
            elif how == "GND":
                check.warnings.append(f"GPIO{g} está fijo a GND: sube bien, pero el chip nunca "
                                      "arrancará tu programa.")
            elif _prefix(how) == "Q":
                auto = True
        for req in download.get("require", []):
            g, level = req["gpio"], req["level"]
            net = self.net(g)
            pull = self.b.pulled(net) if net else None
            if level == 1 and pull in ("down", "both"):
                check.problems.append(f"GPIO{g} está a GND, y para subir debe estar en alto.")
            elif level == 1 and pull is None:
                check.warnings.append(f"GPIO{g} queda al aire: ponle una resistencia a 3,3 V para "
                                      "que la subida sea fiable.")
            elif level == "low_or_float" and pull in ("up", "both"):
                check.problems.append(f"GPIO{g} tiene resistencia a 3,3 V: así no entra en modo "
                                      "descarga. Debe quedar bajo o al aire.")
        for warn in download.get("warn", []):
            net = self.net(warn["gpio"])
            if net and self.b.pulled(net) in ("up", "both"):
                check.warnings.append(warn.get("note", f"Revisa GPIO{warn['gpio']}."))
        en = self.en_net()
        en_auto = en and self.b.driven_by(en, ("DTR", "RTS"))
        if en and not en_auto and not self.b.switch_to_gnd(en):
            check.warnings.append("No hay botón de reset en EN ni transistor desde DTR/RTS: tendrás "
                                  "que quitar y poner la energía para reiniciar.")
        if check.problems:
            return check
        check.ok = True
        check.how = ("esptool reinicia el chip en modo descarga solo (DTR/RTS)."
                     if auto and en_auto else
                     "Mantén BOOT, pulsa RESET y suelta BOOT; luego sube con esptool por "
                     f"{link}.")
        return check

    def check_jtag(self) -> PathCheck | None:
        jtag = self.t.program.get("jtag")
        if not jtag:
            return None
        check = PathCheck("jtag", False)
        refs = set()
        for sig in ("tms", "tdi", "tck", "tdo"):
            net = self.net(jtag[sig])
            ref = self.b.on_connector(net) if net else None
            if ref is None:
                check.problems.append(f"{sig.upper()} (GPIO{jtag[sig]}) no llega a un conector.")
            refs.add(ref)
        if check.problems:
            return check
        check.ok = True
        check.how = (f"Conecta una sonda JTAG (por ejemplo ESP-Prog) a {', '.join(sorted(refs))} "
                     "y sube con OpenOCD.")
        return check

    def run(self, kind: str) -> tuple[list[str], list[str], list[PathCheck]]:
        problems, warnings = self.essentials(kind)
        if self.plug:
            ref, serial = self.plug["ref"], self.plug["kind"] == "serial"
            if serial:
                paths = [self.check_uart()]
                if not any(is_gnd(p["net"]) for p in self.b.by_ref.get(ref, [])):
                    problems.append(f"{ref} no tiene GND: el adaptador y la placa necesitan la misma masa.")
            else:
                problems += self.usb_problems()
                paths = [p for p in (self.check_usj(), self.check_otg(), self.check_uart() if self._bridge() else None)
                         if p is not None]
            for path in paths:
                # Ya se dijo, y como fallo.
                path.warnings = [w for w in path.warnings if "es USB-C" not in w and "hace falta un adaptador" not in w]
            return problems, warnings, paths
        paths = [p for p in (self.check_usj(), self.check_otg(), self.check_uart(),
                             self.check_jtag()) if p is not None]
        return problems, warnings, paths


def classify(comp: dict) -> str:
    text = " ".join((comp.get("lib", ""), comp.get("part", ""), comp.get("value", "")))
    if _BOARD_RE.search(text):
        return "board"
    if _SIP_RE.search(text):
        return "sip"
    if _MODULE_RE.search(text) or comp.get("lib", "").upper().startswith("RF_MODULE"):
        return "module"
    return "chip"


def _is_connector(ref: str, comp: dict) -> bool:
    text = " ".join((comp.get("lib", ""), comp.get("part", ""), comp.get("footprint", "")))
    return bool(re.match(r"(J|P|CN|CON|X)\d", ref) and _CONNECTOR_RE.search(text))


def find_mcus(board: Board) -> list[str]:
    """Los ESP32 de la placa. Un conector rotulado «ESP32-CAM (UART)» lleva a otro
    equipo: solo cuenta si es el zócalo de una placa de desarrollo."""
    refs = []
    for ref, comp in board.comps.items():
        text = " ".join((comp.get("part", ""), comp.get("value", "")))
        if re.search(r"ESP32", text, re.IGNORECASE):
            if _is_connector(ref, comp) and classify(comp) != "board":
                continue
            refs.append(ref)
    return sorted(refs, key=lambda ref: (_is_connector(ref, board.comps[ref]), ref))


def ports(board: Board) -> list[dict]:
    """Los conectores donde cabe un cable para subir el código: ref, nombre y qué cable."""
    out = []
    for ref, comp in sorted(board.comps.items()):
        if _prefix(ref) not in (*_CONNECTORS, "USB") or _prefix(ref) == "TP" or classify(comp) == "board":
            continue
        kind = "usb" if board.is_usb(ref) else "serial"
        if kind == "usb" or len(board.by_ref.get(ref, [])) >= 3:
            out.append({"ref": ref, "label": board.label(ref), "kind": kind})
    return out


def check_plug(board: Board, plug: dict) -> str:
    """Por qué ese cable no entra en ese conector; vacío si entra."""
    ref, kind = plug.get("ref"), plug.get("kind")
    if kind not in CABLES:
        return f"No conozco el cable «{kind}»."
    if ref not in board.comps:
        return f"{ref} ya no está: vuelve a conectar el cable."
    if kind == "usb" and not board.is_usb(ref):
        return f"El cable USB no entra en {ref} ({board.label(ref)}): conéctalo a un conector USB."
    if kind == "serial" and (board.is_usb(ref) or _prefix(ref) not in _CONNECTORS):
        return f"El adaptador USB-serie va en un conector de pines con TX, RX y GND, no en {ref} ({board.label(ref)})."
    return ""


def check_board(board: Board, target_id: str | None = None, mcu_ref: str | None = None,
                source: str = "schematic", plug: dict | None = None) -> UploadReport:
    """Revisa la subida sobre un grafo de redes ya armado (del esquema o de la PCB)."""
    where = "la PCB" if source == "pcb" else "el esquema"
    if mcu_ref is None:
        mcus = find_mcus(board)
        if not mcus:
            raise ValueError(f"No hay un ESP32 en {where} (ningún valor ni símbolo se llama ESP32...).")
        mcu_ref = mcus[0]
    comp = board.comps.get(mcu_ref)
    if comp is None:
        raise ValueError(f"{mcu_ref} no está en {where}.")
    symbol = board.label(mcu_ref)
    from_part = target_from_part(comp.get("part", ""), comp.get("value", ""))
    target = get_target(target_id or from_part or "")
    kind = classify(comp)
    problems: list[str] = []
    warnings: list[str] = []
    if from_part and from_part != target.id and from_part in {t.id for t in all_targets()}:
        problems.append(f"El componente {symbol} es un {get_target(from_part).name}, pero el "
                        f"firmware es para {target.name}.")
    if plug and (wrong := check_plug(board, plug)):
        return UploadReport(mcu_ref, symbol, target.id, kind, False, None, [*problems, wrong], [], [], source)
    if kind == "board" and not plug:
        return UploadReport(mcu_ref, symbol, target.id, kind, not problems,
                            "el USB de la placa de desarrollo", problems,
                            ["La placa de desarrollo ya trae el circuito de programación."], [],
                            source)
    p, w, paths = UploadChecker(board, mcu_ref, target, plug).run(kind)
    problems += p
    warnings += w
    good = [x for x in paths if x.ok]
    via = PATH_NAMES[good[0].name] if good else None
    if not good:
        problems.append((f"Desde {plug['ref']} no se llega al chip: " if plug else
                         "No hay ningún camino completo para subir el código: ")
                        + " ".join(f"[{PATH_NAMES[x.name]}] " + " ".join(x.problems)
                                   for x in paths))
    else:
        warnings += good[0].warnings
    if kind == "module" and not plug:
        # Un módulo ya trae cristal y flash; Niko pidió no exigirle el circuito de subida.
        prefix = "Para subir por la PCB: " if source == "pcb" else "En la placa real: "
        warnings = [f"{prefix}{x}" for x in problems] + warnings
        problems = [x for x in problems if "firmware es para" in x]
        via = via or "el módulo (sin circuito de subida en " + where + ")"
    return UploadReport(mcu_ref, symbol, target.id, kind, not problems, via,
                        problems, warnings, paths, source)


def describe_unrouted(data: PcbData) -> list[str]:
    """"/USB_D+: U1.26 | J1.A6, J1.B6" por cada red partida en la PCB."""
    return [f"{net}: " + " | ".join(", ".join(part) for part in parts)
            for net, parts in sorted(data.unrouted().items())]


def check_upload_pcb(pcb_text: str, target_id: str | None = None,
                     mcu_ref: str | None = None) -> UploadReport:
    """Subida por la PCB terminada: el firmware entra por el conector o los pads de
    programación de la placa, y solo cuenta el cobre que existe."""
    return check_read_pcb(*Board.from_pcb(pcb_text), target_id, mcu_ref)


def check_read_pcb(board: Board, data: PcbData, target_id: str | None = None,
                   mcu_ref: str | None = None, plug: dict | None = None) -> UploadReport:
    """Lo mismo con la placa ya leída: leerla es casi todo el tiempo."""
    report = check_board(board, target_id, mcu_ref, source="pcb", plug=plug)
    report.unrouted = describe_unrouted(data)
    if report.unrouted:
        report.warnings.append(f"Faltan pistas en {len(report.unrouted)} red(es): "
                               + "; ".join(report.unrouted[:6])
                               + ("..." if len(report.unrouted) > 6 else ""))
    report.warnings += data.warnings
    return report


def check_upload_nodes(comps: dict[str, dict], nodes: list[dict], target_id: str | None = None,
                       mcu_ref: str | None = None, source: str = "pcb") -> UploadReport:
    """Interfaz para el simulador de circuito: recibe sus componentes (ref -> value, lib,
    part, footprint) y nodos (ref, pin, pinfunction, pintype, net) y revisa la subida.
    Si las redes vienen del cobre de la PCB, un trozo aislado debe traer un nombre
    propio (por ejemplo "/EN#isla2") para que cuente como cortado."""
    return check_board(Board.from_nodes(comps, nodes), target_id, mcu_ref, source)


def check_upload(text: str, target_id: str | None = None,
                 mcu_ref: str | None = None, plug: dict | None = None) -> UploadReport:
    """Acepta la netlist del esquema o el texto de un .kicad_pcb."""
    if is_pcb_text(text):
        return check_read_pcb(*Board.from_pcb(text), target_id, mcu_ref, plug)
    return check_board(Board.from_text(text), target_id, mcu_ref, plug=plug)
