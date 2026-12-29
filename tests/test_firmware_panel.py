"""Pruebas de la pestaña Firmware (kicad_ai/firmware_panel.py), sin ESP-IDF ni QEMU.

La placa es el ESP32-C3 suelto de netlist_fixtures pasado a cobre (.kicad_pcb), así
que no hace falta kicad-cli. La corrida usa el simulador propio, que se compila con
el compilador de C de la PC; si no hay, esa prueba se salta.
"""

from __future__ import annotations

import json
import shutil
import time

import pytest

from firmware import zigcc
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
    assert out["target"] == {"id": "esp32c3", "name": "ESP32-C3"}
    assert out["upload"]["ok"] and out["upload"]["source"] == "pcb"
    assert out["upload"]["via"] == "USB-Serial/JTAG del chip"
    assert out["folder"]["shown"] == "firmware" and not out["folder"]["exists"]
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


def test_the_code_folder_is_saved_and_the_chip_comes_from_the_drawing(board):
    out = fw.set_value(str(board), "", "pcbnew", "folder", str(board.parent / "codigo"))
    assert out["folder"]["shown"] == "codigo" and out["target"]["id"] == "esp32c3"
    path = board.parent / "placa.fw.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == {"target": None, "mcu": None, "folder": "codigo", "plug": None}
    # Un archivo de antes, con ajustes que ya no existen y otro chip: manda el esquema.
    path.write_text(json.dumps({**saved, "target": "esp32s3", "level": "qemu"}), encoding="utf-8")
    assert fw.overview(str(board), "", "pcbnew")["target"]["id"] == "esp32c3"
    for key in ("target", "level", "duration_ms"):
        with pytest.raises(ValueError):
            fw.set_value(str(board), "", "pcbnew", key, "x")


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
    fw.plug(str(board), "", "pcbnew", "usb", "J1")
    with pytest.raises(FirmwareError, match="No hay código en firmware"):
        fw.live_start(str(board), "", "pcbnew")


def wait_for(session, ready, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        now = fw.live_status(session)["session"]
        if ready(now):
            return now
        time.sleep(0.05)
    raise AssertionError(now)


HAS_CC = zigcc.installed_zig() or shutil.which("gcc") or shutil.which("clang")


@pytest.mark.skipif(not HAS_CC, reason="hace falta un compilador de C")
def test_new_blink_project_stays_on_and_moves_the_led(board):
    out = fw.new_project(str(board), "", "pcbnew")
    assert out["blink_gpio"] == 2                       # GPIO2 va a /LED
    assert "main/main.c" in out["created"] and out["folder"]["kind"] == "idf"
    with pytest.raises(FirmwareError, match="arrastra «Cable USB» hasta J1"):
        fw.live_start(str(board), "", "pcbnew")
    fw.plug(str(board), "", "pcbnew", "usb", "J1")
    session = fw.live_start(str(board), "", "pcbnew")["session"]["id"]
    try:
        now = wait_for(session, lambda s: len(s["serial"]) >= 2 and s["pins_by_net"])
        assert now["running"] and any("GPIO2=" in line for line in now["serial"])
        led = now["pin_rows"][0]
        assert (led["gpio"], led["net"]) == (2, "/LED") and led["level"] in (0, 1)
        json.dumps(now)
    finally:
        assert fw.live_stop(session) == {"stopped": [session]}


@pytest.mark.skipif(not HAS_CC, reason="hace falta un compilador de C")
def test_the_console_goes_both_ways(board):
    folder = board.parent / "firmware"
    folder.mkdir()
    (folder / "eco.ino").write_text("""
void setup() { Serial.begin(115200); Serial.print("Orden: "); }
void loop() {
  if (Serial.available()) {
    String s = Serial.readStringUntil('\\n');
    Serial.println("recibi " + s);
  }
  delay(10);
}
""", encoding="utf-8")
    fw.plug(str(board), "", "pcbnew", "usb", "J1")
    session = fw.live_start(str(board), "", "pcbnew")["session"]["id"]
    try:
        wait_for(session, lambda s: s["serial_open"] == "Orden: ")
        fw.live_serial(session, "hola\n")
        now = wait_for(session, lambda s: s["serial_total"] >= 1)
        assert now["serial"][-1].rstrip() == "Orden: recibi hola"
    finally:
        fw.live_stop(session)
    with pytest.raises(FirmwareError, match="apagada"):
        fw.live_serial(session, "x")
