"""Serigrafía: referencias sin pisarse ni caer sobre pads, y nombres de conector uniformes."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.pcb.model import BOX, turn_box  # noqa: E402
from kicad_ai.pcb.silk import function_of, labels, named_pads, text_box  # noqa: E402
from pcb_boards import chip, connector, layout_of, smd_2pin  # noqa: E402


def _moved(b: BOX, x: float, y: float, rot: float) -> BOX:
    r = turn_box(b, rot)
    return r[0] + x, r[1] + y, r[2] + x, r[3] + y


def _overlaps(a: BOX, b: BOX, tol: float = 1e-3) -> bool:
    return a[0] < b[2] - tol and b[0] < a[2] - tol and a[1] < b[3] - tol and b[1] < a[3] - tol


class SilkTests(unittest.TestCase):
    def test_el_pulsador_lleva_su_funcion_y_no_su_modelo(self):
        says = {v: function_of(smd_2pin("SW1", v, "GND", "X")) for v in ("Reset", "BOOT", "SIGUIENTE", "SW_Push", "TS-1088", "Pulsador")}
        self.assertEqual(says, {"Reset": "RESET", "BOOT": "BOOT", "SIGUIENTE": "SIGUIENTE", "SW_Push": "", "TS-1088": "", "Pulsador": ""})
        self.assertEqual(function_of(smd_2pin("R1", "BOOT", "GND", "X")), "")
        layout = layout_of(smd_2pin("SW1", "MODO", "GND", "X"))
        refs, names = labels(layout, {"SW1": (120.0, 115.0, 90.0)}, (100.0, 100.0, 140.0, 130.0))
        self.assertEqual([n["text"] for n in names], ["MODO"])
        self.assertEqual(len(refs), 1)

    def test_referencias_no_se_tapan_ni_caen_sobre_pads(self):
        parts = [
            chip("U1", "MCU", ["+3V3", "GND", "TX", "RX", "SDA", "SCL"]),
            smd_2pin("R1", "10k", "SDA", "+3V3"),
            smd_2pin("R2", "10k", "SCL", "+3V3"),
            smd_2pin("C1", "100nF", "+3V3", "GND", lib="Capacitor_SMD:C_0603_1608Metric"),
            smd_2pin("R3", "1k", "TX", "RX"),
        ]
        layout = layout_of(*parts)
        at = {
            "U1": (120.0, 115.0, 0.0),
            "R1": (111.5, 112.0, 0.0),
            "R2": (111.5, 115.5, 0.0),
            "C1": (128.5, 112.0, 0.0),
            "R3": (128.5, 115.5, 0.0),
        }
        outline = (100.0, 100.0, 140.0, 130.0)
        refs, _names = labels(layout, at, outline)
        self.assertEqual({r["ref"] for r in refs}, set(at))

        ref_boxes = {r["ref"]: text_box(r["ref"], r["size"], r["x"], r["y"], r["rot"]) for r in refs}
        pad_boxes = [
            _moved(p.box, at[part.ref][0], at[part.ref][1], at[part.ref][2])
            for part in parts for p in part.pads
        ]
        names = sorted(ref_boxes)
        for i, ra in enumerate(names):
            ba = ref_boxes[ra]
            self.assertGreaterEqual(ba[0], outline[0])
            self.assertGreaterEqual(ba[1], outline[1])
            self.assertLessEqual(ba[2], outline[2])
            self.assertLessEqual(ba[3], outline[3])
            for rb in names[i + 1:]:
                self.assertFalse(_overlaps(ba, ref_boxes[rb]), (ra, rb, ba, ref_boxes[rb]))
            for pb in pad_boxes:
                self.assertFalse(_overlaps(ba, pb), (ra, ba, pb))

    def test_nombres_de_conector_tienen_igual_tamano_y_giro(self):
        for mouth, rot, at_xy, outline in (
            ((0, 1), 0.0, (120.0, 125.0), (100.0, 100.0, 140.0, 127.0)),
            ((0, 1), 90.0, (138.0, 115.0), (100.0, 100.0, 140.0, 130.0)),
        ):
            j1 = connector("J1", "PWR", ["+12V", "GND", "TX", "RX"], mouth=mouth, drill=1.0)
            layout = layout_of(j1)
            self.assertEqual(len(named_pads(j1)), 4)
            _refs, names = labels(layout, {"J1": (*at_xy, rot)}, outline)
            self.assertEqual(len(names), 4, (mouth, rot))
            self.assertEqual({n["size"] for n in names}, {names[0]["size"]})
            self.assertEqual({n["rot"] for n in names}, {names[0]["rot"]})
            boxes = [text_box(n["text"], n["size"], n["x"], n["y"], n["rot"]) for n in names]
            for i, a in enumerate(boxes):
                for b in boxes[i + 1:]:
                    self.assertFalse(_overlaps(a, b), (a, b))

    def test_referencias_evitan_agujeros_o_vias(self):
        r1 = smd_2pin("R1", "10k", "A", "B")
        outline = (100.0, 100.0, 120.0, 120.0)
        hole = (110.0, 108.5, 1.2)
        refs, _names = labels(layout_of(r1), {"R1": (110.0, 110.0, 0.0)}, outline, holes=[hole])
        self.assertEqual(len(refs), 1)
        rb = text_box(refs[0]["ref"], refs[0]["size"], refs[0]["x"], refs[0]["y"], refs[0]["rot"])
        hb = (hole[0] - hole[2] / 2, hole[1] - hole[2] / 2, hole[0] + hole[2] / 2, hole[1] + hole[2] / 2)
        self.assertFalse(_overlaps(rb, hb), (rb, hb))

    def test_conector_smd_sin_taladro_grande_no_lleva_nombres(self):
        j_smd = connector("J1", "USB", ["D+", "D-", "VBUS", "GND"], drill=0.0)
        self.assertEqual(named_pads(j_smd), [])

    def test_piezas_de_abajo_no_se_tocan(self):
        r_bot = smd_2pin("R9", "10k", "A", "B", bottom=True)
        r_top = smd_2pin("R1", "10k", "A", "B")
        refs, _names = labels(layout_of(r_bot, r_top), {"R9": (110.0, 110.0, 0.0), "R1": (120.0, 110.0, 0.0)},
                              (100.0, 100.0, 140.0, 130.0))
        self.assertEqual([r["ref"] for r in refs], ["R1"])

    def test_referencia_imposible_se_omite_y_trazo_minimo(self):
        r1 = smd_2pin("R1", "10k", "A", "B")
        # Contorno diminuto donde ni siquiera encogida cabe sin pisar los pads.
        missing: list[str] = []
        refs, _names = labels(layout_of(r1), {"R1": (10.0, 10.0, 0.0)}, (8.5, 9.0, 11.5, 11.0), missing=missing)
        self.assertEqual(refs, [])
        self.assertEqual(missing, ["R1"])

        j1 = connector("J1", "PWR", ["MOTOR_PWM_1", "MOTOR_PWM_2"], mouth=(0, 1), drill=1.0)
        _refs, names = labels(layout_of(j1), {"J1": (120.0, 125.0, 0.0)}, (100.0, 100.0, 140.0, 127.0))
        self.assertEqual(len({n["text"] for n in names}), 2)
        self.assertTrue(all(n["width"] >= 0.12 for n in names))


if __name__ == "__main__":
    unittest.main()
