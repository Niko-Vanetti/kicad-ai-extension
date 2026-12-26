"""Elección automática de huellas para símbolos genéricos."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.pcb import huellas  # noqa: E402


class HuellasTests(unittest.TestCase):
    def test_resistencias_genericas_dan_huella(self):
        self.assertEqual(huellas.pick("Device:R", "10k"), "Resistor_SMD:R_0603_1608Metric")
        self.assertEqual(huellas.pick("Device:R_Small", "1k"), "Resistor_SMD:R_0603_1608Metric")
        self.assertEqual(huellas.pick("Device:R_US", "47R 1/8W"), "Resistor_SMD:R_0805_2012Metric")
        self.assertEqual(huellas.pick("Device:R_Small_US", "10R 1/4W"), "Resistor_SMD:R_1206_3216Metric")
        self.assertEqual(huellas.pick("Device:R", "1R 0.5W"), "Resistor_SMD:R_1210_3225Metric")
        self.assertEqual(huellas.pick("Device:R", "0.22R 1W"), "Resistor_SMD:R_2512_6332Metric")

    def test_condensadores_ceramicos_y_polarizados_dan_huella(self):
        self.assertEqual(huellas.pick("Device:C", "100nF"), "Capacitor_SMD:C_0603_1608Metric")
        self.assertEqual(huellas.pick("Device:C_Small", "1uF 16V"), "Capacitor_SMD:C_0603_1608Metric")
        self.assertEqual(huellas.pick("Device:C", "10uF 16V"), "Capacitor_SMD:C_0805_2012Metric")
        self.assertEqual(huellas.pick("Device:C", "22uF 25V"), "Capacitor_SMD:C_1206_3216Metric")
        self.assertEqual(huellas.pick("Device:C", "47uF 25V"), "Capacitor_SMD:C_1210_3225Metric")
        self.assertTrue(huellas.pick("Device:C_Polarized", "100uF 25V").startswith("Capacitor_SMD:CP_Elec_"))
        self.assertTrue(huellas.pick("Device:CP", "470uF 50V").startswith("Capacitor_SMD:CP_Elec_"))

    def test_conectores_genericos_dan_huella(self):
        self.assertEqual(huellas.pick("Connector_Generic:Conn_01x04", "I2C", pins=4),
                         "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical")
        self.assertEqual(huellas.pick("Connector_Generic:Conn_02x05", "ISP", pins=10),
                         "Connector_PinHeader_2.54mm:PinHeader_2x05_P2.54mm_Vertical")
        self.assertEqual(huellas.pick("Connector:Screw_Terminal_01x02", "12V", pins=2),
                         "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal")
        self.assertIn("TerminalBlock_Phoenix", huellas.pick("Connector:Conn_01x03_Pin", "batería", pins=3))
        self.assertIn("USB_C_Receptacle", huellas.pick("Connector:USB_C_Receptacle_USB2.0_16P", "USB", pins=16))
        self.assertEqual(huellas.pick("Connector:AudioJack3", "Audio", pins=3), "")

    def test_integrado_nunca_se_supone(self):
        for lib, val, pins in (
            ("MCU_ST_STM32F4:STM32F405RGTx", "STM32F405", 64),
            ("MCU_Espressif:ESP32-S3-WROOM-1", "ESP32-S3", 41),
            ("Amplifier_Operational:LM358", "LM358", 8),
            ("Regulator_Linear:AMS1117-3.3", "AMS1117-3.3", 4),
            ("Interface_USB:CH340C", "CH340C", 16),
            ("Device:Q_NMOS", "2N7002", 3),
        ):
            self.assertEqual(huellas.pick(lib, val, pins=pins), "", lib)

    def test_number_extrae_valores_con_unidad(self):
        self.assertAlmostEqual(huellas.number("47uF 25V", "V"), 25.0)
        self.assertAlmostEqual(huellas.number("47uF 25V", "F"), 47e-6)
        self.assertAlmostEqual(huellas.number("2,2µF", "F"), 2.2e-6)
        self.assertAlmostEqual(huellas.number("100nF", "F"), 100e-9)
        self.assertIsNone(huellas.number("100nF", "W"))


if __name__ == "__main__":
    unittest.main()
