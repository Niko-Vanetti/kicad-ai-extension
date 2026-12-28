"""Casos que salieron al revisar placas reales con el simulador. Las placas
de aquí son sintéticas y reproducen cada caso en el formato de KiCad 10."""

from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_ai.problems import from_recommendation  # noqa: E402
from kicad_ai.sim.board import (Board, build_graph, check_decoupling,  # noqa: E402
                                is_connector, programming_paths, rail_voltage, review)
from kicad_ai.sim.engine import find_library  # noqa: E402

HAS_NGSPICE = bool(find_library() or shutil.which("ngspice"))
needs_ngspice = unittest.skipUnless(HAS_NGSPICE, "ngspice no está instalado")

STACK_2L = '''(setup (stackup
    (layer "F.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 1" (type "core") (thickness 1.51) (epsilon_r 4.5))
    (layer "B.Cu" (type "copper") (thickness 0.035))))'''

HEAD = f'''(kicad_pcb (version 20250926) (generator "pcbnew") (generator_version "10.0")
  (general (thickness 1.6))
  {STACK_2L}
  (net 0 "")'''

# Un puente H U1 a 12 V: su salida /M1 sale por una pista ancha al borneo J1
# del borde, la entrada /IN1 llega del conector J2 y J3 trae la tierra del
# chasis (Earth). Un USB-C numerado U4 va a un ESP32-S3 en módulo, U5, y un
# protector USBLC6 (U6) está en las mismas líneas.
POWER_BOARD = HEAD + '''
  (footprint "Package_SO:HTSOP-8" (layer "F.Cu") (at 40 30)
    (property "Reference" "U1") (property "Value" "DRV8870")
    (pad "1" smd rect (at 0 0) (size 0.6 1) (layers "F.Cu") (net "+12V") (pinfunction "VM") (pintype "power_in"))
    (pad "2" smd rect (at 1 0) (size 0.6 1) (layers "F.Cu") (net "/M1") (pinfunction "OUT1") (pintype "output"))
    (pad "3" smd rect (at 2 0) (size 0.6 1) (layers "F.Cu") (net "/IN1") (pinfunction "IN1") (pintype "input"))
    (pad "4" smd rect (at 3 0) (size 0.6 1) (layers "F.Cu") (net "GND") (pinfunction "GND") (pintype "power_in")))
  (footprint "TerminalBlock:TB_1x02" (layer "F.Cu") (at 3 30)
    (property "Reference" "J1") (property "Value" "MOTOR")
    (pad "1" thru_hole rect (at 0 0) (size 2 2) (drill 1.2) (layers "*.Cu") (net "/M1")))
  (footprint "PinHeader_1x02" (layer "F.Cu") (at 3 45)
    (property "Reference" "J2") (property "Value" "CTRL")
    (pad "1" thru_hole rect (at 0 0) (size 1.7 1.7) (drill 1) (layers "*.Cu") (net "/IN1")))
  (footprint "TerminalBlock:TB_1x01" (layer "F.Cu") (at 3 55)
    (property "Reference" "J3") (property "Value" "PE")
    (pad "1" thru_hole rect (at 0 0) (size 2 2) (drill 1.2) (layers "*.Cu") (net "Earth")))
  (footprint "Connector_USB:USB_C_Receptacle" (layer "F.Cu") (at 3 10)
    (property "Reference" "U4") (property "Value" "TYPE-C 16P")
    (pad "A7" smd rect (at 0 0) (size 0.3 1) (layers "F.Cu") (net "/USB_D-") (pinfunction "DN1"))
    (pad "A6" smd rect (at 0 1) (size 0.3 1) (layers "F.Cu") (net "/USB_D+") (pinfunction "DP1")))
  (footprint "RF_Module:ESP32-S3-WROOM-1" (layer "F.Cu") (at 60 10)
    (property "Reference" "U5") (property "Value" "ESP32-S3-WROOM-1")
    (pad "13" smd rect (at 0 0) (size 0.9 1.5) (layers "F.Cu") (net "/USB_D-") (pinfunction "IO19") (pintype "bidirectional"))
    (pad "14" smd rect (at 1 0) (size 0.9 1.5) (layers "F.Cu") (net "/USB_D+") (pinfunction "IO20") (pintype "bidirectional")))
  (footprint "Package_TO_SOT_SMD:SOT-23-6" (layer "F.Cu") (at 20 10)
    (property "Reference" "U6") (property "Value" "USBLC6-2SC6")
    (pad "1" smd rect (at 0 0) (size 0.6 1) (layers "F.Cu") (net "/USB_D-") (pinfunction "I/O1") (pintype "passive")))
  (segment (start 3 30) (end 41 30) (width 1.5) (layer "F.Cu") (net "/M1"))
  (segment (start 3 45) (end 42 30) (width 0.25) (layer "F.Cu") (net "/IN1"))
  (segment (start 3 55) (end 12 55) (width 1) (layer "F.Cu") (net "Earth"))
  (segment (start 3 10) (end 60 10) (width 0.2) (layer "F.Cu") (net "/USB_D-"))
  (segment (start 3 11) (end 61 10) (width 0.2) (layer "F.Cu") (net "/USB_D+"))
  (gr_rect (start 0 0) (end 80 60) (layer "Edge.Cuts"))
)
'''

# Un STM32G4 suelto: SWD y NRST al conector J1, USART1 (PA9/PA10) al
# conector J2, BOOT0 (en el pin PB8-BOOT0) a un botón; PA11/PA12 sin usar.
STM32_BOARD = HEAD + '''
  (footprint "Package_QFP:LQFP-64_10x10mm_P0.5mm" (layer "F.Cu") (at 40 30)
    (property "Reference" "U1") (property "Value" "STM32G474RETx")
    (pad "49" smd rect (at 0 0) (size 0.3 1) (layers "F.Cu") (net "/SWDIO") (pinfunction "PA13") (pintype "bidirectional"))
    (pad "50" smd rect (at 1 0) (size 0.3 1) (layers "F.Cu") (net "/SWCLK") (pinfunction "PA14") (pintype "bidirectional"))
    (pad "7" smd rect (at 2 0) (size 0.3 1) (layers "F.Cu") (net "/NRST") (pinfunction "PG10-NRST") (pintype "input"))
    (pad "60" smd rect (at 3 0) (size 0.3 1) (layers "F.Cu") (net "/BOOT0") (pinfunction "PB8-BOOT0") (pintype "bidirectional"))
    (pad "42" smd rect (at 4 0) (size 0.3 1) (layers "F.Cu") (net "/TX") (pinfunction "PA9") (pintype "bidirectional"))
    (pad "43" smd rect (at 5 0) (size 0.3 1) (layers "F.Cu") (net "/RX") (pinfunction "PA10") (pintype "bidirectional")))
  (footprint "Connector:Tag-Connect" (layer "F.Cu") (at 5 30)
    (property "Reference" "J1") (property "Value" "SWD")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "/SWDIO"))
    (pad "2" smd rect (at 0 2) (size 1 1) (layers "F.Cu") (net "/SWCLK"))
    (pad "3" smd rect (at 0 4) (size 1 1) (layers "F.Cu") (net "/NRST")))
  (footprint "PinHeader_1x02" (layer "F.Cu") (at 70 5)
    (property "Reference" "J2") (property "Value" "UART")
    (pad "1" thru_hole rect (at 0 0) (size 1.7 1.7) (drill 1) (layers "*.Cu") (net "/TX"))
    (pad "2" thru_hole rect (at 0 2.54) (size 1.7 1.7) (drill 1) (layers "*.Cu") (net "/RX")))
  (footprint "Button" (layer "F.Cu") (at 60 50)
    (property "Reference" "SW1") (property "Value" "BOOT0")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "/BOOT0")))
  (segment (start 5 30) (end 40 30) (width 0.2) (layer "F.Cu") (net "/SWDIO"))
  (segment (start 5 32) (end 41 30) (width 0.2) (layer "F.Cu") (net "/SWCLK"))
  (segment (start 5 34) (end 42 30) (width 0.2) (layer "F.Cu") (net "/NRST"))
  (segment (start 43 30) (end 60 50) (width 0.2) (layer "F.Cu") (net "/BOOT0"))
  (segment (start 44 30) (end 70 5) (width 0.2) (layer "F.Cu") (net "/TX"))
  (segment (start 45 30) (end 70 7.54) (width 0.2) (layer "F.Cu") (net "/RX"))
  (gr_rect (start 0 0) (end 80 60) (layer "Edge.Cuts"))
)
'''


def _supply_board(routed: bool, cap_connected: bool = True) -> str:
    """U1 con dos pines de 3.3 V y un regulador U2 que entrega esa tensión;
    C1 está en la misma net. Sin pistas si routed es falso; con la pista de
    C1 suelta si cap_connected es falso."""
    tracks = ""
    if routed:
        tracks = '''
  (segment (start 30 20) (end 40 20) (width 0.3) (layer "F.Cu") (net "+3V3"))
  (segment (start 40 20) (end 41 20) (width 0.3) (layer "F.Cu") (net "+3V3"))'''
        tracks += ('''
  (segment (start 41 20) (end 50 20) (width 0.3) (layer "F.Cu") (net "+3V3"))''' if cap_connected
                   else '''
  (segment (start 55 25) (end 52 25) (width 0.3) (layer "F.Cu") (net "+3V3"))''')
    return HEAD + f'''
  (footprint "Package_QFP:LQFP-48" (layer "F.Cu") (at 40 20)
    (property "Reference" "U1") (property "Value" "MCU")
    (pad "1" smd rect (at 0 0) (size 0.3 1) (layers "F.Cu") (net "+3V3") (pinfunction "VDD") (pintype "power_in"))
    (pad "2" smd rect (at 1 0) (size 0.3 1) (layers "F.Cu") (net "+3V3") (pinfunction "VDD") (pintype "power_in")))
  (footprint "Package_TO_SOT_SMD:SOT-223" (layer "F.Cu") (at 30 20)
    (property "Reference" "U2") (property "Value" "AMS1117-3.3")
    (pad "2" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "+3V3") (pinfunction "VO") (pintype "power_out")))
  (footprint "C_0402" (layer "F.Cu") (at {50 if cap_connected else 55} {20 if cap_connected else 25})
    (property "Reference" "C1") (property "Value" "100n")
    (pad "1" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu") (net "+3V3")))
  {tracks}
  (gr_rect (start 0 0) (end 80 40) (layer "Edge.Cuts"))
)
'''


class Connectors(unittest.TestCase):
    def test_usb_c_numbered_as_u_is_a_connector(self):
        b = Board.from_pcb_text(POWER_BOARD)
        self.assertTrue(is_connector(b, "U4"))
        self.assertFalse(is_connector(b, "U6"))   # USBLC6: protege, no conecta
        self.assertFalse(is_connector(b, "U5"))

    def test_module_usb_reaches_the_u4_connector(self):
        mcu = programming_paths(Board.from_pcb_text(POWER_BOARD))[0]
        usb = mcu["methods"]["usb"]
        self.assertTrue(usb["to_connector"])
        self.assertEqual(usb["signals"]["usb_dm"][0]["reaches"][0]["ref"], "U4")


class Stm32(unittest.TestCase):
    def setUp(self):
        self.mcu = programming_paths(Board.from_pcb_text(STM32_BOARD))[0]

    def test_family_and_swd_to_connector(self):
        self.assertEqual((self.mcu["family"], self.mcu["module"]), ("STM32G4", False))
        swd = self.mcu["methods"]["swd"]
        self.assertTrue(swd["to_connector"])
        self.assertEqual(swd["signals"]["swdio"][0]["pin"], "U1.49")
        self.assertEqual(swd["nrst"][0]["reaches"][0]["ref"], "J1")

    def test_uart_bootloader_needs_boot0(self):
        uart = self.mcu["methods"]["uart"]
        self.assertTrue(uart["to_connector"])
        self.assertEqual(uart["boot0"][0]["reaches"][0]["kind"], "botón")
        self.assertNotIn("usb", self.mcu["methods"])   # PA11/PA12 sin usar
        self.assertIn("AN2606", self.mcu["note"])

    def test_signals_by_net_name_when_the_symbol_has_no_function(self):
        text = STM32_BOARD.replace('(pinfunction "PA13") ', "").replace('(pinfunction "PA14") ', "")
        swd = programming_paths(Board.from_pcb_text(text))[0]["methods"]["swd"]
        self.assertTrue(swd["to_connector"])


@needs_ngspice
class PowerAndEarth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = review(Board.from_pcb_text(POWER_BOARD), checks=["esd"])

    def rec(self, net):
        return [r for r in self.out["recommendations"] if r["net"] == net]

    def test_earth_gets_no_tvs(self):
        self.assertEqual(self.rec("Earth"), [])

    def test_motor_output_has_no_series_resistor(self):
        recs = self.rec("/M1")
        self.assertTrue(recs)
        ev = recs[0]["evidence"]
        self.assertTrue(ev["power_line"])
        self.assertNotIn("en serie junto", recs[0]["message"])
        self.assertIn("salida de potencia", recs[0]["reason"])
        self.assertIn("12 V", recs[0]["reason"])


@needs_ngspice
class Decoupling(unittest.TestCase):
    def dec(self, text):
        out = review(Board.from_pcb_text(text), checks=["desacoplo"])
        return out, [r for r in out["recommendations"] if r["check"] == "desacoplo"]

    def test_unrouted_board_is_not_judged(self):
        out, recs = self.dec(_supply_board(routed=False))
        self.assertEqual(recs, [])
        self.assertTrue(any("pistas" in s for s in out["board_state"]))

    def test_regulator_output_is_not_a_load(self):
        _, recs = self.dec(_supply_board(routed=True))
        self.assertFalse(any("U2" in r["message"] for r in recs))

    def test_load_is_split_between_supply_pins(self):
        _, recs = self.dec(_supply_board(routed=True))
        for r in recs:
            ev = r["evidence"]
            if ev.get("supply_pins"):
                self.assertEqual(ev["supply_pins"], 2)
                self.assertAlmostEqual(ev["load_per_pin_a"], ev["load_a"] / 2, places=4)

    def test_cap_without_copper_is_reported_as_missing_track(self):
        _, recs = self.dec(_supply_board(routed=True, cap_connected=False))
        miss = [r for r in recs if r["kind"] == "pista"]
        self.assertTrue(miss)
        self.assertEqual(miss[0]["severity"], "info")
        self.assertIn("C1", miss[0]["evidence"]["caps_in_net"])


def _part(ref, value, lib, x, y, *pads):
    rows = "".join(f'''
    (pad "{n}" smd rect (at {dx} {dy}) (size 0.6 0.8) (layers "F.Cu") (net "{net}") (pinfunction "{fn}") (pintype "{kind}"))'''
                   for n, dx, dy, net, fn, kind in pads)
    return f'''
  (footprint "{lib}" (layer "F.Cu") (at {x} {y})
    (property "Reference" "{ref}") (property "Value" "{value}"){rows})'''


def _track(net, *pts):
    return "".join(f'''
  (segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.4) (layer "F.Cu") (net "{net}"))'''
                   for a, b in zip(pts, pts[1:]))


def _usb_board(cap_mm=3.0, module="ESP32-C6-MINI-1", caps=("C4", "C5"), sheet="/USB/",
               protector=True) -> str:
    """Un USB-C (J7) con su protector U1, un regulador U2 y un módulo U3 con C4 y C5 a
    cap_mm. La pista de +3V3 pasa por los dos condensadores sin partirse en ellos."""
    vbus = f"{sheet}VBUS"
    end = 40 - cap_mm - 3
    out = HEAD + _part("J7", "USB-C", "Connector_USB:USB_C_Receptacle", 3, 20,
                       ("A4", 0, 0, vbus, "VBUS_A4", "passive"))
    if protector:
        out += _part("U1", "USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6", 13, 20,
                     ("5", 0, 0, vbus, "VBUS_5", "passive"))
    out += _part("C1", "4.7uF", "C_0603", 20, 20, ("1", 0, 0, vbus, "", "passive"))
    out += _part("U2", "AMS1117-3.3", "Package_TO_SOT_SMD:SOT-223", 21, 20,
                 ("3", 0, 0, vbus, "VI_3", "power_in"),
                 ("2", 0, 6, "+3V3", "VO_2", "power_out"))
    out += _part("U3", module, "RF_Module:" + module if "MINI" in module else "QFN-40", 40, 26,
                 ("3", 0, 0, "+3V3", "3V3_3", "power_in"))
    for k, (ref, value) in enumerate((("C5", "100nF"), ("C4", "22uF"))):
        if ref in caps:
            out += _part(ref, value, "C_0402", 40 - cap_mm - 1.5 * k, 26,
                         ("1", 0, 0, "+3V3", "", "passive"))
    return (out + _track(vbus, (3, 20), (21, 20)) + _track("+3V3", (21, 26), (end, 26), (40, 26))
            + '''
  (gr_rect (start 0 0) (end 80 60) (layer "Edge.Cuts"))
)
''')


class Graph(unittest.TestCase):
    def test_track_running_over_a_pad_reaches_it(self):
        g = build_graph(Board.from_pcb_text(_usb_board()), "+3V3")
        dist, _ = g.shortest(g.pad_nodes[("U3", "3")])
        self.assertAlmostEqual(dist[g.pad_nodes[("C5", "1")]], 3.0, places=2)
        self.assertAlmostEqual(dist[g.pad_nodes[("C4", "1")]], 4.5, places=2)
        self.assertAlmostEqual(dist[g.pad_nodes[("U2", "2")]], 19.0, places=2)

    def test_track_ending_on_another_one_joins_it(self):
        text = _usb_board().replace("\n  (gr_rect", _track("+3V3", (36, 26), (36, 40))
                                    + "\n  (gr_rect")
        g = build_graph(Board.from_pcb_text(text), "+3V3")
        dist, _ = g.shortest(g.pad_nodes[("U3", "3")])
        self.assertAlmostEqual(dist[("t", "F.Cu", 36, 40)], 18.0, places=2)

    def test_rail_inside_a_sheet_keeps_its_voltage(self):
        self.assertEqual(rail_voltage("/Motores 12V/5V"), 5.0)
        self.assertEqual(rail_voltage("/USB/VBUS"), 5.0)


@needs_ngspice
class PartsAlreadyThere(unittest.TestCase):
    """Una pieza que ya está no puede salir como «Falta una pieza»."""

    def recs(self, **kw):
        out = review(Board.from_pcb_text(_usb_board(**kw)), checks=["desacoplo", "esd"])
        return {r["id"]: r for r in out["recommendations"]}

    def test_protected_usb_with_its_caps_asks_for_no_part(self):
        for sheet in ("", "/USB/"):
            recs = self.recs(sheet=sheet).values()
            self.assertEqual([r["message"] for r in recs
                              if from_recommendation(r).category == "pieza"], [])

    def test_protector_is_not_a_load(self):
        self.assertFalse([i for i in self.recs() if i.startswith("dec-U1")])

    def test_module_without_any_cap_is_still_missing_one(self):
        rec = self.recs(caps=())["dec-U3-+3V3"]
        self.assertEqual(from_recommendation(rec).category, "pieza")

    def test_bare_chip_far_from_its_own_cap_asks_to_move_it(self):
        rec = self.recs(module="ESP32-C6", cap_mm=8.0)["dec-U3-+3V3"]
        self.assertIn("Acerca C5 a U3", rec["message"])
        self.assertEqual(from_recommendation(rec).title, "Desacople lejos del integrado")
        live = next(r for r in check_decoupling(
            Board.from_pcb_text(_usb_board(module="ESP32-C6", cap_mm=8.0)))
            if r.id == "dec-U3-+3V3").to_live()
        self.assertEqual((live["kind"], live["target_ref"]), ("move", "C5"))

    def test_cap_of_another_chip_does_not_count_as_its_own(self):
        rec = self.recs(module="ESP32-C6", cap_mm=17.0, caps=("C5",))["dec-U3-+3V3"]
        self.assertEqual(from_recommendation(rec).category, "pieza")


@needs_ngspice
class ProtectorFarFromConnector(unittest.TestCase):
    def test_it_is_moved_not_added(self):
        text = POWER_BOARD.replace("(at 20 10)", "(at 50 10)").replace(
            "(start 3 10) (end 60 10)", "(start 3 10) (end 50 10)").replace(
            "  (gr_rect", _track("/USB_D-", (50, 10), (60, 10)) + "\n  (gr_rect")
        recs = [r for r in review(Board.from_pcb_text(text), checks=["esd"])["recommendations"]
                if r["net"] == "/USB_D-"]
        self.assertIn("Mover U6", recs[0]["message"])
        self.assertEqual(from_recommendation(recs[0]).title, "Protección lejos del conector")


if __name__ == "__main__":
    unittest.main()
