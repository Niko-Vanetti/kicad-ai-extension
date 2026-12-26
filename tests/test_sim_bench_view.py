"""Lo que se ve de cada placa en la simulación real, sin KiCad: las piezas, sus pines y los modelos STL."""

import json
import struct

import pytest

from kicad_ai.sim import bench_view as view
from kicad_ai.sim import real
from kicad_ai.sim.panel import PanelSimError

BOARD = '''(kicad_pcb (version 20241229)
 (footprint "TerminalBlock_Phoenix:MKDS_1x02" (layer "F.Cu") (at 100 50 90)
  (property "Reference" "J2") (property "Value" "Motor")
  (fp_rect (start -3 -5) (end 8 5) (layer "F.CrtYd"))
  (pad "1" thru_hole rect (at 0 0 90) (size 2 2) (net 3 "M+") (pinfunction "Pin_1"))
  (pad "2" thru_hole oval (at 5 0 90) (size 2 2) (net "GND")))
 (footprint "LED_THT:LED_D5.0mm" (layer "F.Cu") (at 10 20)
  (property "Reference" "D1") (property "Value" "Verde") (pad "1" thru_hole rect (at 0 0) (size 2 2)))
 (footprint "Resistor_SMD:R_0603" (layer "B.Cu") (at 1 2) (property "Reference" "R1") (property "Value" "1k")
  (pad "1" smd rect (at -1 0) (size 1 1)) (pad "2" smd rect (at 1 0) (size 1 1)))
 (footprint "Button_Switch_THT:SW_PUSH_6mm" (layer "F.Cu") (at 5 5) (property "Reference" "SW1") (property "Value" "x")))
'''


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "casa"))


def test_parts_say_where_a_cable_goes():
    parts = {p["ref"]: p for p in view.parts_of(BOARD)}
    assert [parts[r]["kind"] for r in ("J2", "D1", "R1", "SW1")] == ["connector", "led", "", "switch"]
    one, two = parts["J2"]["pads"]
    assert (one["x"], one["y"], one["net"], one["name"]) == (100, 50, "M+", "Pin_1")
    assert (two["x"], two["y"], two["net"]) == (100, 45, "GND")      # girada 90°: el segundo pin queda arriba
    assert parts["J2"]["box"] == [-3, -5, 8, 5] and parts["R1"]["box"] == [-1.5, -0.5, 1.5, 0.5]
    assert parts["D1"]["color"] == "green" and parts["J2"]["mouth"] == [1, 0]
    assert view._kind("U2", "RF_Module:nRF24L01_Breakout", "nRF24L01") == view._kind("U1", "RF_Module:ESP32-WROOM-32") == "radio"


def test_board_without_anything_says_so(tmp_path):
    assert "no tiene PCB" in view.board_view(tmp_path / "a.kicad_pro")["note"]
    (tmp_path / "a.kicad_pcb").write_text('(kicad_pcb\n\t(layers\n\t\t(25 "Edge.Cuts" user)\n\t)\n)', encoding="utf-8")
    assert "vacía" in view.board_view(tmp_path / "a.kicad_pcb")["note"]


def test_model_is_made_once_and_again_when_the_board_changes(tmp_path, monkeypatch):
    made = []

    def export(pcb, out, cli, *options):
        made.append(pcb.name)
        head = json.dumps({"nodes": [{"name": "J2", "children": [1]}, {"mesh": 0}]}).encode()
        out.write_bytes(struct.pack("<4sIII4s", b"glTF", 2, 0, len(head), b"JSON") + head)

    monkeypatch.setattr(view, "_export", export)
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text(BOARD, encoding="utf-8")
    first = view.board_view(pcb)
    assert view.board_view(pcb) == first and made == ["a.kicad_pcb"]
    assert {p["ref"]: p["model"] for p in first["parts"]} == {"J2": True, "D1": False, "R1": False, "SW1": False}
    pcb.write_text(BOARD + "\n", encoding="utf-8")
    assert view.board_view(pcb)["glb"] != first["glb"] and len(made) == 2
    assert len(list(view.cache_folder().glob("*.glb"))) == 1         # la de antes no se queda ocupando sitio


def test_stl_text_and_binary_give_the_same_model(tmp_path):
    corners = [(0, 0, 0), (10, 0, 0), (0, 20, 5)]
    (tmp_path / "t.stl").write_text("solid a\nfacet normal 0 0 1\nouter loop\n" + "".join(
        "vertex {} {} {}\n".format(*c) for c in corners) + "endloop\nendfacet\nendsolid a", encoding="ascii")
    (tmp_path / "b.stl").write_bytes(b" " * 80 + struct.pack("<I12f", 1, 0, 0, 1, *(v for c in corners for v in c)) + b"\0\0")
    one, two = (open(view.thing_model(tmp_path / n), "rb").read() for n in ("t.stl", "b.stl"))
    assert one[-36:] == two[-36:] == struct.pack("<9f", *(v for c in corners for v in c))
    (tmp_path / "x.stl").write_bytes(b"solid nada")
    with pytest.raises(PanelSimError, match="dañado"):
        view.thing_model(tmp_path / "x.stl")
    with pytest.raises(PanelSimError, match="STEP"):
        view.thing_model(__file__)


def test_things_travel_with_the_project(tmp_path):
    project = tmp_path / "p.kicad_pro"
    project.write_text("{}", encoding="utf-8")
    (tmp_path / "caja.stl").write_text("", encoding="utf-8")
    real.save_scene(project, {"boards": [], "things": [{"name": "Caja", "file": str(tmp_path / "caja.stl"), "at": [1, 2, 3]}]})
    assert json.loads(real.scene_file(project).read_text(encoding="utf-8"))["things"][0]["file"] == "caja.stl"
    assert real.load_scene(project)["things"] == [{"name": "Caja", "file": str(tmp_path / "caja.stl"), "at": [1, 2, 3]}]


def test_bridge_sends_each_board_and_ends(tmp_path, monkeypatch):
    import time
    from kicad_ai.panel_bridge import PanelBridge
    project = tmp_path / "p.kicad_pro"
    project.write_text("{}", encoding="utf-8")
    events = []
    PanelBridge(events.append).handle({"id": 4, "cmd": "real", "action": "view", "project": str(project), "scene": {
        "boards": [{"name": "p", "path": str(project)}], "things": [{"name": "Caja", "file": str(tmp_path / "no.stl")}]}})
    end = time.monotonic() + 5
    while not any(e["type"] == "done" for e in events) and time.monotonic() < end:
        time.sleep(0.01)
    assert [(e["type"], e.get("name")) for e in events] == [("real_board", "p"), ("real_thing", "Caja"), ("done", None)]
    assert "no.stl" in events[1]["note"]
