"""La simulación real: varias placas a la vez, con motores, cables y radio."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import pytest

from kicad_ai.sim import real
from kicad_ai.sim.circuit import Circuit
from kicad_ai.sim.engine import find_library
from kicad_ai.sim.firmware_link import LiveWires
from kicad_ai.sim.motor import Motor
from kicad_ai.sim.panel import Ready
from kicad_ai.sim.schematic import Component, Pin
from kicad_ai.sim.session import SimSession

needs_library = pytest.mark.skipif(not find_library(), reason="falta la biblioteca de ngspice")


def board(name, tag, netlist, connectors, mcu=None):
    parts = {ref: Component(ref, ref, part="Conn", pins={str(k + 1): Pin(str(k + 1), "", "passive", net)
                                                         for k, net in enumerate(nets)}) for ref, nets in connectors.items()}
    circuit = Circuit.from_spice(netlist)
    session = SimSession(circuit=circuit, refs=list(parts))
    return real.make_board(name, tag, Ready(session, netlist, None, None, [], [], "", [], components=parts), mcu)


@pytest.fixture
def start():
    running = []

    def go(sim):
        errors = []

        def run():
            try:
                sim.run()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        running.append((sim, thread))
        return errors
    yield go
    for sim, thread in running:
        sim.stop()
        thread.join(10)
        assert not thread.is_alive()


def wait_for(check, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


BATTERY = "t\nV1 /VM 0 6\nR1 /VM /M+ 0.01\nR2 /VM 0 10k\n.end"
END = real.End.of


@needs_library
def test_a_motor_on_a_terminal_block_turns(start):
    """Las dos placas tienen su R1 y su V1: no se mezclan. El motor cuelga de la bornera de una."""
    events = []
    carro = board("Carro", "b1", BATTERY, {"J1": ["/M+", "GND"]})
    otra = board("Control", "b2", "t\nV1 /VM 0 3\nR1 /VM 0 1k\n.end", {"J1": ["/VM", "GND"]})
    sim = real.RealSim([carro, otra], [Motor("M1", volts=6, rpm=200, amps=0.2, stall=1.5)],
                       [(END("M1.1"), END("Carro:J1.1")), (END("M1.2"), END("Carro:J1.2"))], events.append)
    sim.probes = ["Carro:/VM", "Control:/VM"]
    errors = start(sim)
    speed = lambda: next((e["motors"][0] for e in reversed(events) if e["type"] == "real_state"), {}).get("rpm", 0)  # noqa: E731
    assert wait_for(lambda: speed() > 190 and sim.picture()["motors"][0]["amps"] < 0.24), (errors, events[-1:])
    assert 0.18 < sim.picture()["motors"][0]["amps"] and sim.picture()["motors"][0]["state"] == "running"
    data = [e for e in events if e["type"] == "sim_data"][-1]
    assert data["v"][0][-1] == pytest.approx(6) and data["v"][1][-1] == pytest.approx(3)
    sim.command("set", {"control": "M1", "change": {"lock": 1}})
    assert wait_for(lambda: sim.picture()["motors"][0]["state"] == "stalled"), sim.picture()
    assert wait_for(lambda: sim.picture()["motors"][0]["amps"] > 1.46), sim.picture()
    assert not errors and not sim.warnings


@needs_library
def test_a_cable_carries_power_to_the_other_board(start):
    a = board("Carro", "b1", BATTERY, {"J2": ["/VM", "GND"]})
    b = board("Luces", "b2", "t\nR1 /IN 0 100\n.end", {"J1": ["/IN", "GND"]})
    events = []
    sim = real.RealSim([a, b], [], [(END("Carro:J2.1"), END("Luces:J1.1"))], events.append)
    assert "GND" in sim.warnings[0]
    both = real.RealSim([a, b], [], [(END("Carro:J2.1"), END("Luces:J1.1")), (END("Carro:J2.2"), END("Luces:J1.2"))],
                        events.append)
    assert both.warnings == []
    both.probes = ["Luces:/IN"]
    errors = start(both)
    assert wait_for(lambda: any(e["type"] == "sim_data" for e in events)), errors
    assert [e for e in events if e["type"] == "sim_data"][-1]["v"][0][-1] == pytest.approx(6, abs=0.05)


@dataclass
class Packet:
    t: float
    data: bytes
    air_s: float = 3e-4
    how: str = "ESP-NOW"


class Chip:
    """Emite el nivel de su entrada cada 5 ms y copia en su salida lo que oye."""

    vdd, note = 3.3, ""

    def __init__(self, talks):
        self.outputs, self.talks, self.level, self.out, self.next, self.queue = {"GPIO2"}, talks, 0, 0, 0.0, []

    def advance(self, t):
        if self.talks and t >= self.next:
            self.next = t + 5e-3
            self.queue.append(Packet(t, bytes([self.level])))

    def sent(self):
        out, self.queue = self.queue, []
        return out

    def hear(self, t, packet):
        self.out = packet.data[0]
        return True

    def output_voltage(self, pin, t):
        return 3.3 * self.out

    def on_input(self, pin, t, volts):
        self.level = int(volts > 1.6)

    def serial(self):
        return []

    def stop(self):
        pass


@needs_library
def test_one_board_drives_the_motor_of_the_other_by_radio(start):
    """El control lee su palanca y el carro mueve el motor: solo se hablan por el aire."""
    control = board("Control", "b1", "t\nV1 /BTN 0 3.3\nR1 /BTN 0 10k\n.end", {},
                    (LiveWires("U1", {"GPIO4": "/BTN"}), Chip(True)))
    carro = board("Carro", "b2", "t\nV1 /VM 0 6\nS1 /M- 0 /IN1 0 fet\nR9 /IN1 0 10k\n.model fet SW(VT=1.5 VH=0.2 RON=0.05 ROFF=10Meg)\n.end",
                  {"J1": ["/VM", "/M-"]}, (LiveWires("U1", {"GPIO2": "/IN1"}), Chip(False)))
    sim = real.RealSim([control, carro], [Motor("M1")], [(END("M1.1"), END("Carro:J1.1")), (END("M1.2"), END("Carro:J1.2"))],
                       lambda e: None)
    errors = start(sim)
    assert wait_for(lambda: sim.picture()["motors"] and sim.picture()["motors"][0].get("rpm", 0) > 150), errors
    air = sim.picture()["air"][-1]
    assert (air["from"], air["to"], air["how"]) == ("Control", ["Carro"], "ESP-NOW")
    sim.command("set", {"board": "Control", "control": "V1"})
    assert wait_for(lambda: sim.picture()["motors"][0]["rpm"] < 20), (errors, sim.picture())


@pytest.mark.parametrize("wire, why", [("Carro:J9.1", "J9"), ("Carro:J1.7", "pin 7"), ("Nadie:J1.1", "Nadie"), ("M1.3", "cables"),
                                       ("nada", "extremo")])
def test_a_wire_to_nowhere_says_why(wire, why):
    a = board("Carro", "b1", BATTERY, {"J1": ["/M+", "GND"]})
    with pytest.raises(real.RealError, match=why):
        real.RealSim([a], [Motor("M1")], [(END("M1.1"), END(wire))], lambda e: None)


MOSFET = """t
.subckt FABRICANTE d g s
M1 d g s s nmodelo
R1 d s 10Meg
.model nmodelo VDMOS(Rg=3 Vto=2 Kp=60 Rd=10m Rs=5m Cgdmax=1n Cgdmin=.1n Cgs=2n Cjo=.5n Is=1p)
.ends
V1 /VM GND 6
V2 /EN GND 3.3
R1 /EN /GATE 100
R2 /GATE GND 10k
XQ1 /M- /GATE GND FABRICANTE
.end"""


@needs_library
def test_a_board_with_a_maker_model_and_its_own_ground(start):
    """Con el modelo de un fabricante dentro, guardar todas las corrientes cerraba ngspice; y «GND» en la netlist es la
    tierra de todas, no un nodo suelto de cada placa."""
    events = []
    carro = board("Carro", "b1", MOSFET, {"J1": ["/VM", "/M-"], "J2": ["/VM", "GND"]})
    luces = board("Luces", "b2", "t\nR1 /IN GND 100\n.end", {"J1": ["/IN", "GND"]})
    sim = real.RealSim([carro, luces], [Motor("M1", volts=6, rpm=200, amps=0.2, stall=1.5)],
                       [(END("M1.1"), END("Carro:J1.1")), (END("M1.2"), END("Carro:J1.2")),
                        (END("Carro:J2.1"), END("Luces:J1.1")), (END("Carro:J2.2"), END("Luces:J1.2"))], events.append)
    sim.probes = ["Carro:/GATE", "Luces:R1"]
    errors = start(sim)
    assert wait_for(lambda: sim._started and sim.picture()["motors"][0]["rpm"] > 180), (errors, sim.picture())
    assert "v(gnd)" not in sim._seen[-1][1]["b1"] and not sim.warnings
    data = [e for e in events if e["type"] == "sim_data"][-1]
    assert data["v"][0][-1] == pytest.approx(3.3 * 100 / 101, abs=0.01) and abs(data["v"][1][-1]) == pytest.approx(0.06, abs=0.002)


@needs_library
def test_long_steps_that_stop_at_every_edge(start):
    """Con un PWM, un punto antes y otro después de cada flanco; el resto, pasos largos."""
    class Pwm(Chip):
        pwm_slowed = True

        def output_voltage(self, pin, t):
            return 3.3 if t * 125 % 1 < 0.75 else 0.0

        def next_wake(self):
            return float("inf")

        def next_edge(self, t):
            k = t * 125 % 1
            return t + ((0.75 if k < 0.75 else 1.0) - k) / 125

    wires = LiveWires("U1", {"GPIO2": "/GATE"})
    netlist = MOSFET.replace("V2 /EN GND 3.3\nR1 /EN /GATE 100\n", "") .replace("XQ1", "D1 /M- /VM rapido\n.model rapido D is=1u rs=20m\nXQ1")
    carro = board("Carro", "b1", netlist, {"J1": ["/VM", "/M-"]}, (wires, Pwm(False)))
    sim = real.RealSim([carro], [Motor("M1", volts=6, rpm=200, amps=0.2, stall=1.5)],
                       [(END("M1.1"), END("Carro:J1.1")), (END("M1.2"), END("Carro:J1.2"))], lambda e: None)
    errors = start(sim)
    # A tres cuartos de ciclo, tres cuartos de velocidad: la corriente no se corta entre pulsos.
    assert wait_for(lambda: sim.now > 0.8, 40), (errors, sim.now)
    assert 125 < sim.picture()["motors"][0]["rpm"] < 160
    times = [t for t, _ in sim._seen]
    assert len(times) / (times[-1] - times[0]) < 5000
    gate = [v["b1"]["v(/gate)"] for _, v in sim._seen]
    assert sum(1 for v in gate if v > 3 or v < 0.3) > 0.8 * len(gate)


@needs_library
def test_the_panel_saves_the_scene_and_runs_it(tmp_path, monkeypatch):
    import test_sim_live as single
    from kicad_ai.panel_bridge import PanelBridge
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "home"))
    project = tmp_path / "Carro.kicad_pro"
    project.write_text("{}")
    project.with_suffix(".kicad_sch").write_text("x")
    cli = single.fake_kicad_cli(tmp_path, single.RECTIFIER)
    events = []
    bridge = PanelBridge(events.append)
    ask = lambda n, action, **more: bridge.handle({"id": n, "cmd": "real", "action": action, "project": str(project), **more})  # noqa: E731
    ask(1, "scene")
    assert [(b["name"], b["label"]) for b in events[-1]["boards"]] == [("Carro", "Carro")]
    ask(2, "save", scene={"boards": [{"name": "Carro", "at": [10, 0]}], "motors": [{"ref": "M1"}], "wires": []})
    ask(3, "scene")
    assert events[-1]["boards"][0]["at"] == [10, 0] and events[-1]["motors"] == [{"ref": "M1"}]
    ask(4, "start", kicad_cli=cli)
    assert wait_for(lambda: any(e["type"] == "real_state" for e in events)), events[-3:]
    ask(5, "stop")
    assert wait_for(lambda: {"id": 4, "type": "done"} in events), events[-3:]
    assert not [e for e in events if e["type"] == "error"]
