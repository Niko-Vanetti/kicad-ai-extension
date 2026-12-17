"""Pruebas del gestor de firmware sin ESP-IDF, QEMU, Wokwi ni red.

Los programas externos (idf.py, qemu-system-*, wokwi-cli) se reemplazan por
scripts falsos que dejan los mismos archivos que dejarían los reales. Así se
prueba el pegamento; la prueba contra las herramientas reales queda pendiente.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware import FirmwareManager, PinTrace, all_targets, get_target  # noqa: E402
from firmware.backends import wokwi as wokwi_mod  # noqa: E402
from firmware.backends.qemu import direct_command  # noqa: E402
from firmware.build import BuildResult, load_idf_build, merge_flash_image, parse_flash_size  # noqa: E402
from firmware.netlist import find_esp32_refs, parse_netlist  # noqa: E402
from firmware.pin_bridge import PinProbe, gpio_from_pin_name, probes_from_nodes  # noqa: E402
from firmware.project import create_idf_project  # noqa: E402
from firmware.toolchain import (IdfEnvironment, ToolStatus, detect_tools,  # noqa: E402
                                install_plan, parse_eim_list, run_streaming)
from firmware.vcd import parse_vcd  # noqa: E402

NETLIST = """(export (version "E")
  (components (comp (ref "U1") (value "ESP32-C6-WROOM-1")))
  (nets
    (net (code "1") (name "/LED") (class "Default")
      (node (ref "U1") (pin "6") (pinfunction "IO4") (pintype "bidirectional"))
      (node (ref "R1") (pin "1") (pintype "passive")))
    (net (code "2") (name "/SDA")
      (node (ref "U1") (pin "9") (pinfunction "GPIO6/ADC1_CH6") (pintype "bidirectional")))
    (net (code "3") (name "unconnected-(U1-IO7-Pad10)")
      (node (ref "U1") (pin "10") (pinfunction "IO7") (pintype "bidirectional+no_connect")))
    (net (code "4") (name "GND")
      (node (ref "U1") (pin "1") (pinfunction "GND") (pintype "power_in")))))
"""

VCD = """$timescale 1ns $end
$scope module logic1 $end
$var wire 1 ! D0 $end
$var wire 1 " D1 $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
0!
x"
$end
#500000000
1!
1"
#1000000000
0!
"""


def _script(path: Path, body: str) -> str:
    """Programa falso en Python, ejecutable en Linux, macOS y Windows."""
    path.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    if os.name == "nt":  # en Windows se llama al intérprete
        bat = path.with_suffix(".bat")
        bat.write_text(f'@"{sys.executable}" "{path}" %*\n')
        return str(bat)
    return str(path)


class CatalogTests(unittest.TestCase):
    def test_whole_family(self):
        ids = {t.id for t in all_targets()}
        self.assertTrue({"esp32", "esp32s2", "esp32s3", "esp32c2", "esp32c3", "esp32c5",
                         "esp32c6", "esp32c61", "esp32h2", "esp32p4"} <= ids)

    def test_aliases(self):
        self.assertEqual(get_target("ESP32-C6").id, "esp32c6")
        with self.assertRaises(KeyError):
            get_target("esp8266")

    def test_pin_capable_have_board(self):
        for t in all_targets():
            if t.wokwi:
                self.assertTrue(t.wokwi["board"].startswith("board-"), t.id)
            if t.qemu:
                self.assertIn(t.qemu["binary"], ("qemu-system-xtensa", "qemu-system-riscv32"))
                self.assertEqual(t.qemu["binary"] == "qemu-system-xtensa", t.arch == "xtensa")
        self.assertIsNone(get_target("esp32c2").wokwi)


class ToolchainTests(unittest.TestCase):
    def test_eim_list_parsing(self):
        out = "Installed versions:\n  v5.5.2\n* v6.1.1 (selected)\n  v6.0\n"
        self.assertEqual(parse_eim_list(out), ["v6.1.1", "v6.0", "v5.5.2"])

    def test_idf_command_modes(self):
        self.assertEqual(IdfEnvironment("path").command(["build"]), ["idf.py", "build"])
        cmd = IdfEnvironment("eim", "v6.1.1").command(["-C", "my proj", "build"])
        self.assertEqual(cmd[:2], ["eim", "run"])
        self.assertEqual(cmd[-1], "v6.1.1")
        self.assertIn("build", cmd[2])

    def test_detect_with_eim(self):
        found = {"eim": "/x/eim", "wokwi-cli": "/x/wokwi-cli"}
        status = detect_tools(which=found.get, env={"WOKWI_CLI_TOKEN": "wok_x"},
                              runner=lambda cmd: "v6.1.1\nv6.0.1\n")
        self.assertEqual((status.idf.mode, status.idf.version), ("eim", "v6.1.1"))
        self.assertTrue(status.wokwi_token)

    def test_install_plan_lists_missing_and_installs_nothing(self):
        steps = install_plan(get_target("esp32c3"), ToolStatus())
        text = " ".join(s["what"] for s in steps)
        self.assertIn("ESP-IDF", text)
        self.assertIn("QEMU", text)
        self.assertIn("wokwi-cli", text)
        c6 = install_plan(get_target("esp32c6"), ToolStatus())
        self.assertTrue(any("esp-develop" in s["what"] for s in c6))

    def test_run_streaming_stop_and_timeout(self):
        loop = [sys.executable, "-c",
                "import time\nfor i in range(100):\n print(i, flush=True); time.sleep(0.05)"]
        code, lines = run_streaming(loop, stop_when=lambda l: l == "3")
        self.assertEqual((code, lines[-1]), (0, "3"))
        code, _ = run_streaming(loop, timeout_s=0.3)
        self.assertEqual(code, -9)


class BuildTests(unittest.TestCase):
    def test_flash_size(self):
        self.assertEqual(parse_flash_size("4MB"), 4 * 1024 * 1024)
        self.assertEqual(parse_flash_size("512KB"), 512 * 1024)
        self.assertEqual(parse_flash_size("detect"), 4 * 1024 * 1024)

    def test_project_scaffold_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            created = create_idf_project(Path(tmp), "demo", 4)
            self.assertEqual(len(created), 3)
            self.assertIn("#define BLINK_GPIO 4", (Path(tmp) / "main/main.c").read_text())
            self.assertEqual(create_idf_project(Path(tmp), "demo", 4), [])
            with self.assertRaises(ValueError):
                create_idf_project(Path(tmp), "bad name")

    def test_fake_idf_build_and_flash_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fake = _script(tmp / "idf.py", """
                import json, sys
                from pathlib import Path
                args = sys.argv[1:]
                proj, build = Path(args[args.index("-C") + 1]), Path(args[args.index("-B") + 1])
                if "set-target" in args:
                    t = args[args.index("set-target") + 1]
                    (proj / "sdkconfig").write_text(f'CONFIG_IDF_TARGET="{t}"\\n')
                    print("target", t)
                    sys.exit(0)
                t = (proj / "sdkconfig").read_text().split('"')[1]
                build.mkdir(parents=True, exist_ok=True)
                (build / "bootloader").mkdir(exist_ok=True)
                (build / "bootloader/bootloader.bin").write_bytes(b"B" * 16)
                (build / "partition_table").mkdir(exist_ok=True)
                (build / "partition_table/partition-table.bin").write_bytes(b"P" * 8)
                (build / "app.bin").write_bytes(b"A" * 32)
                (build / "app.elf").write_bytes(b"ELF")
                boot = "0x0" if t.startswith("esp32c") else "0x1000"
                (build / "flasher_args.json").write_text(json.dumps({
                    "flash_files": {boot: "bootloader/bootloader.bin",
                                    "0x8000": "partition_table/partition-table.bin",
                                    "0x10000": "app.bin"},
                    "flash_settings": {"flash_mode": "dio", "flash_size": "2MB"},
                    "extra_esptool_args": {"chip": t}}))
                (build / "project_description.json").write_text(json.dumps({"app_elf": "app.elf"}))
                print("Project build complete.")
            """)
            proj = tmp / "proj"
            create_idf_project(proj, "demo")
            tools = ToolStatus(idf=IdfEnvironment("path", idf_py=fake))
            manager = FirmwareManager(workdir=tmp / "work", detect=lambda: tools)
            lines = []
            build = manager.build(proj, "esp32c6", on_line=lines.append)
            self.assertIn("Project build complete.", lines)
            self.assertEqual(build.flash_size, 2 * 1024 * 1024)
            image = manager.flash(build).read_bytes()
            self.assertEqual(len(image), 2 * 1024 * 1024)
            self.assertEqual(image[:16], b"B" * 16)
            self.assertEqual(image[0x8000:0x8008], b"P" * 8)
            self.assertEqual(image[0x10000:0x10020], b"A" * 32)
            self.assertEqual(image[0x20], 0xFF)
            with self.assertRaises(Exception):
                load_idf_build(build.build_dir, "esp32s3")

    def test_image_too_big(self):
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "app.bin"
            big.write_bytes(b"\0" * 2048)
            build = BuildResult("esp32", Path(tmp), {0x400: big}, 2048)
            with self.assertRaises(Exception):
                merge_flash_image(build, Path(tmp) / "out.bin")


class PinTests(unittest.TestCase):
    def test_gpio_names(self):
        cases = {"IO4": 4, "GPIO04": 4, "GPIO6/ADC1_CH6": 6, "MTMS/GPIO4": 4,
                 "IO21/TOUCH": 21, "GND": None, "EN": None, "TXD0": None, "3V3": None}
        for name, gpio in cases.items():
            self.assertEqual(gpio_from_pin_name(name), gpio, name)

    def test_netlist_to_probes(self):
        nodes = parse_netlist(NETLIST)
        self.assertEqual(find_esp32_refs(nodes), ["U1"])
        probes = probes_from_nodes(nodes, "U1")
        self.assertEqual([(p.gpio, p.net) for p in probes], [(4, "/LED"), (6, "/SDA")])

    def test_vcd_to_trace(self):
        vcd = parse_vcd(VCD)
        self.assertEqual(vcd.end_ns, 1_000_000_000)
        probes = [PinProbe(4, "/LED"), PinProbe(6, "/SDA")]
        trace = wokwi_mod.trace_from_vcd(vcd, probes)
        self.assertEqual(trace.level_at(4, 0), 0)
        self.assertEqual(trace.level_at(4, 600_000_000), 1)
        self.assertEqual(trace.level_at(4, 1_000_000_000), 0)
        self.assertIsNone(trace.level_at(6, 0))
        self.assertEqual(trace.level_at(6, 500_000_000), 1)
        self.assertEqual(trace.net_of(6), "/SDA")

    def test_wokwi_diagram(self):
        probes = [PinProbe(g, f"N{g}") for g in range(10)]
        diagram = wokwi_mod.build_diagram(get_target("esp32c6"), probes)
        types = [p["type"] for p in diagram["parts"]]
        self.assertEqual(types[0], "board-esp32-c6-devkitc-1")
        self.assertEqual(types.count("wokwi-logic-analyzer"), 2)
        self.assertIn(["esp:9", "logic2:D1", "green", []], diagram["connections"])


class BackendTests(unittest.TestCase):
    def test_qemu_direct_command(self):
        x = direct_command("qemu-system-xtensa", "esp32", Path("f.bin"))
        self.assertNotIn("-icount", x)
        r = direct_command("qemu-system-riscv32", "esp32c3", Path("f.bin"))
        self.assertIn("-icount", r)
        self.assertIn("file=f.bin,if=mtd,format=raw", r)

    def test_auto_picks_local_without_pins_and_wokwi_with_pins(self):
        tools = ToolStatus(qemu={"qemu-system-riscv32": "/q"}, wokwi_cli="/w", wokwi_token=True)
        m = FirmwareManager(detect=lambda: tools)
        c3 = get_target("esp32c3")
        self.assertEqual(m.pick_backend(c3, want_pins=False).name, "qemu")
        self.assertEqual(m.pick_backend(c3, want_pins=True).name, "wokwi")
        self.assertEqual(m.pick_backend(get_target("esp32h2"), want_pins=False).name, "wokwi")
        with self.assertRaises(Exception):
            m.pick_backend(get_target("esp32c2"), want_pins=False)

    def _build(self, tmp: Path, target: str) -> tuple[BuildResult, Path]:
        image = tmp / "flash.bin"
        image.write_bytes(b"\xff" * 1024)
        return BuildResult(target, tmp, {0: image}, 1024), image

    def test_fake_qemu_run_stops_on_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fake = _script(tmp / "qemu-system-riscv32", """
                import time
                for line in ["ESP-ROM:esp32c3", "I (10) main: hola", "GPIO2=1"]:
                    print(line, flush=True)
                time.sleep(30)
            """)
            tools = ToolStatus(qemu={"qemu-system-riscv32": fake})
            m = FirmwareManager(workdir=tmp / "w", detect=lambda: tools)
            build, image = self._build(tmp, "esp32c3")
            result = m.run(build, image, expect_text="GPIO2=1", timeout_ms=20_000)
            self.assertEqual((result.backend, result.exit_code), ("qemu", 0))
            self.assertIn("I (10) main: hola", result.serial)

    def test_fake_wokwi_run_publishes_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fake = _script(tmp / "wokwi-cli", f"""
                import sys
                from pathlib import Path
                a = sys.argv[1:]
                proj = Path(a[-1])
                assert (proj / "diagram.json").exists() and (proj / "wokwi.toml").exists()
                Path(a[a.index("--serial-log-file") + 1]).write_text("GPIO4=1\\n")
                Path(a[a.index("--vcd-file") + 1]).write_text({VCD!r})
            """)
            tools = ToolStatus(wokwi_cli=fake, wokwi_token=True)
            m = FirmwareManager(workdir=tmp / "w", detect=lambda: tools)
            got: list[PinTrace] = []

            class Sink:
                def on_pin_trace(self, trace):
                    got.append(trace)

            m.pins.register(Sink())
            build, image = self._build(tmp, "esp32c6")
            result = m.run(build, image, probes=[PinProbe(4, "/LED")])
            self.assertEqual((result.backend, result.exit_code), ("wokwi", 0))
            self.assertEqual(result.serial, ["GPIO4=1"])
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0].level_at(4, 600_000_000), 1)
            toml = (tmp / "w" / "wokwi_esp32c6" / "wokwi.toml").read_text()
            self.assertIn("firmware =", toml)


class AgentToolTests(unittest.TestCase):
    def test_tools_registered(self):
        from kicad_ai.tools import build_tools

        specs, execute = build_tools(object(), FirmwareManager(detect=ToolStatus))
        names = {s.name for s in specs}
        self.assertTrue({"firmware_targets", "firmware_status", "firmware_build",
                         "firmware_run", "firmware_new_project"} <= names)
        status = execute("firmware_status", {"target": "esp32s3"})
        self.assertIn("missing", status)
        with self.assertRaises(ValueError):
            execute("firmware_run", {})


if __name__ == "__main__":
    unittest.main()
