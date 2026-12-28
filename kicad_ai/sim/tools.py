"""Herramientas del simulador para el agente de IA.

Se registran desde kicad_ai/tools.py con `register_sim_tools(tool, bridge)`.
Todas trabajan sobre una sola sesión (`SESSION`), la misma que muestra la
ventana del simulador, así lo que hace el chat se ve en la ventana.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any, Callable

from .circuit import Circuit
from .esd import EsdPath, Tvs, analyze_path, exposed_nets
from .netprops import PadPoint, Segment, branch_lengths, delay_ps_per_mm
from .panel import add_switches
from .schematic import Schematic
from .session import DEMOS, SimSession
from .standins import fill_missing
from .stimulus import ADDED, apply_chosen, fill_stimulus, put_source, remember_source, said_once
from .board import Board, apply_fab_rules, net_parasitics, programming_paths, review
from .instruments import MULTIMETER_MODES
from .pcb import BoardDeck, between_layers
from .views import MODES

SESSION = SimSession()
SCHEMATIC: dict[str, Any] = {}       # «current»: el esquema leído; «path»: su archivo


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


def on_screen(path: str, editor, project: Callable[[], str], folder: str) -> str:
    """El esquema tal como se ve: si `path` es el que está abierto, una copia con lo no guardado."""
    opened = project()
    if editor is None or not opened or Path(opened).resolve() != Path(path).resolve():
        return path
    from ..draw.tools import snapshot
    return snapshot(editor, folder) or path


def register_sim_tools(tool: Callable, bridge, editor=None,
                       project: Callable[[], str] = lambda: "") -> None:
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
          "crea componentes ni bibliotecas. left_out son las piezas sin modelo que quedan fuera: el resto "
          "se simula igual, y se lo dices a la persona. simple_models van con un modelo genérico, y "
          "programmed son los ESP32, que corren su programa con sim_show.",
          {"path": _str("Ruta del .kicad_sch raíz del proyecto")}, ["path"])
    def _(args):
        with tempfile.TemporaryDirectory(prefix="kicad_ai_", ignore_cleanup_errors=True) as tmp:
            path = on_screen(args["path"], editor, project, tmp)
            sch = Schematic.from_file(path)
            circuit = Circuit.from_schematic(path, source=args["path"])
            netlist = "\n".join(p.to_line() for p in circuit.parts)
            for switch in add_switches(circuit, netlist, path, None, sch.components)[0]:
                switch.add_to(circuit, live=False)      # en reposo, como está dibujado
        SCHEMATIC.update(current=sch, path=args["path"])
        SESSION.circuit = circuit
        from .values import NO_GROUND, tidy_values, without_ground, wrong_values
        tidied, wrong = tidy_values(circuit, sch.components)
        problems = ([wrong_values(wrong)] if wrong else []) + (
            [NO_GROUND] if without_ground(circuit) else [])
        found = fill_missing(circuit, sch.components)
        assumed = tidied + fill_stimulus(SESSION.circuit, components=sch.components)
        assumed = said_once(assumed + apply_chosen(SESSION.circuit, args["path"]))
        SESSION.lines.clear()
        SESSION.result = None
        return {**SESSION.summary(), "assumed_sources": assumed, "simple_models": found.simple,
                "left_out": [{"ref": r, "value": found.names.get(r, "")} for r in found.out],
                "programmed": found.mcus, **({"problems": problems} if problems else {})}

    @tool("sim_set_source",
          "Pone o cambia una fuente solo para la simulación, sin tocar el esquemático: la "
          "señal de una fuente que ya existe (ref) o una fuente nueva entre una red y tierra "
          "(net); si la red ya tiene la suya, cambia esa. Vale también para la simulación viva de sim_show. Decide tú el valor por lo que hace el circuito y dilo en la respuesta.",
          {"ref": _str("Referencia de la fuente, por ejemplo V1"),
           "net": _str("Red que alimenta o excita, por ejemplo /entrada"),
           "value": _str("Valor SPICE: 'DC 5', 'SIN(0 2 60)', 'PULSE(0 3.3 0 1n 1n 5u 10u)'")},
          ["value"])
    def _(args):
        value = args["value"].strip()
        if not re.fullmatch(r"[\w ().,+-]+", value):
            raise ValueError("Escribe solo el valor de la fuente, por ejemplo SIN(0 2 60)")
        circuit = SESSION.circuit
        if args.get("ref"):
            part = circuit.part(args["ref"])
            if part.kind not in "vi":
                raise ValueError(f"{part.ref} no es una fuente")
            if "path" in SCHEMATIC:
                remember_source(SCHEMATIC["path"], part.ref, value, part.rest)
            part.rest = value
        else:
            net = args.get("net") or ""
            if net not in circuit.nets():
                raise ValueError(f"No hay ninguna red «{net}»")
            drawn = {p.ref: p.rest for p in circuit.parts if not p.ref.startswith(ADDED)}
            part = put_source(circuit, net, value)
            if "path" in SCHEMATIC:
                before = drawn.get(part.ref)
                remember_source(SCHEMATIC["path"], net if before is None else part.ref, value, before)
        SESSION.result = None
        return {"ref": part.ref, "nodes": part.nodes, "value": part.rest}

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
                        "description": "Osciloscopio: sondas como v(CLK), i(R1), p(R1). "
                                       "Con la placa: v([U8.2]), v([via@x,y:F.Cu],"
                                       "[via@x,y:B.Cu]), i([pista@x,y:B.Cu])"},
           "time_per_div": _num("Osciloscopio: segundos por división"),
           "probe": _str("Multímetro: v(net), v(a,b), i(ref) o p(ref); en la placa, "
                         "puntos entre corchetes como en channels"),
           "net": _str("Placa: solo esta net"),
           "meter": _str("Multímetro (freq, period y duty hacen de frecuencímetro)",
                         list(MULTIMETER_MODES)),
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
           "tvs_cj_pf": _num("Capacidad del TVS en pF (0.5 por defecto)"),
           "series_ohm": _num("Resistencia que ya está en serie hacia el pin (p. ej. 33)"),
           "series_at_mm": _num("Dónde está esa resistencia, en mm desde el pad expuesto"),
           "pin_cap_nf": _num("Condensador que ya está junto al pin, en nF"),
           "tvs_ok_from_mm": _num("No probar el TVS antes de esta distancia (falta sitio)")},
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
                       polyline_mm=poly,
                       series_ohm=args.get("series_ohm", 0.0),
                       series_at_mm=args.get("series_at_mm"),
                       pin_cap_nf=args.get("pin_cap_nf", 0.0),
                       tvs_ok_from_mm=args.get("tvs_ok_from_mm", 0.0))
        vdd = args.get("victim_vdd", 3.3)
        vbr = args.get("tvs_vbr", max(5.0, round(vdd * 1.5, 1)))
        cj = args.get("tvs_cj_pf", 0.5)
        tvs = Tvs(name=f"TVS de {vdd:g} V de trabajo, ruptura {vbr:g} V, {cj:g} pF",
                  vrwm_v=vdd, vbr_v=vbr, cj_pf=cj)
        result = analyze_path(path, args.get("kv", 8.0), tvs)
        SESSION.esd = [r for r in SESSION.esd if r["entry"] != result["entry"]] + [result]
        return result

    # ---- La placa real --------------------------------------------------

    def _need_board() -> Board:
        if SESSION.board is None:
            raise ValueError("No hay placa cargada. Usa board_load primero.")
        return SESSION.board

    @tool("board_load",
          "Carga la PCB para simular sobre su cobre: la que está abierta en KiCad (sin "
          "path, incluye lo no guardado) o un archivo .kicad_pcb. Lee pistas, arcos, "
          "vías, pads con su pin del símbolo, rellenos, stackup y borde.",
          {"path": _str("Ruta de un .kicad_pcb; vacío = la placa abierta en KiCad")})
    def _(args):
        path = args.get("path")
        board = Board.from_pcb_file(path) if path else \
            Board.from_pcb_text(bridge.board_text(), source="KiCad (placa abierta)")
        SESSION.board = board
        SESSION.pcb = BoardDeck(board)
        SESSION.recommendations, SESSION.current_maps = [], []
        return {"source": board.source, "nets": len(board.nets()), "pads": len(board.pads),
                "segments": len(board.segs), "vias": len(board.vias),
                "layers": {k: {"h_mm": round(v.h_mm, 3), "er": v.er, "inner": v.inner,
                               "plane": v.reference} for k, v in board.layers.items()},
                "outline_mm": board.outline}

    @tool("board_fab_rules",
          "Usa el stackup y las tolerancias del fabricante (p. ej. JLCPCB) en lugar de "
          "los del archivo. Después cada tramo trae su impedancia y retardo en el peor "
          "caso del margen que garantiza la fábrica.",
          {"rules": {"type": "object", "description":
                     "{name, thickness_mm, width_tol_pct, dielectric_tol_pct, er_tol, "
                     "layers: {F.Cu: {copper_mm, h_mm, er}}}"}}, ["rules"])
    def _(args):
        board = apply_fab_rules(_need_board(), args["rules"])
        SESSION.pcb = BoardDeck(board)
        return {"fab": board.fab.get("name"), "layers": {
            k: {"copper_mm": v.copper_mm, "h_mm": v.h_mm, "er": v.er}
            for k, v in board.layers.items()}}

    @tool("board_parasitics",
          "Resistencia, inductancia, capacidad, impedancia y retardo de cada tramo de "
          "un net en la placa real, y los totales.",
          {"net": _str("Nombre del net")}, ["net"])
    def _(args):
        return net_parasitics(_need_board(), args["net"])

    @tool("board_review",
          "Revisa la placa con simulaciones sobre el cobre real y devuelve "
          "recomendaciones como datos (posición, capa, net, pieza sugerida, valor y "
          "motivo): desacoplo, corriente en pistas, ESD y TVS, carcasas, ferritas, "
          "pares. No coloca nada en la placa.",
          {"checks": {"type": "array", "items": {"type": "string"},
                      "description": "desacoplo, corriente, esd, ferrita, longitud (todas si falta)"},
           "kv": _num("Descarga de ESD por contacto en kV (8 por defecto)"),
           "hbm_v": _num("Resistencia ESD de los pines, HBM en V (2000 por defecto)"),
           "loads": {"type": "object", "description":
                     "Pico de corriente por integrado: {\"U8\": {\"i_a\": 0.35, "
                     "\"rise_ns\": 5}}"},
           "supplies": {"type": "object", "description":
                        "Reparto de corriente: {\"+3.3V\": {\"source\": \"U3.2\", "
                        "\"volts\": 3.3, \"loads\": {\"U8.2\": 0.4}}}"}})
    def _(args):
        kwargs = {k: args[k] for k in ("checks", "kv", "hbm_v", "loads", "supplies")
                  if k in args}
        out = review(_need_board(), **kwargs)
        SESSION.recommendations = out["recommendations"]
        SESSION.current_maps = out.get("current_maps", [])
        return out

    @tool("board_recommendations",
          "Las recomendaciones de la última revisión, para el copiloto o para "
          "explicarlas. Cada una tiene id, posición, net, pieza, valor y motivo.",
          {"severity": _str("Filtrar", ["rojo", "amarillo", "info"])})
    def _(args):
        recs = SESSION.recommendations
        if args.get("severity"):
            recs = [r for r in recs if r["severity"] == args["severity"]]
        return {"recommendations": recs}

    @tool("board_mark_in_kicad",
          "Dibuja las recomendaciones en la PCB abierta como círculos y textos en una "
          "capa de comentarios (Cmts.User), en un grupo que se borra con "
          "board_clear_marks. No coloca ni mueve componentes.",
          {"ids": {"type": "array", "items": {"type": "string"},
                   "description": "Solo estas recomendaciones (todas si falta)"},
           "layer": _str("Capa de dibujo (Cmts.User por defecto)")})
    def _(args):
        recs = SESSION.recommendations
        if args.get("ids"):
            wanted = set(args["ids"])
            recs = [r for r in recs if r["id"] in wanted]
        return bridge.mark_recommendations(recs, args.get("layer") or "Cmts.User")

    @tool("board_clear_marks", "Borra de la PCB solo las marcas del simulador.")
    def _(args):
        return bridge.clear_marks()

    @tool("board_programming_paths",
          "Por cada ESP32 de la placa, qué pines de programación tiene (USB, UART con "
          "arranque y EN, JTAG), a qué net van y si llegan a un conector, con la "
          "longitud de cobre. Datos para la tarea del firmware; no decide si se puede "
          "subir el código.")
    def _(args):
        return {"mcus": programming_paths(_need_board())}

    @tool("board_simulate",
          "Simula el circuito de la sesión sobre el cobre real de la placa: cada pista "
          "con su R, L y C, cada vía entre capas, cada relleno por capa. Después el "
          "osciloscopio y el multímetro aceptan puntos de la placa entre corchetes: "
          "[U8.2], [U8.2:B.Cu], [via@x,y:In1.Cu], [pista@x,y:F.Cu], [plano@GND:In1.Cu].",
          {"on": {"type": "boolean", "description": "false vuelve a la red ideal"},
           "split_mm": _num("Largo de cada trozo de pista simulado (5 por defecto)"),
           "ground": {"type": "boolean",
                      "description": "Simular también el cobre de tierra (rebote de tierra)"},
           "ground_ref": _str("Pad que hace de nodo 0 con ground, p. ej. U3.2"),
           "nets": {"type": "array", "items": {"type": "string"},
                    "description": "Solo estas nets como cobre (todas si falta)"}})
    def _(args):
        board = _need_board()
        if args.get("on") is False:
            SESSION.on_board = False
            return {"on_board": False}
        SESSION.pcb = BoardDeck(board, split_mm=args.get("split_mm", 5.0),
                                ground=bool(args.get("ground")),
                                ground_ref=args.get("ground_ref"), nets=args.get("nets"))
        SESSION.on_board = True
        SESSION.run()
        return {**SESSION.summary(), "copper_nets": sorted(SESSION.pcb.graphs),
                "assumptions": SESSION.pcb.assumptions}

    @tool("board_probe_points",
          "Puntos donde se puede poner una punta en una net de la placa simulada: "
          "pads, vías por capa, trozos de pista y planos.",
          {"net": _str("Nombre del net")}, ["net"])
    def _(args):
        if SESSION.pcb is None or not SESSION.on_board:
            raise ValueError("Primero board_simulate")
        return {"points": SESSION.pcb.points(args["net"])}

    @tool("board_between_layers",
          "Sondas listas para medir una vía de cara a cara (o de capa a capa).",
          {"x_mm": _num("X de la vía"), "y_mm": _num("Y de la vía")}, ["x_mm", "y_mm"])
    def _(args):
        if SESSION.pcb is None or not SESSION.on_board:
            raise ValueError("Primero board_simulate")
        return {"channels": between_layers(SESSION.pcb, args["x_mm"], args["y_mm"])}
