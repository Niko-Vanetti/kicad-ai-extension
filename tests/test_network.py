"""Pruebas de la red Wi-Fi simulada sin QEMU ni ESP-IDF.

Las que encienden la placa de verdad están en test_network_real.py y solo corren
si la computadora tiene ESP-IDF y libqemu con el parche del router.
"""

from __future__ import annotations

import json
import socket
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware import FirmwareError, FirmwareManager, get_target  # noqa: E402
from firmware.backends.base import SimRun  # noqa: E402
from firmware.backends.qemu_gpio import QemuGpioBackend  # noqa: E402
from firmware.live import LiveSession, start_process  # noqa: E402
from firmware.network import (WifiNetwork, alias_commands, detect_network,  # noqa: E402
                              efuse_with_mac, ip_from_serial, mac_for, plan_forwards,
                              plan_network, qemu_env, qemu_nic)
from firmware.project import create_webctl_project  # noqa: E402
from firmware.toolchain import ToolStatus  # noqa: E402

PATCH = ROOT / "firmware" / "qemu-patches" / "0001-esp32-wifi-router-wpa2.patch"


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


class DetectNetworkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_idf_webctl_template(self):
        create_webctl_project(self.tmp / "p", ssid="Casa Niko", password="una-clave-larga",
                              ip="10.0.0.77", gateway="10.0.0.1")
        net = detect_network(self.tmp / "p")
        self.assertEqual(net.ssid, "Casa Niko")
        self.assertEqual(net.password, "una-clave-larga")
        self.assertEqual(net.static_ip, "10.0.0.77")
        self.assertEqual(net.router_ip, "10.0.0.1")
        self.assertEqual(net.ports, [80])
        self.assertEqual(str(net.subnet), "10.0.0.0/24")
        self.assertEqual(net.problems(), [])

    def test_arduino_static_ip_and_port(self):
        write(self.tmp, "ctl/ctl.ino", """
            #include <WiFi.h>
            #include <WebServer.h>
            const char* ssid = "MiRed";
            const char* password = "12345678";
            IPAddress local_IP(192, 168, 0, 184);
            IPAddress gateway(192, 168, 0, 1);
            IPAddress subnet(255, 255, 255, 0);
            WebServer server(8080);
            void setup() {
              WiFi.config(local_IP, gateway, subnet);
              WiFi.begin(ssid, password);
            }
            void loop() {}
        """)
        net = detect_network(self.tmp / "ctl")
        self.assertEqual((net.ssid, net.password), ("MiRed", "12345678"))
        self.assertEqual((net.static_ip, net.gateway, net.netmask),
                         ("192.168.0.184", "192.168.0.1", "255.255.255.0"))
        self.assertEqual(net.ports, [8080])

    def test_arduino_literals_in_begin_and_dhcp(self):
        write(self.tmp, "d/d.ino", """
            #include <WiFi.h>
            AsyncWebServer server(80);
            void setup() { WiFi.begin("Abierta"); }
        """)
        net = detect_network(self.tmp / "d")
        self.assertEqual(net.ssid, "Abierta")
        self.assertEqual(net.password, "")
        self.assertIsNone(net.static_ip)
        self.assertEqual(net.device_ip, "192.168.1.100")   # primera dirección del DHCP

    def test_ip_written_but_not_applied_is_dhcp(self):
        write(self.tmp, "x/main/main.c", """
            #define WIFI_SSID "A"
            #define WIFI_PASS "abcdefgh"
            #define SERVER_IP "192.168.1.9"   // a dónde manda datos, no su IP
            void app_main(void) { wifi_config_t c; esp_wifi_connect(); }
        """)
        net = detect_network(self.tmp / "x")
        self.assertIsNone(net.static_ip)

    def test_ip4_addr_macro(self):
        write(self.tmp, "y/main/main.c", """
            #define SSID_CASA "Red"
            #define CLAVE "abcdefgh"
            void app_main(void) {
                wifi_config_t wc = {0};
                strcpy((char *)wc.sta.ssid, SSID_CASA);
                strcpy((char *)wc.sta.password, CLAVE);
                esp_netif_ip_info_t info;
                IP4_ADDR(&info.ip, 172, 16, 5, 20);
                IP4_ADDR(&info.gw, 172, 16, 5, 254);
                IP4_ADDR(&info.netmask, 255, 255, 255, 0);
                esp_netif_dhcpc_stop(sta);
                esp_netif_set_ip_info(sta, &info);
            }
        """)
        net = detect_network(self.tmp / "y")
        self.assertEqual((net.ssid, net.password), ("Red", "abcdefgh"))
        self.assertEqual((net.static_ip, net.router_ip), ("172.16.5.20", "172.16.5.254"))

    def test_no_wifi(self):
        write(self.tmp, "z/main/main.c", "void app_main(void) {}\n")
        self.assertIsNone(detect_network(self.tmp / "z"))

    def test_problems_are_reported_like_real_life(self):
        bad = WifiNetwork("R", password="corta", static_ip="192.168.1.50", gateway="10.0.0.1")
        text = " ".join(bad.problems())
        self.assertIn("8 a 63", text)
        self.assertIn("no está en la subred", text)
        self.assertTrue(WifiNetwork("R", static_ip="192.168.1.255").problems())


class QemuArgsTest(unittest.TestCase):
    def test_nic_and_env(self):
        net = WifiNetwork("MiCasa", "clave-secreta", static_ip="192.168.1.50",
                          gateway="192.168.1.1", ports=[80, 81])
        forwards, alias = plan_forwards(net, "local")
        self.assertFalse(alias)
        nic = qemu_nic(net, "esp32_wifi", forwards)
        self.assertTrue(nic.startswith("user,model=esp32_wifi,net=192.168.1.0/24,"
                                       "host=192.168.1.1,dhcpstart=192.168.1.100,"
                                       "dns=192.168.1.3"))
        for fw in forwards:
            self.assertIn(f"hostfwd=tcp:127.0.0.1:{fw.host_port}-192.168.1.50:{fw.guest_port}",
                          nic)
        self.assertEqual(len({f.host_port for f in forwards}), 2)
        self.assertEqual(qemu_env(net), {"ESP32_SIM_WIFI_SSID": "MiCasa",
                                         "ESP32_SIM_WIFI_CHANNEL": "6",
                                         "ESP32_SIM_WIFI_PASSWORD": "clave-secreta"})
        self.assertNotIn("ESP32_SIM_WIFI_PASSWORD", qemu_env(WifiNetwork("Abierta")))

    def test_dns_and_dhcp_avoid_the_device(self):
        net = WifiNetwork("R", static_ip="192.168.1.3", gateway="192.168.1.1")
        self.assertEqual(net.dns_ip, "192.168.1.4")
        net = WifiNetwork("R", static_ip="192.168.1.100")
        self.assertEqual(net.dhcp_start, "192.168.1.101")

    def test_busy_port_moves(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            busy = s.getsockname()[1]
            forwards, _ = plan_forwards(WifiNetwork("R", ports=[busy]), "local")
            self.assertNotEqual(forwards[0].host_port, busy)
            self.assertIn(f":{forwards[0].host_port}/", forwards[0].url)

    def test_alias_detected(self):
        # 127.0.0.2 responde en Linux sin alias (todo 127/8 es la PC); sirve de prueba.
        if sys.platform.startswith("linux"):
            forwards, alias = plan_forwards(WifiNetwork("R", static_ip="127.0.0.2",
                                                        gateway="127.0.0.1"), "auto")
            self.assertTrue(alias)
            self.assertEqual(forwards[0].host, "127.0.0.2")
            # QEMU escucha en 127.0.0.1 y el proceso de la placa pasa las conexiones:
            # si no, el ESP32 vería llegar el navegador desde su propia IP.
            self.assertIsNotNone(forwards[0].relay_port)
            self.assertIn("hostfwd=tcp:127.0.0.1:", forwards[0].qemu("127.0.0.2"))
            self.assertEqual(forwards[0].relay()[:2], ["127.0.0.2", forwards[0].host_port])

    def test_worker_relay_passes_bytes(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "worker", ROOT / "firmware" / "qemu_gpio_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        with socket.socket() as echo:
            echo.bind(("127.0.0.1", 0))
            echo.listen()
            target = echo.getsockname()[1]
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                front = probe.getsockname()[1]
            stop = worker.start_relay("127.0.0.1", front, "127.0.0.1", target)
            self.addCleanup(stop)
            with socket.create_connection(("127.0.0.1", front), timeout=5) as client:
                conn, _ = echo.accept()
                with conn:
                    client.sendall(b"GET / HTTP/1.0\r\n\r\n")
                    self.assertEqual(conn.recv(100), b"GET / HTTP/1.0\r\n\r\n")
                    conn.sendall(b"HTTP/1.0 200 OK\r\n\r\nok")
                    self.assertTrue(client.recv(100).startswith(b"HTTP/1.0 200"))

    def test_alias_commands_never_run(self):
        for platform, os_name in (("linux", "Linux"), ("darwin", "macOS"), ("win32", "Windows")):
            cmds = alias_commands("192.168.1.50", platform)
            self.assertEqual(cmds["os"], os_name)
            self.assertTrue(all("192.168.1.50" in c for c in cmds["remove"]))

    def test_efuse_has_the_mac(self):
        mac = bytes([0x10, 0x01, 0x00, 0xAA, 0xBB, 0xCC])
        data = efuse_with_mac("esp32c3", mac)
        self.assertEqual(len(data), 1024)
        self.assertEqual(data[24:30], bytes(reversed(mac)))
        self.assertEqual(data[38], 0x0C)
        self.assertEqual(mac_for(Path("/a")), mac_for(Path("/a")))
        self.assertNotEqual(mac_for(Path("/a")), mac_for(Path("/b")))

    def test_plan_for_c3_adds_efuse(self):
        tmp = Path(tempfile.mkdtemp())
        plan = plan_network(WifiNetwork("R", static_ip="192.168.1.50"),
                            {"model": "esp32c3_wifi", "efuse_mac": True}, tmp, tmp, "local")
        self.assertTrue((tmp / "efuse.bin").is_file())
        self.assertIn("driver=nvram.esp32c3.efuse,property=drive,value=efuse", plan.qemu_args)
        info = plan.to_dict()
        self.assertFalse(info["alias_active"])
        self.assertIn("same_ip_on_this_pc", info)

    def test_ip_from_serial(self):
        self.assertEqual(ip_from_serial("I (5458) esp_netif_handlers: sta ip: 192.168.1.50, "
                                        "mask: 255.255.255.0"), "192.168.1.50")
        self.assertEqual(ip_from_serial("I (5458) webctl: IP lista: 10.0.0.7"), "10.0.0.7")
        self.assertEqual(ip_from_serial("WiFi conectado. IP: 192.168.0.184"), "192.168.0.184")
        self.assertIsNone(ip_from_serial("I (12) boot: ESP-IDF v6.1.1"))


class TargetsWifiTest(unittest.TestCase):
    def test_wifi_models(self):
        self.assertEqual(get_target("esp32").qemu_gpio["wifi"]["model"], "esp32_wifi")
        self.assertTrue(get_target("esp32c3").qemu_gpio["wifi"]["efuse_mac"])

    def test_patch_is_shipped(self):
        text = PATCH.read_text(encoding="utf-8")
        for needle in ("esp32_wifi_router.c", "ESP32_SIM_WIFI_SSID", "qcrypto_pbkdf2",
                       "esp32_router_seal", "GPL-2.0-or-later"):
            self.assertIn(needle, text)


class FakeTools:
    @staticmethod
    def status(lib_dir: Path) -> ToolStatus:
        status = ToolStatus()
        status.libqemu = {"libqemu-xtensa": str(lib_dir / "libqemu-xtensa.so"),
                          "libqemu-riscv32": str(lib_dir / "libqemu-riscv32.so")}
        return status


class BackendConfigTest(unittest.TestCase):
    def test_config_carries_network_and_realtime(self):
        tmp = Path(tempfile.mkdtemp())
        net = WifiNetwork("MiCasa", "clave-secreta", static_ip="192.168.1.50")
        plan = plan_network(net, {"model": "esp32_wifi"}, tmp, tmp, "local")
        image = tmp / "flash.bin"
        image.write_bytes(b"\xff" * 16)
        sim = SimRun(get_target("esp32"), tmp, flash_image=image, timeout_ms=0,
                     network=plan, realtime=True)
        cfg = json.loads(QemuGpioBackend().write_config(sim, FakeTools.status(tmp))
                         .read_text())
        self.assertTrue(cfg["realtime"])
        self.assertEqual(cfg["end_us"], 0)
        self.assertEqual(cfg["extra_args"][0], "-nic")
        self.assertEqual(cfg["env"]["ESP32_SIM_WIFI_SSID"], "MiCasa")
        self.assertEqual(cfg["relays"], [])          # en localhost QEMU escucha directo

    def test_target_without_wifi_model_is_refused(self):
        tmp = Path(tempfile.mkdtemp())
        target = get_target("esp32")
        plan = plan_network(WifiNetwork("R"), {"model": "esp32_wifi"}, tmp, tmp, "local")
        no_wifi = type(target)(**{**target.__dict__,
                                  "qemu_gpio": {k: v for k, v in target.qemu_gpio.items()
                                                if k != "wifi"}})
        image = tmp / "f.bin"
        image.write_bytes(b"\xff")
        sim = SimRun(no_wifi, tmp, flash_image=image, network=plan)
        with self.assertRaises(Exception):
            QemuGpioBackend().write_config(sim, FakeTools.status(tmp))


class ManagerNetworkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        create_webctl_project(self.tmp / "web")
        self.fm = FirmwareManager(self.tmp / "work", detect=lambda: FakeTools.status(self.tmp))

    def test_plan_supported_and_unsupported(self):
        plan = self.fm.network_plan(self.tmp / "web", "esp32", share="local")
        self.assertTrue(plan["supported"])
        self.assertEqual(plan["network"]["device_ip"], "192.168.1.50")
        other = self.fm.network_plan(self.tmp / "web", "esp32s3")
        self.assertFalse(other["supported"])
        self.assertIn("ESP32-C3", other["note"])

    def test_overrides_fill_gaps(self):
        net = self.fm.detect_network(self.tmp / "web", {"static_ip": "192.168.1.60",
                                                       "ports": [80, 81]})
        self.assertEqual((net.static_ip, net.ports), ("192.168.1.60", [80, 81]))

    def test_router_of_your_house_can_differ(self):
        plan = self.fm._network_for(get_target("esp32"), self.tmp / "web", self.tmp / "w",
                                    "local", None, {"password": "otra-clave"})
        self.assertEqual(plan.env["ESP32_SIM_WIFI_PASSWORD"], "otra-clave")

    def test_live_without_libqemu_explains(self):
        fm = FirmwareManager(self.tmp / "w2", detect=ToolStatus)
        with self.assertRaises(FirmwareError):
            fm.start_live(self.tmp / "web", "esp32")

    def test_unknown_session(self):
        with self.assertRaises(FirmwareError):
            self.fm.live_status("nada")
        self.assertEqual(self.fm.stop_live(), [])


class LiveSessionTest(unittest.TestCase):
    """Una "placa" falsa: un programa que escribe la consola y los pines como el
    proceso real y sirve una página por un puerto de la PC."""

    FAKE = textwrap.dedent('''
        import http.server, sys, threading
        port = int(sys.argv[1])
        print("I (1) esp_netif_handlers: sta ip: 192.168.1.50, mask: 255.255.255.0", flush=True)
        ev = open("events.txt", "w", buffering=1)
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                ev.write("@KSIM pin 10.000 2 1\\n")
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
            def log_message(self, *a): pass
        http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
    ''')

    def test_ready_status_and_stop(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "fake.py").write_text(self.FAKE, encoding="utf-8")
        net = WifiNetwork("R", static_ip="192.168.1.50")
        plan = plan_network(net, {"model": "esp32_wifi"}, tmp, tmp, "local")
        port = plan.forwards[0].host_port
        proc = start_process([sys.executable, "-I", str(tmp / "fake.py"), str(port)], tmp)
        session = LiveSession("esp32-1", "esp32", tmp, proc, plan)
        try:
            self.assertTrue(session.wait_ready(20))
            time.sleep(0.2)
            status = session.status()
            self.assertEqual(status["wifi"], "conectado")
            self.assertEqual(status["ip_seen"], "192.168.1.50")
            self.assertEqual(status["pins"], {"2": 1})
            self.assertTrue(status["running"])
        finally:
            session.stop()
        self.assertFalse(session.running())

    def test_wrong_password_is_reported(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "fake.py").write_text(
            'print("esp32_wifi: router R: wrong password from 10:01:00:00:00:01", flush=True)\n'
            'import time; time.sleep(30)\n', encoding="utf-8")
        plan = plan_network(WifiNetwork("R", "abcdefgh"), {"model": "esp32_wifi"}, tmp, tmp,
                            "local")
        proc = start_process([sys.executable, "-I", str(tmp / "fake.py")], tmp)
        session = LiveSession("esp32-2", "esp32", tmp, proc, plan)
        try:
            self.assertFalse(session.wait_ready(10))
            self.assertTrue(session.status()["wifi"].startswith("contraseña rechazada"))
        finally:
            session.stop()


if __name__ == "__main__":
    unittest.main()
