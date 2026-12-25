"""El cable para subir el código: un USB mal hecho no deja comunicarse."""

from __future__ import annotations

import pytest

from firmware.upload import check_upload
from netlist_fixtures import c3_board, c6_module

USB = {"kind": "usb", "ref": "J1"}


def check(text, plug=USB, target="esp32c3"):
    report = check_upload(text, target, plug=plug)
    said = " ".join([*report.problems, *(p for path in report.paths for p in path.problems)])
    return report.ok, said


def test_a_good_usb_uploads():
    assert check(c3_board())[0]


@pytest.mark.parametrize("text, reason", [
    (c3_board(swap_usb=True), "D"),
    (c3_board(cc_pulldowns=False), "CC1 y CC2 de J1"),
    (c3_board().replace('(comp (ref "R3") (value "5.1k")', '(comp (ref "R3") (value "56k")'), "5,1 kΩ"),
    (c3_board().replace('(node (ref "J1") (pin "A4")', '(node (ref "R9") (pin "A4")'), "VBUS"),
    (c3_board(usb=False), "J1"),
])
def test_a_badly_wired_usb_does_not_upload(text, reason):
    ok, said = check(text)
    assert not ok and reason in said


def test_the_usb_ground_must_reach_the_board():
    text = c3_board().replace('      (node (ref "J1") (pin "A1") (pinfunction "GND") (pintype "passive"))\n', "")
    text = text.replace('  ))\n', '    (net (code "99") (name "Net-(J1-GND)") (class "Default")\n'
                        '      (node (ref "J1") (pin "A1") (pinfunction "GND") (pintype "passive"))\n    )\n  ))\n')
    ok, said = check(text)
    assert not ok and "GND de J1" in said


def in_series(value):
    """La línea D+ pasa por una resistencia antes de llegar al chip."""
    text = c3_board().replace('(node (ref "U1") (pin "26")', '(node (ref "R20") (pin "1")')
    text = text.replace('  (components\n', f'  (components\n    (comp (ref "R20") (value "{value}") '
                        '(libsource (lib "Device") (part "R") (description "")))\n')
    return text.replace('  ))\n', '    (net (code "98") (name "/DP_MCU") (class "Default")\n'
                        '      (node (ref "R20") (pin "2") (pintype "passive"))\n'
                        '      (node (ref "U1") (pin "26") (pinfunction "GPIO19") (pintype "bidirectional"))\n'
                        '    )\n  ))\n')


def test_series_resistors():
    assert check(in_series("22"))[0]
    ok, said = check(in_series("1k"))
    assert not ok and "R20" in said


def test_a_cable_needs_its_own_connector():
    assert not check(c3_board(), {"kind": "serial", "ref": "J1"})[0]
    assert not check(c3_board(), {"kind": "usb", "ref": "U1"})[0]


def test_a_module_without_usb_is_blocked_with_the_cable_on():
    assert not check(c6_module(), USB, "esp32c6")[0]
