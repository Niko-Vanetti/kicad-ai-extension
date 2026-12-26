"""Pruebas de Maker y herramientas pcb_* con un editor de placas falso en memoria."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.draw.link import EditorError, EditorLink  # noqa: E402
from kicad_ai.pcb.maker import Maker  # noqa: E402
from kicad_ai.pcb.tools import register_pcb_tools  # noqa: E402
from kicad_ai.sim.board import Board, Seg, Via  # noqa: E402


def _fp_sexpr(ref: str, value: str, lib: str, x: float, y: float, rot: float = 0.0,
              locked: bool = False, nets: tuple[str, str] = ("+5V", "GND")) -> str:
    lock = " (locked yes)" if locked else ""
    return (
        f'(footprint "{lib}" (layer "F.Cu") (uuid "id-{ref}") (at {x} {y} {rot}){lock}\n'
        f'  (property "Reference" "{ref}" (at 0 -1.5 0) (layer "F.SilkS") (effects (font (size 1 1))))\n'
        f'  (property "Value" "{value}" (at 0 1.5 0) (layer "F.Fab") (effects (font (size 1 1))))\n'
        f'  (fp_line (start -0.8 -0.45) (end 0.8 0.45) (layer "F.Fab"))\n'
        f'  (fp_line (start -1.45 -0.75) (end 1.45 0.75) (layer "F.CrtYd"))\n'
        f'  (pad "1" smd roundrect (at -0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net 1 "{nets[0]}"))\n'
        f'  (pad "2" smd roundrect (at 0.8 0) (size 0.8 0.95) (layers "F.Cu" "F.Paste" "F.Mask") (net 2 "{nets[1]}"))\n'
        f')'
    )


def _pcb_text(parts: list[dict], outline: tuple[float, float, float, float] | None = None) -> str:
    edge = ""
    if outline:
        x0, y0, x1, y1 = outline
        edge = f'(gr_rect (start {x0} {y0}) (end {x1} {y1}) (layer "Edge.Cuts") (stroke (width 0.1)))\n'
    fps = "\n".join(_fp_sexpr(p["ref"], p["value"], p["lib"], p["x"], p["y"],
                              p.get("rot", 0.0), p.get("locked", False), p.get("nets", ("+5V", "GND")))
                    for p in parts)
    return f'(kicad_pcb (version 20240108)\n{edge}{fps}\n)\n'


class FakePcbEditor:
    def __init__(self, parts: list[dict] = (), outline: tuple[float, float, float, float] | None = None,
                 missing: list[dict] = ()) -> None:
        self.parts = {p["ref"]: dict(p) for p in parts}
        self.outline = outline
        self.missing = list(missing)
        self.schematic: list[dict] = [{"ref": "R1", "lib": "Device:R", "value": "10k", "nets": ["A", "B"],
                                       "footprint": "Resistor_SMD:R_0603_1608Metric", "fields": {"LCSC": "C25804"}}]
        self.orders: list[dict] = []
        self.tracks = 0
        self.zones = 0
        self.unconnected = 0
        self.fail_on_apply: str | None = None
        self.link = EditorLink()
        self.link.attach(self._send)

    def _send(self, call: int, order: dict) -> None:
        self.orders.append(order)
        self.link.answer(call, self.do(order))

    def ops(self) -> list[str]:
        return [o["op"] for o in self.orders]

    def moved_ids(self) -> list[str]:
        return [m["id"] for o in self.orders if o["op"] == "apply" for m in o.get("move") or []]

    def do(self, o: dict) -> dict:
        op = o["op"]
        if op == "finish":
            return {"ok": True}
        if op == "view":
            return {"ok": True}
        if op == "state":
            if o.get("editor") == "eeschema":
                return {"ok": True, "others": [], "symbols": []}
            return {"ok": True, "file": "C:/p/demo.kicad_pcb", "tracks": self.tracks,
                    "zones": self.zones, "unconnected": self.unconnected}
        if op == "snapshot":
            path = Path(o["dir"]) / "demo.kicad_pcb"
            path.write_text(_pcb_text(list(self.parts.values()), self.outline), encoding="utf-8")
            return {"ok": True, "source": str(path), "path": str(path)}
        if op == "parts":
            return {"ok": True, "parts": self.schematic}
        if op == "sync":
            if o.get("dry"):
                return {"ok": True, "missing": list(self.missing)}
            added = [m["ref"] for m in self.missing]
            self.missing = []
            return {"ok": True, "added": added, "steps": 1, "notes": []}
        if op == "apply":
            if self.fail_on_apply:
                return {"ok": False, "error": self.fail_on_apply}
            if "edge" in o:
                xs = [pt[0] for seg in o["edge"] for pt in (seg["a"], seg["b"])]
                ys = [pt[1] for seg in o["edge"] for pt in (seg["a"], seg["b"])]
                self.outline = (min(xs), min(ys), max(xs), max(ys))
            for m in o.get("move") or []:
                for p in self.parts.values():
                    if f"id-{p['ref']}" == m["id"]:
                        p["x"], p["y"], p["rot"] = m["x"], m["y"], m["rot"]
            if "tracks" in o:
                self.tracks += len(o["tracks"])
            if "zones" in o:
                self.zones += len(o["zones"])
            return {"ok": True, "steps": 1}
        if op == "undo":
            return {"ok": True, "undone": o.get("steps", 1)}
        return {"ok": False, "error": f"Orden no soportada: {op}"}


def _fake_drc(*_a, **_kw) -> dict:
    return {"errors": 0, "unconnected": 0, "by_type": {}, "first": []}


def _fake_route(_board, _copper, **_kw) -> tuple[Board, int]:
    return Board(segs=[Seg(net="+5V", layer="F.Cu", a=(105.0, 105.0), b=(115.0, 105.0),
                           width_mm=0.4, length_mm=10.0)],
                 vias=[Via(net="+5V", x=110.0, y=105.0, drill_mm=0.3, size_mm=0.6)],
                 outline=(100.0, 130.0, 100.0, 125.0)), 0


class MakerTests(unittest.TestCase):
    def test_faltan_huellas_de_integrados_no_sigue_y_dice_cuales(self):
        ed = FakePcbEditor(missing=[
            {"ref": "R1", "lib": "Device:R", "value": "10k", "pins": 2},
            {"ref": "U1", "lib": "MCU_ST_STM32F4:STM32F405RGTx", "value": "STM32F405", "pins": 64},
        ])
        maker = Maker(ed.link, pause=0)
        with mock.patch("kicad_ai.pcb.maker.orders.route", side_effect=_fake_route) as m_route, \
                mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc) as m_drc, \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            out = maker.make()
        self.assertEqual([m["ref"] for m in out["faltan_huellas"]], ["U1"])
        self.assertIn("next", out)
        self.assertNotIn("apply", ed.ops())
        self.assertIn("finish", ed.ops())
        self.assertEqual(ed.orders[-1]["op"], "finish")
        m_route.assert_not_called()
        m_drc.assert_not_called()

    def test_sin_elegir_las_piezas_no_empieza_la_placa(self):
        ed = FakePcbEditor()
        ed.schematic.append({"ref": "C1", "lib": "Device:C", "value": "100nF", "nets": ["A", "B"], "footprint": "", "fields": {}})
        out = Maker(ed.link, pause=0).make()
        self.assertEqual(out["sin_comprar"], ["C1"])
        self.assertIn("pcb_shop", out["next"])
        self.assertNotIn("sync", ed.ops())

    def test_undo_por_etapas_cuenta_bien_los_pasos(self):
        ed = FakePcbEditor(
            parts=[
                {"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 108.0, "y": 108.0},
                {"ref": "R2", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 122.0, "y": 108.0},
            ],
            outline=(100.0, 100.0, 130.0, 125.0),
            missing=[{"ref": "C1", "lib": "Device:C", "value": "100nF", "pins": 2}],
        )
        maker = Maker(ed.link, pause=0)
        with mock.patch("kicad_ai.pcb.maker.orders.route", side_effect=_fake_route), \
                mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            maker.make()

        por_etapa = dict(maker.steps)
        esperado_rutear = por_etapa["rutear"] + por_etapa["acabar"]
        self.assertGreater(por_etapa["piezas"], 0)
        self.assertGreater(por_etapa["rutear"], 0)
        self.assertGreater(por_etapa["acabar"], 0)

        self.assertEqual(maker.undo("rutear"), esperado_rutear)
        undo_orders = [o for o in ed.orders if o["op"] == "undo"]
        self.assertEqual(undo_orders[-1]["steps"], esperado_rutear)
        # Si se pide deshacer una etapa que ya no está, no debe borrar las anteriores.
        antes = list(maker.steps)
        self.assertEqual(maker.undo("rutear"), 0)
        self.assertEqual(maker.steps, antes)

        restante = sum(n for _k, n in maker.steps)
        self.assertEqual(maker.undo(), restante)
        self.assertEqual(maker.steps, [])

    def test_ya_colocado_dentro_del_contorno_no_se_mueve_salvo_again(self):
        parts = [
            {"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 108.0, "y": 110.0},
            {"ref": "R2", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 122.0, "y": 110.0},
            {"ref": "R3", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 50.0, "y": 50.0},
        ]
        outline = (100.0, 100.0, 130.0, 125.0)
        ed = FakePcbEditor(parts=parts, outline=outline)
        maker = Maker(ed.link, pause=0)
        with mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            maker.make(stages=("colocar",), again=False)
        self.assertEqual(ed.moved_ids(), ["id-R3"])
        self.assertEqual((ed.parts["R1"]["x"], ed.parts["R1"]["y"]), (108.0, 110.0))
        self.assertEqual((ed.parts["R2"]["x"], ed.parts["R2"]["y"]), (122.0, 110.0))

        ed2 = FakePcbEditor(parts=parts, outline=outline)
        maker2 = Maker(ed2.link, pause=0)
        with mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            maker2.make(stages=("colocar",), again=True)
        self.assertEqual(set(ed2.moved_ids()), {"id-R1", "id-R2", "id-R3"})

    def test_pieza_bloqueada_no_se_mueve(self):
        parts = [
            {"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric",
             "x": 108.0, "y": 110.0, "locked": True},
            {"ref": "R2", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 122.0, "y": 110.0},
        ]
        ed = FakePcbEditor(parts=parts, outline=(100.0, 100.0, 130.0, 125.0))
        maker = Maker(ed.link, pause=0)
        with self.assertRaisesRegex(EditorError, "bloqueada"):
            maker.move([{"ref": "R1", "x": 115.0, "y": 115.0}])
        self.assertNotIn("apply", ed.ops())

        with mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            maker.make(stages=("colocar",), again=True)
        self.assertEqual(ed.moved_ids(), ["id-R2"])
        self.assertEqual((ed.parts["R1"]["x"], ed.parts["R1"]["y"]), (108.0, 110.0))

    def test_finish_se_manda_siempre_aunque_algo_falle(self):
        ed = FakePcbEditor(
            parts=[{"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 50.0, "y": 50.0}],
            outline=(100.0, 100.0, 130.0, 125.0),
        )
        ed.fail_on_apply = "fallo simulado"
        maker = Maker(ed.link, pause=0)
        with self.assertRaises(EditorError):
            maker.make(stages=("colocar",))
        self.assertEqual(ed.orders[-1]["op"], "finish")

        ed.orders.clear()
        with self.assertRaises(EditorError):
            maker.move([{"ref": "R1", "x": 110.0, "y": 110.0}])
        self.assertEqual(ed.orders[-1]["op"], "finish")

    def test_look_dice_lo_que_falta_por_colocar(self):
        ed = FakePcbEditor(
            parts=[
                {"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 110.0, "y": 110.0},
                {"ref": "R2", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 110.2, "y": 110.0},
                {"ref": "R3", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 122.0, "y": 112.0},
                {"ref": "R4", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 40.0, "y": 40.0},
            ],
            outline=(100.0, 100.0, 130.0, 125.0),
        )
        info = Maker(ed.link, pause=0).look()
        self.assertEqual(info["sin_colocar"], ["R1", "R2", "R4"])
        self.assertEqual(info["piezas"], 4)
        self.assertEqual(info["placa_mm"], [30.0, 25.0])

    def test_tools_pcb_valida_size_y_delega_en_maker(self):
        ed = FakePcbEditor(
            parts=[{"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 110.0, "y": 110.0}],
            outline=(100.0, 100.0, 130.0, 125.0),
        )
        tools = {}
        register_pcb_tools(lambda name, *_a: lambda f: tools.setdefault(name, f), ed.link)
        with self.assertRaises(ValueError):
            tools["pcb_make"]({"size": [3, 10]})
        with mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            res = tools["pcb_make"]({"stages": ["colocar"]})
        self.assertIn("errores", res)
        self.assertEqual(tools["pcb_look"]({})["sin_colocar"], [])
        self.assertEqual(tools["pcb_move"]({"moves": [{"ref": "R1", "x": 115.0, "y": 112.0}]})["movidas"], ["R1"])
        self.assertEqual(tools["pcb_undo"]({})["undone"], 1)

    def test_acabar_solo_sin_rutear_ejecuta_finish(self):
        ed = FakePcbEditor(
            parts=[{"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 110.0, "y": 110.0}],
            outline=(100.0, 100.0, 130.0, 125.0),
        )
        maker = Maker(ed.link, pause=0)
        with mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            maker.make(stages=("acabar",))
        self.assertTrue(any(o.get("fill") for o in ed.orders if o["op"] == "apply"))

    def test_colocar_sin_rutear_no_borra_cobre(self):
        ed = FakePcbEditor(
            parts=[{"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 50.0, "y": 50.0}],
            outline=(100.0, 100.0, 130.0, 125.0),
        )
        maker = Maker(ed.link, pause=0)
        with mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            maker.make(stages=("colocar",))
        for o in ed.orders:
            if o["op"] == "apply":
                self.assertNotIn("copper", o.get("clear") or [])
                self.assertNotIn("zones", o.get("clear") or [])

    def test_make_conserva_steps_y_undo_parcial(self):
        ed = FakePcbEditor(
            parts=[{"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 50.0, "y": 50.0}],
            outline=(100.0, 100.0, 130.0, 125.0),
        )
        maker = Maker(ed.link, pause=0)
        with mock.patch("kicad_ai.pcb.maker.orders.route", side_effect=_fake_route), \
                mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            maker.make(stages=("colocar",))
            n_colocar = sum(n for k, n in maker.steps if k == "colocar")
            maker.make(stages=("rutear",))
        self.assertGreater(n_colocar, 0)
        self.assertTrue(any(k == "colocar" for k, _ in maker.steps))
        self.assertTrue(any(k == "rutear" for k, _ in maker.steps))

        orig_do = ed.do

        def partial_undo(o):
            if o["op"] == "undo":
                return {"ok": True, "undone": 1}
            return orig_do(o)

        with mock.patch.object(ed, "do", side_effect=partial_undo):
            antes = sum(n for _k, n in maker.steps)
            self.assertEqual(maker.undo(), 1)
            self.assertEqual(sum(n for _k, n in maker.steps), antes - 1)

    def test_finish_sin_contorno_falla_con_editor_error(self):
        ed = FakePcbEditor(
            parts=[{"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 110.0, "y": 110.0}],
            outline=None,
        )
        maker = Maker(ed.link, pause=0)
        with self.assertRaisesRegex(EditorError, "contorno"):
            maker.make(stages=("acabar",))

    def test_contorno_en_L_y_piled_no_falso_positivo(self):
        from kicad_ai.pcb.maker import _piled
        from kicad_ai.pcb.model import Layout
        from pcb_boards import chip, layout_of, smd_2pin

        pcb_l = (
            '(kicad_pcb (version 20240108)\n'
            '  (gr_line (start 0 0) (end 20 0) (layer "Edge.Cuts"))\n'
            '  (gr_line (start 20 0) (end 20 10) (layer "Edge.Cuts"))\n'
            '  (gr_line (start 20 10) (end 10 10) (layer "Edge.Cuts"))\n'
            '  (gr_line (start 10 10) (end 10 20) (layer "Edge.Cuts"))\n'
            '  (gr_line (start 10 20) (end 0 20) (layer "Edge.Cuts"))\n'
            '  (gr_line (start 0 20) (end 0 0) (layer "Edge.Cuts"))\n'
            ')\n'
        )
        lay = Layout.read(pcb_l)
        self.assertTrue(lay.contains(5.0, 5.0))
        self.assertFalse(lay.contains(16.0, 16.0))

        u1 = chip("U1", "MCU", ["A", "B", "C", "D", "E", "F"], x=10.0, y=10.0)
        c1 = smd_2pin("C1", "100nF", "A", "B", x=15.5, y=10.0)
        self.assertEqual(_piled(layout_of(u1, c1)), set())

    def test_place_con_stay_sin_contorno_respeta_size(self):
        ed = FakePcbEditor(
            parts=[
                {"ref": "U1", "value": "MCU", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 100.0, "y": 100.0, "locked": True},
                {"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 50.0, "y": 50.0},
            ],
            outline=None,
        )
        maker = Maker(ed.link, pause=0)
        with mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            maker.make(stages=("colocar",), size=[20.0, 16.0])
        edge_order = next(o for o in ed.orders if o["op"] == "apply" and "edge" in o)
        xs = [pt[0] for s in edge_order["edge"] for pt in (s["a"], s["b"])]
        ys = [pt[1] for s in edge_order["edge"] for pt in (s["a"], s["b"])]
        self.assertAlmostEqual(max(xs) - min(xs), 20.0, places=3)
        self.assertAlmostEqual(max(ys) - min(ys), 16.0, places=3)

    def test_tools_rechaza_amps_y_moves_invalidos(self):
        ed = FakePcbEditor()
        tools = {}
        register_pcb_tools(lambda name, *_a: lambda f: tools.setdefault(name, f), ed.link)
        with self.assertRaises(ValueError):
            tools["pcb_make"]({"amps": {"+5V": -1.0}})
        with self.assertRaises(ValueError):
            tools["pcb_make"]({"amps": {"+5V": float("nan")}})
        with self.assertRaises(ValueError):
            tools["pcb_move"]({"moves": [{"ref": "R1", "x": float("inf"), "y": 10.0}]})

    def test_keep_design_tolera_kicad_pro_corrupto(self):
        import tempfile
        from kicad_ai.pcb.maker import _keep_design

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.kicad_pro"
            p.write_text("{corrupto", encoding="utf-8")
            _keep_design(p, {"rules": {"min_clearance": 0.2}, "classes": [], "patterns": []})
            self.assertIn("min_clearance", p.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
