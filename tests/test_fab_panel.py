"""Pruebas de Fabricación (kicad_ai/fab/panel.py), sin red ni kicad-cli."""

import json

import pytest

from kicad_ai.fab import panel, service
from kicad_ai.fab.project import FabProject
from kicad_ai.fab.stock import LocalCatalogSource
from kicad_ai.parts import easyeda
from test_fab import CATALOG, PCB, FakeRunner, _Searchable


def _no_drawing(part):
    raise ValueError("EasyEDA no tiene dibujo de esa pieza")


@pytest.fixture
def pcb(tmp_path, monkeypatch):
    monkeypatch.setattr(easyeda, "fetch", _no_drawing)
    path = tmp_path / "placa.kicad_pcb"
    path.write_text(PCB, encoding="utf-8")
    service.set_stock_source(_Searchable(LocalCatalogSource(items=CATALOG)))
    yield path
    service.set_stock_source(None)


def test_overview_needs_a_saved_board(tmp_path):
    with pytest.raises(FileNotFoundError, match="Guarda la placa"):
        panel.overview(str(tmp_path / "no.kicad_pcb"))
    with pytest.raises(FileNotFoundError):
        panel.overview("")


def test_overview_reads_board_and_bom_without_writing(pcb):
    out = panel.overview(str(pcb))
    assert out["board"]["name"] == "placa.kicad_pcb" and out["board"]["copper_layers"] == 2
    assert out["fab"]["id"] == "jlcpcb" and not out["configured"]
    assert {o["key"] for o in out["options"]} == set(panel.OPTION_CHOICES)
    layers = next(o for o in out["options"] if o["key"] == "layers")
    assert layers["value"] == 2 and layers["text"] == "2"
    lines = {line["key"]: line for line in out["bom"]}
    assert lines["R1,R2"]["part"] == "C25804" and lines["R1,R2"]["quantity"] == 2
    assert out["report"]["missing_part_number"] == ["J1"]
    assert not (pcb.parent / "placa.kicad_fab").exists()
    json.dumps(out)  # llega al panel como JSON


def test_option_change_saves_order_and_rules(pcb):
    out = panel.set_option(str(pcb), "surface", "ENIG")
    surface = next(o for o in out["options"] if o["key"] == "surface")
    assert surface["text"] == "ENIG (oro)"
    assert out["configured"] and out["saved_rules"].endswith("placa.kicad_dru")
    assert FabProject(pcb).options.surface == "ENIG"
    out = panel.set_option(str(pcb), "board_thickness", 1.0)
    assert next(o for o in out["options"] if o["key"] == "board_thickness")["text"] == "1,0 mm"
    with pytest.raises(ValueError):
        panel.set_option(str(pcb), "surface", "plata")
    with pytest.raises(ValueError):
        panel.set_option(str(pcb), "precio", 3)


def test_layer_mismatch_is_a_warning(pcb):
    out = panel.set_option(str(pcb), "layers", 4)
    assert any("2 capas" in w for w in out["warnings"])


def test_stock_adds_prices_for_the_boards(pcb):
    out = panel.stock(str(pcb), 10)
    by_part = {line["part"]: line for line in out["lines"]}
    assert by_part["C25804"]["status"] == "agotado"
    assert by_part["C1525"]["status"] == "poco"
    assert by_part[""]["status"] == "sin_numero"
    r = by_part["C25804"]
    assert r["unit_price"] == 0.0052 and r["line_price"] == round(0.0052 * r["needed"], 4)
    assert out["parts_total"] > 0 and out["unpriced_lines"] == 1


def test_user_picks_a_passive_substitute(pcb):
    subs = panel.substitutes(str(pcb), "C25804", 30)
    assert subs["candidates"][0]["part"]["lcsc"] == "C98220"
    out = panel.use_substitute(str(pcb), "C25804", "C98220")
    assert out["changed"]["refs"] == ["R1", "R2"]
    line = next(l for l in out["bom"] if l["key"] == "R1,R2")
    assert line["part"] == "C98220" and line["changed"]
    assert [a["ref"] for a in out["approved"]] == ["R1", "R2"]
    out = panel.revert(str(pcb), ["R1", "R2"])
    assert next(l for l in out["bom"] if l["key"] == "R1,R2")["part"] == "C25804"


def test_semiconductor_substitute_goes_through_the_assistant(pcb):
    with pytest.raises(ValueError, match="datasheets"):
        panel.use_substitute(str(pcb), "C20917", "C344010")
    with pytest.raises(ValueError, match="no es equivalente"):
        panel.use_substitute(str(pcb), "C25804", "C99999")


def test_proposal_from_the_assistant_is_decided_here(pcb):
    service.setup(str(pcb), "jlcpcb", FabProject(pcb).options)
    res = service.propose(str(pcb), "C20917", "C344010",
                          review_notes="Mismo pinout SOT-23 GSD, Vds 30 V y Rds(on) comparable.")
    out = panel.overview(str(pcb))
    [prop] = out["proposals"]
    assert prop["id"] == res["proposal"] and prop["needs_datasheet_review"]
    out = panel.decide(str(pcb), prop["id"], False)
    assert out["proposals"] == [] and out["approved"] == []
    with pytest.raises(ValueError):
        panel.decide(str(pcb), prop["id"], True)


def test_prepare_writes_everything_and_orders_nothing(pcb):
    runner = FakeRunner()
    out = panel.prepare(str(pcb), 5, kicad_cli="kicad-cli", runner=runner)
    prep = out["prepared"]
    assert prep["drc"]["violations"] == 0 and prep["gerber_files"] == 5
    assert prep["gerbers_zip"].endswith("placa-jlcpcb-gerbers.zip")
    assert prep["bom"].endswith("placa-BOM-jlcpcb.csv") and prep["cpl"]
    assert "No subí" in prep["not_done"]
    assert out["configured"] and "placa-jlcpcb-gerbers.zip" in out["files"]


def test_only_the_three_files_go_to_the_chosen_folder(pcb, tmp_path):
    mine = tmp_path / "Mis pedidos"
    with pytest.raises(ValueError, match="no existe"):
        panel.set_folder(str(pcb), str(mine))
    mine.mkdir()
    assert panel.set_folder(str(pcb), str(mine))["out_dir"] == str(mine)
    panel.prepare(str(pcb), 5, kicad_cli="kicad-cli", runner=FakeRunner())
    assert sorted(p.name for p in mine.iterdir()) == ["placa-BOM-jlcpcb.csv", "placa-CPL-jlcpcb.csv",
                                                      "placa-jlcpcb-gerbers.zip"]
    assert panel.set_folder(str(pcb), "")["out_dir"].endswith("jlcpcb")


def test_what_could_not_be_checked_is_said(pcb):
    prep = panel.prepare(str(pcb), 5, kicad_cli="kicad-cli", runner=FakeRunner())["prepared"]
    assert any("Sin comprobar el giro" in text and "Q1" in text for text in prep["look"])
    assert any("J1" in text for text in prep["look"])
    assert prep["fix"] and prep["ask"].startswith("Arregla esto")      # el gerber de prueba no trae contorno


def test_bridge_answers_fab_commands(pcb, tmp_path):
    from test_panel_bridge import run
    events = run([{"id": 1, "cmd": "fab", "action": "overview", "board_path": str(pcb)},
                  {"id": 2, "cmd": "fab", "action": "option", "board_path": str(pcb),
                   "key": "mask_color", "value": "black"},
                  {"id": 3, "cmd": "fab", "action": "overview",
                   "board_path": str(tmp_path / "falta.kicad_pcb")}])
    by_id = {e["id"]: e for e in events}
    assert by_id[1]["type"] == "fab" and by_id[1]["action"] == "overview"
    assert next(o for o in by_id[2]["options"] if o["key"] == "mask_color")["text"] == "negra"
    assert by_id[3]["type"] == "error" and by_id[3]["text"].startswith("Guarda la placa")


def test_opening_the_order_creates_its_file(pcb):
    panel.open_file(str(pcb))
    file = pcb.parent / "placa.kicad_fab"
    assert file.is_file() and not panel.overview(str(pcb))["configured"]     # nadie eligió nada todavía


def test_an_order_from_before_becomes_the_new_file(pcb):
    old = pcb.parent / "placa.fab.json"
    old.write_text(json.dumps({"options": {"surface": "ENIG"}}), encoding="utf-8")
    assert FabProject(pcb).configured
    panel.open_file(str(pcb))
    assert not old.exists() and FabProject(pcb).options.surface == "ENIG"
