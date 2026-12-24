"""Que la IA no pueda dar por hecha una pieza a la que le falta algo de su datasheet."""

import json
import re

import pytest

from kicad_ai.components import chip, coverage
from kicad_ai.components.recipes import RECIPES, as_model
from kicad_ai.parts import board, shelf
from kicad_ai.parts.footprint import add_vias, clean_pads, footprint_text
from kicad_ai.sim.board import Board
from kicad_ai.sim.engine import find_library
from kicad_ai.sim.schematic import Component, Pin
from test_parts import BODY, CHIP, PART, TESTS, VALUES, kit, pdf_file  # noqa: F401

needs_spice = pytest.mark.skipif(not find_library(), reason="no hay ngspice")
SHEET = ("MB-1 half bridge driver\nThermal shutdown at 175 C protects the device",
         "Thermal shutdown threshold 175 C typ\nBody text without anything else",
         "Layout\nPlace a 0.1 uF bypass capacitor as close to VM as possible\nUse thermal vias under the GND pad")
CAP = {"part": "C", "value": 1e-7, "pins": ["2", "5"], "covers": ["desacoplo"], "page": 3,
       "quote": "Place a 0.1 uF bypass capacitor as close to VM as possible"}


def test_topics_names_what_the_datasheet_names(tmp_path):
    found = {t["id"]: t for t in coverage.topics(pdf_file(tmp_path, *SHEET))}
    assert found["tsd"]["pages"] == [1, 2] and found["tsd"]["kind"] == "sim"
    assert found["desacoplo"]["kind"] == found["vias"]["kind"] == "board"
    assert "tiempo_muerto" not in found


TABLE = ("MB-1 half bridge\nPARAMETER TEST CONDITIONS MIN TYP MAX UNIT\nVIH Input logic high voltage 1.5 V\n"
         "SRHSOFF Output voltage fall time\nSR = LVL1 1.8 V/us\nSR = LVL2 12.6 V/us\nSR = 3 (SPI only) 7.3 V/us\n"
         "RON\nLow-side on resistance\nIOUT = 2 A 11.8 V\nIERR Current accuracy 5 A",)


def test_every_row_of_the_tables_counts(tmp_path):
    pdf = pdf_file(tmp_path, *TABLE)
    assert {p["symbol"]: len(p["rows"]) for p in coverage.parameters(pdf)} == {
        "VIH": 1, "SRHSOFF": 2, "RON": 1, "IERR": 1}
    sources = {"vih": "p. 1, VIH", "sr_1": "p. 1, SRHSOFF LVL1", "ron": "p. 1 (RON)"}
    skip = {"coverage": [{"topic": "IERR", "skip": "tolerancia"}]}
    left = coverage.missing_parameters(pdf, skip, sources)
    assert len(left) == 1 and "2 niveles y hay 1" in left[0] and "12.6" in left[0]
    sources["sr_2"] = "p. 1, SRHSOFF LVL2"
    assert not coverage.missing_parameters(pdf, skip, sources)
    assert "no es una tolerancia" in coverage.missing_parameters(
        pdf, {"coverage": [*skip["coverage"], {"topic": "VIH", "skip": "tolerancia"}]}, {**sources, "vih": "p. 1"})[0]


def test_a_row_with_a_number_is_not_a_mention(tmp_path):
    pdf = pdf_file(tmp_path, "MB-1 half bridge\nPARAMETER TEST CONDITIONS MIN TYP MAX UNIT\n"
                             "tREADY Time for driver ready to be driven 3.5 ms")
    quote = "tREADY Time for driver ready to be driven"
    left = coverage.missing_parameters(pdf, {"coverage": [{"topic": "tREADY", "skip": "mencion", "quote": quote}]}, {})
    assert len(left) == 1 and "3.5 ms" in left[0]
    assert not coverage.missing_parameters(pdf, {}, {"t_ready": "p. 1, tREADY"})


def test_retry_needs_a_fault_that_stays(tmp_path):
    pdf = pdf_file(tmp_path, "MB-1 half bridge\nFault reaction: auto retry after tRETRY")
    once = {"name": "corto", "take": "cross"}
    model = {"coverage": [{"topic": "reintento", "value": "t_retry", "tests": ["corto"]}], "tests": [once]}
    assert "permanente" in coverage.one_retry(pdf, model)[0]
    assert not coverage.one_retry(pdf, {**model, "tests": [{**once, "take": "freq"}]})
    (tmp_path / "b").mkdir()
    latched = pdf_file(tmp_path / "b", "MB-2 half bridge\nThe output is latched off until reset")
    assert not coverage.one_retry(latched, model)


def test_a_window_next_to_another_crossing_is_refused():
    chip._on_the_edge([(0, 0), (1, 1), (4, 1), (5, 0)], 0.5, 2.0)
    with pytest.raises(ValueError, match="pegado a otro cruce"):
        chip._on_the_edge([(0, 0), (1, 1), (4, 1), (5, 0)], 0.5, 0.51)


def test_untested_numbers_and_silly_thermal_mass_are_told():
    model = {"params": {"ron": 1, "sr": 2, "cth_1": 1e-6}, "body": ["R1 A GND {ron}", "R2 A GND {sr}"], "pins": ["A", "GND"],
             "tests": [{"name": "a", "expect": "12*ron"}], "coverage": []}
    left = " ".join(coverage.gaps(None, model, {"ron": 1, "sr": 2}, {"1": "A"}))
    assert "comprueba (ni en expect ni como value de coverage): sr" in left and "masa térmica irreal" in left


def test_cases_are_separate_tests():
    tests, names = chip.expand([{"name": "nivel", "drive": {"VM": 12}, "loads": ["R1 A GND 1"], "cases": [
        {"loads": ["R2 SR GND 10"], "expect": "sr_1"}, {"set": {"ta": 90}, "drive": {"IN": 1}, "expect": "sr_2"}]}])
    assert names == {"nivel": ["nivel_1", "nivel_2"]} and [t["expect"] for t in tests] == ["sr_1", "sr_2"]
    assert tests[0]["loads"] == ["R1 A GND 1", "R2 SR GND 10"] and tests[1]["drive"] == {"VM": 12, "IN": 1}


def test_a_protection_cannot_be_skipped_with_an_excuse(tmp_path):
    pdf = pdf_file(tmp_path, *SHEET)
    tsd = next(t for t in coverage.topics(pdf) if t["id"] == "tsd")
    quote = "Thermal shutdown threshold 175 C typ"
    assert coverage.skipped(pdf, tsd, {"skip": "mencion", "quote": quote})
    assert coverage.skipped(pdf, tsd, {"skip": "otra_variante", "quote": "only the SPI variant has it"})
    assert not coverage.skipped(pdf, tsd, {"skip": "otra_variante", "quote": quote})


def test_a_pin_with_only_a_resistor_does_nothing():
    pins = {"1": "IN", "2": "SR", "3": "NC", "4": "GND", "5": "SEL"}
    body = ["B1 a GND V={v(IN,GND)+v(x,GND)}", "R1 SR GND 1MEG", "R2 NC GND 1MEG", "R3 SEL x 1k"]
    assert coverage.inert_pins(body, list(pins.values()), pins) == ["SR"]


@needs_spice
@pytest.mark.parametrize("recipe", RECIPES, ids=[r["name"] for r in RECIPES])
def test_the_recipes_work(recipe):
    model, values = as_model(recipe)
    rows = chip.run_tests(model, values)
    assert all(r["passed"] for r in rows), rows


@needs_spice
def test_build_waits_until_nothing_is_missing(kit, tmp_path):
    handlers, _, queue = kit
    pdf = pdf_file(tmp_path, *SHEET)
    base = {**CHIP, "datasheet_path": pdf, "pin_map": {"1": "IN", "2": "VM", "3": "OUT", "4": "OUT", "5": "GND", "6": "nSLEEP"}}
    out = handlers["component_build"](base)
    assert out["saved"] is False and any("tsd" in m for m in out["missing"]) and queue.pending() == []

    # Declararlo con una prueba que no depende de la temperatura no cuela.
    values = {**{k: v for k, v in VALUES.items() if k != "vih"}, "t_tsd": 175}
    fake = {**base, "values": values, "assumed": {"vih": VALUES["vih"]}, "sources": {k: "p. 1" for k in values},
            "body": [*BODY, "Bx x GND V={{t_tsd}}", "Rx x GND 1k"],
            "coverage": [{"topic": "tsd", "value": "t_tsd", "tests": ["alto"]}]}
    assert "da lo mismo" in handlers["component_build"](fake)["missing"][0]

    body = [BODY[0].replace("? 1 : 0", "&& {ta}<{t_tsd} ? 1 : 0"), *BODY[1:]]
    hot = {**next(t for t in TESTS if t["name"] == "alto"), "name": "caliente", "set": {"ta": 180}, "expect": 0, "tol_abs": 0.01}
    good = {**fake, "body": body, "tests": [*TESTS, hot], "assumed": {"ta": 25, "vih": VALUES["vih"]},
            "coverage": [{"topic": "tsd", "value": "t_tsd", "tests": ["caliente"]}]}
    out = handlers["component_build"](good)
    assert out.get("validated"), out


def test_part_make_asks_for_what_goes_around(kit, tmp_path):
    handlers, _, _ = kit
    pdf = pdf_file(tmp_path, *SHEET)
    out = handlers["part_make"]({**PART, "datasheet_path": pdf})
    assert not out["ok"] and {m.split()[0] for m in out["missing"]} == {"desacoplo", "vias"}
    pads = [{**p, "zone": "solid"} for p in PART["footprint"]["pads"]]
    full = {**PART, "datasheet_path": pdf, "board": {"external": [CAP]},
            "footprint": {"pads": pads, "vias": [{"pad": "5", "drill": 0.2, "size": 0.45, "points": [[1.5, 0]]}]}}
    out = handlers["part_make"](full)
    assert out["ok"] and not out["missing"], out
    text = (shelf.footprints_dir() / "MB-1.kicad_mod").read_text(encoding="utf-8")
    assert text.count("thru_hole circle") == 1 and "(attr smd)" in text and "(zone_connect 2)" in text
    with pytest.raises(ValueError, match="no está en la página"):
        handlers["part_make"]({**full, "board": {"external": [{**CAP, "quote": "Place a 10 uF capacitor"}]}})
    with pytest.raises(ValueError, match="cae fuera"):
        handlers["part_make"]({**full, "footprint": {"pads": pads, "vias": [{"pad": "5", "drill": 0.2, "points": [[0, 0]]}]}})


def test_paste_windows_and_filled_vias():
    pads = add_vias(clean_pads([{"num": "1", "x": 0, "y": 0, "w": 4, "h": 3, "shape": "rect",
                                 "paste": {"grid": [2, 2], "cover": 0.64}}]), [{"pad": "1", "drill": 0.3, "pitch": 1}])
    text = footprint_text("X", pads, {"w": 5, "l": 5})
    assert sum(1 for p in pads if p.get("via")) == 12
    assert text.count('(layers "F.Paste")') == 4 and '(layers "F.Cu" "F.Mask")' in text
    size = re.findall(r'smd roundrect \(at \S+ \S+\) \(size (\S+) (\S+)\) \(layers "F.Paste"\)', text)[0]
    assert float(size[0]) * float(size[1]) * 4 == pytest.approx(12 * 0.64)


def test_mask_opens_less_than_the_copper():
    from kicad_ai.parts.footprint import picture
    pads = clean_pads([{"num": "1", "x": 0, "y": 0, "w": 4, "h": 2, "shape": "rect",
                        "mask": {"windows": [[0, -0.5, 3.8, 0.4], [-1, 0.3, 0.3, 1.2]]}}])
    text = footprint_text("X", pads, {"w": 5, "l": 5})
    assert '(layers "F.Cu")' in text and text.count('(layers "F.Mask")') == 2 == text.count('(layers "F.Paste")')
    assert picture(pads, {"w": 5, "l": 5})["data"]
    with pytest.raises(ValueError, match="máscara .* se sale 0.50 mm"):
        clean_pads([{"num": "1", "x": 0, "y": 0, "w": 4, "h": 2, "mask": {"windows": [[2, 0, 1, 1]]}}])


def _part(ref, value, lib="Device:C", **nets):
    lib, name = lib.split(":")
    return Component(ref, value, lib=lib, part=name,
                     pins={n[1:]: Pin(n[1:], n[1:], "passive", net) for n, net in nets.items()})


def test_the_schematic_misses_the_capacitor(kit):
    shelf.save_cad("MB-1", {"board": board.clean({"external": [CAP]}, ["2", "5"])})
    chip_ = _part("U1", "MB-1", "KiCad_AI:MB-1", p2="+12V", p5="GND")
    assert "100 nF" in board.missing({"U1": chip_})[0]["text"]
    small = _part("C1", "1nF", p1="+12V", p2="GND")
    assert board.missing({"U1": chip_, "C1": small})
    right = _part("C2", "100nF", p1="GND", p2="+12V")
    assert not board.missing({"U1": chip_, "C2": right})


def test_the_board_brings_its_own_rules(kit):
    from kicad_ai.layout import evaluate, rules_of
    spec = {"external": [{**CAP, "max_mm": 3}],
            "rules": [{"kind": "copper", "pins": ["5"], "value": 50, "covers": ["cobre"], "quote": "GND copper area", "page": 3}]}
    shelf.save_cad("MB-1", {"board": board.clean(spec, ["2", "5"])})

    def pcb(cap_x, fill):
        def fp(lib, ref, value, x, *pads):
            return (f'(footprint "{lib}" (layer "F.Cu") (at {x} 10) (property "Reference" "{ref}") (property "Value" "{value}")'
                    + "".join(f'(pad "{n}" smd rect (at {dx} 0) (size 1 1) (layers "F.Cu") (net "{net}"))' for n, dx, net in pads) + ")")
        zone = ('(zone (net "GND") (layer "F.Cu") ' + ('(filled_polygon (layer "F.Cu") (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10)))'
                                                      if fill else "") + ")")
        return Board.from_pcb_text("(kicad_pcb " + fp("KiCad_AI:MB-1", "U1", "MB-1", 10, (2, 0, "+12V"), (5, 2, "GND"))
                                   + (fp("Device:C", "C1", "100nF", cap_x, (1, 0, "+12V"), (2, 1, "GND")) if cap_x else "") + zone + ")")

    def judge(b):
        return {f.id.split("-")[1]: f.ok for f in evaluate(b, rules_of(b))}
    assert judge(pcb(12, True)) == {"near": True, "copper": True}
    assert judge(pcb(30, False)) == {"near": False, "copper": None}
    assert judge(pcb(None, True))["external"] is False


def test_vias_of_several_pads_count_together():
    from kicad_ai.layout import evaluate
    pads = "".join(f'(pad "{n}" smd rect (at {x} 0) (size 1 1) (layers "F.Cu") (net "OUT"))'
                   f'(pad "{n}" thru_hole circle (at {x} 0) (size 0.4 0.4) (drill 0.2) (layers "*.Cu") (net "OUT"))'
                   for n, x in ((5, 0), (6, 2)))
    b = Board.from_pcb_text('(kicad_pcb (footprint "a:b" (layer "F.Cu") (at 9 9 90) (property "Reference" "U1")' + pads + "))")
    rule = {"ref": "U1", "kind": "thermal_vias", "value": 2, "source": {"document": "d", "quote": "q"}}
    assert [f.ok for f in evaluate(b, [{**rule, "pad": "5,6"}])] == [True]
    assert [f.ok for f in evaluate(b, [{**rule, "pad": "5"}])] == [False]


def test_topics_tool_and_guide_are_json(kit, tmp_path):
    handlers, _, _ = kit
    json.dumps(handlers["datasheet_topics"]({"path": pdf_file(tmp_path, *SHEET)}))
    assert "recipes" in json.loads(json.dumps(chip.GUIDE))
