"""Placas irregulares: el contorno desde una imagen, un DXF, un 3D o puntos, con su plano y su aprobación."""

from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai import contexto  # noqa: E402
from kicad_ai.pcb import shape  # noqa: E402
from kicad_ai.pcb.maker import Maker  # noqa: E402
from kicad_ai.pcb.outline_tool import register_outline_tool  # noqa: E402
from test_pcb_maker import FakePcbEditor  # noqa: E402


def heart(n=200):
    at = [2 * math.pi * k / n for k in range(n)]
    return [(16 * math.sin(t) ** 3, -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))) for t in at]


def box_mesh(w, d, h, wall):
    """Una caja sin tapa ni fondo: dos paredes de prisma, la de fuera y la del hueco."""
    out = []
    for x0, y0, x1, y1 in ((0, 0, w, d), (wall, wall, w - wall, d - wall)):
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        for a, b in zip(ring, ring[1:] + ring[:1]):
            out += [((*a, 0), (*b, 0), (*b, h)), ((*a, 0), (*b, h), (*a, h))]
    return out


def stl(path, mesh):
    path.write_bytes(b"\0" * 80 + struct.pack("<I", len(mesh)) + b"".join(struct.pack("<12f", 0, 0, 0, *t[0], *t[1], *t[2]) + b"\0\0" for t in mesh))


def test_the_gap_goes_inwards_whatever_the_direction():
    square = [(0, 0), (40, 0), (40, 20), (0, 20)]
    for loop in (square, square[::-1]):
        assert shape.span(shape.inset(loop, 0.5)) == pytest.approx((39, 19))
    with pytest.raises(ValueError, match="menor"):
        shape.inset(square, 11)


def test_a_drawing_with_arcs_bulges_and_loose_lines(tmp_path):
    def dxf(*things):
        rows = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
        for kind, *data in things:
            rows += ["0", kind] + [str(v) for pair in data for v in pair]
        (tmp_path / "a.dxf").write_text("\n".join([*rows, "0", "ENDSEC", "0", "EOF"]), encoding="utf-8")
        return shape.from_dxf(tmp_path / "a.dxf")
    slot = dxf(("LWPOLYLINE", (70, 1), (10, 0), (20, 0), (10, 30), (20, 0), (42, 1), (10, 30), (20, 10), (10, 0), (20, 10), (42, 1)),
               ("CIRCLE", (10, 15), (20, 5), (40, 1.5)))
    assert shape.span(slot[0]) == pytest.approx((40, 10), abs=0.05) and len(slot) == 2       # media luna a cada lado
    line = lambda a, b: ("LINE", (10, a[0]), (20, a[1]), (11, b[0]), (21, b[1]))
    mixed = dxf(line((0, 0), (20, 0)), line((0, 10), (0, 0)), line((20, 10), (0, 10)), ("ARC", (10, 20), (20, 5), (40, 5), (50, 270), (51, 90)))
    assert shape.span(mixed[0]) == pytest.approx((25, 10), abs=0.05)


def test_a_box_is_cut_where_the_board_goes():
    outer, inner = shape.section(box_mesh(60, 40, 20, 2), 8)
    assert shape.span(outer) == pytest.approx((60, 40)) and shape.span(inner) == pytest.approx((56, 36))
    assert len(inner) == 4


@pytest.fixture
def bench(monkeypatch, tmp_path):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "casa"))
    folder = tmp_path / "piezas"
    folder.mkdir()
    contexto.add("p", str(folder), str(folder))
    said = ["hola"]
    editor, tools = FakePcbEditor(), {}
    register_outline_tool(lambda name, *_a: lambda f: tools.setdefault(name, f), Maker(editor.link, pause=0), lambda: "p", lambda: "\n".join(said))
    return folder, editor, tools["pcb_outline"], said


def test_a_picture_waits_for_the_person(bench):
    image = pytest.importorskip("PIL.Image")
    draw = pytest.importorskip("PIL.ImageDraw")
    pytest.importorskip("numpy")
    folder, editor, outline, said = bench
    picture = image.new("RGB", (900, 900), "white")
    draw.Draw(picture).polygon([(450 + x * 22, 430 + y * 22) for x, y in heart()], fill="#C62828")
    picture.save(folder / "corazon.png")
    with pytest.raises(ValueError, match="cuánto mide"):
        outline({"name": "piezas", "file": "corazon.png"})
    plan = outline({"name": "piezas", "file": "corazon.png", "width": 80})
    real = shape.span(heart())
    assert plan["size_mm"] == pytest.approx([80, 80 * real[1] / real[0]], abs=0.6) and plan["_images"]
    assert "ask_person" in plan["next"] and editor.outline is None
    with pytest.raises(ValueError, match="no contestó"):
        outline({"plan": plan["plan"]})
    said.append("sí, así está bien")
    assert outline({"plan": plan["plan"]})["size_mm"] == pytest.approx(plan["size_mm"], abs=0.02)
    assert editor.outline[2] - editor.outline[0] == pytest.approx(80, abs=0.1)


def test_a_box_goes_straight_with_its_gap(bench):
    pytest.importorskip("PIL")
    folder, editor, outline, said = bench
    stl(folder / "caja.stl", box_mesh(60, 40, 20, 2))
    seen = outline({"name": "piezas", "file": "caja.stl"})
    assert seen["heights"] == [0, 20] and seen["sections"][2]["sizes"][1] == [56, 36]
    plan = outline({"name": "piezas", "file": "caja.stl", "z": 8, "pick": 1, "margin": 0.4})
    assert plan["size_mm"] == pytest.approx([55.2, 35.2], abs=0.01) and plan["cutouts"] == 0
    outline({"plan": plan["plan"]})
    assert editor.outline[2] - editor.outline[0] == pytest.approx(55.2, abs=0.01)


def test_an_antenna_reaches_a_curved_edge_and_a_plug_does_not():
    """En un disco de 60 mm: un módulo de 24 mm deja salir su antena; un conector igual de ancho pide borde recto."""
    from kicad_ai.pcb.place import Item, Table
    rows = [(y, 30 - math.sqrt(900 - (y + 0.5 - 30) ** 2)) for y in range(60)]
    voids = [v for y, x in rows for v in ((0, y, x, y + 1), (60 - x, y, 60, y + 1))]

    def edge(**more):
        it = Item("U1", (-12, -8, 12, 8), [], rim=5.0, x=30, y=40, **more)
        return Table([it], {}, frame=(0, 0, 60, 60), voids=voids), it
    table, module = edge(away=[(-12, 5, 12, 8)])
    table._settle(module, None)
    assert table._clash(module) == 0 and 53 < module.y + module.rim < 58
    table, plug = edge()
    table._settle(plug, None)
    assert table._clash(plug) > 0
