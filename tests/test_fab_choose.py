"""La compra antes de la placa, con una tienda y un KiCad de mentira."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kicad_ai.draw.link import EditorLink  # noqa: E402
from kicad_ai.fab import choose  # noqa: E402
from kicad_ai.fab.stock import JlcSearchSource  # noqa: E402
from kicad_ai.parts import easyeda  # noqa: E402
from kicad_ai.pcb import shopping  # noqa: E402


def row(lcsc, mfr, package, text, price=0.01, stock=100000, basic=False, **more):
    return {"lcsc": lcsc, "mfr": mfr, "package": package, "description": text, "price1": price, "stock": stock,
            "is_basic": basic, "is_preferred": False, **more}


def r(lcsc, ohms, package="0603", watts=0.1, tol=0.01, **more):
    return row(lcsc, f"R{lcsc}", package, f"{watts * 1000:g}mW {ohms:g}Ω ±{tol * 100:g}% {package}", resistance=ohms, tolerance_fraction=tol, **more)


def c(lcsc, farads, volts, kind="X7R", package="0603", **more):
    return row(lcsc, f"C{lcsc}", package, f"{volts:g}V {f"{farads * 1e12:g}pF" if farads < 1e-9 else f"{farads * 1e6:g}uF"} {kind} ±10% {package}", capacitance_farads=farads, voltage_rating=volts,
               temperature_coefficient=kind, tolerance_fraction=0.1, capacitor_type="ceramic", **more)


class Libs:
    fp = {"Connector_USB": None}
    _names = {"Capacitor_SMD": ["CP_Elec_6.3x5.4", "CP_Elec_6.3x7.7", "CP_Elec_8x10.5"], "Connector_USB": ["USB_C_Receptacle_HRO_TYPE-C-31-M-12"]}

    def footprint_names(self, lib):
        return self._names.get(lib, [])

    def footprint(self, name):
        pads = ["A1", "B1"] if "USB" in name else map(str, range(1, 10))
        return mock.Mock(pads=[{"number": n} for n in pads]) if name else None


def shop(parts, tables=None, found=None, **more):
    def fetch(url):
        path = url.split("tscircuit.com/")[1]
        name = path.split("/")[0]
        if name == "components":
            return {"components": found or []}
        rows = (tables or {}).get(name, [])
        return {name: [x for x in rows if ("is_basic=true" not in url or x["is_basic"]) and ("is_preferred=true" not in url or x["is_preferred"])]}
    needs = choose.needs_of(parts, more.pop("volts", None), more.pop("amps", None))
    return choose.shop(needs, JlcSearchSource(fetch=fetch), libs=Libs(), **more)


def part(ref, lib, value, *nets, **more):
    return {"ref": ref, "lib": lib, "value": value, "nets": [[str(i + 1), n] for i, n in enumerate(nets)], "footprint": "", "fields": {}, **more}


class ChooseTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("maker", ""), ("fetch", ValueError("sin red"))):
            p = mock.patch.object(easyeda, name, side_effect=value if isinstance(value, Exception) else None, return_value=value)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)

    def code(self, out, ref):
        return out.chosen[ref].info.lcsc

    def test_the_fee_makes_a_dearer_basic_part_cheaper(self):
        out = shop([part("R1", "Device:R", "10k", "A", "GND")], {"resistors": [r(1, 1e4, price1=0.0005), r(2, 1e4, basic=True, price1=0.002)]})
        self.assertEqual((self.code(out, "R1"), out.chosen["R1"].footprint), ("C2", "Resistor_SMD:R_0603_1608Metric"))

    def test_power_and_tolerance_are_met(self):
        rows = [r(1, 0.15, "0603", 0.1, basic=True), r(2, 0.15, "2512", 2, tol=0.05), r(3, 0.15, "2512", 2), r(4, 0.15, "1206", 3)]
        out = shop([part("R1", "Device:R", "0.15R 1W 1%", "A", "GND")], {"resistors": rows})
        self.assertEqual(self.code(out, "R1"), "C3")        # la 4 dice 3 W en un 1206: no es creíble

    def test_a_resistor_across_a_supply_gets_twice_its_power(self):
        rows = [r(1, 220, "0603", 0.1, basic=True), r(2, 220, "2512", 2)]
        out = shop([part("R1", "Device:R", "220", "+12V", "GND")], {"resistors": rows})
        self.assertEqual(self.code(out, "R1"), "C2")

    def test_ceramics_get_voltage_margin_and_a_stable_dielectric(self):
        rows = [c(1, 1e-5, 16, "X5R", "0805", basic=True), c(2, 1e-5, 50, "Y5V", "1206", basic=True), c(3, 1e-5, 25, "X5R", "0805")]
        out = shop([part("C1", "Device:C", "10uF", "+12V", "GND")], {"capacitors": rows})
        self.assertEqual(self.code(out, "C1"), "C3")

    def test_small_values_want_c0g_and_false_c0g_is_rejected(self):
        out = shop([part("C1", "Device:C", "18pF", "X1", "GND")], {"capacitors": [c(1, 18e-12, 50, "X7R", basic=True), c(2, 18e-12, 50, "C0G")]})
        self.assertEqual(self.code(out, "C1"), "C2")
        out = shop([part("C1", "Device:C", "10uF", "+5V", "GND")], {"capacitors": [c(1, 1e-5, 16, "C0G", "0805")]})
        self.assertEqual(out.ask[0]["refs"], ["C1"])

    def test_a_three_cell_battery_is_not_twelve_volts(self):
        need = choose.needs_of([part("J1", "Connector_Generic:Conn_01x02", "Batería_3S_12V", "VBAT", "GND"), part("C1", "Device:C", "1uF", "VBAT", "GND")])[1]
        self.assertAlmostEqual(need.volts, 12.6)
        self.assertEqual(choose.needs_of([part("C1", "Device:C", "1uF", "VBAT", "GND")], {"VBAT": 14.6})[0].volts, 14.6)

    def test_electrolytics_take_the_footprint_of_their_can(self):
        can = row(5, "RVT", "SMD,D6.3xL5.4mm", "47uF 25V ±20%", capacitance_farads=47e-6, voltage_rating=25, capacitor_type="electrolytic")
        out = shop([part("C1", "Device:C_Polarized", "47uF 25V", "+12V", "GND")], {"capacitors": [can]})
        self.assertEqual(out.chosen["C1"].footprint, "Capacitor_SMD:CP_Elec_6.3x5.4")

    def test_a_chip_is_its_number_and_its_maker(self):
        chip = part("U1", "Driver_Motor:DRV8870DDA", "DRV8870DDA", "A", footprint="Package_SO:X", fields={"Datasheet": "https://www.ti.com/lit/ds/drv8870.pdf"})
        rows = [row(1, "DRV8870DDAR", "ESOP-8", "3.5A", 0.1), row(2, "DRV8870DDAR", "HSOP-8", "3.6A", 0.3), row(3, "DRV8870DDAR-S", "ESOP-8", "3A", 0.05)]
        self.maker.side_effect = lambda code: {"C1": "Otra", "C2": "TI"}.get(code, "")
        self.assertEqual(self.code(shop([chip], found=rows), "U1"), "C2")
        self.maker.side_effect = lambda code: ""                # sin saber la marca no se compra: se pregunta
        self.assertEqual(shop([chip], found=rows).ask[0]["refs"], ["U1"])

    def test_the_coil_rating_is_the_lower_of_its_two_currents(self):
        rows = [row(1, "L1040A", "SMD,7x7mm", "10uH 4.5A 8A ±20%", 0.05, subcategory="Power Inductors"),
                row(2, "L1040B", "SMD,11x10mm", "10uH 7.5A 9A ±20%", 0.2, subcategory="Power Inductors")]
        self.fetch.side_effect = None
        self.fetch.return_value = {"pads": [{"num": "1", "x": -4, "y": 0}, {"num": "2", "x": 4, "y": 0}]}
        with mock.patch("kicad_ai.parts.shelf.keep_footprint", return_value="KiCad_AI:L1040B"):
            out = shop([part("L1", "Device:L", "10uH 7A", "SW", "OUT")], found=rows)
        self.assertEqual((self.code(out, "L1"), out.chosen["L1"].footprint), ("C2", "KiCad_AI:L1040B"))

    def test_a_shop_footprint_with_other_pin_numbers_is_refused(self):
        self.fetch.side_effect = None
        self.fetch.return_value = {"pads": [{"num": "A", "x": 0, "y": 0}, {"num": "K", "x": 1, "y": 0}]}
        out = shop([part("L1", "Device:L", "10uH 1A", "SW", "OUT")], found=[row(1, "LX", "SMD", "10uH 2A", subcategory="Power Inductors")])
        self.assertIn("no son los pines", out.ask[0]["por_que"])

    def test_nearly_sold_out_parts_are_not_chosen(self):
        out = shop([part("R1", "Device:R", "10k", "A", "GND")], {"resistors": [r(1, 1e4, stock=8)]}, boards=5)
        self.assertEqual((out.chosen, out.ask[0]["candidatas"][0]["lcsc"]), ({}, "C1"))

    def test_equal_parts_share_one_fee_and_the_bill_adds_up(self):
        out = shop([part(f"R{i}", "Device:R", "442k", "A", "B") for i in range(3)], {"resistors": [r(1, 442e3, price1=0.01), r(9, 430e3, basic=True)]})
        bill = choose.bill(out, 10, 3.0)
        self.assertEqual((bill["extendidas"], bill["cargos_usd"], bill["piezas_usd"]), (1, 3.0, 0.33))
        self.assertEqual(out.notes[0]["sin_cargo_cerca_ohm"], [430e3])


class ShopTests(unittest.TestCase):
    def setUp(self):
        self.parts = [part("R1", "Device:R", "10k", "A", "GND"), part("U2", "RF_Module:X", "modulo", "A", footprint="RF_Module:X"),
                      part("H1", "Mechanical:MountingHole", "M3")]
        self.link, self.orders = EditorLink(), []
        self.link.attach(self.send)

    def send(self, call, order):
        self.orders.append(order)
        if order["op"] == "assign":
            for p in self.parts:
                if got := order["parts"].get(p["ref"]):
                    p["fields"] = {**p["fields"], **got["fields"]}
                    p["footprint"] = got.get("footprint", p["footprint"])
        self.link.answer(call, {"ok": True, "parts": self.parts} if order["op"] == "parts" else {"ok": True})

    def test_what_is_bought_is_written_in_the_schematic(self):
        self.assertEqual(shopping.pending(self.parts), ["R1", "U2"])
        source = JlcSearchSource(fetch=lambda url: {"resistors": [r(25804, 1e4, basic=True)]})
        with mock.patch.object(shopping, "stock_source", return_value=source), mock.patch.object(choose.Store, "libs", Libs()):
            out = shopping.shop(self.link, skip=["U2"])
        self.assertEqual((out["elegidas"], out["quedan"], shopping.pending(self.parts)), (1, [], []))
        self.assertEqual(self.parts[0]["fields"]["LCSC"], "C25804")
        self.assertEqual(self.parts[1]["footprint"], "RF_Module:X")

    def test_other_shops_are_told_apart(self):
        with self.assertRaisesRegex(ValueError, "digikey"):
            shopping.shop(self.link, store="digikey")

    def test_an_unknown_reference_is_said(self):
        with self.assertRaisesRegex(ValueError, "R9"):
            shopping.shop(self.link, picks={"R9": "C1"})



class ShopDownTests(unittest.TestCase):
    def ask(self, *codes):
        import io
        import urllib.error
        from kicad_ai.fab import stock
        answers = [urllib.error.HTTPError("https://x", code, "", {}, None) if code != 200 else io.BytesIO(b'{"ok": 1}') for code in codes]
        with mock.patch.object(stock.urllib.request, "urlopen", side_effect=answers), mock.patch.object(stock.time, "sleep"):
            return stock._http_json("https://x")

    def test_a_passing_failure_is_retried(self):
        self.assertEqual(self.ask(500, 503, 200), {"ok": 1})

    def test_a_lasting_one_is_told_plainly(self):
        with self.assertRaisesRegex(OSError, "no responde ahora"):
            self.ask(500, 500, 500)


if __name__ == "__main__":
    unittest.main()
