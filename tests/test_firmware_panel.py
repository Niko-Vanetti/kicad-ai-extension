"""Pruebas de la pestaña Firmware (kicad_ai/firmware_panel.py), sin ESP-IDF ni QEMU.

La placa es el ESP32-C3 suelto de netlist_fixtures pasado a cobre (.kicad_pcb), así
que no hace falta kicad-cli. La corrida usa el simulador propio, que se compila con
el compilador de C de la PC; si no hay, esa prueba se salta.
"""

from __future__ import annotations

import json
import shutil

import pytest

from firmware.manager import FirmwareError
from kicad_ai import firmware_panel as fw
from netlist_fixtures import c3_board
from pcb_fixtures import pcb_from_netlist


@pytest.fixture
def board(tmp_path):
    path = tmp_path / "placa.kicad_pcb"
    path.write_text(pcb_from_netlist(c3_board()), encoding="utf-8")
    return path


def test_needs_a_saved_file(tmp_path):
    with pytest.raises(FileNotFoundError, match="Guarda el esquema o la placa"):
        fw.overview(str(tmp_path / "no.kicad_pcb"), "", "pcbnew")


def test_overview_finds_the_chip_and_checks_the_copper(board):
    out = fw.overview(str(board), "", "pcbnew")
    assert out["source"] == {"path": str(board), "name": "placa.kicad_pcb", "kind": "pcb"}
    assert out["mcu"]["ref"] == "U1" and out["mcu"]["kind"] == "chip"
    assert out["target"] == {"id": "esp32c3", "name": "ESP32-C3", "chosen": False}
    assert out["upload"]["ok"] and out["upload"]["source"] == "pcb"
    assert out["upload"]["via"] == "USB-Serial/JTAG del chip"
    assert out["folder"]["shown"] == "firmware" and not out["folder"]["exists"]
    assert [lv["id"] for lv in out["levels"]] == ["auto", "qemu_gpio", "qemu", "host"]
    assert {t["name"] for t in out["tools"]} >= {"ESP-IDF", "Compilador de la PC"}
    assert not (board.parent / "placa.fw.json").exists()      # leer no escribe nada
    json.dumps(out)


def test_broken_usb_on_the_copper_says_why(tmp_path):
    path = tmp_path / "rota.kicad_pcb"
    path.write_text(pcb_from_netlist(c3_board(), drop=("/USB_D-",)), encoding="utf-8")
    out = fw.overview(str(path), "", "pcbnew")
    assert not out["upload"]["ok"]
    usb = next(p for p in out["upload"]["paths"] if p["path"] == "usb_serial_jtag")
    assert not usb["ok"] and usb["problems"]
    assert out["upload"]["summary"].startswith("No se puede subir a U1")


def test_choices_are_saved_next_to_the_project(board):
    out = fw.set_value(str(board), "", "pcbnew", "target", "esp32s3")
    assert out["target"]["id"] == "esp32s3" and out["target"]["chosen"]
    # El chip del esquema es un C3: la revisión lo dice como en la placa real.
    assert "firmware es para ESP32-S3" in " ".join(out["upload"]["problems"])
    fw.set_value(str(board), "", "pcbnew", "level", "host")
    fw.set_value(str(board), "", "pcbnew", "duration_ms", 1000)
    out = fw.set_value(str(board), "", "pcbnew", "folder", str(board.parent / "codigo"))
    assert out["folder"]["shown"] == "codigo" and out["level"] == "host"
    saved = json.loads((board.parent / "placa.fw.json").read_text(encoding="utf-8"))
    assert saved == {"target": "esp32s3", "mcu": None, "folder": "codigo", "level": "host",
                     "duration_ms": 1000, "plug": None}
    with pytest.raises(ValueError):
        fw.set_value(str(board), "", "pcbnew", "level", "wokwi")
    with pytest.raises(KeyError):
        fw.set_value(str(board), "", "pcbnew", "target", "esp99")


def test_the_cable_goes_in_its_connector_and_comes_out(board):
    where = (str(board), "", "pcbnew")
    out = fw.overview(*where)
    assert out["needs_plug"] and out["plug"] is None
    assert [(p["ref"], p["kind"]) for p in out["ports"]] == [("J1", "usb")]
    for kind, ref in (("serial", "J1"), ("usb", "R1"), ("usb", "J9"), ("hdmi", "J1")):
        with pytest.raises(FirmwareError):
            fw.plug(*where, kind, ref)
    out = fw.plug(*where, "usb", "J1")
    assert out["plug"] == {"kind": "usb", "ref": "J1", "name": "Cable USB"} and out["upload"]["ok"]
    assert not out["needs_plug"]
    assert fw.plug(*where)["needs_plug"]


def test_run_without_code_explains(board):
    with pytest.raises(FirmwareError, match="No hay código en firmware"):
        fw.run(str(board), "", "pcbnew")


@pytest.mark.skipif(not (shutil.which("gcc") or shutil.which("clang") or shutil.which("cc")),
                    reason="hace falta un compilador de C")
def test_new_blink_project_runs_and_moves_the_led(board):
    out = fw.new_project(str(board), "", "pcbnew")
    assert out["blink_gpio"] == 2                       # GPIO2 va a /LED
    assert "main/main.c" in out["created"] and out["folder"]["kind"] == "idf"
    fw.set_value(str(board), "", "pcbnew", "level", "host")
    fw.set_value(str(board), "", "pcbnew", "duration_ms", 1000)
    with pytest.raises(FirmwareError, match="arrastra «Cable USB» hasta J1"):
        fw.run(str(board), "", "pcbnew")
    fw.plug(str(board), "", "pcbnew", "usb", "J1")
    done = fw.run(str(board), "", "pcbnew")["run"]
    assert done["backend"] == "host" and done["exit_code"] == 0
    assert done["level_label"] == "Simulador propio"
    led = done["pins"][0]
    assert (led["gpio"], led["net"]) == (2, "/LED") and led["changes"] >= 2
    assert any("GPIO2=" in line for line in done["serial"])
    json.dumps(done)
