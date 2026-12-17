"""Herramientas del simulador para el agente de IA.

Se registran desde kicad_ai/tools.py con `register_sim_tools(tool, bridge)`.
Todas trabajan sobre una sola sesión (`SESSION`), la misma que muestra la
ventana del simulador, así lo que hace el chat se ve en la ventana.
"""

from __future__ import annotations

from typing import Any, Callable

from .circuit import Circuit
from .esd import EsdPath, Tvs, analyze_path, exposed_nets
from .netprops import PadPoint, Segment, branch_lengths, delay_ps_per_mm
from .schematic import Schematic
from .session import DEMOS, SimSession
from .views import MODES

SESSION = SimSession()
SCHEMATIC: dict[str, Schematic] = {}


def _num(desc: str) -> dict:
    return {"type": "number", "description": desc}


def _str(desc: str, enum: list[str] | None = None) -> dict:
    out: dict[str, Any] = {"type": "string", "description": desc}
    if enum:
        out["enum"] = enum
    return out


def load_demo(name: str, **kwargs) -> SimSession:
    global SESSION
    if name not in DEMOS:
        raise ValueError(f"Demo desconocida: {name}. Hay: {', '.join(DEMOS)}")
    fresh = DEMOS[name](**kwargs)
    SESSION.__dict__.update({k: v for k, v in fresh.__dict__.items() if k != "_lock"})
    return SESSION


def pcb_branches(bridge, net: str, driver: str) -> tuple[dict[str, float], float, list]:
    """Longitud de cada ramal del net en la PCB y el retardo por mm según el
    stackup. Devuelve también la polilínea más larga para el informe de ESD."""
    routing = bridge.net_routing(net)
    stackup = bridge.stackup_summary()
    segments = [Segment(tuple(s["start"]), tuple(s["end"]), s["length_mm"], s["layer"])
                for s in routing["segments"]]
    pads = [PadPoint(p["ref"], p["pad"], (p["x_mm"], p["y_mm"])) for p in routing["pads"]]
    branches = branch_lengths(segments, pads, driver, routing["vias"],
                              via_length_mm=stackup.get("thickness_mm") or 0.0)
    width = routing["segments"][0]["width_mm"] if routing["segments"] else None
    er = stackup.get("er") or 4.3
    ps_mm = delay_ps_per_mm(er, True, width, stackup.get("outer_dielectric_mm") or None)
    poly = [tuple(s["start"]) for s in routing["segments"]]
    if routing["segments"]:
        poly.append(tuple(routing["segments"][-1]["end"]))
    return branches, ps_mm, poly


def register_sim_tools(tool: Callable, bridge) -> None:
    @tool("sim_demo",
          "Carga y corre una demostración del simulador. desfase_reloj: el ESP32 manda "
          "reloj y dato a un biestable por pistas de distinta longitud. led_pwm: un pin "
          "PWM enciende un LED (corriente positiva y negativa, multímetro).",
          {"name": _str("Demo", list(DEMOS)),
           "clk_mm": _num("Solo desfase_reloj: longitud de la pista del reloj en mm"),
           "data_mm": _num("Solo desfase_reloj: longitud de la pista del dato en mm")},
          ["name"])
    def _(args):
        kwargs = {k: args[k] for k in ("clk_mm", "data_mm") if k in args}
        session = load_demo(args["name"], **kwargs)
        session.run()
        return session.summary()

    @tool("sim_load_schematic",
          "Carga el esquemático (con sus hojas jerárquicas) tal como está, con los "
          "componentes de las bibliotecas de KiCad, de extensiones o del usuario. No "
          "crea componentes ni bibliotecas. Dice qué componentes no tienen modelo de "
          "simulación todavía.",
          {"path": _str("Ruta del .kicad_sch raíz del proyecto")}, ["path"])
    def _(args):
        sch = Schematic.from_file(args["path"])
        SCHEMATIC["current"] = sch
        SESSION.circuit = Circuit.from_schematic(args["path"])
        SESSION.lines.clear()
        SESSION.result = None
        return {**SESSION.summary(), "unsimulated": sch.unsimulated()}

    @tool("sim_set_analysis",
          "Cambia el análisis de ngspice, por ejemplo '.tran 1n 10u' o '.op'.",
          {"analysis": _str("Línea de análisis SPICE")}, ["analysis"])
    def _(args):
        line = args["analysis"].strip()
        if not line.lower().startswith((".tran", ".op", ".ac", ".dc", ".noise")):
            raise ValueError("Usa .tran, .op, .ac, .dc o .noise")
        SESSION.analysis = line
        return {"analysis": line}

    @tool("sim_set_net_length",
          "Fija a mano la longitud de pista de un net (o de cada ramal) para simular "
          "su retraso como línea de transmisión. Ejemplo: CLK a 15 mm y DATA a 16 mm.",
          {"net": _str("Nombre del net"),
           "driver": _str("Referencia del que maneja la señal, p. ej. U1"),
           "length_mm": _num("Longitud igual para todos los receptores"),
           "branches": {"type": "object", "additionalProperties": {"type": "number"},
                        "description": "Longitud por receptor: {\"U2\": 15.0}"},
           "er": _num("Permitividad relativa (FR-4 ≈ 4.3)"),
           "z0_ohm": _num("Impedancia característica (50 por defecto)")},
          ["net", "driver"])
    def _(args):
        line = SESSION.set_net_length(args["net"], args["driver"], args.get("length_mm"),
                                      args.get("branches"), None, args.get("z0_ohm"),
                                      args.get("er"))
        return line.to_dict()

    @tool("sim_net_length_from_pcb",
          "Lee de la PCB abierta la longitud real de cada ramal de un net (arcos y vías "
          "incluidos) y el retardo por mm según el stackup, y la usa en la simulación.",
          {"net": _str("Nombre del net"), "driver": _str("Referencia del que maneja la señal")},
          ["net", "driver"])
    def _(args):
        branches, ps_mm, _ = pcb_branches(bridge, args["net"], args["driver"])
        line = SESSION.set_net_length(args["net"], args["driver"], None, branches,
                                      ps_mm)
        line.source = "pcb"
        return line.to_dict()

    @tool("sim_clear_net", "Quita la longitud simulada de un net.",
          {"net": _str("Nombre del net")}, ["net"])
    def _(args):
        SESSION.clear_net(args["net"])
        return {"net": args["net"], "cleared": True}

    @tool("sim_run", "Corre la simulación con lo que haya en la sesión.")
    def _(args):
        SESSION.run()
        return SESSION.summary()

    @tool("sim_view",
          "Cambia el modo de vista, como en Circuit Wizard: " +
          "; ".join(f"{k}: {v}" for k, v in MODES.items()),
          {"mode": _str("Modo", list(MODES)),
           "at_s": _num("Instante del transitorio en segundos (el último si falta)"),
           "flow": _str("Sentido de la corriente", ["convencional", "electrones"]),
           "channels": {"type": "array", "items": {"type": "string"},
                        "description": "Osciloscopio: sondas como v(CLK), i(R1), p(R1)"},
           "time_per_div": _num("Osciloscopio: segundos por división"),
           "probe": _str("Multímetro: v(net), v(a,b), i(ref) o p(ref)"),
           "meter": _str("Multímetro", ["dc", "rms", "ac_rms", "min", "max", "pp"]),
           "clock": _str("Tiempos: net del reloj en el receptor"),
           "data": _str("Tiempos: net del dato en el receptor"),
           "setup_s": _num("Tiempos: preparación mínima en s"),
           "hold_s": _num("Tiempos: retención mínima en s")},
          ["mode"])
    def _(args):
        opts = dict(args)
        mode = opts.pop("mode")
        if "at_s" in opts:
            opts["at"] = opts.pop("at_s")
        view = SESSION.view(mode, **opts)
        if mode == "osciloscopio":
            for ch in view.get("channels", []):   # al agente le bastan las medidas
                ch.pop("t", None)
                ch.pop("y", None)
        return view

    @tool("esd_exposed_pads",
          "Pads de la PCB que quedan al alcance de la mano (conectores, botones, "
          "puntos de prueba), candidatos a recibir una descarga electrostática.")
    def _(args):
        return exposed_nets(bridge.list_pads())

    @tool("esd_check",
          "Simula una descarga IEC 61000-4-2 en un pad expuesto y busca dónde poner el "
          "diodo TVS en la pista hacia el integrado. Si falta trace_mm, la mide en la PCB.",
          {"entry_ref": _str("Pad expuesto: J1, SW2..."),
           "entry_net": _str("Net de ese pad"),
           "victim_ref": _str("Integrado que se protege, p. ej. U1"),
           "trace_mm": _num("Longitud de pista del pad al pin"),
           "kv": _num("Tensión de la descarga por contacto (8 por defecto)"),
           "victim_vdd": _num("Alimentación del integrado (3.3 por defecto)"),
           "victim_hbm_v": _num("Resistencia ESD del pin según su datasheet, HBM en V"),
           "max_series_ohm": _num("Mayor resistencia en serie que admite la señal"),
           "tvs_vbr": _num("Ruptura del TVS en V (5 por defecto)"),
           "tvs_cj_pf": _num("Capacidad del TVS en pF (0.5 por defecto)")},
          ["entry_ref", "entry_net", "victim_ref"])
    def _(args):
        poly: list = []
        trace = args.get("trace_mm")
        if trace is None:
            branches, _, poly = pcb_branches(bridge, args["entry_net"], args["entry_ref"])
            trace = branches.get(args["victim_ref"])
            if trace is None:
                raise ValueError("No encontré pista entre el pad y el integrado en la PCB")
        path = EsdPath(args["entry_ref"], args["entry_net"], args["victim_ref"], trace,
                       victim_vdd=args.get("victim_vdd", 3.3),
                       victim_hbm_v=args.get("victim_hbm_v", 2000),
                       max_series_ohm=args.get("max_series_ohm", 220),
                       polyline_mm=poly)
        vdd = args.get("victim_vdd", 3.3)
        vbr = args.get("tvs_vbr", max(5.0, round(vdd * 1.5, 1)))
        cj = args.get("tvs_cj_pf", 0.5)
        tvs = Tvs(name=f"TVS de {vdd:g} V de trabajo, ruptura {vbr:g} V, {cj:g} pF",
                  vrwm_v=vdd, vbr_v=vbr, cj_pf=cj)
        result = analyze_path(path, args.get("kv", 8.0), tvs)
        SESSION.esd = [r for r in SESSION.esd if r["entry"] != result["entry"]] + [result]
        return result
