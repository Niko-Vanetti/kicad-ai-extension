"""Pruebas de la simulación viva (kicad_ai/sim/live.py y controls.py)."""

from __future__ import annotations

import math
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from firmware.zigcc import installed_zig  # noqa: E402
from kicad_ai.panel_bridge import PanelBridge  # noqa: E402
from kicad_ai.sim import live, panel  # noqa: E402
from kicad_ai.sim.circuit import Circuit, Part  # noqa: E402
from kicad_ai.sim.controls import Level, Switch, take_controls, take_source  # noqa: E402
from kicad_ai.sim.firmware_link import LiveWires  # noqa: E402
from kicad_ai.sim.live_firmware import start_program  # noqa: E402
from kicad_ai.sim.session import SimSession  # noqa: E402
from kicad_ai.sim.engine import find_library  # noqa: E402
from test_sim_panel import RECTIFIER, fake_kicad_cli  # noqa: E402

needs_library = unittest.skipUnless(find_library(), "falta la biblioteca de ngspice")


def wait_for(check, seconds: float = 15.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def ready(text: str, switches=()) -> panel.Ready:
    return panel.Ready(SimSession(circuit=Circuit.from_spice(text)), text, None, None, [], [], "",
                       list(switches))


class ControlTests(unittest.TestCase):
    def source(self, rest):
        return take_source(Part("V1", ["a", "0"], rest))

    def test_the_usual_sources_become_controls(self):
        sine = self.source("DC 0 SIN( 0 1 1k 0 0 0 ) AC 1")
        self.assertAlmostEqual(sine.at(0.25e-3), 1.0)
        square = self.source("PULSE(0 3.3 0 1u 1u 0.5m 1m)")
        self.assertEqual((square.shape, square.at(0.2e-3), square.at(0.7e-3)), ("square", 3.3, 0.0))
        self.assertEqual(self.source("DC 5").at(1), 5.0)
        self.assertEqual(self.source("3.3").at(1), 3.3)

    def test_a_delayed_pulse_waits_low(self):
        wave = self.source("PULSE(0 5 2m 1u 1u 0.5m 1m)")
        self.assertEqual((wave.at(1e-3), wave.at(2.2e-3)), (0.0, 5.0))

    def test_what_cannot_be_imitated_stays_as_it_was(self):
        self.assertIsNone(self.source("PWL(0 0 1m 5)"))
        self.assertIsNone(self.source("SIN(0 1 1k 0 100)"))
        circuit = Circuit.from_spice("t\nV1 a 0 PULSE(0 5 1m)\nR1 a 0 1k\n.end")
        self.assertEqual(take_controls(circuit, [], 1e-6), {})
        self.assertIn("1e-06 1e-06", circuit.part("V1").rest)

    def test_changing_the_frequency_does_not_jump(self):
        wave = self.source("SIN(0 1 1k)")
        before = wave.at(1.13e-3)
        wave.set(1.13e-3, {"freq": 333.0})
        self.assertAlmostEqual(wave.at(1.13e-3), before, places=9)

    def test_a_level_moves_with_an_edge_and_toggles(self):
        level = Level("V2", 5.0, edge_s=1e-6)
        level.set(1.0, {})
        self.assertAlmostEqual(level.at(1.0 + 0.5e-6), 2.5)
        self.assertEqual(level.at(1.1), 0.0)
        level.set(2.0, {})
        self.assertEqual(level.at(2.1), 5.0)

    def test_the_screen_holds_five_periods_or_the_time_constant(self):
        circuit = Circuit.from_spice("t\nV1 a 0 5\nR1 a b 10k\nC1 b 0 1u\n.end")
        self.assertAlmostEqual(live.screen_time(circuit, [], None), 0.1)
        self.assertAlmostEqual(live.screen_time(circuit, [self.source("SIN(0 1 50)")], None), 0.1)


class FakeMcu:
    """Un programa como el del encargo: con la entrada en 1 saca 3,3 V; con 0, cuadrada."""

    vdd, note = 3.3, "prueba"

    def __init__(self):
        self.outputs, self.level, self.t, self.stopped = set(), 0, 0.0, False

    def advance(self, t):
        self.t = t
        if t > 1e-4:
            self.outputs = {"GPIO25"}

    def output_voltage(self, pin, t):
        return 3.3 if self.level or (t * 2000) % 1 < 0.5 else 0.0

    def on_input(self, pin, t, volts):
        if pin == "GPIO4":
            self.level = int(volts > 1.65)

    def serial(self):
        return []

    def stop(self):
        self.stopped = True


@needs_library
class LiveTests(unittest.TestCase):
    def start(self, sim):
        self.errors = []

        def run():
            try:
                sim.run()
            except Exception as exc:
                self.errors.append(exc)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (sim.stop(), thread.join(10)))
        return thread

    def recent(self, events, trace, count=8):
        rows = [e for e in list(events) if e["type"] == "sim_data"][-count:]
        return [v for e in rows for v in e["v"][trace]]

    def test_it_runs_pauses_steps_and_follows_the_controls(self):
        events = []
        sim = live.LiveSim(ready(RECTIFIER), events.append)
        thread = self.start(sim)
        self.assertTrue(wait_for(lambda: sim.now > 0.3 * sim.window), self.errors)
        names = [t["name"] for t in events[0]["traces"]]
        sim.command("pause", {})
        time.sleep(0.1)
        at = sim.now
        time.sleep(0.2)
        self.assertEqual(sim.now, at)
        sim.command("step", {})
        self.assertTrue(wait_for(lambda: sim.now >= at + sim.window / 20))
        sim.command("set", {"control": "V1", "change": {"amp": 5, "shape": "triangle"}})
        sim.command("speed", {"value": 8})
        sim.command("resume", {})
        k = names.index("/signal_in")
        self.assertTrue(wait_for(lambda: max(self.recent(events, k), default=0) > 4.5), self.errors)
        sim.stop()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.errors, [])

    def test_a_static_run_takes_over_even_if_paused(self):
        sim = live.LiveSim(ready(RECTIFIER), lambda e: None)
        thread = self.start(sim)
        self.assertTrue(wait_for(lambda: sim.keys), self.errors)
        sim.command("pause", {})
        session = SimSession(circuit=Circuit.from_spice(RECTIFIER), analysis=".tran 10u 2m")
        self.assertGreater(len(session.run().time), 100)
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_only_the_probes_that_were_placed_are_measured(self):
        events = []
        sim = live.LiveSim(ready(RECTIFIER), events.append, auto=False)
        self.start(sim)
        self.assertTrue(wait_for(lambda: sim.now > 0.1 * sim.window), self.errors)
        self.assertEqual(events[0]["traces"], [])
        self.assertIn("/signal_in", events[0]["nets"])
        sim.command("probes", {"probes": ["/signal_in", "/nada", "i(R1)"]})
        start = next(e for e in list(events)[1:] if e["type"] == "sim_start")
        self.assertEqual([(t["name"], t["unit"]) for t in start["traces"]],
                         [("/signal_in", "V"), ("R1", "A")])
        self.assertEqual(start["missing"], ["/nada"])
        self.assertTrue(wait_for(lambda: self.recent(events, 0, 1)), self.errors)
        sim.command("probes", {"probes": []})
        self.assertEqual([e for e in list(events) if e["type"] == "sim_start"][-1]["traces"], [])
        self.assertEqual(self.errors, [])

    def test_a_switch_opens_and_closes_the_circuit(self):
        events = []
        switch = Switch("SW1", ["/a", "/out"])
        sim = live.LiveSim(ready("t\nV1 /a 0 5\nR1 /out 0 1k\nC1 /out 0 10n\n.end", [switch]),
                           events.append)
        sim.probes = ["/out"]
        sim.speed = 8
        self.start(sim)
        self.assertTrue(wait_for(lambda: sim.keys), self.errors)
        self.assertLess(max(events[2]["v"][0]), 0.1)
        sim.command("set", {"control": "SW1"})
        self.assertTrue(wait_for(lambda: self.recent(events, 0, 1)[-1:] > [4.9]), self.errors)
        sim.command("set", {"control": "SW1"})
        self.assertTrue(wait_for(lambda: self.recent(events, 0, 1)[-1] < 0.1), self.errors)

    def test_the_program_of_a_microcontroller_follows_its_input(self):
        events, mcu = [], FakeMcu()
        wires = LiveWires("U1", {"GPIO25": "/out", "GPIO4": "/in"})
        sim = live.LiveSim(ready("t\nV1 /in 0 3.3\nR1 /out 0 10k\n.end"), events.append,
                           window=5e-3, mcu=(wires, mcu))
        sim.probes = ["/out"]
        sim.speed = 4
        self.start(sim)
        self.assertTrue(wait_for(lambda: min(self.recent(events, 0, 4), default=0) > 3.2),
                        self.errors)
        sim.command("set", {"control": "V1"})
        self.assertTrue(wait_for(lambda: min(self.recent(events, 0, 3)) < 0.1), self.errors)
        self.assertGreater(max(self.recent(events, 0, 20)), 3.2)
        self.assertEqual(sorted(events[0]["nets"]), ["/in", "/out", "R1", "U1|/in", "U1|/out", "U1|GND", "V1"])
        self.assertTrue(all(abs(v["v(/in)"]) < 3.4 for _, v in list(sim._seen)))
        sim.stop()
        self.assertTrue(wait_for(lambda: mcu.stopped))

    def test_the_edges_of_a_fast_pwm_are_not_missed(self):
        class Pwm(FakeMcu):                 # 1 kHz al 78 %, con una pantalla de 1,5 s
            def output_voltage(self, pin, t):
                return 3.3 if (t * 1000) % 1 < 0.78 else 0.0

            def next_edge(self, t):
                turn = (t * 1000) % 1
                return t + ((0.78 if turn < 0.78 else 1.0) - turn) / 1000
        sim = live.LiveSim(ready("t\nR1 /out 0 10k\n.end"), lambda e: None, window=1.5,
                           mcu=(LiveWires("U1", {"GPIO25": "/out"}), Pwm()))
        self.start(sim)
        self.assertTrue(wait_for(lambda: sim.now > 0.06), self.errors)
        points = [(t, v["v(/out)"]) for t, v in list(sim._seen) if t > 0.01]
        area = sum((t1 - t0) * (a + b) / 2 for (t0, a), (t1, b) in zip(points, points[1:]))
        self.assertAlmostEqual(area / (points[-1][0] - points[0][0]) / 3.3, 0.78, delta=0.02)

    def test_after_following_the_edges_a_plain_run_does_not_crash(self):
        # ngspice no suelta la función que limita el paso: al quitársela, la simulación siguiente cerraba el programa.
        for limit in (lambda t: 1e-5, None):
            sim = live.LiveSim(ready("t\nV1 /in 0 5\nR1 /in 0 1k\n.end"), lambda e: None, window=5e-3)
            sim._limit_step = limit
            thread = self.start(sim)
            self.assertTrue(wait_for(lambda: sim.now > 1e-4), self.errors)
            sim.stop()
            thread.join(5)

    def test_what_is_typed_reaches_the_program(self):
        mcu, typed = FakeMcu(), []
        mcu.write_serial = typed.append
        sim = live.LiveSim(ready("t\nR1 /out 0 10k\n.end"), lambda e: None,
                           mcu=(LiveWires("U1", {"GPIO25": "/out"}), mcu))
        sim.command("serial", {"text": "w"})
        self.assertEqual(typed, ["w"])
        with self.assertRaises(ValueError):
            live.LiveSim(ready(RECTIFIER), lambda e: None).command("serial", {"text": "w"})

    def test_the_bridge_streams_until_stop(self):
        events = []
        bridge = PanelBridge(events.append)
        with tempfile.TemporaryDirectory() as tmp:
            sch = Path(tmp) / "rect.kicad_sch"
            sch.write_text("x")
            cli = fake_kicad_cli(Path(tmp), RECTIFIER)
            bridge.handle({"id": 7, "cmd": "sim_live", "action": "start", "schematic": str(sch),
                           "kicad_cli": cli})
            self.assertTrue(wait_for(lambda: any(e["type"] == "sim_data" for e in events)), events)
            bridge.handle({"id": 8, "cmd": "sim_live", "action": "pause"})
            self.assertEqual(events[-1], {"id": 8, "type": "ok"})
            bridge.handle({"id": 9, "cmd": "sim_live", "action": "stop"})
            self.assertTrue(wait_for(lambda: {"id": 7, "type": "done"} in events), events[-2:])
            self.assertFalse([e for e in events if e["type"] == "error"])
            bridge.handle({"id": 10, "cmd": "sim_live", "action": "pause"})
            self.assertEqual(events[-1]["type"], "error")


class CycleTests(unittest.TestCase):
    def test_measures_what_repeats_and_nothing_else(self):
        times = [i * 1e-5 for i in range(1000)]
        self.assertAlmostEqual(live.cycle_time([(t, math.sin(2 * math.pi * 1e3 * t)) for t in times]), 1e-3, 5)
        self.assertAlmostEqual(live.cycle_time([(t, 3.3 * (t % 5e-4 < 2.5e-4)) for t in times]), 5e-4, 5)
        self.assertIsNone(live.cycle_time([(t, 3.3) for t in times]))
        self.assertIsNone(live.cycle_time([(t, 3.3 * (t > 5e-3)) for t in times]))


class SwitchTests(unittest.TestCase):
    def test_push_buttons_are_momentary_and_some_rest_closed(self):
        found = {}
        for part in ("SW_Push", "SW_SPST", "SW_Push_Open"):
            state = Switch("SW1", ["/a", "/b"], part=part).add_to(Circuit(), live=True)
            found[part] = (state.info()["momentary"], state.info()["value"])
        self.assertEqual(found, {"SW_Push": (True, 0.0), "SW_SPST": (False, 0.0),
                                 "SW_Push_Open": (True, 1.0)})

    def test_connectors_are_dropped_and_a_two_way_switch_has_two_contacts(self):
        circuit = Circuit()
        Switch("SW2", ["/a", "/com", "/b"]).add_to(circuit, live=True)
        contacts = [p.nodes[:2] for p in circuit.parts if p.kind == "s"]
        self.assertEqual(contacts, [["/com", "/b"], ["/com", "/a"]])
        text = "t\nR1 a b 1k\nJ1 __J1\nTP1 __TP1\n.end\n"
        circuit = Circuit.from_spice(text)
        self.assertEqual(panel.add_switches(circuit, text, "x", None), ([], [], {}))
        self.assertEqual([p.ref for p in circuit.parts], ["R1"])


EXAMPLE = Path(__file__).resolve().parents[1] / "ejemplos" / "generador-esp32"
HAS_CC = installed_zig() is not None or bool(shutil.which("gcc") and shutil.which("g++"))


@needs_library
@unittest.skipUnless(HAS_CC and panel.find_kicad_cli(), "hacen falta un compilador y kicad-cli")
class GeneratorTests(unittest.TestCase):
    """El encargo: el ESP32 cambia de onda cuando le llega un 1, con todo en marcha."""

    def test_the_screen_follows_the_rhythm_of_the_program(self):
        schematic = str(EXAMPLE / "generador.kicad_sch")
        ready = panel.prepare(schematic, [])
        program, about = start_program(schematic, None, ready.session.circuit, None)
        self.addCleanup(shutil.rmtree, program.folder, True)
        events = []
        sim = live.LiveSim(ready, events.append, mcu=program[:2], program=about)
        thread = threading.Thread(target=sim.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (sim.stop(), thread.join(10)))
        wide = sim.window
        self.assertTrue(wait_for(lambda: sim.window < wide, 25))
        self.assertTrue(8e-3 <= sim.window <= 25e-3, sim.window)       # ondas de 2 a 3 ms
        starts = [e for e in list(events) if e["type"] == "sim_start"]
        self.assertEqual(starts[-1]["window"], sim.window)
        self.assertFalse([t["name"] for t in starts[-1]["traces"] if "mando" in t["name"]])

    def test_the_button_changes_the_wave(self):
        schematic = str(EXAMPLE / "generador.kicad_sch")
        ready = panel.prepare(schematic, ["SALIDA"])
        program, about = start_program(schematic, None, ready.session.circuit, None)
        self.addCleanup(shutil.rmtree, program.folder, True)
        self.assertEqual(about, "U1 con el código de «firmware»")
        self.assertEqual(sorted(program.wires.pins), ["GPIO25", "GPIO4"])
        events = []
        sim = live.LiveSim(ready, events.append, 0.02, mcu=program[:2], program=about)
        thread = threading.Thread(target=sim.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (sim.stop(), thread.join(10)))

        def recent(count):
            """Los últimos milisegundos, repartidos por igual en el tiempo."""
            rows = [(t, v) for e in list(events) if e["type"] == "sim_data"
                    for t, v in zip(e["t"], e["v"][0])]
            return [v for t, v in rows if t > rows[-1][0] - count]

        def halfway(values):
            return sum(0.6 < v < 2.7 for v in values) / len(values)

        def said():
            return [line for e in list(events) if e["type"] == "sim_serial" for line in e["lines"]]

        sim.command("speed", {"value": 8})
        self.assertTrue(wait_for(lambda: sim.now > 0.015, 25))
        self.assertEqual(said(), ["Onda cuadrada"])
        self.assertLess(halfway(recent(0.01)), 0.3)
        self.assertLess(max(recent(0.01)), 3.45)          # sin picos falsos
        sim.command("set", {"control": "SW1", "change": {}})
        start = sim.now
        self.assertTrue(wait_for(lambda: sim.now > start + 0.015, 25))
        self.assertEqual(said()[-1], "Onda triangular")
        self.assertGreater(halfway(recent(0.01)), 0.4)


if __name__ == "__main__":
    unittest.main()
