"""Una pieza sin modelo no deja sin simular el resto (kicad_ai/sim/standins.py)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from kicad_ai.sim import panel  # noqa: E402
from kicad_ai.sim.circuit import Circuit  # noqa: E402
from kicad_ai.sim.engine import find_library  # noqa: E402
from kicad_ai.sim.schematic import Component, Pin  # noqa: E402
from kicad_ai.sim.standins import fill_missing  # noqa: E402
from kicad_ai.sim.stimulus import fill_stimulus  # noqa: E402
from test_sim_panel import fake_kicad_cli  # noqa: E402

needs_library = pytest.mark.skipif(find_library() is None, reason="hace falta la biblioteca de ngspice")


def piece(ref, value, lib, part, pins, description=""):
    """`pins`: {número: (función, red)}"""
    return Component(ref, value, lib=lib, part=part, fields={"Description": description},
                     pins={n: Pin(n, f, "passive", net) for n, (f, net) in pins.items()})


# Una placa corriente: USB-C con su protección, regulador, LED, pulsador, ESP32 y un chip sin modelo.
PIECES = [
    piece("J1", "USB-C", "Connector", "USB_C_Receptacle", {"A4": ("VBUS", "/VBUS"), "A7": ("D-", "/CONN"),
                                                           "A1": ("GND", "GND")}),
    piece("U1", "USBLC6-2SC6", "Power_Protection", "USBLC6-2SC6",
          {"1": ("I/O1_1", "/CONN"), "6": ("I/O1_6", "/DM"), "2": ("GND_2", "GND"), "5": ("VBUS_5", "/VBUS")},
          "Very low capacitance ESD protection diode"),
    piece("U2", "AMS1117-3.3", "Regulator_Linear", "AMS1117-3.3",
          {"1": ("GND_1", "GND"), "2": ("VO_2", "+3V3"), "3": ("VI_3", "/VBUS")},
          "1A Low Dropout regulator, positive, 3.3V fixed output, SOT-223"),
    piece("U3", "ESP32-C6-MINI-1", "RF_Module", "ESP32-C6-MINI-1", {"3": ("3V3_3", "+3V3"), "5": ("IO2_5", "/IN")}),
    piece("U4", "DRV8833", "Driver_Motor", "DRV8833PW", {"1": ("VM", "+3V3"), "2": ("OUT1", "/M")}),
    piece("SW1", "BOOT", "Switch", "SW_Push", {"1": ("1", "GND"), "2": ("2", "/IN")}),
    piece("D1", "PWR_3V3", "Device", "LED_Small", {"1": ("K_1", "GND"), "2": ("A_2", "/A")}, "Light emitting diode"),
]
NETLIST = """.title placa
J1 __J1
U1 __U1
U2 __U2
U3 __U3
U4 __U4
SW1 __SW1
D1 GND /A PWR_3V3
R1 +3V3 /A 330
R2 /DM GND 1Meg
R3 /IN +3V3 10k
C1 +3V3 GND 10u
.end
"""


@pytest.fixture
def board(tmp_path, monkeypatch):
    path = tmp_path / "placa.kicad_sch"
    path.write_text("(kicad_sch)", encoding="utf-8")
    monkeypatch.setattr(panel, "components_of", lambda *_: {c.ref: c for c in PIECES})
    return str(path), fake_kicad_cli(tmp_path, NETLIST)


@needs_library
def test_an_ordinary_board_simulates_without_asking_for_models(board):
    out = panel.simulate_schematic(board[0], "op", ["+3V3"], board[1])
    volts = {v["name"].lower(): v["value"] for v in out["values"]}
    assert volts["+3v3"] == pytest.approx(3.3, abs=0.02)            # la pone el regulador, no una fuente
    assert volts["/a"] == pytest.approx(1.9, abs=0.2)               # el LED conduce
    said = " · ".join(out["assumed"])
    assert "+3V3:" not in said and "U2 regulador ideal de 3,3 V" in said
    assert "fuera, por no tener modelo, U4 (DRV8833)" in said       # y no se inventa cómo funciona
    assert "U3 apagado" in said
    assert not re.search(r"\b(SW1|J1)\b", said)


def test_what_is_left_out_is_said_first_and_the_esp32_is_not_missing(board):
    ready = panel.prepare(board[0], kicad_cli=board[1])
    assert (ready.left_out, ready.mcus) == (["U4"], ["U3"])
    assert ready.assumed[0].startswith("fuera")
    assert [s.ref for s in ready.switches] == ["SW1"]


def _run(circuit, analysis=".op"):
    from kicad_ai.sim.engine import simulate
    return {k: v[-1] for k, v in simulate(circuit.to_spice(analysis, save_currents=False)).vectors.items()}


@needs_library
@pytest.mark.parametrize("value, description, pins, vin, load, want", [
    ("LM7805", "Positive 1A 35V Linear Regulator, Fixed Output 5V", ("IN", "GND", "OUT"), 12, 100, 5.0),
    ("LM7805", "Positive 1A 35V Linear Regulator, Fixed Output 5V", ("IN", "GND", "OUT"), 5, 1e3, 3.3),   # sin margen
    ("LM7905", "Negative 1A 35V Linear Regulator, Fixed Output -5V", ("VI", "GND", "VO"), -12, 100, -5.0),
    ("AMS1117-3.3", "1A Low Dropout regulator, 3.3V fixed output", ("VI", "GND", "VO"), 5, 1.65, 1.65),   # 2 A no los da
])
def test_a_linear_regulator(value, description, pins, vin, load, want):
    names = dict(zip(pins, ("/in", "GND", "/out")))
    part = piece("U1", value, "Regulator_Linear", value, {str(i): (f, n) for i, (f, n) in enumerate(names.items())},
                 description)
    circuit = Circuit.from_spice(f"t\nU1 __U1\nV1 /in 0 {vin}\nR1 /out 0 {load}\n.end")
    assert fill_missing(circuit, {"U1": part}).out == []
    assert _run(circuit)["v(/out)"] == pytest.approx(want, abs=0.06)


def test_a_switching_converter_is_not_taken_for_a_linear_one():
    part = piece("U1", "TPS54331", "Regulator_Switching", "TPS54331",
                 {"1": ("VIN", "/in"), "2": ("GND", "GND"), "3": ("PH", "/sw"), "4": ("VOUT", "+5V")})
    circuit = Circuit.from_spice("t\nU1 __U1\nV1 /in 0 12\nR1 +5V 0 100\n.end")
    assert fill_missing(circuit, {"U1": part}).out == ["U1"]
    assert fill_stimulus(circuit) == ["+5V: 5 V"]                   # el resto recibe su tensión


@needs_library
def test_discrete_parts_without_model():
    parts = [piece("Q1", "2N7002", "Transistor_FET", "2N7002", {"1": ("G", "/g"), "2": ("S", "GND"), "3": ("D", "/d")},
                   "N-Channel MOSFET, SOT-23"),
             piece("F1", "500mA", "Device", "Fuse", {"1": ("", "/in"), "2": ("", "/f")}),
             piece("Y1", "16MHz", "Device", "Crystal", {"1": ("1", "/g"), "2": ("2", "/d")})]
    circuit = Circuit.from_spice("t\nQ1 __Q1\nF1 __F1\nY1 __Y1\nV1 /in 0 5\nV2 /g 0 3.3\nR1 /f /d 1k\n.end")
    done = fill_missing(circuit, {p.ref: p for p in parts})
    assert done.out == ["Y1"] and len(done.simple) == 2
    volts = _run(circuit)
    assert volts["v(/f)"] == pytest.approx(5, abs=0.01) and volts["v(/d)"] < 0.1


def test_a_written_model_is_respected():
    circuit = Circuit.from_spice("t\n.model __D1 D(IS=1n)\n.model __Q1 VDMOS NCHAN(VTO=1)\nD1 0 a __D1\n"
                                 "MQ1 a b 0 __Q1 m=0.5\nR1 a 0 1k\n.end")
    before = [p.to_line() for p in circuit.parts]
    parts = [piece("D1", "SS14", "Device", "D", {"1": ("K", "a"), "2": ("A", "GND")}),
             piece("Q1", "AO3400A", "Transistor_FET", "AO3400A", {"1": ("G", "b"), "2": ("S", "GND"), "3": ("D", "a")})]
    assert fill_missing(circuit, {p.ref: p for p in parts}).lines() == []
    assert [p.to_line() for p in circuit.parts] == before


def test_an_input_connector_feeds_its_rail():
    def fed(net, value):
        circuit = Circuit.from_spice(f"t\nR1 {net} 0 1k\n.end")
        return fill_stimulus(circuit, components={"J1": piece("J1", value, "Connector", "Screw_Terminal",
                                                              {"1": ("Pin_1", net), "2": ("Pin_2", "GND")})})
    assert fed("/Placa/VM", "VM_5V_9V") == ["VM: 5 V"]
    assert fed("VIN", "Entrada 12V") == ["VIN: 12 V"]
    assert fed("VBAT", "Pila") == ["VBAT: 3,7 V"]
    assert fed("/SENSOR", "Entrada 12V") == []                      # no parece una alimentación
    assert fill_stimulus(Circuit.from_spice("t\nR1 VIN 0 1k\n.end"), components={}) == []
