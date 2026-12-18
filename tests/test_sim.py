"""Pruebas del simulador. Las que corren ngspice se saltan si no está
(la biblioteca de KiCad 10 o el programa `ngspice`).

Ejecutar desde la carpeta del plugin:  python -m unittest discover tests
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai import server  # noqa: E402
from kicad_ai.agent import ChatController  # noqa: E402
from kicad_ai.kicad_bridge import _track_length_mm  # noqa: E402
from kicad_ai.sim import http as sim_http  # noqa: E402
from kicad_ai.sim.circuit import Circuit, spice_node  # noqa: E402
from kicad_ai.sim.engine import NgspiceShared, _candidate_libraries, canonical_name, find_library  # noqa: E402
from kicad_ai.sim.esd import EsdPath, Tvs, analyze_path, exposed_nets  # noqa: E402
from kicad_ai.sim.firmware_link import PinTraceSink, RecordedPins  # noqa: E402
from kicad_ai.sim.instruments import multimeter, setup_hold  # noqa: E402
from kicad_ai.sim.netprops import (NetLine, PadPoint, Segment, apply_lines,  # noqa: E402
                                   branch_lengths, delay_ps_per_mm)
from kicad_ai.sim.schematic import Schematic  # noqa: E402
from kicad_ai.sim.session import SimSession, demo_clock_skew, demo_led_pwm  # noqa: E402

HAS_NGSPICE = bool(find_library() or shutil.which("ngspice"))
needs_ngspice = unittest.skipUnless(HAS_NGSPICE, "ngspice no está instalado")

# Netlist de KiCad (formato kicadsexpr) escrito a mano con la forma que da
# `kicad-cli sch export netlist --format kicadsexpr`.
NETLIST = """
(export (version "E")
  (components
    (comp (ref "U1") (value "ESP32-C6")
      (footprint "Package_DFN_QFN:QFN-40-1EP_5x5mm_P0.4mm_EP3.6x3.6mm")
      (libsource (lib "MCU_Espressif") (part "ESP32-C6") (description ""))
      (sheetpath (names "/MCU/") (tstamps "/1/")))
    (comp (ref "J1") (value "USB_C_Receptacle")
      (libsource (lib "Connector") (part "USB_C_Receptacle_USB2.0_16P") (description ""))
      (sheetpath (names "/USB/") (tstamps "/2/")))
    (comp (ref "R1") (value "10k")
      (libsource (lib "Device") (part "R") (description "")))
    (comp (ref "D1") (value "LED")
      (libsource (lib "Device") (part "LED") (description ""))
      (property (name "Sim.Device") (value "D"))
      (property (name "Sim.Params") (value "is=1e-19 n=1.8"))))
  (nets
    (net (code "1") (name "/USB/D+")
      (node (ref "U1") (pin "26") (pinfunction "GPIO13/USB_D+") (pintype "bidirectional"))
      (node (ref "J1") (pin "A6") (pinfunction "D+") (pintype "bidirectional")))
    (net (code "2") (name "/USB/D-")
      (node (ref "U1") (pin "25") (pinfunction "GPIO12/USB_D-") (pintype "bidirectional"))
      (node (ref "J1") (pin "A7") (pinfunction "D-") (pintype "bidirectional")))
    (net (code "3") (name "unconnected-(U1-GPIO9-Pad15)")
      (node (ref "U1") (pin "15") (pinfunction "GPIO9") (pintype "bidirectional")))))
"""


class NamesAndParsing(unittest.TestCase):
    def test_canonical_names(self):
        self.assertEqual(canonical_name("V(CLK)"), "v(clk)")
        self.assertEqual(canonical_name("clk"), "v(clk)")
        self.assertEqual(canonical_name("@r1[i]"), "i(r1)")
        self.assertEqual(canonical_name("@d1[id]"), "i(d1)")
        self.assertEqual(canonical_name("@q1[ic]"), "i(q1:c)")
        self.assertEqual(canonical_name("v1#branch"), "i(v1)")
        self.assertIsNone(canonical_name("t1#int1"))

    def test_spice_node(self):
        self.assertEqual(spice_node("GND"), "0")
        self.assertEqual(spice_node("/USB/D+"), "/USB/D+")
        self.assertEqual(spice_node("Net (R1-Pad1)"), "Net__R1-Pad1_")

    def test_from_spice_and_lines(self):
        c = Circuit.from_spice(".title prueba\nR1 A B 100\nC1 B 0 1n\n.tran 1n 1u\n.end\n")
        self.assertEqual([p.ref for p in c.parts], ["R1", "C1"])
        rename, extra = apply_lines(c, [NetLine("B", "R1", 20.0)])
        deck = c.to_spice(".tran 1p 1n", extra, rename)
        self.assertIn("T_B_C1 B 0 B__C1 0", deck)
        self.assertIn("C1 B__C1 0 1n", deck)
        self.assertIn(".options savecurrents", deck)

    def test_delay_per_mm_fr4(self):
        self.assertTrue(5.5 < delay_ps_per_mm(4.3) < 7.5)


class WindowsNgspice(unittest.TestCase):
    def test_detects_user_and_system_installations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            system = root / "Program Files" / "KiCad/10.0/bin/libngspice-0.dll"
            user = root / "Local/Programs/KiCad/10.0/bin/ngspice.dll"
            for dll in (system, user):
                dll.parent.mkdir(parents=True)
                dll.touch()
            env = {"ProgramFiles": str(root / "Program Files"), "LOCALAPPDATA": str(root / "Local")}
            with patch.dict(os.environ, env, clear=True), patch.object(sys, "platform", "win32"), \
                    patch("kicad_ai.sim.engine.ctypes.util.find_library", return_value=None):
                self.assertEqual(_candidate_libraries()[:2], [str(system), str(user)])

    def test_loads_bundled_code_models_with_spaces_in_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "KiCad Test"
            dll = root / "bin/ngspice.dll"
            model = root / "lib/ngspice/digital.cm"
            model.parent.mkdir(parents=True)
            model.touch()
            with patch.dict(os.environ, {}, clear=True), patch.object(sys, "platform", "win32"), \
                    patch("kicad_ai.sim.engine.ctypes.CDLL"), patch.object(NgspiceShared, "_cmd") as cmd:
                NgspiceShared(str(dll))
                cmd.assert_called_once_with(f"codemodel '{model.as_posix()}'")
                cmd.reset_mock()
                os.environ["SPICE_SCRIPTS"] = str(root)
                NgspiceShared(str(dll))
                cmd.assert_not_called()


class Geometry(unittest.TestCase):
    def test_arc_uses_real_length(self):
        arc = NS(start=NS(x=0, y=0), end=NS(x=2_000_000, y=0), length=lambda: 3_141_593)
        self.assertAlmostEqual(_track_length_mm(arc), 3.141593, places=5)

    def test_branch_lengths_follow_tracks_and_vias(self):
        segments = [Segment((0, 0), (10, 0), 10.0, "F.Cu"),
                    Segment((10, 0), (10, 5), 5.0, "F.Cu"),
                    Segment((10, 0), (20, 0), 12.0, "B.Cu")]   # arco: más largo que su cuerda
        pads = [PadPoint("U1", "1", (0, 0)), PadPoint("U2", "3", (10, 5)),
                PadPoint("U3", "7", (20, 0))]
        lengths = branch_lengths(segments, pads, "U1", via_points=[(10, 0)], via_length_mm=1.6)
        self.assertEqual(lengths, {"U2": 15.0, "U3": 23.6})


class SchematicPins(unittest.TestCase):
    def setUp(self):
        self.sch = Schematic.from_netlist(NETLIST)

    def test_pins_by_number_and_function(self):
        self.assertEqual(self.sch.net_of("U1", "26"), "/USB/D+")
        self.assertEqual(self.sch.net_of("U1", "USB_D-"), "/USB/D-")
        self.assertEqual(self.sch.net_of("U1", "GPIO13"), "/USB/D+")
        self.assertEqual(self.sch.components["U1"].sheet, "/MCU/")

    def test_connected_to_follows_the_programming_path(self):
        self.assertEqual(self.sch.connected_to("U1", "USB_D+"),
                         [{"ref": "J1", "pin": "A6", "function": "D+", "net": "/USB/D+"}])
        self.assertEqual(self.sch.connected_to("U1", "GPIO9"), [])

    def test_unsimulated_parts_are_reported_not_replaced(self):
        refs = {c["ref"] for c in self.sch.unsimulated()}
        self.assertEqual(refs, {"U1", "J1"})   # R1 es implícito, D1 tiene Sim.*
        self.assertEqual(self.sch.components["D1"].sim_fields["Sim.Device"], "D")


class FirmwareBridge(unittest.TestCase):
    def test_pin_trace_becomes_recorded_source(self):
        session = SimSession()
        probes = [NS(gpio=4, net="CLK", ref="U1", pin="9"),
                  NS(gpio=5, net="BTN", ref="U1", pin="10")]
        edges = [NS(t_ns=100, gpio=4, level=1), NS(t_ns=200, gpio=4, level=None),
                 NS(t_ns=300, gpio=4, level=0)]
        PinTraceSink(session).on_pin_trace(NS(probes=probes, edges=edges, end_ns=400))
        mcu, pins = session.mcu
        self.assertEqual(mcu.ref, "U1")
        self.assertEqual(mcu.outputs, {"GPIO4": "CLK"})
        self.assertEqual(mcu.inputs, {"GPIO5": "BTN"})
        self.assertIsInstance(pins, RecordedPins)
        self.assertEqual(pins.events["GPIO4"], [(1e-7, 1), (2e-7, 1), (3e-7, 0)])

    def test_exposed_pads(self):
        pads = [{"ref": "J1", "net": "/BOTON"}, {"ref": "J1", "net": "GND"},
                {"ref": "U1", "net": "/BOTON"}, {"ref": "SW2", "net": "EN"}]
        self.assertEqual([p["ref"] for p in exposed_nets(pads)], ["J1", "SW2"])

    def test_json_is_strict(self):
        self.assertEqual(sim_http.clean({"a": float("inf"), "b": [1.0, float("nan")]}),
                         {"a": None, "b": [1.0, None]})


@needs_ngspice
class Simulation(unittest.TestCase):
    def test_one_millimetre_changes_what_the_flip_flop_captures(self):
        late_clock = demo_clock_skew(clk_mm=16, data_mm=15)
        r = late_clock.run()
        self.assertGreater(multimeter(r, "v(q)", "max")["value"], 3.0)
        early_clock = demo_clock_skew(clk_mm=15, data_mm=16)
        r = early_clock.run()
        self.assertLess(multimeter(r, "v(q)", "max")["value"], 3.0)
        delays = early_clock.view("osciloscopio", channels=["v(clk__u2)", "v(data__u2)"])["delays"]
        self.assertAlmostEqual(delays[0]["delay_s"] * 1e12, 6.2, delta=0.5)
        check = setup_hold(r, "DATA__U2", "CLK__U2", 50e-12, 0)
        json.dumps(check, allow_nan=False)

    def test_led_current_has_sign_and_direction(self):
        s = demo_led_pwm()
        s.run()
        self.assertGreater(s.view("multimetro", probe="i(d1)", meter="max")["value"], 0.005)
        conv = {p["ref"]: p for p in s.view("corriente", flow="convencional", at=10e-6)["parts"]}
        elec = {p["ref"]: p for p in s.view("corriente", flow="electrones", at=10e-6)["parts"]}
        self.assertEqual((conv["R1"]["from"], conv["R1"]["to"]), ("PWM", "LED_A"))
        self.assertEqual((elec["R1"]["from"], elec["R1"]["to"]), ("LED_A", "PWM"))
        levels = {n["net"]: n["level"] for n in s.view("logica", at=10e-6)["nets"]}
        self.assertEqual(levels["PWM"], "1")

    def test_tvs_at_the_connector_protects_the_pin(self):
        result = analyze_path(EsdPath("J1", "BOTON", "U1", 10.0), 8.0, Tvs(), segments=4)
        self.assertFalse(result["without_tvs"]["ok"])
        rec = result["recommendation"]
        self.assertTrue(rec["protected"])
        self.assertEqual(rec["position_mm_from_entry"], 0.0)
        peaks = [s["pin_peak_a"] for s in result["sweep"]]
        self.assertEqual(peaks, sorted(peaks))   # más lejos del conector, peor

    def test_capacitor_at_the_pin_is_counted(self):
        # Botón con pista larga y el filtro RC habitual (100 nF junto al pin)
        bare = analyze_path(EsdPath("SW1", "BTN", "U1", 100.0), 8.0, Tvs(), segments=2)
        filt = analyze_path(EsdPath("SW1", "BTN", "U1", 100.0, pin_cap_nf=100), 8.0,
                            Tvs(), segments=2)
        self.assertLess(filt["without_tvs"]["pin_peak_a"],
                        bare["without_tvs"]["pin_peak_a"] / 2)
        self.assertEqual(filt["already_on_board"]["pin_cap_nf"], 100)
        self.assertTrue(filt["recommendation"]["protected"])
        self.assertIsNone(filt["recommendation"]["series_resistor_ohm"])

    def test_tvs_goes_before_the_series_resistor(self):
        # USB: conector, 33 Ω a 18 mm, pin a 24 mm. El TVS antes de la
        # resistencia deja pasar menos corriente al pin que después de ella.
        path = EsdPath("J1", "USB_DN", "U1", 24.0, series_ohm=33, series_at_mm=18.0,
                       max_series_ohm=0)
        sweep = {s["position_mm"]: s["pin_peak_a"]
                 for s in analyze_path(path, 8.0, Tvs(vrwm_v=5, vbr_v=6), segments=8)["sweep"]}
        self.assertLess(sweep[0.0], sweep[21.0] / 2)

    def test_window_routes(self):
        urls: list[str] = []
        thread = threading.Thread(target=server.serve, daemon=True,
                                  kwargs={"on_ready": urls.append,
                                          "controller": ChatController(NS())})
        thread.start()
        while not urls:
            pass
        base, token = urls[0].split("/?t=")
        page = urllib.request.urlopen(f"{base}/sim?t={token}").read().decode()
        self.assertIn("Simulador", page)

        def post(path, body):
            req = urllib.request.Request(base + path, json.dumps(body).encode(),
                                         {"X-Session-Token": token,
                                          "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req) as res:
                    return res.status, json.loads(res.read())
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read())

        self.assertEqual(post("/api/sim/tool", {"name": "kicad_board_summary"})[0], 400)
        status, _ = post("/api/sim/tool", {"name": "sim_demo", "args": {"name": "led_pwm"}})
        self.assertEqual(status, 200)
        status, view = post("/api/sim/view", {"mode": "osciloscopio",
                                              "options": {"channels": ["v(pwm)"]}})
        self.assertEqual(status, 200)
        self.assertAlmostEqual(view["channels"][0]["measure"]["duty"], 0.3, delta=0.03)


if __name__ == "__main__":
    unittest.main()
