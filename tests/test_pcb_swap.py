"""pcb_swap: cambiar la huella y el número de una pieza ya colocada sin rehacer la placa, y exportar lo que se ve."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai.fab import review, service  # noqa: E402
from kicad_ai.fab.pcbfile import Board, Footprint, Pad  # noqa: E402
from kicad_ai.fab.profile import load_fab  # noqa: E402
from kicad_ai.fab.project import FabProject  # noqa: E402
from kicad_ai.parts import easyeda, shelf  # noqa: E402
from kicad_ai.pcb import maker as making, swap  # noqa: E402
from kicad_ai.pcb.model import Layout  # noqa: E402
from test_pcb_maker import FakePcbEditor, _fake_drc, _fake_route  # noqa: E402


def drawing(*names):
    """Dos patillas a ±2 mm, numeradas como las llama la fábrica."""
    return {"title": "PIEZA-1", "package": "SOD-X", "body": {"w": 3, "l": 1.5}, "model": None, "pins": [{"num": n, "name": n} for n in names],
            "pads": [{"num": n, "shape": "rect", "x": x, "y": 0.0, "w": 1.0, "h": 1.0, "rot": 0.0} for n, x in zip(names, (-2.0, 2.0))]}


class Editor(FakePcbEditor):
    """El esquema recibe la huella y al sincronizar la placa la toma."""

    def do(self, o):
        if o["op"] == "assign":
            for ref, new in o["parts"].items():
                one = next(p for p in self.schematic if p["ref"] == ref)
                one["footprint"] = new["footprint"]
                one["fields"].update(new["fields"])
            return {"ok": True, "set": list(o["parts"])}
        if o["op"] == "library":
            return {"ok": True}
        if o["op"] == "sync" and not o.get("dry"):
            assert o["only"] == [p["ref"] for p in self.schematic]     # las demás no cambian de huella
            for one in self.schematic:
                self.parts[one["ref"]]["lib"] = one["footprint"]
        return super().do(o)


@pytest.fixture
def bench(monkeypatch, tmp_path):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))
    monkeypatch.setattr("kicad_ai.fab.gerbers.run_drc", _fake_drc)
    monkeypatch.setattr(making, "picture_of", lambda *a: None)
    monkeypatch.setattr(making.orders, "route", _fake_route)
    kept = []
    monkeypatch.setattr(shelf, "keep_footprint", lambda name, got, text="": kept.append((name, got)) or f"KiCad_AI:{name}")
    editor = Editor([{"ref": "D1", "value": "PIEZA", "lib": "Diode_SMD:D_SMA", "x": 110.0, "y": 110.0}], outline=(100, 100, 130, 125))
    editor.schematic = [{"ref": "D1", "lib": "Device:D", "value": "PIEZA", "nets": [["1", "+5V"], ["2", "GND"]],
                         "footprint": "Diode_SMD:D_SMA", "fields": {"LCSC": "C1"}}]
    maker = making.Maker(editor.link, pause=0)
    return editor, maker, kept


def test_takes_the_factory_footprint_and_stays_in_place(bench, monkeypatch):
    editor, maker, kept = bench
    monkeypatch.setattr(easyeda, "fetch", lambda code: drawing("1", "2"))
    out = swap.swap(maker, [{"ref": "D1", "lcsc": "c77"}])
    assert editor.schematic[0]["footprint"] == "KiCad_AI:PIEZA-1"
    assert editor.schematic[0]["fields"]["LCSC"] == "C77"
    assert out["cambiadas"]["D1"] == {"antes": "Diode_SMD:D_SMA", "ahora": "KiCad_AI:PIEZA-1", "lcsc": "C77"}
    assert not editor.moved_ids()
    assert (editor.parts["D1"]["x"], editor.parts["D1"]["y"]) == (110.0, 110.0)


def test_unmatched_pins_change_nothing_and_say_which(bench, monkeypatch):
    editor, maker, kept = bench
    monkeypatch.setattr(easyeda, "fetch", lambda code: drawing("K", "A"))
    with pytest.raises(ValueError, match="1, 2.*pads"):
        swap.swap(maker, [{"ref": "D1"}])
    assert "assign" not in editor.ops() and not kept


def test_a_pad_left_without_pin_is_told(bench, monkeypatch):
    editor, maker, kept = bench
    three = {**drawing("1", "2")}
    three["pads"] = [*three["pads"], {**three["pads"][0], "num": "3", "y": 3.0}]
    monkeypatch.setattr(easyeda, "fetch", lambda code: three)
    assert "pads 3 quedan sin patilla" in swap.swap(maker, [{"ref": "D1"}])["cambiadas"]["D1"]["ojo"]


def test_pins_told_apart_are_written_on_the_part(bench, monkeypatch):
    editor, maker, kept = bench
    monkeypatch.setattr(easyeda, "fetch", lambda code: drawing("K", "A"))
    swap.swap(maker, [{"ref": "D1", "pads": {"K": "1", "A": "2"}}])
    assert [p["num"] for p in kept[0][1]["pads"]] == ["1", "2"]
    assert editor.schematic[0]["fields"][review.PINS] == "A=2 K=1"
    assert editor.schematic[0]["footprint"] != "KiCad_AI:PIEZA-1"       # no pisa la que otra pieza use sin cambiar


def test_the_check_reads_those_pins():
    ours = [Pad("3", "", -2, 0, 1, 1), Pad("1", "", 2, 0, 1, 1), Pad("2", "", 0, 2, 1, 1)]
    theirs = {**drawing("1", "3"), "package": "SOT", "pins": []}
    theirs["pads"].append({"num": "2", "shape": "rect", "x": 0.0, "y": -2.0, "w": 1.0, "h": 1.0, "rot": 0.0})
    fp = Footprint("Q1", "", "Package:SOT", "F.Cu", 0, 0, 0, smd=True, fields={"LCSC": "C1"}, pads=ours)
    see = lambda: review.check_parts(Board("", [fp], 2, None, None), load_fab("jlcpcb"), fetch=lambda code: theirs)["problems"]
    assert see()
    fp.fields[review.PINS] = "1=3 3=1"
    assert not see()


def _board(pad_x: float, tracks: str) -> Layout:
    return Layout.read(f'''(kicad_pcb (net 0 "") (net 1 "A")
      (footprint "L:F" (layer "F.Cu") (uuid "f") (at 100 100) (property "Reference" "D1" (at 0 0) (layer "F.SilkS"))
        (pad "1" smd rect (at {pad_x} 0) (size 1 1) (layers "F.Cu") (net 1 "A"))
        (pad "2" smd rect (at 20 0) (size 1 1) (layers "F.Cu") (net 1 "A"))
        (pad "3" smd rect (at 5 9) (size 1 1) (layers "F.Cu") (net 1 "A"))) {tracks})''')


def _seg(name, x0, y0, x1, y1, more=""):
    return f'(segment (start {x0} {y0}) (end {x1} {y1}) (width 0.2) (layer "F.Cu") (net 1) (uuid "{name}") {more})'


def test_only_the_stretch_to_the_old_pad_goes():
    tracks = _seg("a", 100, 100, 102, 100) + _seg("b", 102, 100, 105, 100) + _seg("c", 105, 100, 120, 100) + _seg("d", 105, 100, 105, 109)
    before = _board(0, tracks).parts
    assert swap.loose(before, _board(0, tracks), {"D1"}) == []
    assert swap.loose(before, _board(-4, tracks), {"D1"}) == ["a", "b"]
    held = tracks.replace('(uuid "a") )', '(uuid "a") (locked yes))')
    assert swap.loose(before, _board(-4, held), {"D1"}) == []


def _part(rot, *pads):
    tree = "".join(f'(pad "{i}" smd rect (at {x} {y} {rot}) (size 1 1) (layers "F.Cu") (net {n} "{net}"))' for i, (x, y, n, net) in enumerate(pads))
    return Layout.read(f'(kicad_pcb (net 0 "") (net 1 "A") (net 2 "K") (footprint "L:F" (layer "F.Cu") (uuid "f") (at 100 100 {rot}) '
                       f'(property "Reference" "D1" (at 0 0) (layer "F.SilkS")) {tree}))').parts["D1"]


def test_another_zero_and_another_center_are_undone():
    old = _part(0, (0, 2, 1, "A"), (0, -2, 2, "K"))                 # K arriba, A abajo
    assert swap.onto(old, _part(0, (0, 2.2, 1, "A"), (0, -2.2, 2, "K"))) is None
    x, y, rot = swap.onto(old, _part(0, (-2, 0, 2, "K"), (2, 0, 1, "A")))
    assert (x, y, rot) == (100, 100, 270)
    assert swap.onto(old, _part(0, (3, 2, 1, "A"), (3, -2, 2, "K"))) == (97, 100, 0)
    assert swap.onto(old, _part(90, (0, 2, 1, "A"), (0, -2, 2, "K")))[2] == 0
    assert swap.onto(old, _part(0, (0, 2, 1, "A"))) is None         # con una sola red no se sabe


def test_the_files_come_from_what_is_on_screen(tmp_path):
    real, temp = tmp_path / "p", tmp_path / "t"
    real.mkdir(), temp.mkdir()
    for folder in (real, temp):
        (folder / "x.kicad_pcb").write_text(folder.name)
    shot = {"source": str(real / "x.kicad_pcb"), "path": str(temp / "x.kicad_pcb")}
    with service.as_seen(shot, shot["source"]) as board:
        assert Path(board).read_text() == "t"
        assert FabProject(board).out_dir == real / "fabricacion" / "jlcpcb"
    with service.as_seen(shot, str(real / "otra.kicad_pcb")) as board:
        assert board.endswith("otra.kicad_pcb")
    assert not (real / "x.kicad_fab").exists()


def test_a_big_pad_that_changes_net_is_told():
    def diode(big, few):
        return Layout.read(f'''(kicad_pcb (net 0 "") (net 1 "OUT") (net 2 "IN") (footprint "L:F" (layer "F.Cu") (uuid "f") (at 0 0)
          (property "Reference" "D1" (at 0 0) (layer "F.SilkS"))
          (pad "1" smd rect (at 0 -2) (size 4 4) (layers "F.Cu") (net {big}))
          (pad "2" smd rect (at 0 2) (size 1 1) (layers "F.Cu") (net {few}))))''').parts["D1"]
    right, wrong = diode('1 "OUT"', '2 "IN"'), diode('2 "IN"', '1 "OUT"')
    assert not swap.crossed(right, right)
    assert "llevaba OUT y ahora lleva IN" in swap.crossed(right, wrong)
    same = _part(0, (0, 2, 1, "A"), (0, -2, 2, "K"))
    assert not swap.crossed(same, _part(0, (0, 2, 2, "K"), (0, -2, 1, "A")))   # iguales de grandes: no se sabe
