"""Red Wi-Fi simulada: la IP que el firmware se pone se abre en el navegador de la PC.

Cómo funciona, de punta a punta:

1. El QEMU con GPIO (fork de lcgamboa, con el parche de `qemu-patches/`) emula
   el radio Wi-Fi del ESP32 y del ESP32-C3. El parche le agrega un router con
   el nombre y la contraseña que tu código usa, con WPA2-PSK de verdad: el
   saludo de 4 pasos, la clave derivada de la contraseña y el rechazo cuando la
   contraseña está mal (el firmware ve el mismo error que en tu casa).
2. Detrás del router hay una red con la subred de tu código (por ejemplo
   192.168.1.0/24, puerta de enlace .1). Si el código pone IP fija, el ESP32 la
   usa; si pide DHCP, el router le da la primera dirección libre.
3. Los puertos del servidor del firmware (80 por defecto) se reenvían a la PC.
   Si la PC tiene la misma IP como alias (un comando que tú corres como
   administrador; la extensión nunca lo corre sola), abres http://192.168.1.50/
   tal cual. Sin alias, la misma página sale en http://127.0.0.1:<puerto>/.

Este módulo solo prepara la configuración y los comandos. No toca la red de la
computadora.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Router del parche: canal 6 si el código no fija otro.
DEFAULT_CHANNEL = 6
DEFAULT_SUBNET = "192.168.1.0/24"
SOURCE_SUFFIXES = {".c", ".cpp", ".cc", ".h", ".hpp", ".ino"}

ENV_SSID = "ESP32_SIM_WIFI_SSID"
ENV_PASSWORD = "ESP32_SIM_WIFI_PASSWORD"
ENV_CHANNEL = "ESP32_SIM_WIFI_CHANNEL"


@dataclass
class WifiNetwork:
    """La red de tu casa, como la ve el firmware."""
    ssid: str
    password: str = ""                    # "" = red abierta
    channel: int = DEFAULT_CHANNEL
    static_ip: str | None = None          # None = DHCP
    gateway: str | None = None
    netmask: str = "255.255.255.0"
    ports: list[int] = field(default_factory=lambda: [80])
    found_in: list[str] = field(default_factory=list)   # de dónde salió cada dato

    @property
    def interface(self) -> ipaddress.IPv4Interface:
        base = self.static_ip or self.gateway
        if base:
            return ipaddress.IPv4Interface(f"{base}/{self.netmask}")
        return ipaddress.IPv4Interface(DEFAULT_SUBNET.replace("0/", "1/"))

    @property
    def subnet(self) -> ipaddress.IPv4Network:
        return self.interface.network

    @property
    def router_ip(self) -> str:
        if self.gateway and ipaddress.IPv4Address(self.gateway) in self.subnet:
            return self.gateway
        return str(self.subnet.network_address + 1)

    @property
    def dhcp_start(self) -> str:
        """Primera dirección que el router da por DHCP (.100, o la siguiente libre)."""
        hosts = list(self.subnet.hosts())
        start = hosts[min(99, len(hosts) - 1)]
        taken = {self.router_ip, self.static_ip, self.dns_ip}
        while str(start) in taken:
            start += 1
        return str(start)

    @property
    def dns_ip(self) -> str:
        taken = {self.router_ip, self.static_ip}
        candidate = self.subnet.network_address + 3
        while str(candidate) in taken:
            candidate += 1
        return str(candidate)

    @property
    def device_ip(self) -> str:
        """IP que tendrá el ESP32: la fija del código o la primera de DHCP."""
        return self.static_ip or self.dhcp_start

    def problems(self) -> list[str]:
        out = []
        if not self.ssid:
            out.append("El código no dice a qué red Wi-Fi conectarse (falta el SSID).")
        if len(self.ssid.encode()) > 32:
            out.append("El SSID pasa de 32 bytes: ningún router real lo acepta.")
        if self.password and not 8 <= len(self.password) <= 63:
            out.append("Una contraseña WPA2 tiene de 8 a 63 caracteres; el ESP32 no "
                       "conectará con esta, igual que en la vida real.")
        if self.static_ip:
            ip = ipaddress.IPv4Address(self.static_ip)
            if ip == self.subnet.network_address or ip == self.subnet.broadcast_address:
                out.append(f"{self.static_ip} es la dirección de red o de difusión, no sirve "
                           "como IP de un equipo.")
            if self.gateway and ipaddress.IPv4Address(self.gateway) not in self.subnet:
                out.append(f"La puerta de enlace {self.gateway} no está en la subred "
                           f"{self.subnet}: el ESP32 no podría salir de su red.")
            if self.gateway == self.static_ip:
                out.append("La IP fija y la puerta de enlace son la misma.")
        return out

    def to_dict(self) -> dict:
        return {"ssid": self.ssid, "secured": bool(self.password), "channel": self.channel,
                "static_ip": self.static_ip, "gateway": self.router_ip,
                "netmask": self.netmask, "device_ip": self.device_ip,
                "ports": self.ports, "found_in": self.found_in, "problems": self.problems()}


# ---------------------------------------------------------------------------
# Lectura del código fuente
# ---------------------------------------------------------------------------

_STR = r'"((?:[^"\\]|\\.)*)"'
_IP = r"(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})"
_NUM4 = r"(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})"

_DEFINE_RE = re.compile(r"^\s*#\s*define\s+(\w+)\s+" + _STR, re.MULTILINE)
# const char *ssid = "x";  char pass[] = "x";  String ssid = "x";  static const char X[] = "x";
_VAR_RE = re.compile(r"\b(\w+)\s*(?:\[\s*\d*\s*\])?\s*=\s*" + _STR + r"\s*;")
_FIELD_RE = re.compile(r"\.(ssid|password)\s*=\s*(" + _STR + r"|\w+)")
_STRCPY_RE = re.compile(r"str(?:n|l)?cpy\s*\(\s*\(?[^,]*?\b(ssid|password)\)?\s*,\s*(" + _STR
                        + r"|\w+)")
_BEGIN_RE = re.compile(r"WiFi\.begin\s*\(\s*(" + _STR + r"|[\w\.\(\)]+)\s*(?:,\s*(" + _STR
                       + r"|[\w\.\(\)]+)\s*)?(?:,\s*(\d+)\s*)?")
_IPADDR_RE = re.compile(r"\bIPAddress\s+(\w+)\s*[\(\{]\s*" + _NUM4 + r"\s*[\)\}]")
_IP4ADDR_RE = re.compile(r"IP4_ADDR\s*\(\s*&?\s*[\w\.\->]*?(ip|gw|netmask)\s*,\s*" + _NUM4)
_IPFIELD_RE = re.compile(r"\.(ip|gw|netmask)(?:\.addr)?\s*=\s*(?:ipaddr_addr|inet_addr|"
                         r"esp_ip4addr_aton)\s*\(\s*(" + _STR + r"|\w+)\s*\)")
_CONFIG_RE = re.compile(r"WiFi\.config\s*\(\s*(\w+)\s*(?:,\s*(\w+))?(?:,\s*(\w+))?")
_SOFTAP_RE = re.compile(r"WiFi\.softAP\s*\(|WIFI_MODE_AP\b")
_CHANNEL_RE = re.compile(r"\.channel\s*=\s*(\d+)")
_PORT_RES = [
    re.compile(r"\b(?:WebServer|AsyncWebServer|WiFiServer|EthernetServer|ESP8266WebServer|"
               r"WebSocketsServer)\s+\w+\s*[\(\{]\s*(\d+)\s*[\)\}]"),
    re.compile(r"\.server_port\s*=\s*(\d+)"),
]
_HTTPD_RE = re.compile(r"HTTPD_DEFAULT_CONFIG|HTTPD_SSL_CONFIG_DEFAULT|\bWebServer\s+\w+\s*;")
_SDK_RE = re.compile(r"^CONFIG_(\w*(?:SSID|PASSWORD|PASS|STATIC_IP\w*|GATEWAY\w*|NETMASK\w*))"
                     r"=\"([^\"]*)\"", re.MULTILINE)

_SSID_NAME = re.compile(r"ssid", re.I)
_PASS_NAME = re.compile(r"pass|psk|pwd|clave|contrase", re.I)
_GW_NAME = re.compile(r"gate|gw|puerta|router", re.I)
_MASK_NAME = re.compile(r"mask|subnet|mascara|máscara|subred", re.I)
_DNS_NAME = re.compile(r"dns", re.I)


def _unescape(text: str) -> str:
    return bytes(text, "utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")


def _valid_ip(text: str) -> bool:
    try:
        ipaddress.IPv4Address(text)
        return True
    except ValueError:
        return False


def _source_files(project: Path) -> list[Path]:
    project = Path(project)
    if project.is_file():
        return [project]
    files = []
    for path in sorted(project.rglob("*")):
        rel = path.relative_to(project).parts
        if any(p.startswith(("build", ".")) or p in ("managed_components", "components")
               for p in rel[:-1]):
            continue
        if path.suffix.lower() in SOURCE_SUFFIXES and path.is_file():
            files.append(path)
    return files


def detect_network(project: Path) -> WifiNetwork | None:
    """Lee el SSID, la contraseña, la IP fija y los puertos del código.

    Reconoce ESP-IDF (wifi_config_t, esp_netif_set_ip_info, IP4_ADDR, httpd) y
    Arduino (WiFi.begin, IPAddress, WiFi.config, WebServer). Devuelve None si el
    código no usa Wi-Fi como estación (por ejemplo, si solo es punto de acceso).
    """
    texts: dict[str, str] = {}
    for path in _source_files(project):
        texts[path.name] = path.read_text(encoding="utf-8", errors="replace")
    sdkconfig = Path(project) / "sdkconfig"
    sdk = sdkconfig.read_text(encoding="utf-8", errors="replace") if sdkconfig.is_file() else ""
    if not texts:
        return None
    joined = "\n".join(texts.values())
    if not re.search(r"WiFi\.begin|esp_wifi_set_config|esp_wifi_connect|WIFI_MODE_STA|"
                     r"WiFiMulti|wifi_config_t", joined):
        return None

    strings: dict[str, str] = {}
    for m in _DEFINE_RE.finditer(joined):
        strings[m.group(1)] = _unescape(m.group(2))
    for m in _VAR_RE.finditer(joined):
        strings.setdefault(m.group(1), _unescape(m.group(2)))
    for m in _SDK_RE.finditer(sdk):
        strings.setdefault("CONFIG_" + m.group(1), m.group(2))

    def value(token: str | None) -> str | None:
        if not token:
            return None
        if token.startswith('"'):
            return _unescape(token[1:-1])
        return strings.get(token.split("(")[0].strip())

    found: list[str] = []
    ssid = password = None
    channel = DEFAULT_CHANNEL

    for m in _BEGIN_RE.finditer(joined):
        ssid = ssid or value(m.group(1))
        if m.group(3):
            password = password if password is not None else value(m.group(3))
        if m.group(5):
            channel = int(m.group(5))
        found.append("WiFi.begin")
    for regex in (_FIELD_RE, _STRCPY_RE):
        for m in regex.finditer(joined):
            v = value(m.group(2))
            if v is None:
                continue
            if m.group(1) == "ssid" and ssid is None:
                ssid = v
                found.append("ssid del wifi_config_t")
            elif m.group(1) == "password" and password is None:
                password = v
    if ssid is None:
        for name, v in strings.items():
            if _SSID_NAME.search(name):
                ssid = v
                found.append(f"constante {name}")
                break
    if password is None:
        for name, v in strings.items():
            if _PASS_NAME.search(name) and not _SSID_NAME.search(name):
                password = v
                break
    if ssid is None:
        return None
    m = _CHANNEL_RE.search(joined)
    if m and 1 <= int(m.group(1)) <= 13:
        channel = int(m.group(1))

    # ---- IP fija ----
    ips: dict[str, str] = {}          # nombre -> "a.b.c.d"
    for m in _IPADDR_RE.finditer(joined):
        ips[m.group(1)] = ".".join(m.group(i) for i in range(2, 6))
    for name, v in strings.items():
        if _valid_ip(v):
            ips.setdefault(name, v)
    role: dict[str, str] = {}         # "ip" | "gw" | "netmask" -> valor
    for m in _IP4ADDR_RE.finditer(joined):
        role.setdefault(m.group(1), ".".join(m.group(i) for i in range(2, 6)))
    for m in _IPFIELD_RE.finditer(joined):
        tok = m.group(2)
        v = _unescape(tok[1:-1]) if tok.startswith('"') else ips.get(tok)
        if v and _valid_ip(v):
            role.setdefault(m.group(1), v)
    for m in _CONFIG_RE.finditer(joined):
        for key, tok in zip(("ip", "gw", "netmask"), m.groups()):
            if tok and tok in ips:
                role.setdefault(key, ips[tok])
        found.append("WiFi.config")
    for name, v in ips.items():
        if _DNS_NAME.search(name):
            continue
        if _MASK_NAME.search(name):
            role.setdefault("netmask", v)
        elif _GW_NAME.search(name):
            role.setdefault("gw", v)
        elif v.startswith("255."):
            role.setdefault("netmask", v)
        else:
            role.setdefault("ip", v)
    static_ip = role.get("ip")
    if static_ip and not re.search(r"dhcpc_stop|WiFi\.config|esp_netif_set_ip_info",
                                   joined):
        static_ip = None   # una IP escrita en el código no basta: también hay que fijarla
    if static_ip:
        found.append(f"IP fija {static_ip}")

    ports: list[int] = []
    for regex in _PORT_RES:
        ports += [int(p) for p in regex.findall(joined)]
    if not ports and _HTTPD_RE.search(joined):
        ports = [80]
    ports = sorted(set(p for p in ports if 0 < p < 65536)) or [80]

    net = WifiNetwork(ssid=ssid, password=password or "", channel=channel,
                      static_ip=static_ip, gateway=role.get("gw"),
                      netmask=role.get("netmask") or "255.255.255.0", ports=ports,
                      found_in=found)
    return net


def is_soft_ap(project: Path) -> bool:
    return any(_SOFTAP_RE.search(p.read_text(encoding="utf-8", errors="replace"))
               for p in _source_files(project))


# ---------------------------------------------------------------------------
# Puertos y alias en la PC
# ---------------------------------------------------------------------------

def address_on_this_pc(ip: str) -> bool:
    """True si la PC ya tiene esta IP (por ejemplo, porque el usuario añadió el alias)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((ip, 0))
        return True
    except OSError:
        return False


def port_free(host: str, port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, port))
        return True
    except OSError:
        return False


def pick_port(host: str, wanted: int, avoid: set[int] | None = None) -> int:
    avoid = avoid or set()
    if wanted not in avoid and port_free(host, wanted):
        return wanted
    for candidate in [8000 + wanted % 1000, 8080, *range(18080, 18200)]:
        if candidate not in avoid and port_free(host, candidate):
            return candidate
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


@dataclass
class Forward:
    """Un puerto del firmware abierto en la PC.

    Si la PC escucha en una IP que no es de bucle (el alias con la IP del ESP32, o
    todas las interfaces con share="lan"), QEMU escucha en 127.0.0.1:relay_port y
    el proceso de la placa pasa las conexiones de host:host_port a ese puerto. Así
    el ESP32 ve llegar al navegador desde la puerta de enlace, como en una red real;
    si QEMU recibiera directo la conexión de 192.168.1.50 hacia 192.168.1.50, el
    ESP32 se vería a sí mismo como cliente y nunca contestaría."""
    guest_port: int
    host: str
    host_port: int
    relay_port: int | None = None

    @property
    def url(self) -> str:
        port = "" if self.host_port == 80 else f":{self.host_port}"
        host = "localhost" if self.host == "127.0.0.1" else self.host
        return f"http://{host}{port}/"

    def qemu(self, guest_ip: str) -> str:
        if self.relay_port is not None:
            return f"hostfwd=tcp:127.0.0.1:{self.relay_port}-{guest_ip}:{self.guest_port}"
        return f"hostfwd=tcp:{self.host}:{self.host_port}-{guest_ip}:{self.guest_port}"

    def relay(self) -> list | None:
        if self.relay_port is None:
            return None
        return [self.host, self.host_port, "127.0.0.1", self.relay_port]

    def to_dict(self) -> dict:
        return {"guest_port": self.guest_port, "host": self.host,
                "host_port": self.host_port, "url": self.url}


def plan_forwards(net: WifiNetwork, share: str = "auto") -> tuple[list[Forward], bool]:
    """Decide dónde escucha la PC. share: "auto" (la IP del ESP32 si la PC la tiene,
    si no 127.0.0.1), "local" (solo 127.0.0.1) o "lan" (todas las interfaces, para
    abrirla también desde el teléfono en la misma red). Devuelve (reenvíos, alias_activo)."""
    alias = share == "auto" and address_on_this_pc(net.device_ip)
    host = net.device_ip if alias else ("0.0.0.0" if share == "lan" else "127.0.0.1")
    used: set[int] = set()
    out = []
    for port in net.ports:
        hp = pick_port(host, port, used)
        used.add(hp)
        relay = None
        if host != "127.0.0.1":
            relay = pick_port("127.0.0.1", 20000 + port % 1000, used)
            used.add(relay)
        out.append(Forward(port, host, hp, relay))
    return out, alias


def alias_commands(ip: str, platform: str | None = None) -> dict:
    """Comandos para que la PC responda en la IP del ESP32. Los corre el usuario como
    administrador; la extensión solo los muestra."""
    platform = platform or sys.platform
    if platform.startswith("win"):
        return {
            "os": "Windows",
            "add": [f'netsh interface ipv4 add address "Loopback" {ip} 255.255.255.255',
                    "netsh interface ipv4 show interfaces"],
            "remove": [f'netsh interface ipv4 delete address "Loopback" {ip}'],
            "note": ("Corre PowerShell como administrador. Windows necesita un adaptador de "
                     "bucle: instala el 'Microsoft KM-TEST Loopback Adapter' (Administrador "
                     "de dispositivos > Acción > Agregar hardware heredado) y nómbralo "
                     "Loopback. No uses la IP de un equipo que ya exista en tu red."),
        }
    if platform == "darwin":
        return {
            "os": "macOS",
            "add": [f"sudo ifconfig lo0 alias {ip} 255.255.255.255"],
            "remove": [f"sudo ifconfig lo0 -alias {ip}"],
            "note": "El alias dura hasta que reinicies la Mac.",
        }
    cmds = [f"sudo ip addr add {ip}/32 dev lo"]
    return {
        "os": "Linux",
        "add": cmds + ["sudo sysctl -w net.ipv4.ip_unprivileged_port_start=80"],
        "remove": [f"sudo ip addr del {ip}/32 dev lo"],
        "note": ("El segundo comando deja que un programa sin permisos abra el puerto 80, "
                 "que es el de la página. Los dos duran hasta reiniciar."),
    }


# ---------------------------------------------------------------------------
# Argumentos de QEMU
# ---------------------------------------------------------------------------

def qemu_env(net: WifiNetwork) -> dict[str, str]:
    env = {ENV_SSID: net.ssid, ENV_CHANNEL: str(net.channel)}
    if net.password:
        env[ENV_PASSWORD] = net.password
    return env


def qemu_nic(net: WifiNetwork, model: str, forwards: list[Forward]) -> str:
    parts = [f"user,model={model}", f"net={net.subnet}", f"host={net.router_ip}",
             f"dhcpstart={net.dhcp_start}", f"dns={net.dns_ip}"]
    parts += [f.qemu(net.device_ip) for f in forwards]
    return ",".join(parts)


def efuse_with_mac(chip: str, mac: bytes) -> bytes:
    """eFuse por defecto del chip (como `idf.py qemu`) con la MAC de fábrica escrita.

    El Wi-Fi del ESP32-C3 en el QEMU con GPIO lee la MAC del eFuse; sin ella el
    radio no arranca. Se escribe al revés en los bytes 24..29 (bloque 1)."""
    if chip != "esp32c3":
        raise ValueError(f"No hace falta eFuse para {chip}.")
    data = bytearray(1024)
    data[38] = 0x0C                    # revisión del chip 0.3, igual que idf.py qemu
    data[24:30] = bytes(reversed(mac))
    return bytes(data)


def mac_for(project: Path) -> bytes:
    """MAC estable por proyecto, con el OUI de Espressif (10:01:00 es el del QEMU)."""
    digest = int.from_bytes(hashlib.sha1(str(Path(project).resolve()).encode()).digest()[:3],
                            "big")
    return bytes([0x10, 0x01, 0x00, (digest >> 16) & 0xFF, (digest >> 8) & 0xFF,
                  digest & 0xFF])


_IP_SEEN = [
    re.compile(r"sta ip:\s*" + _IP),
    re.compile(r"(?:got ip|IP address|IP lista|local ?IP|IP:)\s*:?\s*" + _IP, re.I),
]


def ip_from_serial(line: str) -> str | None:
    for regex in _IP_SEEN:
        m = regex.search(line)
        if m and _valid_ip(m.group(1)):
            return m.group(1)
    return None


@dataclass
class NetworkPlan:
    """Todo lo que hace falta para que la IP del firmware se abra en la PC."""
    net: WifiNetwork
    model: str
    forwards: list[Forward]
    alias_active: bool
    efuse: Path | None = None

    @property
    def qemu_args(self) -> list[str]:
        args = ["-nic", qemu_nic(self.net, self.model, self.forwards)]
        if self.efuse is not None:
            chip = "esp32c3" if "c3" in self.model else "esp32"
            args += ["-drive", f"file={self.efuse},if=none,format=raw,id=efuse",
                     "-global", f"driver=nvram.{chip}.efuse,property=drive,value=efuse"]
        return args

    @property
    def env(self) -> dict[str, str]:
        return qemu_env(self.net)

    @property
    def relays(self) -> list[list]:
        return [r for r in (f.relay() for f in self.forwards) if r]

    @property
    def urls(self) -> list[str]:
        return [f.url for f in self.forwards]

    def to_dict(self) -> dict:
        out = {"network": self.net.to_dict(), "forwards": [f.to_dict() for f in self.forwards],
               "urls": self.urls, "alias_active": self.alias_active}
        if not self.alias_active and self.net.device_ip:
            out["same_ip_on_this_pc"] = {
                "why": (f"Para abrir http://{self.net.device_ip}/ tal cual, la PC tiene que "
                        "responder en esa IP. Corre estos comandos como administrador y "
                        "vuelve a arrancar la simulación; la extensión no los corre sola."),
                **alias_commands(self.net.device_ip)}
        return out


def plan_network(net: WifiNetwork, wifi: dict, workdir: Path, project: Path,
                 share: str = "auto") -> NetworkPlan:
    """`wifi` es la entrada "wifi" de qemu_gpio en targets.json."""
    forwards, alias = plan_forwards(net, share)
    efuse = None
    if wifi.get("efuse_mac"):
        efuse = Path(workdir) / "efuse.bin"
        efuse.parent.mkdir(parents=True, exist_ok=True)
        efuse.write_bytes(efuse_with_mac("esp32c3", mac_for(project)))
    return NetworkPlan(net, wifi["model"], forwards, alias, efuse)
