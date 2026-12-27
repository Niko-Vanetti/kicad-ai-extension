"""Tamaño pedido, contornos que no son un rectángulo, piezas que se quedan y piezas nuevas en una placa ya hecha."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.pcb import orders  # noqa: E402
from kicad_ai.pcb.maker import Maker, _piled  # noqa: E402
from kicad_ai.pcb.model import Layout, Track, poly_edge_dist, turn, turn_box  # noqa: E402
from kicad_ai.pcb.place import Plan, plan_board, slot_in, ties_of, trodden  # noqa: E402
from kicad_ai.pcb.silk import labels, old_names, text_box  # noqa: E402
from kicad_ai.sim.board import Board, Seg  # noqa: E402
from pcb_boards import chip, connector, layout_of, mounting_hole, pad, smd_2pin  # noqa: E402
from test_pcb_maker import FakePcbEditor, _fake_drc  # noqa: E402

PLUG = "TerminalBlock:TerminalBlock_1x02_Horizontal"


def _edges(*loops) -> str:
    return "".join(f'(gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (layer "Edge.Cuts"))\n'
                   for loop in loops for a, b in zip(loop, loop[1:] + loop[:1]))


ELE = [(100, 100), (150, 100), (150, 120), (120, 120), (120, 150), (100, 150)]


def _on(layout: Layout, *loops) -> Layout:
    return Layout(layout.parts, Layout.read(f"(kicad_pcb {_edges(*loops)})").tree)


def _box(p, at):
    b = turn_box(p.court, at[2])
    return b[0] + at[0], b[1] + at[1], b[2] + at[0], b[3] + at[1]


def _cross(a, b) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 1e-3 and min(a[3], b[3]) - max(a[1], b[1]) > 1e-3


def _track(net, a, b, layer="F.Cu", ident="t1", locked=False) -> Track:
    return Track(ident, net, a, b, 0.125, layer, locked)


class TamanoTests(unittest.TestCase):
    def assertLibre(self, layout, at, voids=()):
        boxes = {r: _box(p, at.get(r, (p.x, p.y, p.rot))) for r, p in layout.parts.items()}
        refs = sorted(boxes)
        for i, a in enumerate(refs):
            for v in voids if a in at and not layout.parts[a].mouth else ():
                self.assertFalse(_cross(boxes[a], v), (a, v))
            for b in refs[:i]:
                self.assertFalse(_cross(boxes[a], boxes[b]), (a, b))

    def _largo(self):
        """Un solo bloque que, montado aparte, sale casi cuadrado."""
        nets = [f"S{k}" for k in range(8)]
        return layout_of(chip("U1", "MCU", nets), *[smd_2pin(f"R{k + 1}", "10k", nets[k % 8], f"N{k}") for k in range(20)])

    def test_un_bloque_que_no_cabe_entero_se_coloca_pieza_a_pieza(self):
        layout = self._largo()
        size = (100.0, 100.0, 160.0, 108.2)
        plan = plan_board(layout, size=size)
        self.assertTrue(plan.clear)
        self.assertLibre(layout, plan.at)
        for r, at in plan.at.items():
            b = _box(layout.parts[r], at)
            self.assertTrue(b[0] >= size[0] and b[1] >= size[1] and b[2] <= size[2] and b[3] <= size[3], (r, b))

    def test_si_no_cabe_dice_en_que_medida_si(self):
        plan = plan_board(self._largo(), size=(100.0, 100.0, 120.0, 108.0), effort=0.3)
        self.assertFalse(plan.clear)
        w, h = plan.need
        self.assertGreaterEqual(w, h)               # tumbada, como la pedida
        self.assertGreater(w * h, 20 * 8)

    def test_en_una_L_nada_cae_en_la_muesca_y_el_conector_va_a_un_borde(self):
        layout = _on(layout_of(chip("U1", "MCU", ["A", "B", "C", "D", "E", "F"]), chip("U2", "MCU", ["C", "D", "G", "H", "I", "J"]),
                               connector("J1", "ENT", ["A", "B"], lib=PLUG), connector("J2", "SAL", ["G", "H"], lib=PLUG),
                               *[smd_2pin(f"R{k}", "10k", "ABCDEFGHIJ"[k], f"N{k}") for k in range(10)]), ELE)
        self.assertEqual(layout.voids(), [(120.0, 120.0, 150.0, 150.0)])
        plan = plan_board(layout, size=layout.outline, effort=0.6)
        self.assertTrue(plan.clear)
        self.assertLibre(layout, plan.at, layout.voids())
        for ref in ("J1", "J2"):
            p, (x, y, rot) = layout.parts[ref], plan.at[ref]
            mx, my = turn(*p.mouth, rot)
            self.assertLess(poly_edge_dist(x + mx * p.lip, y + my * p.lip, ELE), 0.05, ref)

    def test_taladros_en_una_L_no_caen_en_la_muesca(self):
        layout = _on(layout_of(*[mounting_hole(f"H{k}") for k in range(1, 5)]), ELE)
        plan = plan_board(layout, size=layout.outline, effort=0.2)
        self.assertLibre(layout, plan.at, layout.voids())

    def test_un_recorte_no_se_toma_por_contorno_ni_se_tapa(self):
        out, cut = [(100, 100), (130, 100), (130, 120), (100, 120)], [(110, 105), (120, 105), (120, 115), (110, 115)]
        for loops in ((out, cut), (cut, out)):
            layout = _on(layout_of(), *loops)
            self.assertEqual(sorted(layout.edge_polygon()), sorted((float(x), float(y)) for x, y in out))
            self.assertEqual(layout.voids(), [(110.0, 105.0, 120.0, 115.0)])

    def test_las_esquinas_redondeadas_no_son_muescas(self):
        loop = "".join(f'(gr_arc (start {s["a"][0]} {s["a"][1]}) (mid {s["mid"][0]} {s["mid"][1]}) (end {s["b"][0]} {s["b"][1]}) (layer "Edge.Cuts"))'
                       if "mid" in s else _edges([tuple(s["a"]), tuple(s["b"])]).splitlines()[0] for s in orders.edge((0, 0, 40, 30)))
        layout = Layout.read(f"(kicad_pcb {loop})")
        self.assertIsNotNone(layout.edge_polygon())
        self.assertEqual(layout.voids(), [])

    def test_con_el_chip_puesto_sus_condensadores_van_a_su_lado(self):
        u1 = chip("U1", "MCU", ["+3V3", "S1", "S2", "GND", "S3", "S4"], x=112.0, y=112.0)
        layout = layout_of(u1, smd_2pin("C1", "100nF", "+3V3", "GND"), smd_2pin("C2", "10uF", "+3V3", "GND"), smd_2pin("R1", "10k", "S1", "S2"))
        plan = plan_board(layout, keep={"U1"}, size=(100.0, 100.0, 150.0, 140.0), effort=0.6)
        self.assertTrue(plan.clear)
        pin = u1.spot(u1.pads[0])
        for ref in ("C1", "C2"):
            x, y, rot = plan.at[ref]
            dx, dy = turn(-0.8, 0.0, rot)
            self.assertLess(math.dist((x + dx, y + dy), pin), 6.0, ref)

    # ---- piezas nuevas
    def test_condensador_nuevo_va_al_chip_de_su_hoja(self):
        u1 = chip("U1", "A", ["+3V3", "S1", "GND", "S2"], x=110.0, y=110.0, sheet="/radio/")
        u2 = chip("U2", "B", ["+3V3", "S3", "GND", "S4"], x=140.0, y=110.0, sheet="/motor/")
        old = smd_2pin("C1", "100nF", "+3V3", "GND", x=104.0, y=108.0, sheet="/radio/")
        new = smd_2pin("C9", "100nF", "+3V3", "GND", sheet="/radio/")
        plan = slot_in(layout_of(u1, u2, old, new), {"U1", "U2", "C1"}, (100.0, 100.0, 150.0, 120.0), effort=0.6)
        self.assertTrue(plan.clear)
        self.assertLess(math.dist(plan.at["C9"][:2], (110.0, 110.0)), 9.0)

    def test_el_condensador_puesto_es_del_chip_que_tiene_al_lado(self):
        u1 = chip("U1", "A", ["+3V3", "S1", "GND", "S2"], x=110.0, y=110.0)
        u2 = chip("U2", "B", ["+3V3", "S3", "GND", "S4"], x=140.0, y=110.0)
        c1 = smd_2pin("C1", "100nF", "+3V3", "GND", x=134.0, y=109.0)
        ties = ties_of([u1, u2, c1, smd_2pin("C2", "100nF", "+3V3", "GND")], fixed={"U1", "U2", "C1"})
        self.assertEqual({t.a[0]: t.b[0] for t in ties}, {"C1": "U2", "C2": "U1"})

    def test_el_condensador_de_salida_es_de_la_bobina(self):
        u1 = chip("U1", "BUCK", ["VIN", "SW", "FB", "GND"])
        ties = ties_of([u1, smd_2pin("L1", "10uH", "SW", "+3V3"), smd_2pin("C8", "22uF", "+3V3", "GND")])
        self.assertEqual([(t.a[0], t.b) for t in ties], [("C8", ("L1", 1))])

    def test_una_pieza_nueva_evita_pisar_pistas_de_otra_red(self):
        u1 = chip("U1", "A", ["N1", "N2", "N3", "GND"], x=115.0, y=110.0)
        layout = layout_of(u1, smd_2pin("R9", "10k", "N1", "N2"))
        tracks = [_track("X", (100.0, 104.0 + k), (111.0, 104.0 + k), ident=f"t{k}") for k in range(12)]
        plan = slot_in(layout, {"U1"}, (100.0, 100.0, 130.0, 120.0), effort=0.6, tracks=tracks)
        self.assertTrue(plan.clear)
        self.assertEqual(trodden(layout, plan.at, tracks), [])

    def test_trodden_solo_da_las_que_estorban(self):
        layout = layout_of(smd_2pin("R1", "10k", "A", "B"))
        at = {"R1": (10.0, 10.0, 0.0)}
        tracks = [_track("X", (9.2, 0), (9.2, 20), ident="pisa"), _track("A", (9.2, 0), (9.2, 20), ident="suya"),
                  _track("X", (9.2, 0), (9.2, 20), "B.Cu", "otra cara"), _track("X", (0, 10), (5, 10), ident="lejos"),
                  _track("X", (9.2, 0), (9.2, 20), ident="bloqueada", locked=True), _track("X", (10.8, 10), (10.8, 10), "", "vía")]
        self.assertEqual(trodden(layout, at, tracks), ["pisa", "vía"])

    def test_una_abertura_de_pasta_no_es_un_pad(self):
        p = smd_2pin("R1", "10k", "A", "B")
        p.pads = [pad("", "", 0.0, 0.0, 2.0, 2.0)]
        for layers, gone in ((("F.Paste",), []), (("F.Cu", "F.Mask"), ["t1"])):
            p.pads[0].layers = layers
            self.assertEqual(trodden(layout_of(p), {}, [_track("GND", (-5, 0), (5, 0))]), gone)

    def test_los_nombres_de_borne_se_van_con_su_conector(self):
        text = lambda t, x, i: f'(gr_text "{t}" (at {x} 14 0) (layer "F.SilkS") (uuid "{i}"))'
        tree = Layout.read(f'(kicad_pcb {text("A", 9, "suyo")}{text("A", 90, "lejos")}{text("ROVER", 10, "de la persona")})').tree
        j1 = connector("J1", "ENT", ["A", "B"], x=10.0, y=10.0, lib=PLUG)
        self.assertEqual(old_names(Layout({"J1": j1}, tree), ["J1"]), ["suyo"])

    def test_letras_nuevas_no_pisan_las_puestas(self):
        r1, r2 = smd_2pin("R1", "10k", "A", "B", x=110.0, y=110.0), smd_2pin("R2", "10k", "A", "B", x=110.0, y=107.0)
        r1.texts = [{"what": "Reference", "text": "R1", "x": 0.0, "y": -1.4, "size": 0.8, "rot": 0.0, "layer": "F.SilkS", "hidden": False}]
        layout = layout_of(r1, r2)
        refs, _ = labels(layout, {r: (p.x, p.y, p.rot) for r, p in layout.parts.items()}, (100.0, 100.0, 120.0, 120.0), only={"R2"})
        self.assertEqual([r["ref"] for r in refs], ["R2"])
        got = text_box("R2", refs[0]["size"], refs[0]["x"], refs[0]["y"], refs[0]["rot"])
        self.assertFalse(_cross(got, text_box("R1", 0.8, 110.0, 108.6, 0.0)))

    def test_quince_nuevas_caben_sin_tocar_nada(self):
        u1 = chip("U1", "A", [f"N{k}" for k in range(8)], x=120.0, y=115.0)
        layout = layout_of(u1, *[smd_2pin(f"R{k}", "10k", f"N{k % 8}", f"M{k}") for k in range(15)])
        size = (100.0, 100.0, 140.0, 130.0)
        plan = slot_in(layout, {"U1"}, size, effort=0.3)
        self.assertTrue(plan.clear)
        self.assertEqual(len(plan.at), 15)
        self.assertLibre(layout, plan.at)

    def test_taladro_nuevo_va_a_la_esquina_que_falta(self):
        had = [mounting_hole("H1", 103.0, 103.0), mounting_hole("H2", 147.0, 103.0), mounting_hole("H3", 103.0, 137.0)]
        plan = slot_in(layout_of(*had, mounting_hole("H4")), {"H1", "H2", "H3"}, (100.0, 100.0, 150.0, 140.0), effort=0.2)
        self.assertTrue(plan.clear)
        self.assertLess(math.dist(plan.at["H4"][:2], (147.0, 137.0)), 1.0)

    def test_condensador_dentro_de_un_zocalo_no_esta_amontonado(self):
        socket = chip("U1", "DIP", ["A", "B", "C", "D", "E", "F", "G", "H"], x=110.0, y=110.0)
        self.assertEqual(_piled(layout_of(socket, smd_2pin("C1", "100nF", "A", "B", x=110.0, y=111.0))), set())
        self.assertEqual(_piled(layout_of(socket, smd_2pin("C1", "100nF", "A", "B", x=110.0, y=110.0))), {"U1", "C1"})


class PlacaHechaTests(unittest.TestCase):
    """Maker con el editor falso sobre una placa que ya tiene sus pistas."""

    PARTS = [{"ref": "R1", "value": "10k", "lib": "R", "x": 108.0, "y": 110.0, "nets": ("A", "B")},
             {"ref": "R2", "value": "10k", "lib": "R", "x": 122.0, "y": 110.0, "nets": ("B", "GND")}]
    NEW = {"ref": "R3", "value": "10k", "lib": "R", "x": 115.0, "y": 140.0, "nets": ("B", "GND")}

    def _editor(self, parts, copper=True, edge=None):
        ed = FakePcbEditor(parts=parts, outline=None if edge else (100.0, 100.0, 130.0, 125.0))
        send = ed.do
        extra = (edge or "") + ('(segment (start 108.8 110) (end 121.2 110) (width 0.25) (layer "F.Cu") (net "B") (uuid "s1"))\n' if copper else "")

        def do(o):
            out = send(o)
            if o["op"] == "snapshot":
                path = Path(out["path"])
                path.write_text(path.read_text(encoding="utf-8").replace("(kicad_pcb", "(kicad_pcb " + extra, 1), encoding="utf-8")
            return out

        ed.do = do
        return ed

    def _make(self, ed, **how):
        old = Seg(net="B", layer="F.Cu", a=(108.8, 110.0), b=(121.2, 110.0), width_mm=0.25, length_mm=12.4)
        new = Seg(net="B", layer="F.Cu", a=(121.2, 110.0), b=(121.2, 114.0), width_mm=0.25, length_mm=4.0)
        with mock.patch("kicad_ai.pcb.maker.orders.route", return_value=(Board(segs=[old, new], vias=[], outline=(100, 130, 100, 125)), 0)) as route, \
                mock.patch("kicad_ai.fab.gerbers.run_drc", side_effect=_fake_drc), \
                mock.patch("kicad_ai.pcb.maker.picture_of", return_value=None):
            out = Maker(ed.link, pause=0).make(unshopped=True, **how)
        return out, [o for o in ed.orders if o["op"] == "apply"], route

    def test_al_anadir_una_pieza_se_quedan_las_pistas(self):
        out, sent, route = self._make(self._editor([*self.PARTS, self.NEW]))
        self.assertFalse([o for o in sent if o.get("clear")])
        self.assertTrue(route.call_args.kwargs["keep"])
        tracks = [t for o in sent for t in o.get("tracks") or []]
        self.assertEqual([t["b"] for t in tracks], [[121.2, 114.0]])        # la que ya estaba no se repite
        self.assertEqual({r["id"] for o in sent for r in o.get("refs") or []}, {"id-R3"})
        self.assertIn("pistas", out)

    def test_con_again_o_solo_rutear_se_trazan_todas(self):
        for how in ({"again": True}, {"stages": ("rutear", "acabar")}):
            _out, sent, route = self._make(self._editor(self.PARTS), **how)
            self.assertTrue(any("copper" in (o.get("clear") or []) for o in sent), how)
            self.assertFalse(route.call_args.kwargs["keep"])

    def test_again_sin_size_respeta_el_contorno_de_la_persona(self):
        _out, sent, _ = self._make(self._editor(self.PARTS, edge=_edges(ELE)), again=True, stages=("colocar",))
        self.assertFalse([o for o in sent if "edge" in o or "edge" in (o.get("clear") or [])])

    def test_size_con_again_y_keep_cambia_el_contorno_con_la_pieza_dentro(self):
        ed = self._editor(self.PARTS)
        self._make(ed, again=True, size=[24.0, 14.0], keep=["R2"], stages=("colocar",))
        o = ed.outline
        self.assertEqual((round(o[2] - o[0], 3), round(o[3] - o[1], 3)), (24.0, 14.0))
        self.assertTrue(o[0] <= 122 - 1.45 and 122 + 1.45 <= o[2] and o[1] <= 110 - 0.75 and 110 + 0.75 <= o[3], o)
        self.assertEqual(ed.moved_ids(), ["id-R1"])

    def test_size_sin_again_no_toca_el_contorno_y_lo_dice(self):
        out, sent, _ = self._make(self._editor([*self.PARTS, self.NEW]), size=[60.0, 60.0], stages=("colocar",))
        self.assertIn("again", out["contorno"])
        self.assertFalse([o for o in sent if "edge" in o])

    def test_si_no_cabe_no_mueve_ni_rutea_nada(self):
        ed = self._editor([*self.PARTS, self.NEW])
        out, sent, route = self._make(ed, again=True, size=[5.0, 5.0])
        self.assertIn("no moví nada", out["no_cabe"])
        self.assertIn("Caben en", out["no_cabe"])
        self.assertEqual(sent, [])
        route.assert_not_called()
        self.assertEqual(ed.orders[-1]["op"], "finish")

    def test_un_plano_sin_pistas_no_se_llena_de_pistas(self):
        import tempfile
        zone = '(zone (net "GND") (layer "B.Cu") (polygon (pts (xy 0 0) (xy 9 0) (xy 9 9))))'
        for extra, keep, planes in ((zone, True, True), (zone, False, False),
                                    (zone + '(segment (start 0 0) (end 1 0) (width 0.2) (layer "B.Cu") (net "GND"))', True, False)):
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(orders.engine, "ensure_router", return_value="r"), \
                    mock.patch.object(orders.engine, "find_pcb_python", return_value="p"), \
                    mock.patch.object(orders.engine, "run", return_value=mock.Mock(returncode=0, stdout="", stderr="")) as run:
                board = Path(folder) / "a.kicad_pcb"
                board.write_text(f"(kicad_pcb {extra})", encoding="utf-8")
                orders.route(board, orders.Copper({}, {}, {}), keep=keep)
            self.assertEqual("--zones-as-planes" in run.call_args.args[0], planes)

    def test_en_un_circulo_sin_borde_recto_dice_por_que_no_cabe(self):
        ed = self._editor(self.PARTS, edge='(gr_circle (center 115 110) (end 145 110) (layer "Edge.Cuts"))\n')
        with mock.patch("kicad_ai.pcb.maker.plan_board", return_value=Plan({}, (85, 80, 145, 140), {}, clear=False)):
            out, sent, _ = self._make(ed, again=True)
        self.assertIn("tramo recto", out["no_cabe"])
        self.assertEqual(sent, [])

    def test_rutear_lo_colocado_aparte_pone_el_plano_de_masa(self):
        _out, sent, _ = self._make(self._editor(self.PARTS, copper=False), stages=("rutear",))
        self.assertEqual([z["net"] for o in sent for z in o.get("zones") or []], ["GND"])


if __name__ == "__main__":
    unittest.main()
