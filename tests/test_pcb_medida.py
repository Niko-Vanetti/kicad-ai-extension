"""El tamaño de una placa nueva lo decide la persona, y varias placas en un archivo se avisan."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.pcb.maker import several  # noqa: E402
from kicad_ai.pcb.model import Layout  # noqa: E402
from kicad_ai.pcb.tools import register_pcb_tools  # noqa: E402
from test_pcb_maker import FakePcbEditor, _fake_drc, _fp_sexpr  # noqa: E402


def _tools(outline, monkeypatch):
    monkeypatch.setattr("kicad_ai.fab.gerbers.run_drc", _fake_drc)
    monkeypatch.setattr("kicad_ai.pcb.maker.picture_of", lambda *a: None)
    ed = FakePcbEditor([{"ref": "R1", "value": "10k", "lib": "Resistor_SMD:R_0603_1608Metric", "x": 110.0, "y": 110.0}], outline=outline)
    tools = {}
    register_pcb_tools(lambda name, *_a: lambda f: tools.setdefault(name, f), ed.link)
    return ed, tools["pcb_make"]


def test_a_new_board_waits_for_its_size(monkeypatch):
    ed, make = _tools(None, monkeypatch)
    out = make({"stages": ["colocar"], "unshopped": True})
    assert out["falta_medida"] and "Menor tamaño posible" in out["next"]
    assert ed.outline is None and not ed.moved_ids()
    assert "falta_medida" not in make({"stages": ["colocar"], "smallest": True})
    assert ed.outline


def test_a_given_size_or_an_outline_is_enough(monkeypatch):
    ed, make = _tools(None, monkeypatch)
    assert "falta_medida" not in make({"stages": ["colocar"], "size": [30, 20]})
    ed, make = _tools((100, 100, 130, 125), monkeypatch)
    assert "falta_medida" not in make({"stages": ["colocar"]})


def _layout(*boxes):
    edges = "".join(f'(gr_rect (start {a} {b}) (end {c} {d}) (layer "Edge.Cuts") (stroke (width 0.1)))' for a, b, c, d in boxes)
    parts = _fp_sexpr("R1", "1k", "L:R", 10, 10) + _fp_sexpr("R2", "1k", "L:R", 60, 10)
    return Layout.read(f"(kicad_pcb (version 20240108) {edges}{parts})")


def test_two_outlines_are_two_boards_and_a_cutout_is_not():
    assert several(_layout((0, 0, 40, 30))) == {}
    assert several(_layout((0, 0, 80, 30), (5, 15, 20, 25))) == {}          # un recorte
    told = several(_layout((0, 0, 40, 30), (50, 0, 80, 30)))["varias_placas"]
    assert [b["piezas"] for b in told] == [["R1"], ["R2"]]
