"""Huella por defecto al dibujar en el esquema con sch_draw."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from fakesheet import LIBS, FakeEditor  # noqa: E402
from kicad_ai.draw import spots  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet  # noqa: E402
from kicad_ai.draw.tools import draw_steps, register_draw_tools  # noqa: E402


class FootprintFakeEditor(FakeEditor):
    """Como FakeEditor, pero guarda el campo Footprint igual que el editor real."""

    def __init__(self) -> None:
        super().__init__()
        self.lib_footprints: dict[str, str] = {}

    def do(self, o: dict) -> dict:
        op = o["op"]
        if op == "symbol" and o["lib"] in LIBS:
            fields = dict(o.get("fields") or {})
            fp = o.get("footprint") or self.lib_footprints.get(o["lib"], "")
            if fp:
                fields["Footprint"] = fp
            o = {**o, "fields": fields}
        out = super().do(o)
        if op == "edit" and out.get("ok") and o.get("footprint"):
            self.items[o["id"]]["fields"]["Footprint"] = o["footprint"]
            return {"ok": True, **self._symbol(self.items[o["id"]])}
        return out


def _draw(ed: FootprintFakeEditor, *steps: dict) -> dict:
    return draw_steps(ed.link, list(steps), pause_s=0)


class DrawHuellasTests(unittest.TestCase):
    def test_piezas_genericas_reciben_huella_por_defecto_y_se_informan(self):
        ed = FootprintFakeEditor()
        out = _draw(
            ed,
            {"do": "place", "lib": "Device:R", "ref": "R1", "value": "10k", "x": 100, "y": 100},
            {"do": "place", "lib": "Device:C_Small", "ref": "C1", "value": "100nF", "x": 120, "y": 100},
            {"do": "place", "lib": "Connector:Screw_Terminal_01x02", "ref": "J1", "value": "12V", "x": 140, "y": 100},
        )
        self.assertNotIn("failed", out)
        by_ref = {s["ref"]: s["fields"].get("Footprint", "") for s in ed.state()["symbols"]}
        self.assertEqual(by_ref["R1"], "Resistor_SMD:R_0603_1608Metric")
        self.assertEqual(by_ref["C1"], "Capacitor_SMD:C_0603_1608Metric")
        self.assertEqual(by_ref["J1"], "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal")
        self.assertEqual(out["huellas_supuestas"], by_ref)

    def test_no_pisa_huella_dada_por_la_ia_ni_la_del_simbolo(self):
        ed = FootprintFakeEditor()
        ed.lib_footprints["Device:C_Small"] = "Capacitor_SMD:C_1206_3216Metric"
        out = _draw(
            ed,
            {"do": "place", "lib": "Device:R", "ref": "R1", "value": "10k", "x": 100, "y": 100,
             "footprint": "Resistor_SMD:R_0805_2012Metric"},
            {"do": "place", "lib": "Device:C_Small", "ref": "C1", "value": "100nF", "x": 120, "y": 100},
        )
        self.assertNotIn("failed", out)
        by_ref = {s["ref"]: s["fields"].get("Footprint", "") for s in ed.state()["symbols"]}
        self.assertEqual(by_ref["R1"], "Resistor_SMD:R_0805_2012Metric")
        self.assertEqual(by_ref["C1"], "Capacitor_SMD:C_1206_3216Metric")
        self.assertNotIn("huellas_supuestas", out)

    def test_integrado_no_inventa_huella_ni_saca_campo(self):
        ed = FootprintFakeEditor()
        out = _draw(ed, {"do": "place", "lib": "Test:Chip", "ref": "U1", "value": "STM32F405", "x": 100, "y": 100})
        self.assertNotIn("failed", out)
        [u1] = ed.state()["symbols"]
        self.assertEqual(u1["fields"].get("Footprint", ""), "")
        self.assertNotIn("huellas_supuestas", out)

    def test_no_cambia_huella_de_piezas_que_ya_existian(self):
        ed = FootprintFakeEditor()
        ed.do({"op": "symbol", "lib": "Device:R", "ref": "R1", "value": "10k", "x": 100, "y": 100})
        out = _draw(ed, {"do": "set", "ref": "R1", "value": "22k"})
        self.assertNotIn("failed", out)
        [r1] = ed.state()["symbols"]
        self.assertEqual(r1["fields"].get("Footprint", ""), "")
        self.assertNotIn("huellas_supuestas", out)

    def test_attach_pone_huella_por_defecto_y_descarta_si_falla(self):
        ed = FootprintFakeEditor()
        out = _draw(
            ed,
            {"do": "place", "lib": "Test:Chip", "ref": "U1", "value": "MCU", "x": 100, "y": 100},
            {"do": "attach", "pin": "U1.1", "to": "GND",
             "parts": [{"lib": "Device:C_Small", "ref": "C1", "value": "100nF"}]},
        )
        self.assertNotIn("failed", out)
        by_ref = {s["ref"]: s["fields"].get("Footprint", "") for s in ed.state()["symbols"] if not s["power"]}
        self.assertEqual(by_ref["U1"], "")
        self.assertEqual(by_ref["C1"], "Capacitor_SMD:C_0603_1608Metric")
        self.assertEqual(out["huellas_supuestas"], {"C1": "Capacitor_SMD:C_0603_1608Metric"})

        ed2 = FootprintFakeEditor()
        _draw(ed2, {"do": "place", "lib": "Test:Chip", "ref": "U1", "value": "MCU", "x": 100, "y": 100})
        with mock.patch("kicad_ai.draw.attach._find", return_value=None):
            out2 = _draw(ed2, {"do": "attach", "pin": "U1.1", "to": "GND",
                               "parts": [{"lib": "Device:C_Small", "ref": "C2", "value": "100nF"}]})
        self.assertIn("failed", out2)
        self.assertNotIn("huellas_supuestas", out2)

    def test_sch_draw_herramienta_devuelve_huellas_supuestas(self):
        ed, tools = FootprintFakeEditor(), {}
        register_draw_tools(lambda name, *_a: lambda f: tools.setdefault(name, f), ed.link)
        with mock.patch.object(spots, "power_spots", return_value=[]):
            res = tools["sch_draw"]({"steps": [
                {"do": "place", "lib": "Device:R", "ref": "R5", "value": "4k7", "x": 100, "y": 100},
            ]})
        self.assertEqual(res["huellas_supuestas"], {"R5": "Resistor_SMD:R_0603_1608Metric"})

    def test_sheet_place_y_fallback_sin_small_asignan_huella(self):
        ed = FootprintFakeEditor()
        sheet = LiveSheet(ed.link, pause_s=0)
        done, _note = sheet.place("Device:R", 100, 100, ref="R1", value="10R 1/4W")
        self.assertEqual(done["fields"]["Footprint"], "Resistor_SMD:R_1206_3216Metric")
        self.assertEqual(sheet.guessed, {"R1": "Resistor_SMD:R_1206_3216Metric"})


if __name__ == "__main__":
    unittest.main()
