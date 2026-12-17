"""Pruebas del simulador sobre la placa real: cobre por capas, puntas en la
PCB, revisión con recomendaciones y caminos de programación.

Las placas son sintéticas, escritas aquí en el formato de KiCad 10."""

from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_ai.sim.board import (Board, apply_fab_rules, build_graph,  # noqa: E402
                                net_parasitics, programming_paths, review)
from kicad_ai.sim.circuit import Circuit  # noqa: E402
from kicad_ai.sim.engine import find_library  # noqa: E402
from kicad_ai.sim.pcb import BoardDeck, between_layers  # noqa: E402
from kicad_ai.sim.session import SimSession  # noqa: E402

HAS_NGSPICE = bool(find_library() or shutil.which("ngspice"))
needs_ngspice = unittest.skipUnless(HAS_NGSPICE, "ngspice no está instalado")

STACK_2L = '''(setup (stackup
    (layer "F.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 1" (type "core") (thickness 1.51) (epsilon_r 4.5))
    (layer "B.Cu" (type "copper") (thickness 0.035))))'''

# Un oscilador U1 en la cara de arriba manda un reloj por 30 mm de F.Cu,
# baja por una vía y sigue 30 mm por B.Cu hasta R1, que está abajo.
CLOCK_BOARD = f'''(kicad_pcb (version 20250926) (generator "pcbnew") (generator_version "10.0")
  (general (thickness 1.6))
  {STACK_2L}
  (net 0 "")
  (footprint "Package:TEST" (layer "F.Cu") (at 10 10)
    (property "Reference" "U1") (property "Value" "osc")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "/CLK")
      (pinfunction "OUT") (pintype "output"))
    (pad "2" smd rect (at 0 3) (size 1 1) (layers "F.Cu") (net "GND")
      (pinfunction "GND") (pintype "power_in")))
  (footprint "Resistor_SMD:R_0603" (layer "B.Cu") (at 71 10)
    (property "Reference" "R1") (property "Value" "50")
    (pad "1" smd rect (at -1 0) (size 0.8 0.9) (layers "B.Cu") (net "/CLK"))
    (pad "2" smd rect (at 1 0) (size 0.8 0.9) (layers "B.Cu") (net "GND")))
  (segment (start 10 10) (end 40 10) (width 0.3) (layer "F.Cu") (net "/CLK"))
  (via (at 40 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/CLK"))
  (segment (start 40 10) (end 70 10) (width 0.3) (layer "B.Cu") (net "/CLK"))
  (segment (start 10 13) (end 40 13) (width 0.5) (layer "F.Cu") (net "GND"))
  (via (at 40 13) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))
  (zone (net "GND") (net_name "GND") (layer "B.Cu"))
  (gr_rect (start 0 0) (end 80 20) (layer "Edge.Cuts"))
)
'''

# Un ESP32-C6 suelto: USB por 22 Ω al conector J1, solo TX al conector J2,
# IO9 al botón SW1 y EN sin nada; un botón SW2 en el borde va a IO4.
ESP_BOARD = f'''(kicad_pcb (version 20250926) (generator "pcbnew") (generator_version "10.0")
  (general (thickness 1.6))
  {STACK_2L}
  (net 0 "")
  (footprint "Package_DFN_QFN:QFN-40" (layer "F.Cu") (at 50 30)
    (property "Reference" "U1") (property "Value" "ESP32-C6")
    (pad "1" smd rect (at 0 0) (size 0.3 0.8) (layers "F.Cu") (net "/USB_DN") (pinfunction "IO12") (pintype "bidirectional"))
    (pad "2" smd rect (at 1 0) (size 0.3 0.8) (layers "F.Cu") (net "/USB_DP") (pinfunction "IO13") (pintype "bidirectional"))
    (pad "3" smd rect (at 2 0) (size 0.3 0.8) (layers "F.Cu") (net "/TX") (pinfunction "IO16") (pintype "bidirectional"))
    (pad "4" smd rect (at 3 0) (size 0.3 0.8) (layers "F.Cu") (net "/BOOT") (pinfunction "IO9") (pintype "bidirectional"))
    (pad "5" smd rect (at 4 0) (size 0.3 0.8) (layers "F.Cu") (net "/EN") (pinfunction "CHIP_PU") (pintype "input"))
    (pad "6" smd rect (at 5 0) (size 0.3 0.8) (layers "F.Cu") (net "/KEY") (pinfunction "IO4") (pintype "bidirectional"))
    (pad "7" smd rect (at 6 0) (size 0.3 0.8) (layers "F.Cu") (net "+3V3") (pinfunction "VDD3P3") (pintype "power_in")))
  (footprint "R_0402" (layer "F.Cu") (at 30 30)
    (property "Reference" "R1") (property "Value" "22")
    (pad "1" smd rect (at -0.5 0) (size 0.5 0.5) (layers "F.Cu") (net "/D-"))
    (pad "2" smd rect (at 0.5 0) (size 0.5 0.5) (layers "F.Cu") (net "/USB_DN")))
  (footprint "R_0402" (layer "F.Cu") (at 30 33)
    (property "Reference" "R2") (property "Value" "22")
    (pad "1" smd rect (at -0.5 0) (size 0.5 0.5) (layers "F.Cu") (net "/D+"))
    (pad "2" smd rect (at 0.5 0) (size 0.5 0.5) (layers "F.Cu") (net "/USB_DP")))
  (footprint "USB_C" (layer "F.Cu") (at 3 31)
    (property "Reference" "J1") (property "Value" "USB_C")
    (pad "A7" smd rect (at 0 0) (size 0.3 1) (layers "F.Cu") (net "/D-") (pinfunction "D-"))
    (pad "A6" smd rect (at 0 2) (size 0.3 1) (layers "F.Cu") (net "/D+") (pinfunction "D+")))
  (footprint "PinHeader_1x02" (layer "F.Cu") (at 70 5)
    (property "Reference" "J2") (property "Value" "UART")
    (pad "1" thru_hole rect (at 0 0) (size 1.7 1.7) (drill 1) (layers "*.Cu") (net "/TX")))
  (footprint "Button" (layer "F.Cu") (at 60 50)
    (property "Reference" "SW1") (property "Value" "BOOT")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "/BOOT")))
  (footprint "Button" (layer "F.Cu") (at 95 30)
    (property "Reference" "SW2") (property "Value" "KEY")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "/KEY")))
  (segment (start 3 31) (end 29.5 30) (width 0.2) (layer "F.Cu") (net "/D-"))
  (segment (start 30.5 30) (end 50 30) (width 0.2) (layer "F.Cu") (net "/USB_DN"))
  (segment (start 3 33) (end 29.5 33) (width 0.2) (layer "F.Cu") (net "/D+"))
  (segment (start 30.5 33) (end 51 30) (width 0.2) (layer "F.Cu") (net "/USB_DP"))
  (segment (start 52 30) (end 70 5) (width 0.2) (layer "F.Cu") (net "/TX"))
  (segment (start 53 30) (end 60 50) (width 0.2) (layer "F.Cu") (net "/BOOT"))
  (segment (start 55 30) (end 95 30) (width 0.2) (layer "F.Cu") (net "/KEY"))
  (gr_rect (start 0 0) (end 98 60) (layer "Edge.Cuts"))
)
'''


def clock_session(**deck) -> SimSession:
    board = Board.from_pcb_text(CLOCK_BOARD)
    c = Circuit("reloj sobre la placa")
    c.add("VU1", ["/CLK", "GND"], "PULSE(0 3.3 0 0.5n 0.5n 4.5n 10n)", owner="U1")
    c.add("R1", ["/CLK", "GND"], "50")
    s = SimSession(circuit=c, analysis=".tran 20p 40n")
    s.board, s.pcb, s.on_board = board, BoardDeck(board, split_mm=5, **deck), True
    return s


class CopperGraph(unittest.TestCase):
    def test_layers_have_depth(self):
        b = Board.from_pcb_text(CLOCK_BOARD)
        self.assertLess(b.layers["F.Cu"].z_mm, b.layers["B.Cu"].z_mm)
        self.assertAlmostEqual(b.layers["B.Cu"].z_mm - b.layers["F.Cu"].z_mm, 1.545, places=3)

    def test_via_joins_layers_through_its_barrel(self):
        g = build_graph(Board.from_pcb_text(CLOCK_BOARD), "/CLK")
        stack = g.via_layers[(40.0, 10.0)]
        self.assertEqual(set(stack), {"F.Cu", "B.Cu"})
        barrel = [e for e in g.edges if e["kind"] == "via"]
        self.assertEqual(len(barrel), 1)
        self.assertGreater(barrel[0]["l_nh"], 0.5)
        # las dos pistas no se tocan entre sí: solo por la vía
        f_end = ("t", "F.Cu", 40.0, 10.0)
        b_end = ("t", "B.Cu", 40.0, 10.0)
        self.assertNotIn(b_end, [w for w, _ in g.adj[f_end]])

    def test_parasitics_of_the_clock(self):
        p = net_parasitics(Board.from_pcb_text(CLOCK_BOARD), "/CLK")
        self.assertAlmostEqual(p["totals"]["length_mm"], 60.0, places=3)
        self.assertGreater(p["totals"]["via_l_nh"], 0)

    def test_fab_rules_give_the_guaranteed_range(self):
        b = apply_fab_rules(Board.from_pcb_text(CLOCK_BOARD),
                            {"name": "fábrica de prueba", "width_tol_pct": 20,
                             "dielectric_tol_pct": 10, "er_tol": 0.2,
                             "layers": {"F.Cu": {"h_mm": 0.2, "er": 4.4}}})
        row = net_parasitics(b, "/CLK")["segments"][0]
        lo, hi = row["fab"]["z0_ohm"]
        self.assertLess(lo, row["z0_ohm"])
        self.assertGreater(hi, row["z0_ohm"])
        self.assertEqual(net_parasitics(b, "/CLK")["fab"], "fábrica de prueba")


@needs_ngspice
class PcbInstruments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = clock_session()
        cls.s.run()

    def meter(self, probe, meter):
        return self.s.view("multimetro", probe=probe, meter=meter)

    def test_frequency_and_duty_on_a_pad(self):
        self.assertAlmostEqual(self.meter("v([R1.1])", "freq")["value"], 100e6, delta=1e6)
        self.assertAlmostEqual(self.meter("v([R1.1])", "duty")["value"], 50, delta=2)

    def test_signal_arrives_later_at_the_far_pad(self):
        scope = self.s.view("osciloscopio", channels=["v([U1.1])", "v([R1.1])"])
        delay = scope["delays"][0]["delay_s"]
        self.assertGreater(delay, 0.2e-9)
        self.assertEqual(scope["pcb_points"][self.s.pcb.resolve("R1.1")]["layer"], "B.Cu")

    def test_voltage_between_the_faces_of_a_via(self):
        spec = between_layers(self.s.pcb, 40, 10)[0]
        self.assertGreater(self.meter(spec, "max")["value"], 0.01)
        self.assertLess(self.meter(spec, "min")["value"], -0.01)

    def test_current_in_a_track_point(self):
        amps = self.meter("i([pista@55,10:B.Cu])", "max")["value"]
        self.assertAlmostEqual(amps, 3.3 / 50, delta=0.015)

    def test_board_view_has_live_copper(self):
        v = self.s.view("placa")
        self.assertTrue(v["live"]["tracks"])
        self.assertTrue(any(p["layer"] == "B.Cu" for p in v["live"]["points"]))

    def test_unknown_point_is_explained(self):
        with self.assertRaises(ValueError):
            self.s.pcb.resolve("via@1,1")

    def test_ground_copper_shows_bounce(self):
        s = clock_session(ground=True)
        s.run()
        bounce = s.view("multimetro", probe="v([R1.2])", meter="pp")["value"]
        self.assertGreater(bounce, 0.05)
        self.assertTrue(any("acople mutuo" in a for a in s.pcb.assumptions))


class Programming(unittest.TestCase):
    def test_paths_of_a_bare_esp32_c6(self):
        mcu = programming_paths(Board.from_pcb_text(ESP_BOARD))[0]
        self.assertEqual((mcu["ref"], mcu["family"], mcu["module"]), ("U1", "ESP32-C6", False))
        usb = mcu["methods"]["usb"]
        self.assertTrue(usb["to_connector"])
        dm = usb["signals"]["usb_dm"][0]
        self.assertEqual(dm["pin"], "U1.1")
        hit = dm["reaches"][0]
        self.assertEqual((hit["ref"], hit["pad"], hit["through"]), ("J1", "A7", "R1"))
        self.assertGreater(hit["length_mm"], 40)
        uart = mcu["methods"]["uart"]
        self.assertFalse(uart["to_connector"])
        self.assertEqual(uart["missing_signals"], ["uart_rx"])
        self.assertEqual(uart["boot"][0]["reaches"][0]["kind"], "botón")
        self.assertEqual(uart["en"][0]["reaches"], [])
        self.assertIn("jtag", mcu["methods"])   # IO4 es MTMS en el C6


@needs_ngspice
class Review(unittest.TestCase):
    def test_button_at_the_edge_gets_a_tvs_with_data(self):
        out = review(Board.from_pcb_text(ESP_BOARD), checks=["esd"])
        recs = [r for r in out["recommendations"] if r["net"] == "/KEY"]
        self.assertTrue(recs)
        rec = recs[0]
        for key in ("id", "x_mm", "y_mm", "net", "part", "reason", "severity"):
            self.assertIn(key, rec)
        self.assertEqual(rec["part"]["type"], "tvs")

    def test_recommendation_in_live_copilot_format(self):
        from kicad_ai.sim.board import Recommendation
        out = review(Board.from_pcb_text(ESP_BOARD), checks=["esd"])
        rec = next(r for r in out["recommendations"] if r["net"] == "/KEY")
        live = Recommendation(**rec).to_live()
        self.assertEqual(live["kind"], "tvs")
        self.assertIn(live["severity"], ("info", "warning", "critical"))
        self.assertEqual(live["anchor"]["x_mm"], rec["x_mm"])
        self.assertTrue(live["title"] and live["reason"])
        try:
            from kicad_ai.live.model import recommendation_from_dict
        except ImportError:
            return  # el copiloto en vivo aún no está en esta rama
        parsed = recommendation_from_dict(live)
        self.assertEqual(parsed.kind, "tvs")
        self.assertEqual(parsed.anchor.net, "/KEY")


if __name__ == "__main__":
    unittest.main()
