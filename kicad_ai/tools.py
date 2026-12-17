"""Herramientas que el agente puede usar. Se definen una sola vez aquí y se
entregan a cualquier proveedor (y, en la fase 2, al servidor MCP)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from firmware import FirmwareManager
from providers import ToolSpec

from . import calculators
from .kicad_bridge import KiCadBridge


def _num(desc: str) -> dict:
    return {"type": "number", "description": desc}


def build_tools(bridge: KiCadBridge, firmware: FirmwareManager | None = None
                ) -> tuple[list[ToolSpec], Callable[[str, dict], Any]]:
    firmware = firmware or FirmwareManager()
    last_build: dict[str, Any] = {}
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

    _target = {"type": "string", "description": "Variante: esp32, esp32s2, esp32s3, esp32c2, "
               "esp32c3, esp32c5, esp32c6, esp32c61, esp32h2, esp32p4..."}

    @tool("firmware_targets",
          "Variantes ESP32 soportadas: si compilan con ESP-IDF o Arduino y en qué emulador "
          "corren (wokwi = pines y periféricos, qemu = local, solo consola).")
    def _(args):
        return firmware.targets()

    @tool("firmware_status",
          "Herramientas instaladas para una variante (ESP-IDF, QEMU, wokwi-cli, arduino-cli, "
          "kicad-cli), qué emuladores están listos y qué falta instalar. No instala nada.",
          {"target": _target}, ["target"])
    def _(args):
        return firmware.status(args["target"])

    @tool("firmware_new_project",
          "Crea un proyecto ESP-IDF mínimo (parpadeo de un GPIO y mensajes por consola) "
          "en una carpeta. No pisa archivos existentes.",
          {"path": {"type": "string", "description": "Carpeta del proyecto"},
           "name": {"type": "string", "description": "Nombre del proyecto (letras, números, _)"},
           "blink_gpio": {"type": "integer", "description": "GPIO que parpadea (2 por defecto)"}},
          ["path"])
    def _(args):
        return {"created": firmware.new_project(Path(args["path"]), args.get("name", "firmware"),
                                                int(args.get("blink_gpio", 2)))}

    @tool("firmware_build",
          "Compila con ESP-IDF (idf.py) o Arduino-ESP32 (arduino-cli) para la variante "
          "elegida y arma la imagen de flash que se carga en la placa simulada.",
          {"project": {"type": "string", "description": "Carpeta del proyecto o sketch"},
           "target": _target,
           "kind": {"type": "string", "enum": ["auto", "idf", "arduino"]}},
          ["project", "target"])
    def _(args):
        build = firmware.build(Path(args["project"]), args["target"], args.get("kind", "auto"))
        image = firmware.flash(build)
        last_build.update(build=build, image=image, project=Path(args["project"]))
        return {**build.to_dict(), "flash_image": str(image)}

    @tool("firmware_run",
          "Ejecuta el último firmware compilado en el emulador. Con 'schematic' lee qué GPIO "
          "van a qué red y entrega sus señales al simulador del circuito. backend: auto, "
          "wokwi (sube el firmware a la nube de Wokwi; úsalo solo si la persona lo aceptó) o "
          "qemu (local, sin pines).",
          {"backend": {"type": "string", "enum": ["auto", "wokwi", "qemu"]},
           "schematic": {"type": "string", "description": "Ruta del .kicad_sch (opcional)"},
           "mcu_ref": {"type": "string", "description": "Referencia del ESP32, p. ej. U1"},
           "timeout_ms": {"type": "integer", "description": "Tiempo de simulación en ms"},
           "expect_text": {"type": "string", "description": "Termina bien al ver este texto"}},
          [])
    def _(args):
        if not last_build:
            raise ValueError("Primero compila con firmware_build.")
        probes = []
        if args.get("schematic"):
            probes = firmware.probes_from_schematic(Path(args["schematic"]), args.get("mcu_ref"))
        result = firmware.run(last_build["build"], last_build["image"],
                              args.get("backend", "auto"), probes,
                              int(args.get("timeout_ms", 10_000)), args.get("expect_text"),
                              project=last_build["project"])
        return result.to_dict()

    def execute(name: str, args: dict) -> Any:
        handler = handlers.get(name)
        if handler is None:
            raise KeyError(f"Herramienta desconocida: {name}")
        return handler(args)

    return specs, execute
