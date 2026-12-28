"""sch_check: los errores del ERC no se confunden con avisos y los pines que sobran se marcan solos."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

import fakesheet  # noqa: E402
from kicad_ai.draw import tools as draw  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet  # noqa: E402
from kicad_ai.draw.unused import loose_pins  # noqa: E402
from kicad_ai.sim.schematic import Component, Pin  # noqa: E402

LIB = {"Test:Mcu": ((-7.62, -7.62, 7.62, 7.62), {"1": ("IO4", -10.16, -5.08), "2": ("IO5", -10.16, 0),
                                                 "3": ("EN", 10.16, 0), "4": ("SBU1", 10.16, -5.08)}, "U")}
TYPES = {"IO4": "bidirectional", "IO5": "bidirectional", "EN": "input", "SBU1": "bidirectional"}


@pytest.fixture
def desk(monkeypatch, tmp_path):
    """Un editor de mentira y un kicad-cli que dice lo que diría de esa hoja."""
    monkeypatch.setattr(fakesheet, "LIBS", {**fakesheet.LIBS, **LIB})
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))      # la hoja de otra prueba no cuenta
    ed = fakesheet.FakeEditor()

    def parts(*_):
        bags = {**ed.saved, ed.here: ed._bags()}
        joined = {tuple(w[k]) for _i, wires, *_r in bags.values() for w in wires.values() for k in "ab"}
        out = {}
        for path, (items, *_rest) in bags.items():
            for s in map(ed._symbol, items.values()):
                if not s["power"]:
                    out[s["ref"]] = Component(s["ref"], s["value"], sheet=path, pins={p["num"]: Pin(
                        p["num"], f"{p['name']}_{p['num']}", TYPES.get(p["name"], "passive") + "+no_connect" * p["nc"],
                        "/A" if tuple(p["at"]) in joined else f"unconnected-({s['ref']}-Pad{p['num']})") for p in s["pins"]})
        return out

    def erc(_copy):
        found = [{"severity": "error", "what": "Pin not connected", "where": [pin]} for _s, pin, *_n in loose_pins(parts())]
        return found + [{"severity": "warning", "what": "Dos nombres", "where": []}]
    monkeypatch.setattr(draw, "copy_open", lambda link, folder: "copia")
    monkeypatch.setattr(draw, "erc", erc)
    monkeypatch.setattr("kicad_ai.sim.panel.components_of", parts)
    monkeypatch.setattr("kicad_ai.parts.board.missing", lambda _parts: [])
    monkeypatch.setattr(LiveSheet, "_pause", lambda *_a: None)
    found = {}

    def tool(name, *_a, **_k):
        return lambda fn: found.setdefault(name, fn)
    draw.register_draw_tools(tool, ed.link)
    return ed, found["sch_check"]


def _place(ed, **more):
    out = draw.draw_steps(ed.link, [{"do": "place", "lib": "Test:Mcu", "ref": "U1", "x": 100, "y": 100, "value": "MCU", **more},
                                    {"do": "place", "lib": "Device:R", "ref": "R1", "x": 60, "y": 60, "value": "1k"},
                                    {"do": "connect", "from": "R1.2", "to": "U1.1"}], pause_s=0)
    assert "failed" not in out, out


def test_spare_pins_are_marked_and_the_rest_are_errors_to_fix(desk):
    ed, check = desk
    _place(ed)
    out = check({})
    assert sorted(out["marcados_sin_conectar"]) == ["U1.2", "U1.4"]     # el GPIO libre y el SBU; IO4 está unido
    sheet = LiveSheet(ed.link)
    assert [p["num"] for p in sheet.symbols("U1")[0]["pins"] if p["nc"]] == ["2", "4"]
    assert not out["ok"] and len(out["errors"]) == 2 and len(out["warnings"]) == 1
    assert out["pines_sueltos"] == {"/": ["U1.3 EN", "R1.1 1"]}          # un EN al aire puede ser un olvido
    assert "2 errores" in out["next"] and '"nc"' in out["next"]

    draw.draw_steps(ed.link, [{"do": "nc", "pins": ["U1.3", "R1.1"]}], pause_s=0)
    out = check({})
    assert out["ok"] and out["errors"] == [] and "next" not in out and len(out["warnings"]) == 1


def test_what_the_person_placed_is_not_marked(desk):
    ed, check = desk
    _place(ed)
    ed.person_moves("U1", 0, 0)
    out = check({})
    assert "marcados_sin_conectar" not in out and len(out["errors"]) == 4


def test_pins_of_another_sheet_are_marked_there(desk):
    ed, check = desk
    ed.boxes["Placa"] = {"id": "caja", "kind": "sheet", "text": "Placa", "box": [20, 20, 40, 40], "body": [20, 20, 40, 40],
                         "parent": "/", "pins": []}
    draw.draw_steps(ed.link, [{"do": "open", "title": "Placa"}], pause_s=0)
    assert ed.here == "/Placa/"
    _place(ed)
    draw.draw_steps(ed.link, [{"do": "open", "title": "/"}], pause_s=0)
    assert sorted(check({})["marcados_sin_conectar"]) == ["U1.2", "U1.4"]
    assert ed.here == "/"


def test_an_esd_array_without_wires_is_not_a_spare_gpio():
    pin = {"1": Pin("1", "IO1_1", "bidirectional", "unconnected-(U1-IO1-Pad1)")}
    assert [spare for *_x, spare in loose_pins({"U1": Component("U1", "X", lib="Power_Protection", pins=pin)})] == [False]
