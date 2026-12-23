"""Pruebas del gestor de firmware sin ESP-IDF, QEMU ni red.

Los programas externos (idf.py, qemu-system-*, libqemu) se reemplazan por
programas falsos que dejan los mismos archivos o llaman las mismas funciones
que los reales. El simulador propio sí se compila y se corre de verdad con el
compilador de C de la PC (gcc o clang); si no hay, esas pruebas se saltan.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware import FirmwareError, FirmwareManager, PinTrace, all_targets, get_target  # noqa: E402
from firmware import ksim  # noqa: E402
from firmware.backends.base import SimRun  # noqa: E402
from firmware.backends.host import HostBackend, arduino_translation_unit  # noqa: E402
from firmware.backends.qemu import QemuBackend, direct_command  # noqa: E402
from firmware.backends.qemu_gpio import QemuGpioBackend  # noqa: E402
from firmware.build import BuildResult, load_idf_build, merge_flash_image, parse_flash_size  # noqa: E402
from firmware.netlist import find_esp32_refs, parse_netlist  # noqa: E402
from firmware.pin_bridge import (PinEdge, PinProbe, gpio_from_pin_name,  # noqa: E402
                                 pin_aliases, probes_from_nodes)
from firmware.project import create_idf_project  # noqa: E402
from firmware.toolchain import (IdfEnvironment, ToolStatus, detect_tools,  # noqa: E402
                                install_plan, parse_eim_list, run_streaming)
from firmware.pcb import read_pcb  # noqa: E402
from firmware.upload import check_upload, check_upload_nodes, find_mcus  # noqa: E402
from firmware.zigcc import installed_zig  # noqa: E402
from firmware.vcd import parse_vcd, write_vcd  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
from netlist_fixtures import c3_board, c3_devkit, c6_module  # noqa: E402
from pcb_fixtures import pcb_from_netlist, pcb_from_parts  # noqa: E402

HAS_CC = installed_zig() is not None or bool((shutil.which("gcc") or shutil.which("clang")) and
              (shutil.which("g++") or shutil.which("clang++")))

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
        self.assertEqual(ids, {"esp32", "esp32s2", "esp32s3", "esp32c2", "esp32c3", "esp32c5",
                               "esp32c6", "esp32c61", "esp32h2", "esp32p4", "esp32s31",
                               "esp32h21", "esp32h4"})

    def test_aliases(self):
        self.assertEqual(get_target("ESP32-C6").id, "esp32c6")
        with self.assertRaises(KeyError):
            get_target("esp8266")

    def test_gpio_tables(self):
        esp32 = get_target("esp32")
        self.assertEqual(esp32.gpio_count, 40)
        self.assertTrue((esp32.valid_mask >> 34) & 1)
        self.assertFalse((esp32.output_mask >> 34) & 1)   # 34-39 solo entrada
        self.assertFalse((esp32.valid_mask >> 24) & 1)    # el ESP32 no tiene GPIO24
        self.assertEqual(get_target("esp32c6").gpio_count, 31)
        self.assertEqual(get_target("esp32p4").gpio_count, 55)

    def test_program_pins_exist(self):
        for t in all_targets():
            pins = [t.program["uart0"]["tx"], t.program["uart0"]["rx"]]
            for key in ("usb_serial_jtag", "usb_otg"):
                if t.program.get(key):
                    pins += [t.program[key]["dm"], t.program[key]["dp"]]
            if t.program.get("jtag"):
                pins += list(t.program["jtag"].values())
            for sel in (t.program.get("download") or {}).get("select", []):
                pins.append(sel["gpio"])
            for pin in pins:
                self.assertTrue((t.valid_mask >> pin) & 1, f"{t.id} GPIO{pin}")

    def test_levels(self):
        for t in all_targets():
            self.assertIn("host", t.levels())
            if t.qemu:
                self.assertEqual(t.qemu["binary"] == "qemu-system-xtensa", t.arch == "xtensa")
        self.assertEqual(get_target("esp32").levels()[0], "qemu_gpio")
        self.assertEqual(get_target("esp32c3").levels()[0], "qemu_gpio")
        self.assertEqual(get_target("esp32h2").levels(), ["host"])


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

    def test_detect_with_eim_and_libqemu(self):
        with tempfile.TemporaryDirectory() as tmp:
            suffix = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")
            (Path(tmp) / f"libqemu-riscv32{suffix}").write_bytes(b"")
            found = {"eim": "/x/eim", "gcc": "/x/gcc", "g++": "/x/g++"}
            status = detect_tools(which=found.get, env={"KICAD_AI_LIBQEMU_DIR": tmp},
                                  runner=lambda cmd: "v6.1.1\nv6.0.1\n")
        self.assertEqual((status.idf.mode, status.idf.version), ("eim", "v6.1.1"))
        self.assertEqual((status.cc, status.cxx), ("/x/gcc", "/x/g++"))
        self.assertIn("libqemu-riscv32", status.libqemu)

    def test_install_plan_lists_missing_and_installs_nothing(self):
        steps = install_plan(get_target("esp32c3"), ToolStatus())
        text = " ".join(s["what"] for s in steps)
        self.assertIn("ESP-IDF", text)
        self.assertIn("QEMU", text)
        self.assertIn("lcgamboa", " ".join(s.get("where", "") for s in steps))
        self.assertIn("gcc", text)
        self.assertNotIn("wokwi", text.lower())
        c6 = install_plan(get_target("esp32c6"), ToolStatus())
        self.assertTrue(any("esp-develop" in s["what"] for s in c6))

    def test_run_streaming_stop_and_timeout(self):
        loop = [sys.executable, "-c",
                "import time\nfor i in range(100):\n print(i, flush=True); time.sleep(0.05)"]
        code, lines = run_streaming(loop, stop_when=lambda l: l == "3")
        self.assertEqual((code, lines[-1]), (0, "3"))
        code, _ = run_streaming(loop, timeout_s=0.3)
        self.assertEqual(code, -9)

    @unittest.skipUnless(os.name == "nt", "proceso lanzado desde un archivo .bat")
    def test_run_streaming_timeout_stops_windows_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = _script(Path(tmp) / "wrapper", """
                import time
                print("ready", flush=True)
                time.sleep(30)
            """)
            code, lines = run_streaming([fake], cwd=tmp, timeout_s=1)
            self.assertEqual((code, lines), (-9, ["ready"]))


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
                 "IO21/TOUCH": 21, "GND": None, "EN": None, "TXD0": None, "3V3": None,
                 "GPIO19/USB_D-": 19, "RXD0/IO3": 3}
        for name, gpio in cases.items():
            self.assertEqual(gpio_from_pin_name(name), gpio, name)

    def test_function_names_per_variant(self):
        c3 = pin_aliases(get_target("esp32c3").program)
        self.assertEqual(gpio_from_pin_name("U0TXD", c3), 21)
        self.assertEqual(gpio_from_pin_name("MTMS", c3), 4)
        s2 = pin_aliases(get_target("esp32s2").program)
        self.assertEqual(gpio_from_pin_name("MTD0", s2), 40)   # así viene escrito en el símbolo
        self.assertEqual(gpio_from_pin_name("TXD0", pin_aliases(get_target("esp32").program)), 1)

    def test_netlist_to_probes(self):
        nodes = parse_netlist(NETLIST)
        self.assertEqual(find_esp32_refs(nodes), ["U1"])
        probes = probes_from_nodes(nodes, "U1")
        self.assertEqual([(p.gpio, p.net) for p in probes], [(4, "/LED"), (6, "/SDA")])

    def test_netlist_pin_names_with_number_suffix(self):
        # KiCad 10 escribe "DN1_A7" o "IO12_13" (nombre y número) cuando el símbolo repite nombres de pin.
        text = NETLIST.replace('(pinfunction "IO4")', '(pinfunction "IO4_6")')
        nodes = parse_netlist(text)
        self.assertIn("IO4", [n["pinfunction"] for n in nodes])
        self.assertEqual([(p.gpio, p.net) for p in probes_from_nodes(nodes, "U1")],
                         [(4, "/LED"), (6, "/SDA")])

    def test_vcd_round_trip(self):
        vcd = parse_vcd(VCD)
        self.assertEqual(vcd.end_ns, 1_000_000_000)
        self.assertEqual(vcd.by_name("D0").changes, [(0, 0), (500_000_000, 1), (1_000_000_000, 0)])
        trace = PinTrace([PinProbe(4, "/LED")],
                         [PinEdge(0, 4, 0), PinEdge(500, 4, 1), PinEdge(700, 4, None)], 1000)
        back = parse_vcd(write_vcd(trace))
        self.assertEqual(back.by_name("GPIO4_LED").changes, [(0, None), (0, 0), (500, 1), (700, None)])
        self.assertEqual(back.end_ns, 1000)

    def test_ksim_events(self):
        text = ("@KSIM start 0.000 ESP32-C6\n@KSIM dir 0.000 8 out\n@KSIM pin 0.000 8 0\n"
                "@KSIM pin 0.000 8 0\n@KSIM pin 500000.000 8 1\n@KSIM pwm 10.500 5 5000 0.25\n"
                "@KSIM warn 12.000 GPIO40 no existe\n@KSIM dir 600000.000 8 in\n"
                "@KSIM end 1000000.000\n")
        report = ksim.parse_events(text, [PinProbe(8, "/LED")])
        self.assertTrue(report.finished)
        self.assertEqual([(e.t_ns, e.level) for e in report.trace.edges],
                         [(0, 0), (500_000_000, 1), (600_000_000, None)])
        self.assertEqual(report.trace.pwm[0].t_ns, 10_500)
        self.assertEqual(report.warnings, ["GPIO40 no existe"])
        self.assertEqual(report.trace.end_ns, 1_000_000_000)

    def test_target_headers(self):
        h = ksim.target_headers(get_target("esp32"), led_builtin=2)
        self.assertIn("#define CONFIG_IDF_TARGET_ESP32 1", h["sdkconfig.h"])
        self.assertIn("SOC_GPIO_PIN_COUNT 40", h["sdkconfig.h"])
        self.assertIn("KSIM_OUTPUT_MASK 0x30effffffULL", h["ksim_target.h"])
        self.assertIn("KSIM_FLASH_MASK 0xfc0ULL", h["ksim_target.h"])
        self.assertIn("KSIM_LED_BUILTIN 2", h["ksim_target.h"])


IDF_APP = r"""
#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/gpio.h"
#include "driver/ledc.h"
#include "esp_log.h"

static volatile int presses;
static void IRAM_ATTR on_button(void *arg) { presses++; gpio_set_level(4, presses & 1); }

static void worker(void *arg) {
    for (int i = 0; i < 2; i++) { ESP_LOGI("work", "tick %d", i); vTaskDelay(pdMS_TO_TICKS(300)); }
    vTaskDelete(NULL);
}

void app_main(void) {
    gpio_config_t out = {.pin_bit_mask = (1ULL << 8) | (1ULL << 4), .mode = GPIO_MODE_OUTPUT};
    ESP_ERROR_CHECK(gpio_config(&out));
    gpio_config_t in = {.pin_bit_mask = 1ULL << 9, .mode = GPIO_MODE_INPUT,
                        .pull_up_en = GPIO_PULLUP_ENABLE, .intr_type = GPIO_INTR_NEGEDGE};
    gpio_config(&in);
    gpio_install_isr_service(0);
    gpio_isr_handler_add(9, on_button, NULL);
    xTaskCreate(worker, "worker", 2048, NULL, 5, NULL);
    ledc_timer_config_t timer = {.speed_mode = LEDC_LOW_SPEED_MODE,
        .duty_resolution = LEDC_TIMER_10_BIT, .timer_num = LEDC_TIMER_0, .freq_hz = 5000};
    ledc_timer_config(&timer);
    ledc_channel_config_t ch = {.gpio_num = 5, .speed_mode = LEDC_LOW_SPEED_MODE,
        .channel = LEDC_CHANNEL_0, .timer_sel = LEDC_TIMER_0, .duty = 256};
    ledc_channel_config(&ch);
    for (int i = 0; i < 4; i++) {
        gpio_set_level(8, i & 1);
        printf("LED=%d boton=%d pulsos=%d\n", i & 1, gpio_get_level(9), presses);
        vTaskDelay(pdMS_TO_TICKS(500));
    }
    gpio_set_level(40, 1);
    printf("FIN\n");
}
"""

ARDUINO_SKETCH = r"""
struct Blink { int pin; int ms; };
Blink cfg = {2, 100};
int laps = 0;

void blinkOnce(const Blink &b) {
  digitalWrite(b.pin, HIGH); delay(b.ms);
  digitalWrite(b.pin, LOW); delay(b.ms);
}

void setup() {
  Serial.begin(115200);
  pinMode(cfg.pin, OUTPUT);
  pinMode(34, OUTPUT);
  Serial.println("listo");
}

void loop() {
  blinkOnce(cfg);
  Serial.printf("vuelta %d adc=%d\n", ++laps, analogRead(36));
  if (laps == 3) Serial.println("FIN");
}
"""


@unittest.skipUnless(HAS_CC, "hace falta gcc o clang")
class HostSimulatorTests(unittest.TestCase):
    def _run(self, tmp: Path, target: str, **kw):
        tools = detect_tools()
        sim = SimRun(get_target(target), tmp / "w", **kw)
        sim.workdir.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        return HostBackend().run(sim, tools, lines.append), lines

    def test_idf_app_with_tasks_isr_pwm_and_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "proj/main").mkdir(parents=True)
            (tmp / "proj/main/main.c").write_text(IDF_APP, encoding="utf-8")
            result, _ = self._run(tmp, "esp32c6", project=tmp / "proj",
                                  probes=[PinProbe(8, "/LED")], timeout_ms=5000,
                                  stimulus=[(700_000, "D", 9, 0), (800_000, "D", 9, 1)])
        self.assertEqual(result.exit_code, 0, result.serial)
        self.assertIn("LED=1 boton=1 pulsos=1", result.serial)   # el pulso llegó a la ISR
        self.assertIn("I (300) work: tick 1", result.serial)
        trace = result.trace
        self.assertEqual(trace.level_at(8, 499_000_000), 0)
        self.assertEqual(trace.level_at(8, 500_000_000), 1)
        self.assertEqual(trace.level_at(4, 700_000_000), 1)
        self.assertEqual((trace.pwm[0].gpio, trace.pwm[0].freq_hz, trace.pwm[0].duty), (5, 5000, 0.25))
        self.assertTrue(any("GPIO40 no existe" in w for w in result.warnings), result.warnings)
        self.assertEqual(trace.end_ns, 2_000_000_000)

    def test_arduino_sketch_on_classic_esp32(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "blink").mkdir()
            (tmp / "blink/blink.ino").write_text(ARDUINO_SKETCH, encoding="utf-8")
            result, _ = self._run(tmp, "esp32", project=tmp / "blink", expect_text="FIN",
                                  stimulus=[(0, "A", 36, 1234)])
        self.assertEqual(result.exit_code, 0, result.serial)
        self.assertIn("vuelta 2 adc=1234", result.serial)
        self.assertEqual(result.trace.level_at(2, 50_000_000), 1)
        self.assertEqual(result.trace.level_at(2, 150_000_000), 0)
        self.assertTrue(any("solo de entrada" in w for w in result.warnings), result.warnings)

    def test_unsupported_api_is_explained(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "proj/main").mkdir(parents=True)
            (tmp / "proj/main/main.c").write_text(
                '#include "driver/i2c_master.h"\nvoid app_main(void) {}\n', encoding="utf-8")
            with self.assertRaises(Exception) as ctx:
                self._run(tmp, "esp32s3", project=tmp / "proj")
        self.assertIn("driver/i2c_master.h", str(ctx.exception))

    def test_ino_prototypes(self):
        with tempfile.TemporaryDirectory() as tmp:
            ino = Path(tmp) / "a.ino"
            ino.write_text(ARDUINO_SKETCH, encoding="utf-8")
            unit = arduino_translation_unit([ino])
        self.assertTrue(unit.startswith("#include <Arduino.h>"))
        self.assertIn("void blinkOnce(const Blink &b);", unit)
        self.assertLess(unit.index("struct Blink"), unit.index("void setup();"))
        self.assertIn('#line 6 "a.ino"', unit)   # el sketch empieza con una línea vacía


class UploadCheckTests(unittest.TestCase):
    def test_bare_c3_with_usb_serial_jtag(self):
        report = check_upload(c3_board())
        self.assertTrue(report.ok, report.problems)
        self.assertEqual((report.kind, report.target, report.via),
                         ("chip", "esp32c3", "USB-Serial/JTAG del chip"))

    def test_swapped_usb_fails_like_real_board(self):
        report = check_upload(c3_board(swap_usb=True))
        self.assertFalse(report.ok)
        self.assertIn("cruzados", " ".join(report.problems))

    def test_chip_needs_crystal_flash_and_en(self):
        self.assertIn("cristal", " ".join(check_upload(c3_board(crystal=False)).problems))
        self.assertIn("flash", " ".join(check_upload(c3_board(flash=False)).problems))
        self.assertTrue(check_upload(c3_board(flash=False, value="ESP32-C3FH4")).ok)
        self.assertIn("EN", " ".join(check_upload(c3_board(en_pullup=False)).problems))

    def test_uart_with_bridge_and_boot_pins(self):
        ok = check_upload(c3_board(usb=False, bridge=True))
        self.assertTrue(ok.ok, ok.problems)
        self.assertEqual(ok.via, "UART0 con pines de arranque")
        self.assertIn("BOOT", ok.paths[1].how)
        self.assertIn("cruzarlos", " ".join(check_upload(
            c3_board(usb=False, bridge=True, swap_uart=True)).problems))
        self.assertIn("GPIO8 está a GND", " ".join(check_upload(
            c3_board(usb=False, bridge=True, gpio8="down")).problems))
        self.assertIn("GPIO9 a GND", " ".join(check_upload(
            c3_board(usb=False, bridge=True, boot_button=False)).problems))

    def test_jtag_header(self):
        report = check_upload(c3_board(usb=False, jtag_header=True))
        self.assertEqual((report.ok, report.via), (True, "JTAG"))

    def test_usb_c_with_numbered_pin_names(self):
        # Huellas de EasyEDA nombran los pines DP1/DN1 y DP2/DN2 (One-Air-Max de KiCad).
        text = c3_board().replace('"D+"', '"DP1"').replace('"D-"', '"DN1"')
        report = check_upload(text)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.via, "USB-Serial/JTAG del chip")

    def test_usb_c_without_cc_resistors_warns(self):
        report = check_upload(c3_board(cc_pulldowns=False))
        self.assertTrue(report.ok)
        self.assertIn("5,1 kΩ", " ".join(report.warnings))

    def test_module_and_devkit(self):
        module = check_upload(c6_module())
        self.assertEqual((module.ok, module.kind, module.target), (True, "module", "esp32c6"))
        self.assertTrue(any(w.startswith("En la placa real") for w in module.warnings))
        board = check_upload(c3_devkit())
        self.assertEqual((board.ok, board.kind), (True, "board"))

    def test_un_conector_rotulado_esp32_no_es_el_microcontrolador(self):
        header = {"lib": "Connector_Generic", "part": "Conn_01x04", "value": "ESP32-S3-CAM (UART)"}
        kit = {"lib": "Propia", "part": "ESP32_S3_DevKit_44P", "value": "ESP32-S3 DevKit 44P"}
        socket = {**header, "value": "ESP32 DevKit"}
        find = lambda comps: find_mcus(mock.Mock(comps=comps))  # noqa: E731
        self.assertEqual(find({"J4": header, "U1": kit}), ["U1"])
        self.assertEqual(find({"J4": header}), [])
        self.assertEqual(find({"J1": socket, "U1": kit}), ["U1", "J1"])

    def test_wrong_variant(self):
        report = check_upload(c3_board(), "esp32s3")
        self.assertFalse(report.ok)
        self.assertIn("ESP32-S3", report.problems[0])


FAKE_LIBQEMU = r"""
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>
typedef struct {
  void (*write_pin)(int, int); void (*dir_pin)(int, int);
  int (*i2c)(const uint8_t, const uint8_t, const uint16_t);
  uint8_t (*spi)(const uint8_t, const uint16_t);
  void (*uart_tx)(const uint8_t, const uint8_t); const short *pinmap;
  void (*rmt)(const uint8_t, const uint32_t, const uint32_t);
} callbacks_t;
static callbacks_t cb; static int64_t clk; static int last_in = -1; static int argc_seen;
void qemu_picsimlab_register_callbacks(void *a) { cb = *(callbacks_t *)a; }
void qemu_picsimlab_set_pin(int slot, int v) { last_in = slot * 10 + v; }
void qemu_picsimlab_set_apin(int c, int v) { (void)c; (void)v; }
int64_t qemu_clock_get_ns(int type) { return type == 1 ? clk : 0; }
void qemu_init(int argc, char **argv) { argc_seen = argc; (void)argv; }
static int slot_of(int g) { for (int i = 1; i <= cb.pinmap[0]; i++) if (cb.pinmap[i] == g) return i; return 0; }
int qemu_main_loop(void) {
  const char *msg = "ESP-ROM:fake\n";
  for (const char *p = msg; *p; p++) cb.uart_tx(0, *p);
  cb.dir_pin(-1, 0);
  cb.dir_pin(slot_of(2), 1);
  for (int i = 0; i < 4; i++) { cb.write_pin(slot_of(2), i & 1); clk += 100000000; usleep(30000); }
  char buf[64]; int n = snprintf(buf, sizeof buf, "argc=%d in=%d\n", argc_seen, last_in);
  for (int i = 0; i < n; i++) cb.uart_tx(0, buf[i]);
  return 0;
}
"""


class BackendTests(unittest.TestCase):
    def test_qemu_direct_command(self):
        x = direct_command("qemu-system-xtensa", "esp32", Path("f.bin"))
        self.assertNotIn("-icount", x)
        r = direct_command("qemu-system-riscv32", "esp32c3", Path("f.bin"))
        self.assertIn("-icount", r)
        self.assertIn("file=f.bin,if=mtd,format=raw", r)

    def test_auto_choice(self):
        idf = IdfEnvironment("path")
        tools = ToolStatus(idf=idf, qemu={"qemu-system-riscv32": "/q"}, cc="/cc", cxx="/cxx")
        m = FirmwareManager(detect=lambda: tools)
        c3 = get_target("esp32c3")
        self.assertEqual(m.pick_backend(c3, want_pins=False).name, "qemu")
        self.assertEqual(m.pick_backend(c3, want_pins=True).name, "host")
        self.assertEqual(m.pick_backend(get_target("esp32h2"), want_pins=False).name, "host")
        tools.libqemu["libqemu-riscv32"] = "/lib.so"
        self.assertEqual(m.pick_backend(c3, want_pins=True).name, "qemu_gpio")
        bare = FirmwareManager(detect=lambda: ToolStatus())
        # Sin gcc ni clang, el simulador propio usa Zig (se descarga la primera vez).
        with mock.patch("firmware.zigcc._platform_key", return_value=("win32", "amd64")):
            self.assertEqual(bare.pick_backend(get_target("esp32c2"), want_pins=False).name,
                             "host")
        # Ni compilador ni Zig para este sistema: no hay con qué simular.
        with mock.patch("firmware.zigcc._platform_key", return_value=("otro", "cpu")), \
                mock.patch("firmware.zigcc.installed_zig", return_value=None):
            with self.assertRaises(FirmwareError):
                bare.pick_backend(get_target("esp32c2"), want_pins=False)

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
            image = tmp / "flash.bin"
            image.write_bytes(b"\xff" * 1024)
            sim = SimRun(get_target("esp32c3"), tmp, flash_image=image, timeout_ms=20_000,
                         expect_text="GPIO2=1")
            result = QemuBackend().run(sim, tools)
            self.assertEqual((result.backend, result.exit_code), ("qemu", 0))
            self.assertIn("I (10) main: hola", result.serial)
            self.assertIsNone(result.trace)

    @unittest.skipUnless(HAS_CC and sys.platform.startswith("linux"), "biblioteca falsa en Linux")
    def test_fake_libqemu_pins_and_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "fake.c").write_text(FAKE_LIBQEMU, encoding="utf-8")
            lib = tmp / "libqemu-riscv32.so"
            subprocess.run([shutil.which("gcc") or "clang", "-shared", "-fPIC", "-o", str(lib),
                            str(tmp / "fake.c")], check=True)
            image = tmp / "flash.bin"
            image.write_bytes(b"\xff" * 16)
            tools = ToolStatus(libqemu={"libqemu-riscv32": str(lib)})
            sim = SimRun(get_target("esp32c3"), tmp, flash_image=image,
                         probes=[PinProbe(2, "/LED")], stimulus=[(150_000, "D", 9, 0)])
            result = QemuGpioBackend().run(sim, tools)
        self.assertEqual(result.exit_code, 0, result.serial)
        self.assertEqual(result.serial[0], "ESP-ROM:fake")
        self.assertIn("in=100", result.serial[1])   # GPIO9 (posición 10) puesto a 0
        self.assertEqual([(e.t_ns, e.level) for e in result.trace.edges],
                         [(0, 0), (100_000_000, 1), (200_000_000, 0), (300_000_000, 1)])
        self.assertEqual(result.trace.source, "qemu-gpio")


@unittest.skipUnless(HAS_CC, "hace falta gcc o clang")
def _two_pads(fp2_at: str, pad1: str, extra: str) -> str:
    return f"""(kicad_pcb (version 20250901) (generator "pcbnew")
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (at {fp2_at})
    (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "10k" (at 0 0 0) (layer "F.Fab"))
    (pad "1" smd {pad1} (layers "F.Cu") (net "/A")))
  (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (at 20 9)
    (property "Reference" "R2" (at 0 0 0) (layer "F.SilkS"))
    (property "Value" "10k" (at 0 0 0) (layer "F.Fab"))
    (pad "1" smd rect (at 0 0) (size 0.4 0.4) (layers "F.Cu") (net "/A")))
  {extra}
)
"""


class PcbUploadTests(unittest.TestCase):
    """La subida por la PCB terminada: solo cuenta el cobre que existe."""

    def test_routed_board_uploads_through_its_usb(self):
        for kw in ({}, {"net_codes": True}, {"via_nets": ("/USB_D+",)}, {"zone_nets": ("GND",)}):
            report = check_upload(pcb_from_netlist(c3_board(), **kw))
            self.assertTrue(report.ok, (kw, report.problems))
            self.assertEqual((report.source, report.via), ("pcb", "USB-Serial/JTAG del chip"))
            self.assertEqual(report.unrouted, [])

    def test_missing_track_breaks_the_upload(self):
        report = check_upload(pcb_from_netlist(c3_board(), drop=("/USB_D+",)))
        self.assertFalse(report.ok)
        self.assertIn("/USB_D+: J1.A6, J1.B6 | U1.26", report.unrouted)
        self.assertIn("no llegan a un conector USB", " ".join(report.problems))
        uart = check_upload(pcb_from_netlist(c3_board(usb=False, bridge=True), drop=("/TX0",)))
        self.assertFalse(uart.ok)
        self.assertIn("EN", " ".join(check_upload(
            pcb_from_netlist(c3_board(), drop=("/EN",))).problems))
        self.assertIn("VDDA", " ".join(check_upload(
            pcb_from_netlist(c3_board(), drop=("+3V3",))).problems))

    def test_unfilled_ground_zone(self):
        report = check_upload(pcb_from_netlist(c3_board(), zone_nets=("GND",), unfilled_zone=True))
        self.assertFalse(report.ok)
        self.assertIn("GND del chip", " ".join(report.problems))
        self.assertIn("rellenar zonas", " ".join(report.warnings))

    def test_jtag_through_test_pads(self):
        text = c3_board(usb=False, jtag_header=True)
        from firmware.netlist import parse_components
        comps, nodes = parse_components(text), parse_netlist(text)
        del comps["J2"]
        for i, node in enumerate(n for n in nodes if n["ref"] == "J2"):
            comps[f"TP{i + 1}"] = {"value": "TestPoint", "lib": "Connector", "part": "TestPoint",
                                   "footprint": "", "description": ""}
            node.update(ref=f"TP{i + 1}", pin="1", pinfunction="1")
        report = check_upload(pcb_from_parts(comps, nodes))
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.via, "JTAG")
        self.assertIn("TP1", report.paths[-1].how)

    def test_footprint_rotation_and_thermal_spokes(self):
        seg = '(segment (start 10 9) (end 20 9) (width 0.2) (layer "F.Cu") (net "/A"))'
        rotated = '(at 1 0 90) (size 0.4 0.4)'
        # huella girada 90°: el pad local (1, 0) queda en (10, 9), como en KiCad
        self.assertEqual(len(read_pcb(_two_pads("10 10 90", "rect " + rotated, seg))
                             .islands["/A"]), 1)
        self.assertEqual(len(read_pcb(_two_pads("10 12 90", "rect " + rotated, seg))
                             .islands["/A"]), 2)
        circle = "circle (at 0 0) (size 1 1)"

        def spoke(x0):
            pts = f"(xy {x0} -0.2) (xy 21 -0.2) (xy 21 0.2) (xy {x0} 0.2)"
            return (f'(zone (net "/A") (layer "F.Cu") (filled_polygon (layer "F.Cu") '
                    f'(pts {pts})))'.replace("-0.2)", "8.8)").replace(" 0.2)", " 9.2)"))
        self.assertEqual(len(read_pcb(_two_pads("0 9 0", circle, spoke(0.3))).islands["/A"]), 1)
        self.assertEqual(len(read_pcb(_two_pads("0 9 0", circle, spoke(0.8))).islands["/A"]), 2)

    def test_simulator_interface_and_module(self):
        text = pcb_from_netlist(c6_module())
        data = read_pcb(text)
        report = check_upload_nodes(data.comps, data.nodes, "esp32c6")
        self.assertTrue(report.ok)
        self.assertIn("Para subir por la PCB", " ".join(report.warnings))
        self.assertEqual(report.to_dict()["source"], "pcb")


class SimulateTests(unittest.TestCase):
    def test_upload_gate_and_pins_to_circuit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "proj/main").mkdir(parents=True)
            (tmp / "proj/main/main.c").write_text(
                '#include "driver/gpio.h"\n#include "freertos/FreeRTOS.h"\n'
                '#include "freertos/task.h"\nvoid app_main(void) {\n'
                '  gpio_set_direction(2, GPIO_MODE_OUTPUT);\n'
                '  for (int i = 0; i < 4; i++) { gpio_set_level(2, i & 1); vTaskDelay(10); }\n}\n',
                encoding="utf-8")
            (tmp / "bad.net").write_text(c3_board(swap_usb=True), encoding="utf-8")
            (tmp / "good.net").write_text(c3_board(), encoding="utf-8")
            (tmp / "bad.kicad_pcb").write_text(pcb_from_netlist(c3_board(), drop=("/USB_D-",)),
                                               encoding="utf-8")
            (tmp / "good.kicad_pcb").write_text(pcb_from_netlist(c3_board()), encoding="utf-8")
            m = FirmwareManager(workdir=tmp / "w")
            with self.assertRaises(FirmwareError) as ctx:
                m.simulate(tmp / "proj", "esp32c3", schematic=tmp / "bad.net")
            self.assertIn("La subida falló", str(ctx.exception))
            with self.assertRaises(FirmwareError):
                m.simulate(tmp / "proj", "esp32c3", schematic=tmp / "bad.kicad_pcb")
            by_pcb = m.simulate(tmp / "proj", "esp32c3", schematic=tmp / "good.kicad_pcb",
                                timeout_ms=1000)
            self.assertEqual(by_pcb.upload["source"], "pcb")
            self.assertEqual(by_pcb.trace.net_of(2), "/LED")
            got: list[PinTrace] = []

            class Sink:
                def on_pin_trace(self, trace):
                    got.append(trace)

            m.pins.register(Sink())
            result = m.simulate(tmp / "proj", "esp32c3", schematic=tmp / "good.net",
                                timeout_ms=1000)
        self.assertEqual((result.backend, result.exit_code), ("host", 0))
        self.assertTrue(result.upload["ok"])
        self.assertEqual(got[0].net_of(2), "/LED")
        self.assertEqual(got[0].level_at(2, 150_000_000), 1)


class AgentToolTests(unittest.TestCase):
    def test_tools_registered(self):
        from kicad_ai.tools import build_tools

        specs, execute = build_tools(object(), firmware=FirmwareManager(detect=ToolStatus))
        names = {s.name for s in specs}
        self.assertTrue({"firmware_targets", "firmware_status", "firmware_build",
                         "firmware_run", "firmware_new_project", "firmware_upload_check"} <= names)
        status = execute("firmware_status", {"target": "esp32s3"})
        self.assertIn("missing", status)
        with tempfile.TemporaryDirectory() as tmp:
            net = Path(tmp) / "board.net"
            net.write_text(c3_board(swap_usb=True), encoding="utf-8")
            report = execute("firmware_upload_check", {"schematic": str(net)})
        self.assertFalse(report["ok"])


if __name__ == "__main__":
    unittest.main()
