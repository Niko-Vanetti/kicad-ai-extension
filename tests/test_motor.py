"""Los motores: que hagan lo que dice su etiqueta, calculado con ngspice."""
import math

import pytest

from kicad_ai.sim.circuit import Circuit
from kicad_ai.sim.engine import find_library, simulate
from kicad_ai.sim.motor import Motor, MotorError

needs_library = pytest.mark.skipif(not find_library(), reason="falta la biblioteca de ngspice")


def run(motor, sources, load=1.0, lock=0.0, stop=1.0, step="50u"):
    circuit = Circuit()
    for i, (net, value) in enumerate(sources):
        circuit.add(f"V{i + 1}", [net, "0"], value)
    controls = motor.add_to(circuit, [n for n, _ in sources][:motor.terminals] if motor.kind == "bldc" else ["a", "0"])
    for part in circuit.parts:
        if part.ref.lower() in controls:
            part.rest = f"dc {load if controls[part.ref.lower()].label == 'load' else lock}"
    got = simulate(circuit.to_spice(f".tran {step} {stop} 0 {step} uic", save_currents=False))
    return motor.read({k: v[-1] for k, v in got.vectors.items()}), got


@needs_library
def test_the_label_is_what_it_does():
    m = Motor("M1", volts=6, rpm=200, amps=0.2, stall=1.5)
    now, got = run(m, [("a", "dc 6")])
    assert now["rpm"] == pytest.approx(200, rel=0.01) and now["amps"] == pytest.approx(0.2, rel=0.01)
    start = max(got.get("i(vm1_i)"))
    assert 1.2 < start <= 1.5           # al arrancar pide casi la de bloqueo
    free, _ = run(m, [("a", "dc 6")], load=0)
    assert free["rpm"] > 220 and free["amps"] < 0.01
    stuck, _ = run(m, [("a", "dc 6")], lock=1)
    assert abs(stuck["rpm"]) < 2 and stuck["amps"] == pytest.approx(1.5, rel=0.02)
    back, _ = run(m, [("a", "dc -6")])
    assert back["rpm"] == pytest.approx(-200, rel=0.01)


def spin(volts, load=1.0, start="1"):
    """Un brushless movido como lo hace su driver: tres fases que siguen al rotor."""
    m = Motor("M2", kind="bldc", volts=12, rpm=3000, amps=1, stall=12, poles=4)
    circuit = Circuit()
    for k, net in enumerate("uvw"):
        circuit.add(f"B{net}", [net, "0"], f"V={volts / math.sqrt(3):.6g}*{start}*sin(V(m2_ang)-{2 * math.pi * k / 3:.9g})")
    controls = m.add_to(circuit, ["u", "v", "w"])
    for part in circuit.parts:
        if part.ref.lower() in controls:
            part.rest = f"dc {load if controls[part.ref.lower()].label == 'load' else 0}"
    got = simulate(circuit.to_spice(".tran 50u 1 0 50u uic", save_currents=False))
    tail = {k: v[-400:] for k, v in got.vectors.items()}
    return sum(tail["v(m2_w)"]) / 400 * 3000, max(tail["i(vm2_i1)"])


@needs_library
def test_a_brushless_follows_its_three_phases():
    rpm, amps = spin(12)
    assert rpm == pytest.approx(3000, rel=0.02) and amps == pytest.approx(2 / math.sqrt(3), rel=0.05)
    half, _ = spin(6)
    assert 1400 < half < 1700
    back, _ = spin(-12)
    assert back == pytest.approx(-3000, rel=0.02)


@pytest.mark.parametrize("bad, why", [({"stall": 0.1}, "bloqueo"), ({"rpm": 0}, "revoluciones"), ({"kind": "gas"}, "brushless"),
                                      ({"kind": "bldc", "poles": 7}, "polos")])
def test_impossible_motors_say_why(bad, why):
    with pytest.raises(MotorError, match=why):
        Motor("M1", **bad)


def test_the_wires_have_to_match():
    with pytest.raises(MotorError, match="3 cables"):
        Motor("M1", kind="bldc").add_to(Circuit(), ["a", "b"])
