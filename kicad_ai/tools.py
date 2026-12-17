"""Herramientas que el agente puede usar. Se definen una sola vez aquí y se
entregan a cualquier proveedor (y, en la fase 2, al servidor MCP)."""

from __future__ import annotations

from typing import Any, Callable

from providers import ToolSpec

from . import calculators
from .components.agent_tools import register_component_tools
from .kicad_bridge import KiCadBridge


def _num(desc: str) -> dict:
    return {"type": "number", "description": desc}


def build_tools(bridge: KiCadBridge, live: Callable[[], Any] | None = None
                ) -> tuple[list[ToolSpec], Callable[[str, dict], Any]]:
    """live: función que devuelve la sesión en vivo (ver kicad_ai/live)."""
    handlers: dict[str, Callable[[dict], Any]] = {}
    specs: list[ToolSpec] = []

    def tool(name: str, description: str, properties: dict | None = None,
             required: list[str] | None = None):
        schema = {"type": "object", "properties": properties or {},
                  "required": required or [], "additionalProperties": False}

        def register(fn: Callable[[dict], Any]):
            specs.append(ToolSpec(name, description, schema))
            handlers[name] = fn
            return fn
        return register

    # Simulador de circuito (kicad_ai/sim): instrumentos, longitudes por net y ESD.
    from .sim.tools import register_sim_tools
    register_sim_tools(tool, bridge)
    # Componentes simulados desde datasheets (kicad_ai/components)
    register_component_tools(tool)
    # Reglas de diseño propias de la persona, leídas de su computadora (kicad_ai/user_rules)
    from .user_rules import register_rule_tools
    register_rule_tools(tool)

    @tool("kicad_board_summary",
          "Resumen de la PCB abierta en KiCad: capas de cobre, huellas, redes, "
          "pistas, vías, zonas y longitud total de pistas.")
    def _(args):
        return bridge.board_summary()

    @tool("kicad_list_footprints",
          "Lista las huellas de la PCB con referencia, valor, posición en mm, rotación y capa.")
    def _(args):
        return bridge.list_footprints()

    @tool("kicad_list_nets", "Lista los nombres de las redes de la PCB.")
    def _(args):
        return bridge.list_nets()

    @tool("kicad_net_length",
          "Longitud total de pista ruteada de una red, en mm, con los anchos usados.",
          {"net": {"type": "string", "description": "Nombre exacto de la red"}}, ["net"])
    def _(args):
        return bridge.net_track_length(args["net"])

    @tool("calc_led_resistor",
          "Resistencia en serie para un LED, con el valor E24 más cercano y su potencia.",
          {"supply_v": _num("Tensión de alimentación en V"),
           "led_vf": _num("Caída directa del LED en V, del datasheet"),
           "led_ma": _num("Corriente deseada en mA")},
          ["supply_v", "led_vf", "led_ma"])
    def _(args):
        return calculators.led_resistor(**args)

    @tool("calc_voltage_divider", "Tensión de salida y corriente de un divisor resistivo.",
          {"vin": _num("Tensión de entrada en V"), "r_top": _num("Resistencia superior en ohm"),
           "r_bottom": _num("Resistencia inferior en ohm")},
          ["vin", "r_top", "r_bottom"])
    def _(args):
        return calculators.voltage_divider(**args)

    @tool("calc_trace_width",
          "Ancho mínimo de pista para una corriente según IPC-2221.",
          {"current_a": _num("Corriente en A"),
           "temp_rise_c": _num("Aumento de temperatura permitido en °C (10 por defecto)"),
           "copper_oz": _num("Espesor de cobre en oz (1 por defecto)"),
           "external": {"type": "boolean", "description": "Capa externa (true) o interna"}},
          ["current_a"])
    def _(args):
        return calculators.ipc2221_trace_width(**args)

    @tool("calc_microstrip",
          "Impedancia característica y retardo por mm de una microcinta.",
          {"width_mm": _num("Ancho de la pista en mm"),
           "height_mm": _num("Altura del dieléctrico hasta el plano en mm"),
           "er": _num("Permitividad relativa (FR-4 ≈ 4.3)"),
           "thickness_mm": _num("Espesor del cobre en mm (0.035 = 1 oz)")},
          ["width_mm", "height_mm"])
    def _(args):
        return calculators.microstrip_impedance(**args)

    if live is not None:
        from .live.tools import register_live_tools
        register_live_tools(tool, live)
    # Fabricación (kicad_ai/fab): reglas y tolerancias de la fábrica, BOM, CPL, stock.
    from .fab.agent_tools import register_fab_tools
    register_fab_tools(tool, bridge)
    # Módulos ya hechos (ESC, BEC...) acoplados a la placa (kicad_ai/modules).
    from .modules.tools import register_module_tools
    register_module_tools(tool, bridge)

    def execute(name: str, args: dict) -> Any:
        handler = handlers.get(name)
        if handler is None:
            raise KeyError(f"Herramienta desconocida: {name}")
        return handler(args)

    return specs, execute
