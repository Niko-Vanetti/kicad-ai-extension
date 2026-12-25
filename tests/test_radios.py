"""Las radios de una placa: por dónde llegan al ESP32, su consumo y las direcciones."""

from __future__ import annotations

from kicad_ai.sim import radios
from kicad_ai.sim.circuit import Circuit
from kicad_ai.sim.schematic import Component, Pin

NAMES = {"1": "GND", "2": "VCC", "3": "CE", "4": "~{CSN}", "5": "SCK", "6": "MOSI", "7": "MISO", "8": "IRQ"}


def module(**nets) -> Component:
    default = {"GND": "GND", "VCC": "+3V3", "CE": "/CE", "CSN": "/CSN", "SCK": "/SCK", "MOSI": "/MOSI", "MISO": "/MISO", "IRQ": ""}
    default.update(nets)
    return Component("U2", "NRF24L01_Breakout", part="NRF24L01_Breakout", pins={
        n: Pin(n, f, "", default[f.strip("~{}")]) for n, f in NAMES.items()})


PINS = {"GPIO4": "/CE", "GPIO5": "/CSN", "GPIO18": "/SCK", "GPIO23": "/MOSI", "GPIO19": "/MISO_MCU"}


def test_the_wiring_comes_from_the_schematic_even_through_a_series_resistor():
    r = Component("R1", "33", pins={"1": Pin("1", "", "", "/MISO"), "2": Pin("2", "", "", "/MISO_MCU")})
    chips = radios.spi_chips({"U2": module(), "R1": r}, PINS)
    assert chips == "nrf24:ce=4,csn=5,irq=-1,sck=18,mosi=23,miso=19"
    assert radios.missing({"U2": module()}, chips) == []


def test_a_wire_that_does_not_reach_the_chip_is_told():
    parts = {"U2": module()}
    assert "MISO no llega" in radios.missing(parts, radios.spi_chips(parts, PINS))[0]


def test_the_radio_loads_its_supply_unless_it_has_a_model():
    circuit = Circuit.from_spice("t\nXU2 0 +3V3 a b c d e f __U2\n.end")
    circuit.parts[0].ref = "U2"
    assert radios.add_radios(circuit, {"U2": module()}, set()) == set()
    assert radios.add_radios(circuit, {"U2": module()}, {"U2"}) == {"U2"}
    assert [(p.ref, p.rest) for p in circuit.parts] == [("RU2_radio", "244")]


def test_each_board_gets_the_address_the_other_one_writes(tmp_path):
    for name, code in (("Control", "uint8_t carro[] = {0x24, 0x6F, 0x28, 0xAB, 0xCD, 0xEF}; uint8_t t[]={0xFF,0xFF,0xFF,0xFF,0xFF,0xFF};"),
                       ("Carro", "// sin direcciones")):
        (tmp_path / name).mkdir()
        (tmp_path / name / f"{name}.ino").write_text(code, encoding="utf-8")
    got = radios.addresses({"Control": tmp_path / "Control", "Carro": tmp_path / "Carro", "Base": None})
    assert got["Carro"] == "24:6f:28:ab:cd:ef"
    assert len(set(got.values())) == 3
    assert radios.addresses({"Control": tmp_path / "Control", "Carro": None}, {"Carro": "24:6F:28:01:02:03"})["Carro"] == "24:6f:28:01:02:03"
