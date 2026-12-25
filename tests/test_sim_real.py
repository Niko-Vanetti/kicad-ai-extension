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
    assert wait_for(lambda: speed() > 190), (errors, events[-1:])
    assert 0.18 < sim.picture()["motors"][0]["amps"] < 0.24 and sim.picture()["motors"][0]["state"] == "running"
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
