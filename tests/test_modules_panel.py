"""Pruebas de la pestaña Módulos (kicad_ai/modules/panel.py), sin KiCad abierto.

El proyecto se arma como lo deja la IA: hoja del módulo en el esquema con las
bibliotecas de prueba de KiCad 10. La placa se escribe como queda tras pasar el
esquema a la PCB y, en algunas pruebas, con el módulo ya colocado y guardado.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from kicad_ai.modules import panel  # noqa: E402
from kicad_ai.modules.kicad_libs import LibIndex  # noqa: E402
from kicad_ai.modules.mating import plan as make_plan  # noqa: E402
from kicad_ai.modules.schematic import add_module_sheet, load_records  # noqa: E402
from kicad_ai.modules.spec import parse_spec  # noqa: E402
from module_board import module_board  # noqa: E402
from test_modules import VARS, full_spec, new_project  # noqa: E402


@pytest.fixture
def project(tmp_path):
    new_project(tmp_path)
    ix = LibIndex(tmp_path, VARS, use_global=False)
    spec, _, _ = parse_spec(full_spec())
    add_module_sheet(tmp_path, spec, make_plan(spec, ix), ix,
                     connections={"VBAT": "+BATT", "M1": "MOTOR1"})
    rec = load_records(tmp_path)[0]
    return tmp_path, rec, ix


def test_no_project_open():
    with pytest.raises(ValueError, match="guarda el proyecto"):
        panel.overview("", "", "pcbnew")


def test_project_without_modules(tmp_path):
    new_project(tmp_path)
    out = panel.overview("", str(tmp_path / "demo.kicad_sch"), "eeschema")
    assert out["modules"] == [] and out["detail"] is None
    assert out["can_place"]["ok"] is False


def test_module_not_on_the_board_yet(project):
    proj, rec, _ = project
    out = panel.overview("", str(proj / "demo.kicad_sch"), "eeschema")
    row = out["modules"][0]
    assert row["instance"] == rec["sheet"]["instance"]
    assert row["name"] == "ESC 4 en 1 de ejemplo"
    assert row["refs"] == "J1, J2, H1, H2, H3, H4"
    assert row["state"] == "missing" and row["state_text"] == "Falta pasarlo a la PCB"
    d = out["detail"]
    assert d["subtitle"] == "Ejemplo ESC4IN1-DEMO · 36 mm × 36 mm · 4,5 mm de alto"
    assert d["datasheet"] == "Datos del datasheet, revisión demo"
    parts = {p["key"]: p for p in d["parts"]}
    assert parts["J1"]["check"].startswith("Va por cable")
    assert parts["J2"]["tone"] == "warn" and "juego de acople" in parts["J2"]["check"]
    assert parts["MH1"]["check"].startswith("Tornillo M3: agrando el agujero a 3,3 mm")
    assert all(p["aside"] == "No está en la PCB" for p in d["parts"])
    sig = {s["name"]: s for s in d["signals"]}
    assert sig["VBAT"]["where"] == "Unida a +BATT" and sig["GND"]["where"] == "Tierra común"
    assert sig["SDA"]["tone"] == "warn"
    assert "NC1" not in sig
    assert [m["ref"] for m in d["models"]] == ["J1", "J2"]
    assert any("juego de acople" in m for m in d["missing"])
    assert out["can_place"] == {"ok": False, "why": "Para colocarlo abre el editor de PCB."}


def test_module_on_the_board_but_not_placed(project):
    proj, rec, ix = project
    pcb = module_board(proj / "demo.kicad_pcb", rec, ix)
    out = panel.overview(str(pcb), "", "pcbnew")
    assert out["modules"][0]["state"] == "unplaced"
    assert out["board_center"] == {"x": 40.0, "y": 30.0}
    d = out["detail"]
    assert d["place"] == {"x": 40.0, "y": 30.0, "rotation": 0, "side": "top"}
    assert d["placed_before"] is False
    assert all(p["aside"] == "En la PCB" for p in d["parts"])


@pytest.mark.parametrize("rotation", [0, 90])
def test_placed_and_saved_board_fits(project, rotation):
    proj, rec, ix = project
    where = {"x": 40.0, "y": 30.0, "rotation": rotation, "side": "top"}
    pcb = module_board(proj / "demo.kicad_pcb", rec, ix, placement=where)
    panel.save_place(proj, rec["sheet"]["instance"], **where)
    saved_at = panel._load_place(proj, rec["sheet"]["instance"])["at"] + 1
    os.utime(pcb, (saved_at, saved_at))  # guardada después de colocar
    out = panel.overview(str(pcb), "", "pcbnew")
    assert out["modules"][0]["state"] == "placed"
    assert out["modules"][0]["state_text"] == "Encaja"
    asides = {p["key"]: p["aside"] for p in out["detail"]["parts"]}
    assert asides == {"J1": "Por cable", "J2": "Encaja", "MH1": "Encaja", "MH2": "Encaja",
                      "MH3": "Encaja", "MH4": "Encaja"}
    assert out["detail"]["placed_before"] is True
    assert out["detail"]["place"]["rotation"] == rotation


def test_moved_socket_is_reported(project):
    proj, rec, ix = project
    where = {"x": 40.0, "y": 30.0, "rotation": 0, "side": "top"}
    # el zócalo J2 quedó medio milímetro a la derecha
    pcb = module_board(proj / "demo.kicad_pcb", rec, ix, placement=where,
                       shift={"J2": (0.5, 0.0)})
    panel.save_place(proj, rec["sheet"]["instance"], **where)
    saved_at = panel._load_place(proj, rec["sheet"]["instance"])["at"] + 1
    os.utime(pcb, (saved_at, saved_at))
    out = panel.overview(str(pcb), "", "pcbnew")
    assert out["modules"][0]["state"] == "moved"
    parts = {p["key"]: p for p in out["detail"]["parts"]}
    assert parts["J2"]["aside"] == "Movido 0,5 mm" and parts["J2"]["aside_tone"] == "bad"
    assert parts["MH1"]["aside"] == "Encaja"


def test_placed_but_board_not_saved(project):
    proj, rec, ix = project
    pcb = module_board(proj / "demo.kicad_pcb", rec, ix)
    os.utime(pcb, (1, 1))
    panel.save_place(proj, rec["sheet"]["instance"], 40, 30, 0, "top")
    out = panel.overview(str(pcb), "", "pcbnew")
    assert out["modules"][0]["state"] == "unsaved"
    assert all(p["aside"] == "En la PCB" for p in out["detail"]["parts"])


def test_place_needs_the_kicad_api(project, monkeypatch):
    proj, rec, ix = project
    pcb = module_board(proj / "demo.kicad_pcb", rec, ix)
    monkeypatch.delenv("KICAD_API_SOCKET", raising=False)
    with pytest.raises(RuntimeError, match="servidor de API"):
        panel.place(str(pcb), "", "pcbnew", rec["sheet"]["instance"], 40, 30)
    assert not panel._place_path(proj, rec["sheet"]["instance"]).exists()


def test_select_another_module_keeps_the_first_when_unknown(project):
    proj, rec, _ = project
    out = panel.overview("", str(proj / "demo.kicad_sch"), "eeschema", instance="otro")
    assert out["selected"] == rec["sheet"]["instance"]


def test_saved_placement_file(project):
    proj, rec, _ = project
    panel.save_place(proj, rec["sheet"]["instance"], 10, 20, 90, "bottom")
    data = json.loads(panel._place_path(proj, rec["sheet"]["instance"]).read_text())
    assert (data["x"], data["y"], data["rotation"], data["side"]) == (10.0, 20.0, 90.0, "bottom")
