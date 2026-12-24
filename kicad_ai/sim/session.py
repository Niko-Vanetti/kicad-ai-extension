"""Sesión de simulación: el circuito, las propiedades de sus nets, el
microcontrolador emulado y el último resultado. La usan el chat (como
herramientas del agente) y la ventana del simulador."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

from .circuit import Circuit
from .currents import Meters
from .engine import SimResult, simulate
from .firmware_link import McuAttachment, McuPins, RecordedPins, attach, live_callbacks
from .instruments import fmt_si, oscilloscope, setup_hold
from .netprops import NetLine, apply_lines, delay_ps_per_mm
from .views import MODES, render


def _resolve_points(value, pcb):
    """Cambia los [puntos de la placa] de las opciones de una vista."""
    if pcb is None:
        return value
    if isinstance(value, str):
        return pcb.spec(value) if "[" in value else value
    if isinstance(value, list):
        return [_resolve_points(v, pcb) for v in value]
    if isinstance(value, dict):
        return {k: _resolve_points(v, pcb) for k, v in value.items()}
    return value


@dataclass
class SimSession:
    circuit: Circuit = field(default_factory=Circuit)
    lines: dict[str, NetLine] = field(default_factory=dict)
    mcu: tuple[McuAttachment, McuPins] | None = None
    live: bool = False
    analysis: str = ".tran 1n 1u"
    result: SimResult | None = None
    vdd: float = 3.3
    prefer: str = "auto"
    compat: str = ""                       # ngbehavior: cómo se leen los modelos
    limit_s: float | None = None           # tiempo máximo de cálculo
    folder: str | None = None              # carpeta de los archivos que citan los modelos
    esd: list[dict] = field(default_factory=list)   # últimos análisis de ESD
    # placa real: con pcb y on_board, el circuito se simula sobre su cobre
    board: object | None = None            # board.Board
    pcb: object | None = None              # pcb.BoardDeck
    on_board: bool = False
    recommendations: list[dict] = field(default_factory=list)
    current_maps: list[dict] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)   # las piezas del esquema, para nombrarlas
    meters: Meters | None = None                    # los amperímetros del último circuito escrito
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # ---- propiedades por net ----
    def set_net_length(self, net: str, driver: str, length_mm: float | None = None,
                       branches: dict[str, float] | None = None,
                       delay_ps_per_mm_: float | None = None, z0_ohm: float | None = None,
                       er: float | None = None) -> NetLine:
        line = self.lines.get(net) or NetLine(net=net, driver=driver)
        line.driver = driver
        if length_mm is not None:
            line.length_mm = length_mm
        if branches:
            line.branches.update(branches)
        if er is not None:
            line.delay_ps_per_mm = delay_ps_per_mm(er)
        if delay_ps_per_mm_ is not None:
            line.delay_ps_per_mm = delay_ps_per_mm_
        if z0_ohm is not None:
            line.z0_ohm = z0_ohm
        line.source = "manual"
        self.lines[net] = line
        return line

    def clear_net(self, net: str) -> None:
        self.lines.pop(net, None)

    # ---- simulación ----
    def deck(self) -> str:
        circuit = Circuit(self.circuit.title, list(self.circuit.parts),
                          list(self.circuit.directives), self.circuit.ground)
        if self.mcu:
            attach(circuit, self.mcu[0], self.mcu[1], self.live)
        rename, extra = apply_lines(circuit, list(self.lines.values()))
        if self.pcb is not None and self.on_board:
            # las nets con longitud puesta a mano se quedan con su línea
            prename, pextra = self.pcb.build(circuit, skip=set(self.lines))
            for ref, mapping in prename.items():
                rename.setdefault(ref, {}).update(mapping)
            extra = list(extra) + pextra
        self.meters = Meters(circuit, self.refs)
        return circuit.to_spice(self.analysis, extra, rename, meters=self.meters)

    def run(self) -> SimResult:
        with self._lock:
            external = on_step = None
            if self.mcu and self.live:
                external, on_step = live_callbacks(*self.mcu)
            self.result = simulate(self.deck(), external=external, on_step=on_step,
                                   prefer=self.prefer, compat=self.compat,
                                   folder=self.folder, limit_s=self.limit_s)
            self.result.vectors = self.meters.named(self.result.vectors)
            return self.result

    def view(self, mode: str, **opts) -> dict:
        if mode == "esd":
            return {"mode": mode, "paths": self.esd}
        if mode == "tiempos":
            return self.timing_view(**opts)
        if mode == "placa":
            return self.board_view(**opts)
        if self.result is None:
            raise ValueError("Todavía no hay simulación. Corre una primero.")
        opts.setdefault("vdd", self.vdd)
        opts = _resolve_points(opts, self.pcb if self.on_board else None)
        out = render(mode, self.result, self.circuit, **opts)
        if self.pcb is not None and self.on_board:
            nodes = set()
            for key in ("channels", "probe"):
                val = opts.get(key)
                for spec in (val if isinstance(val, list) else [val] if val else []):
                    nodes |= set(re.findall(r"[\w/+.\-]+", str(spec)))
            out["pcb_points"] = {n: self.pcb.describe(n) for n in nodes
                                 if n in self.pcb.where}
        return out

    def board_view(self, net: str | None = None, at: float | None = None,
                   **_ignored) -> dict:
        """La placa con sus recomendaciones; si ya se simuló sobre el cobre,
        el voltaje de cada nodo y la corriente de cada trozo de pista en el
        instante `at` (por defecto, el final)."""
        if self.board is None:
            raise ValueError("No hay placa cargada. Usa board_load primero.")
        out = {"mode": "placa", "geometry": self.board.geometry(),
               "recommendations": self.recommendations, "current_maps": self.current_maps}
        if self.pcb is not None and self.on_board and self.result is not None:
            out["live"] = self.pcb_snapshot(at, net)
        return out

    def pcb_snapshot(self, at: float | None = None, net: str | None = None) -> dict:
        """Voltaje en cada punto y corriente por cada trozo de pista simulados."""
        res = self.result
        t = res.time
        idx = len(t) - 1 if (at is None or not t) else min(
            range(len(t)), key=lambda i: abs(t[i] - at))
        idx = max(idx, 0)

        def val(name):
            try:
                v = res.get(name)
            except KeyError:
                return None
            return v[idx] if v else None

        points = []
        for name, info in self.pcb.where.items():
            if net and info["net"] != net or info.get("alias_of"):
                continue
            points.append({"node": name, "net": info["net"], "layer": info["layer"],
                           "xy": info["xy"], "kind": info["kind"], "v": val(f"v({name})")})
        tracks = []
        for (gnet, i), ref in self.pcb.edge_refs.items():
            if net and gnet != net:
                continue
            e = self.pcb.graphs[gnet].edges[i]
            if e["kind"] not in ("track", "via") or not ref.startswith("lp"):
                continue
            tracks.append({"net": gnet, "kind": e["kind"], "a": e["pa"], "b": e["pb"],
                           "layer": e.get("layer") or "/".join(e.get("layers", ())),
                           "width_mm": e.get("width_mm"), "i": val(f"i({ref})")})
        return {"t": t[idx] if t else None, "points": points, "tracks": tracks,
                "assumptions": self.pcb.assumptions}

    def timing_view(self, clock: str | None = None, data: str | None = None,
                    setup_s: float = 0.0, hold_s: float = 0.0, **_ignored) -> dict:
        """Retraso de cada ramal y, si se dan reloj y dato, el margen de
        preparación y retención en el receptor."""
        rows = []
        for line in self.lines.values():
            for ref, mm in (line.branches or {"*": line.length_mm}).items():
                if mm is None:
                    continue
                delay = mm * line.delay_ps_per_mm * 1e-12
                rows.append({"net": line.net, "from": line.driver, "to": ref,
                             "length_mm": mm, "delay_s": delay,
                             "display": fmt_si(delay, "s"), "source": line.source})
        out: dict = {"mode": "tiempos", "lines": rows}
        if self.result is not None and clock and data:
            out["check"] = setup_hold(self.result, data, clock, setup_s, hold_s, self.vdd)
            out["scope"] = oscilloscope(self.result, [f"v({clock})", f"v({data})"])["delays"]
        return out

    def summary(self) -> dict:
        return {"title": self.circuit.title, "analysis": self.analysis,
                "nets": self.circuit.nets(), "parts": [p.ref for p in self.circuit.parts],
                "net_lines": [line.to_dict() for line in self.lines.values()],
                "mcu": self.mcu[0].ref if self.mcu else None, "live": self.live,
                "modes": MODES,
                "vectors": self.result.names() if self.result else [],
                "t_start": self.result.time[0] if self.result and self.result.time else None,
                "t_end": self.result.time[-1] if self.result and self.result.time else None,
                "esd": len(self.esd),
                "board": self.board.source if self.board is not None else None,
                "on_board": self.on_board,
                "recommendations": len(self.recommendations)}


# ---------------------------------------------------------------------------
# Demostraciones

def demo_clock_skew(clk_mm: float = 15.0, data_mm: float = 16.0) -> SimSession:
    """El ESP32 (U1) lanza reloj y dato en el mismo instante hacia un
    biestable D (U2). Si el reloj llega antes que el dato, U2 captura el
    valor viejo; si llega después, el nuevo. Con flancos rápidos, 1 mm de
    diferencia (≈ 6-7 ps en FR-4) basta para cambiar lo que se captura.
    En un diseño real el dato nunca cambia en el flanco del reloj: la demo
    exagera el caso para que el retraso se vea."""
    c = Circuit("Desfase entre reloj y dato")
    c.directives += [
        ".model adc1 adc_bridge(in_low=1.0 in_high=2.3)",
        ".model dff1 d_dff(clk_delay=50p set_delay=50p reset_delay=50p ic=0 "
        "rise_delay=50p fall_delay=50p)",
        ".model dac1 dac_bridge(out_low=0 out_high=3.3 t_rise=100p t_fall=100p)",
    ]
    # Receptor U2: entrada de 3 pF por pin y biestable D
    c.add("CU2CLK", ["CLK", "0"], "3p", owner="U2")
    c.add("CU2D", ["DATA", "0"], "3p", owner="U2")
    c.add_xspice("AU2IN", "[{CLK} {DATA}] [u2_clk u2_d] adc1", owner="U2")
    c.add_xspice("AU2FF", "u2_d u2_clk null null u2_q u2_qn dff1", owner="U2")
    c.add_xspice("AU2OUT", "[u2_q] [{Q}] dac1", owner="U2")
    c.add("RLOAD", ["Q", "0"], "100k")
    session = SimSession(circuit=c, analysis=".tran 1p 30n 0 2p")
    pins = RecordedPins({"GPIO4": [(5e-9, 1), (15e-9, 0), (25e-9, 1)],
                         "GPIO5": [(5e-9, 1), (25e-9, 0)]}, edge_s=200e-12)
    session.mcu = (McuAttachment("U1", outputs={"GPIO4": "CLK", "GPIO5": "DATA"}), pins)
    session.set_net_length("CLK", "U1", clk_mm)
    session.set_net_length("DATA", "U1", data_mm)
    return session


def demo_led_pwm() -> SimSession:
    """Un pin PWM del ESP32 enciende un LED con su resistencia: para ver la
    corriente positiva y negativa, el multímetro y el osciloscopio."""
    c = Circuit("LED con PWM")
    c.directives.append(".model LEDR D(IS=1e-19 N=1.8 RS=2 CJO=20p)")
    c.add("R1", ["PWM", "LED_A"], "100")
    c.add("D1", ["LED_A", "0"], "LEDR")
    c.add("C1", ["PWM", "0"], "1n")
    session = SimSession(circuit=c, analysis=".tran 50n 200u")
    events = []
    period, duty = 50e-6, 0.3
    for k in range(4):
        events += [(k * period, 1), (k * period + duty * period, 0)]
    session.mcu = (McuAttachment("U1", outputs={"GPIO2": "PWM"}), RecordedPins({"GPIO2": events}))
    return session


DEMOS = {"desfase_reloj": demo_clock_skew, "led_pwm": demo_led_pwm}
