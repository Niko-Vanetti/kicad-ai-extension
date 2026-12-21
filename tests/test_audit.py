"""Pruebas de la auditoría: cada comprobación se prueba con una placa que falla y
otra que cumple, para que un «Cumple» signifique algo."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_ai import audit, calculators  # noqa: E402
from kicad_ai.fab import gerbers  # noqa: E402
from kicad_ai.fab.profile import FabOptions, load_fab  # noqa: E402
from kicad_ai.problems import board_problems  # noqa: E402
from kicad_ai.sim.board import Board  # noqa: E402

STACK4 = '''(setup (stackup
  (layer "F.Cu" (type "copper") (thickness 0.035)) (layer "d1" (type "prepreg") (thickness 0.2))
  (layer "In1.Cu" (type "copper") (thickness 0.0175)) (layer "d2" (type "core") (thickness 1.1))
  (layer "In2.Cu" (type "copper") (thickness 0.0175)) (layer "d3" (type "prepreg") (thickness 0.2))
  (layer "B.Cu" (type "copper") (thickness 0.035))))'''
LAYERS4 = '(layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (2 "B.Cu" signal))'
EDGE = '(gr_rect (start 0 0) (end 60 40) (layer "Edge.Cuts"))'


def pad(num, x, y, net, fn="", pt="", size="0.5 0.5", kind="smd", layers='"F.Cu" "F.Mask"', drill=""):
    return (f'(pad "{num}" {kind} rect (at {x} {y}) (size {size}) {drill} (layers {layers}) '
            f'(net "{net}") (pinfunction "{fn}") (pintype "{pt}"))')


def fp(ref, value, x, y, pads, lib="Package:X", extra=""):
    return (f'(footprint "{lib}" (layer "F.Cu") (at {x} {y}) (property "Reference" "{ref}" (at 0 0) '
            f'(layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15)))) '
            f'(property "Value" "{value}") {extra} {" ".join(pads)})')


def seg(net, x1, y1, x2, y2, layer="F.Cu", w=0.2):
    return f'(segment (start {x1} {y1}) (end {x2} {y2}) (width {w}) (layer "{layer}") (net "{net}"))'


def via(net, x, y, size=0.5, drill=0.3):
    return f'(via (at {x} {y}) (size {size}) (drill {drill}) (layers "F.Cu" "B.Cu") (net "{net}"))'


def plane(net, layer, *box):
    x0, y0, x1, y1 = box or (0, 0, 60, 40)
    pts = f'(pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))'
    return (f'(zone (net "{net}") (layer "{layer}") (polygon {pts}) '
            f'(filled_polygon (layer "{layer}") {pts}))')


def board(*items, head=LAYERS4 + STACK4, edge=EDGE) -> Board:
    return Board.from_pcb_text(f'(kicad_pcb (version 20250926) (general (thickness 1.6)) {head} '
                               f'{" ".join(items)} {edge})')


def run(b, **kw):
    return {c["id"]: c for c in audit.audit_board(b, **kw)["checks"]}


def cap(ref, x, y, net="+3V3", lib="Capacitor_SMD:C_0402_1005Metric", value="100nF"):
    return fp(ref, value, x, y, [pad(1, -0.5, 0, net), pad(2, 0.5, 0, "GND")], lib)


def res(ref, value, x, y, a, b):
    return fp(ref, value, x, y, [pad(1, -0.5, 0, a), pad(2, 0.5, 0, b)], "Resistor_SMD:R_0402")


class TrackTests(unittest.TestCase):
    def test_turns(self):
        good = run(board(seg("A", 5, 5, 10, 5), seg("A", 10, 5, 15, 10)))
        self.assertEqual([good[k]["status"] for k in ("angulo_agudo", "giro_90", "rejilla_45")],
                         ["ok"] * 3)
        right = run(board(seg("A", 5, 5, 10, 5), seg("A", 10, 5, 10, 10)))
        self.assertEqual((right["giro_90"]["status"], right["angulo_agudo"]["status"]), ("aviso", "ok"))
        self.assertEqual(right["giro_90"]["kind"], "estilo")
        acute = run(board(seg("A", 5, 5, 10, 5), seg("A", 10, 5, 5, 10)))
        self.assertEqual(acute["angulo_agudo"]["total"], 1)
        odd = run(board(seg("A", 5, 5, 10, 7)))
        self.assertEqual(odd["rejilla_45"]["total"], 1)

    def test_turn_inside_via_or_tee_is_fine(self):
        out = run(board(seg("A", 5, 5, 10, 5), seg("A", 10, 5, 10, 10), via("A", 10, 5),
                        seg("B", 20, 5, 25, 5), seg("B", 25, 5, 30, 5), seg("B", 25, 5, 25, 10)))
        self.assertEqual(out["giro_90"]["status"], "ok")

    def test_via_ring_uses_the_via_rule_not_the_pth_one(self):
        self.assertEqual(run(board(via("A", 5, 5, 0.5, 0.3)))["anillo_min"]["status"], "ok")
        self.assertEqual(run(board(via("A", 5, 5, 0.38, 0.3)))["anillo_min"]["status"], "falla")
        pth = lambda s: fp("J1", "x", 5, 5, [pad(1, 0, 0, "A", size=f"{s} {s}", kind="thru_hole",
                                                 layers='"*.Cu"', drill="(drill 1)")])
        self.assertEqual(run(board(pth(1.2)))["anillo_min"]["status"], "falla")
        self.assertEqual(run(board(pth(1.7)))["anillo_min"]["status"], "ok")

    def test_fab_rules_separate_vias_from_pads(self):
        for layers, pth in ((2, 0.18), (4, 0.15)):
            r = load_fab().rules(FabOptions(layers=layers))
            self.assertEqual((r["via_annular"], r["annular_ring"]), (0.05, pth))

    def test_return_plane(self):
        clk = seg("SPI_SCK", 5, 10, 50, 10)
        self.assertEqual(run(board(clk, plane("GND", "In1.Cu")))["plano_retorno"]["status"], "ok")
        split = run(board(clk, plane("GND", "In1.Cu", 0, 0, 20, 40), plane("GND", "In1.Cu", 25, 0, 60, 40)))
        self.assertEqual(split["plano_retorno"]["status"], "aviso")
        self.assertIn("5.", split["plano_retorno"]["result"])
        # el plano de otra capa que no es vecina no sirve de retorno
        far = run(board(clk, plane("GND", "In2.Cu")))
        self.assertEqual(far["plano_retorno"]["status"], "aviso")
        self.assertEqual(run(board(clk))["plano_retorno"]["status"], "manual")
        self.assertEqual(run(board(seg("LED", 5, 5, 9, 5)))["plano_retorno"]["status"], "no_aplica")

    def test_return_via(self):
        base = [seg("USB_DP", 5, 10, 20, 10), via("USB_DP", 20, 10)]
        self.assertEqual(run(board(*base, via("GND", 21, 10)))["via_retorno"]["status"], "ok")
        self.assertEqual(run(board(*base, via("GND", 25, 10)))["via_retorno"]["status"], "aviso")

    def test_every_matrix_row_is_reported(self):
        from kicad_ai.audit import audit_board
        rows = {c["row"] for c in audit_board(board(seg("A", 5, 5, 20, 5)))["checks"]}
        self.assertEqual(rows, set(range(1, 28)))

    def test_voltage_between_opposite_rails(self):
        near = board(seg("VPOS", 5, 5, 20, 5), seg("VNEG", 5, 5.3, 20, 5.3))     # 0,1 mm
        self.assertEqual(run(near, voltages={"VPOS": 24, "VNEG": -24})["tension"]["status"], "falla")

    def test_voltage_spacing(self):
        near = board(seg("VBAT", 5, 5, 20, 5), seg("SIG", 5, 5.5, 20, 5.5))      # 0,3 mm
        self.assertEqual(run(near, voltages={"VBAT": 42})["tension"]["status"], "ok")
        self.assertEqual(run(near, voltages={"VBAT": 300})["tension"]["status"], "falla")
        self.assertEqual(run(near)["tension"]["status"], "manual")


class PartTests(unittest.TestCase):
    def ic(self, x=20, value="MCU"):
        return fp("U1", value, x, 20, [pad(1, 0, 0, "+3V3", "VDD", "power_in")])

    def test_decoupling(self):
        self.assertEqual(run(board(self.ic(), cap("C1", 22, 20)))["desacoplo"]["status"], "ok")
        far = run(board(self.ic(), cap("C1", 40, 20)))["desacoplo"]
        self.assertEqual(far["status"], "aviso")
        self.assertIn("C1", far["result"])
        self.assertIn("no tiene condensador", run(board(self.ic()))["desacoplo"]["result"])
        # el pin VP de un array ESD no cuenta
        self.assertEqual(run(board(self.ic(value="USBLC6-2SC6")))["desacoplo"]["status"], "no_aplica")

    def test_usb_c(self):
        def usb(n1, n2, *parts):
            j = fp("J1", "USB-C", 5, 20, [pad("A5", 0, 0, n1, "CC1"), pad("B5", 1, 0, n2, "CC2")])
            return run(board(j, *parts))["usb_c"]["status"]
        r1, r2 = res("R1", "5.1k", 10, 20, "CC1", "GND"), res("R2", "5k1", 10, 22, "CC2", "GND")
        self.assertEqual(usb("CC1", "CC2", r1, r2), "ok")
        self.assertEqual(usb("CC1", "CC2", r1), "falla")
        self.assertEqual(usb("CC1", "CC1", r1), "falla")
        self.assertEqual(usb("CC1", "CC2", res("R1", "56k", 10, 20, "CC1", "GND"), r2), "falla")
        pd = fp("U5", "FUSB302", 12, 20, [pad(1, 0, 0, "CC1"), pad(2, 1, 0, "CC2")])
        self.assertEqual(usb("CC1", "CC2", pd), "manual")

    def test_i2c(self):
        dev = fp("U1", "IMU", 20, 20, [pad(1, 0, 0, "I2C_SDA", "SDA")])
        one = res("R1", "4.7k", 10, 20, "I2C_SDA", "+3V3")
        self.assertEqual(run(board(dev, one))["i2c"]["status"], "ok")
        self.assertIn("sin pull-up", run(board(dev))["i2c"]["result"])
        many = [res(f"R{i}", "2.2k", 10, 20 + i, "I2C_SDA", "+3V3") for i in range(1, 4)]
        self.assertIn("733", run(board(dev, *many))["i2c"]["result"])

    def test_esp_enable(self):
        mcu = fp("U1", "ESP32-S3", 20, 20, [pad(1, 0, 0, "EN", "CHIP_PU")])
        r = res("R1", "10k", 10, 20, "EN", "+3V3")
        self.assertEqual(run(board(mcu, r, cap("C1", 10, 22, "EN", value="1uF")))["esp_en"]["status"],
                         "ok")
        self.assertEqual(run(board(mcu, r, cap("C1", 10, 22, "EN")))["esp_en"]["status"], "aviso")

    def test_flex_uses_real_outline(self):
        big = lambda x, y: cap("C1", x, y, lib="Capacitor_SMD:C_1206_3216Metric")
        self.assertEqual(run(board(big(30, 20)))["flexion"]["status"], "ok")
        self.assertEqual(run(board(big(3, 20)))["flexion"]["status"], "aviso")
        round_edge = '(gr_circle (center 20 20) (end 40 20) (layer "Edge.Cuts"))'
        # dentro del rectángulo que envuelve al círculo, pero a 1,6 mm de su borde
        self.assertEqual(run(board(big(33, 33), edge=round_edge))["flexion"]["status"], "aviso")

    def test_exposed_pad(self):
        pads = [pad(i, i, 4, f"N{i}") for i in range(1, 7)] + [pad(9, 3, 0, "GND", size="3 3")]
        few = run(board(fp("U1", "DRV", 20, 20, pads)))
        self.assertEqual((few["ep_vias"]["status"], few["ep_mascara"]["status"]), ("aviso", "ok"))
        vias = [via("GND", 22.5 + dx, 19.5 + dy) for dx in (0, 1) for dy in (0, 1)]
        self.assertEqual(run(board(fp("U1", "DRV", 20, 20, pads), *vias))["ep_vias"]["status"], "ok")
        closed = pads[:-1] + [pad(9, 3, 0, "GND", size="3 3", layers='"F.Cu"')]
        self.assertEqual(run(board(fp("U1", "DRV", 20, 20, closed)))["ep_mascara"]["status"], "falla")


class ReportTests(unittest.TestCase):
    def test_never_claims_release(self):
        rep = audit.audit_board(board(seg("A", 5, 5, 10, 5)))
        self.assertIn("No liberar", rep["verdict"])
        rows = {c["row"] for c in rep["checks"]}
        self.assertTrue({1, 2, 3, 6, 8, 22, 23} <= rows)
        self.assertIn("| Fila |", audit.to_markdown({**rep, "source": "x.kicad_pcb"}))

    def test_kicad_cli_results_and_project_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "p.kicad_pcb"
            pcb.write_text("(kicad_pcb)", encoding="utf-8")
            (Path(tmp) / "p.kicad_sch").write_text("(kicad_sch)", encoding="utf-8")
            seen = []

            def runner(cmd):
                seen.append(cmd)
                Path(cmd[cmd.index("-o") + 1]).write_text(
                    '{"violations": [{"type": "clearance", "severity": "error"},'
                    '{"type": "x", "severity": "error", "excluded": true}],'
                    '"schematic_parity": [{"type": "p", "severity": "warning"}]}'
                    if "drc" in cmd else '{"sheets": [{"violations": []}]}', encoding="utf-8")
                return SimpleNamespace(returncode=0, stderr="")

            erc, drc = audit.check_kicad(str(pcb), runner, "kicad-cli")
            self.assertEqual((erc.status, drc.status), ("ok", "falla"))
            self.assertIn("1 errores y 1 advertencias", drc.result)
            self.assertIn("1 excluidas", drc.result)
            self.assertTrue(all(str(pcb) not in c for c in seen))
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()),
                             ["p.kicad_pcb", "p.kicad_sch"])

    def test_panel_gets_one_problem_per_check(self):
        b = board(fp("U1", "x", 30, 30, [pad(1, 0, 0, "A")]),
                  *[via("A", 5 + i, 5, 0.38, 0.3) for i in range(20)])
        out = board_problems(b, checks=["auditoria"])["problems"]
        rings = [p for p in out if p["id"] == "audit-anillo_min"]
        self.assertEqual((len(rings), rings[0]["category"]), (1, "error"))
        self.assertIn("20 en total", rings[0]["detail"])

    def test_mechanical_contract(self):
        hole = lambda ref, x, y: fp(ref, "M3", x, y, [
            f'(pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu"))'],
            "MountingHole:MountingHole_3.2mm_M3")
        c = audit.mechanical_contract(board(hole("H1", 5, 5), hole("H2", 55, 5), hole("H3", 5, 35)))
        self.assertEqual(c["size_mm"], [60, 40])
        self.assertEqual({p["ref"] for p in c["check_points"]}, {"H1", "H2", "H3"})
        self.assertEqual(len(c["holes"]), 3)


class CalculatorTests(unittest.TestCase):
    def test_published_values(self):
        self.assertEqual(calculators.ipc2221_spacing(42, "B2")["spacing_mm"], 0.6)
        self.assertEqual(calculators.ipc2221_spacing(42, "B4")["spacing_mm"], 0.13)
        self.assertEqual(calculators.ipc2221_spacing(600, "B1")["spacing_mm"], 0.5)
        self.assertIn("warning", calculators.ipc2221_spacing(230))
        i2c = calculators.i2c_pullup(3.3, 200)
        self.assertEqual((i2c["r_min_ohm"], i2c["r_max_ohm"]), (967, 1770))
        # ejemplo I de la guía de Bayer: 19 mm, 3,28 mm, 2,4 mm -> 2 %
        snap = calculators.snap_fit(19, 3.28, 2.4, 4, tapered=True)
        self.assertAlmostEqual(snap["strain_pct"], 2.0, delta=0.02)
        self.assertLess(calculators.critical_length(1)["caution_mm"],
                        calculators.critical_length(1)["limit_mm"])

    def test_kicad_cli_in_user_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            for v in ("9.0", "10.0"):
                exe = Path(tmp) / "Programs" / "KiCad" / v / "bin" / "kicad-cli.exe"
                exe.parent.mkdir(parents=True)
                exe.write_bytes(b"")
            env = {"LOCALAPPDATA": tmp, "ProgramFiles": str(Path(tmp) / "no")}
            with mock.patch.dict(os.environ, env), mock.patch.object(
                    gerbers.shutil, "which", return_value=None), mock.patch.object(
                    gerbers.platform, "system", return_value="Windows"):
                os.environ.pop("KICAD_CLI", None)
                self.assertIn(os.path.join("KiCad", "10.0"), gerbers.find_kicad_cli())
            from firmware.toolchain import find_installed_kicad_cli
            self.assertIn("10.0", find_installed_kicad_cli(env))


if __name__ == "__main__":
    unittest.main()
