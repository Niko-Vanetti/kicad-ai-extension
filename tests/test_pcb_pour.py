"""Las pistas de masa por dentro del plano se quitan, salvo la que de verdad une algo."""

import json
from pathlib import Path

from kicad_ai.pcb import pour


def seg(name, x0, x1, more=""):
    return (f'\n\t(segment\n\t\t(start {x0} 100)\n\t\t(end {x1} 100)\n\t\t(width 0.3)\n\t\t(layer "F.Cu")\n\t\t(net "GND")\n\t\t(uuid "{name}"){more}\n\t)')


def pad(ref, x):
    return (f'\n\t(footprint "L:F" (layer "F.Cu") (uuid "{ref}") (at {x} 100) (property "Reference" "{ref}" (at 0 0) (layer "F.SilkS")) '
            f'(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "GND")))')


ZONE = '\n\t(zone (net "GND") (net_name "GND") (layer "F.Cu") (uuid "z") (polygon (pts (xy 90 90) (xy 130 90) (xy 130 110))))'
BOARD = "(kicad_pcb" + pad("A", 100) + pad("B", 105) + pad("C", 110) + "{zone}" + seg("ab1", 100, 102) + seg("ab2", 102, 105) + seg("bc", 105, 110) + "\n)\n"


def judge(needed):
    """El DRC: se queja de C si le falta alguna de esas pistas."""
    def run(board: Path, report: Path):
        lost = [n for n in needed if f'"{n}"' not in board.read_text(encoding="utf-8")]
        report.write_text(json.dumps({"unconnected_items": [{"type": "unconnected_items", "items": [
            {"uuid": "C", "pos": {"x": 110, "y": 100}}, {"uuid": "z", "pos": {"x": 90, "y": 90}}]}] if lost else [], "violations": []}), encoding="utf-8")
    return run


def spare(text, tmp_path, needed=(), **more):
    return sorted(t.id for t in pour.spare(text, tmp_path / "x.kicad_pcb", "GND", runner=judge(needed), **more))


def test_only_what_the_plane_already_joins_goes(tmp_path):
    text = BOARD.replace("{zone}", ZONE)
    assert spare(text, tmp_path) == ["ab1", "ab2", "bc"]
    assert spare(text, tmp_path, ["bc"]) == ["ab1", "ab2"]
    assert spare(text, tmp_path, mine=lambda t: t.id != "ab1") == ["ab2", "bc"]
    assert spare(BOARD.replace("{zone}", ""), tmp_path) == []


def test_without_a_drc_nothing_goes(tmp_path):
    def broken(*_):
        raise FileNotFoundError("kicad-cli")
    assert pour.spare(BOARD.replace("{zone}", ZONE), tmp_path / "x.kicad_pcb", "GND", runner=broken) == []
