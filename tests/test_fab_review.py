"""La comprobación de giro y polaridad contra la biblioteca de la fábrica, y la relectura de los archivos."""

import csv
import zipfile

import pytest

from kicad_ai.fab import assembly, review
from kicad_ai.fab.orient import fit
from kicad_ai.fab.pcbfile import Board, Footprint, Pad
from kicad_ai.fab.profile import load_fab


def pads(*rows):
    return [Pad(num, name, x, y, w, h, 0) for num, name, x, y, w, h in rows]


SOT23 = pads(("1", "G", -0.95, 0.95, 1.4, 0.6), ("2", "S", -0.95, -0.95, 1.4, 0.6), ("3", "D", 0.95, 0, 1.4, 0.6))


def board_with(fp):
    return Board(path="placa.kicad_pcb", footprints=[fp], copper_layers=2, aux_origin=None, thickness=1.6)


def make(pad_list, rotation=0.0, bottom=False, ref="Q1"):
    fp = Footprint(ref=ref, value="x", lib_id="Lib:Pieza", layer="B.Cu" if bottom else "F.Cu",
                   x=10, y=20, rotation=rotation)
    fp.pads, fp.fields = pad_list, {"LCSC": "C20917"}
    return fp


def drawing(pad_list, turn=0, shift=(0.0, 0.0), names=None):
    """La ficha de EasyEDA de esas patillas, giradas `turn` cuartos y corridas. En la ficha, Y va hacia abajo."""
    out = []
    for p in pad_list:
        x, y, w, h = p.x + shift[0], p.y + shift[1], p.w, p.h
        for _ in range(turn):
            x, y, w, h = -y, x, h, w
        out.append({"num": p.num, "shape": "rect", "x": x, "y": -y, "w": w, "h": h, "rot": 0})
    return {"title": "x", "package": "SOT-23", "pads": out, "body": None, "model": None,
            "pins": [{"num": p.num, "name": (names or {}).get(p.num, p.name)} for p in pad_list]}


@pytest.mark.parametrize("turn", [0, 1, 2, 3])
def test_turn_is_found_in_any_quarter(turn):
    got = fit(make(SOT23), drawing(SOT23, turn))
    assert got.state == "ok" and got.turn % 360 == -90 * turn % 360


def test_swapped_pins_are_a_problem():
    got = fit(make(SOT23), drawing(SOT23, names={"1": "S", "2": "G", "3": "D"}))
    assert got.state == "bad" and got.problems


@pytest.mark.parametrize("bottom", [False, True])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_the_part_lands_on_its_pads(bottom, rotation):
    """Se monta la pieza como lo hace la fábrica, con el CPL, y sus patillas tienen que caer en las de la placa."""
    import math
    part, fp = drawing(SOT23, 1, (0.4, -0.2)), make(SOT23, rotation, bottom)
    [row], _ = assembly.build_cpl(board_with(fp), load_fab("jlcpcb"), fits={"Q1": fit(fp, part)})
    side = -1 if bottom else 1

    def spin(x, y, deg):
        a = math.radians(deg)
        return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)

    for pad, theirs in zip(fp.pads, part["pads"]):
        x, y = spin(pad.x, side * pad.y, rotation)
        want = fp.x + x, -fp.y + y
        # Abajo se mide mirando esa cara de frente: la pieza se gira ahí y luego se ve en espejo.
        x, y = spin(theirs["x"], -theirs["y"], row.rotation)
        assert (row.mid_x + side * x, row.mid_y + y) == pytest.approx(want, abs=0.02)


def test_unknown_part_is_not_called_good():
    def fetch(part):
        raise ValueError("EasyEDA no tiene dibujo de esa pieza")
    seen = review.check_parts(board_with(make(SOT23)), load_fab("jlcpcb"), fetch=fetch)
    assert seen["checked"] == 0 and seen["unchecked"][0]["refs"] == ["Q1"]


def test_wrong_chip_size():
    row = assembly.BomRow(comment="10k", designators=["R1"], footprint="R_0603_1608Metric", part="C1")
    bad = review.check_sizes([row], {"lines": [{"part": "C1", "info": {"package": "0402"}}]})
    assert "0603" in bad[0]["text"] and "0402" in bad[0]["text"]
    assert not review.check_sizes([row], {"lines": [{"part": "C1", "info": {"package": "0603"}}]})


def test_files_are_read_back(tmp_path):
    edge = "%FSLAX46Y46*%\n%MOMM*%\nX0Y0D02*\nX50000000Y0D01*\nX50000000Y-30000000D01*\n"
    bom, cpl, box = tmp_path / "b.csv", tmp_path / "c.csv", tmp_path / "g.zip"

    def write(names, x):
        with zipfile.ZipFile(box, "w") as zf:
            for name in names:
                zf.writestr(name, edge)
        with bom.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows([["Comment", "Designator", "Footprint", "LCSC"], ["x", "R1,R2", "0603", "C1"]])
        with cpl.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows([["Designator", "Mid X", "Mid Y", "Rotation", "Layer"],
                                      ["R1", x, -10, 0, "Top"], ["R2", 5, -5, 0, "Top"]])
        return review.check_files(box, bom, cpl, 2)

    whole = ["p-F_Cu.gtl", "p-B_Cu.gbl", "p-Edge_Cuts.gm1", "p.drl"]
    assert write(whole, 10) == []
    assert "fuera del contorno" in write(whole, 200)[0]
    assert "capas de cobre" in write(whole[1:], 10)[0]
    assert "taladros" in write(whole[:3], 10)[0]
