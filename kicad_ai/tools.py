"""Herramientas que el agente puede usar. Se definen una sola vez aquí y se
entregan a cualquier proveedor (y, en la fase 2, al servidor MCP)."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from firmware import FirmwareManager
from providers import ToolSpec

from . import calculators
from .components.agent_tools import register_component_tools
from .kicad_bridge import KiCadBridge


def _num(desc: str) -> dict:
    return {"type": "number", "description": desc}


def build_tools(bridge: KiCadBridge, live: Callable[[], Any] | None = None,
                firmware: FirmwareManager | None = None, editor=None,
                project: Callable[[], str] = lambda: "",
                projects: Callable[[Callable], None] | None = None, desk=None,
                words: Callable[[], str] | None = None, topic: Callable[[], str] | None = None,
                permits=None
                ) -> tuple[list[ToolSpec], Callable[[str, dict], Any]]:
    """live: función que devuelve la sesión en vivo (ver kicad_ai/live).
    editor: canal con el esquema abierto (ver kicad_ai/draw).
    project: ruta del esquema o la placa abiertos y guardados, o "".
    projects: en la ventana principal, registra las herramientas de proyectos.
    desk: lo que la persona ve mientras trabaja (ver kicad_ai/desk.py).
    permits: lo que solo se hace si la persona pulsa que sí (ver kicad_ai/permisos.py).
    words: lo que la persona escribió en esta conversación; topic: su proyecto (ver kicad_ai/contexto.py)."""
    firmware = firmware or FirmwareManager()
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

    if words is not None:
        from .contexto import register_context_tools
        register_context_tools(tool, topic or project, words, permits)
    if permits is not None:
        from .github import CLIENT_ID, register_github_tools
        if CLIENT_ID:       # sin ella no hay con qué entrar: que la IA no lo ofrezca
            register_github_tools(tool, permits, project, topic or project, lambda text: editor.progress(text) if editor is not None else None)
    if desk is not None:
        from .desk import register_desk_tools
        register_desk_tools(tool, desk)
    # Simulador de circuito (kicad_ai/sim): instrumentos, longitudes por net y ESD.
    from .sim.tools import on_screen, register_sim_tools
    register_sim_tools(tool, bridge, editor, project)
    from .firmware_code import register_firmware_code_tools
    register_firmware_code_tools(tool, project, editor)
    # Componentes simulados desde datasheets (kicad_ai/components)
    from .parts.tools import refresh, register_part_tools
    register_part_tools(tool, editor, project)
    register_component_tools(tool, refresh=lambda: refresh(editor, project), project=project)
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

    @tool("calc_spacing",
          "Separación mínima entre conductores por tensión (IPC-2221, tabla 6-1). No vale como "
          "aislamiento de seguridad frente a la red eléctrica.",
          {"voltage_v": _num("Tensión de pico entre los dos conductores en V"),
           "case": {"type": "string", "enum": ["B1", "B2", "B4", "A6"],
                    "description": "B1 interna, B2 externa sin recubrir, B4 externa bajo "
                                   "máscara (por defecto), A6 terminal sin recubrir"}},
          ["voltage_v"])
    def _(args):
        return calculators.ipc2221_spacing(**args)

    @tool("calc_critical_length",
          "Longitud a partir de la cual una pista se comporta como línea de transmisión, "
          "según el tiempo de subida del driver.",
          {"rise_ns": _num("Tiempo de subida del driver en ns, del datasheet o modelo IBIS"),
           "delay_ps_per_mm": _num("Retardo por mm (6 en FR-4, o el de calc_microstrip)")},
          ["rise_ns"])
    def _(args):
        return calculators.critical_length(**args)

    @tool("calc_i2c_pullup", "Intervalo de resistencia de pull-up para un bus I2C.",
          {"vdd": _num("Tensión del bus en V"), "bus_pf": _num("Capacidad total del bus en pF"),
           "rise_ns": _num("Subida máxima en ns (1000 a 100 kHz, 300 a 400 kHz, 120 a 1 MHz)"),
           "iol_ma": _num("Corriente IOL garantizada en mA (3 por defecto)")},
          ["vdd", "bus_pf"])
    def _(args):
        return calculators.i2c_pullup(**args)

    @tool("calc_snap_fit",
          "Deformación de un gancho a presión (voladizo) de una carcasa frente a la admisible.",
          {"length_mm": _num("Largo del brazo en mm"),
           "root_thickness_mm": _num("Espesor en la raíz en mm"),
           "deflection_mm": _num("Flexión al encajar en mm"),
           "allowable_strain_pct": _num("Deformación admisible del material impreso en %"),
           "tapered": {"type": "boolean", "description": "La punta mide la mitad que la raíz"},
           "repeated": {"type": "boolean", "description": "Se abre y cierra muchas veces"}},
          ["length_mm", "root_thickness_mm", "deflection_mm", "allowable_strain_pct"])
    def _(args):
        return calculators.snap_fit(**args)

    _target = {"type": "string", "description": "Variante: esp32, esp32s2, esp32s3, esp32c2, "
               "esp32c3, esp32c5, esp32c6, esp32c61, esp32h2, esp32p4..."}

    @tool("firmware_targets",
          "Variantes ESP32 soportadas: si compilan con ESP-IDF o Arduino, cuántos GPIO "
          "tienen, por dónde se programan y en qué nivel se simulan (qemu_gpio = código "
          "máquina con pines, qemu = código máquina sin pines, host = simulador propio con "
          "pines, para todas).")
    def _(args):
        return firmware.targets()

    @tool("firmware_status",
          "Qué simuladores están listos para una variante. El simulador propio (host) viene con "
          "KiCad AI y siempre sirve; los demás son opcionales. Nunca le pidas a la persona que "
          "instale nada.",
          {"target": _target}, ["target"])
    def _(args):
        return firmware.status(args["target"])

    @tool("firmware_new_project",
          "Crea un proyecto ESP-IDF en una carpeta, sin pisar archivos existentes. template "
          "'blink': parpadea un GPIO y escribe por consola. template 'webctl': se conecta al "
          "Wi-Fi (WPA2) con IP fija y sirve una página con botones Encender y Apagar que "
          "mueven el GPIO.",
          {"path": {"type": "string", "description": "Carpeta del proyecto"},
           "name": {"type": "string", "description": "Nombre del proyecto (letras, números, _)"},
           "blink_gpio": {"type": "integer", "description": "GPIO del LED (2 por defecto)"},
           "template": {"type": "string", "enum": ["blink", "webctl"]},
           "wifi": {"type": "object", "description":
                    "Solo webctl: ssid, password, ip, gateway, netmask",
                    "properties": {k: {"type": "string"} for k in
                                   ("ssid", "password", "ip", "gateway", "netmask")}}},
          ["path"])
    def _(args):
        return {"created": firmware.new_project(Path(args["path"]), args.get("name", "firmware"),
                                                int(args.get("blink_gpio", 2)),
                                                args.get("template", "blink"), args.get("wifi"))}

    @tool("firmware_build",
          "Compila con ESP-IDF (idf.py) o Arduino-ESP32 (arduino-cli) para la variante "
          "elegida y arma la imagen de flash completa, como la que se graba en el chip.",
          {"project": {"type": "string", "description": "Carpeta del proyecto o sketch"},
           "target": _target,
           "kind": {"type": "string", "enum": ["auto", "idf", "arduino"]}},
          ["project", "target"])
    def _(args):
        build = firmware.build(Path(args["project"]), args["target"], args.get("kind", "auto"))
        image = firmware.flash(build)
        return {**build.to_dict(), "flash_image": str(image)}

    _schematic = {"type": "string",
                  "description": "Ruta del .kicad_sch, de una netlist .net exportada de KiCad, "
                                 "o del .kicad_pcb para subir por la PCB terminada"}

    @tool("firmware_upload_check",
          "Revisa si el código se puede subir al ESP32 como en la placa real, en el esquema "
          "o en la PCB terminada (con la PCB solo cuenta el cobre: pistas, vías y zonas "
          "rellenas; una red sin rutar queda cortada y la entrada puede ser un conector o "
          "pads de prueba TP): "
          "con un chip suelto exige cristal, flash, EN y un camino completo (USB D-/D+ del "
          "USB-Serial/JTAG, UART0 con puente USB-serie y pines de arranque, USB OTG o "
          "JTAG). Un módulo o una placa de desarrollo ya traen lo suyo. Solo lee los "
          "símbolos y huellas que ya están en el proyecto; no crea componentes.",
          {"schematic": _schematic, "target": _target,
           "mcu_ref": {"type": "string", "description": "Referencia del ESP32, p. ej. U1"}},
          ["schematic"])
    def _(args):
        with tempfile.TemporaryDirectory(prefix="kicad_ai_") as tmp:
            return firmware.check_upload(Path(on_screen(args["schematic"], editor, project, tmp)),
                                         args.get("target"), args.get("mcu_ref")).to_dict()

    @tool("firmware_run",
          "Sube el firmware del proyecto a la placa simulada y la ejecuta. Con 'schematic' "
          "primero revisa que la subida esté bien cableada (si no, falla como en la placa "
          "real) y luego entrega las señales de los GPIO al simulador del circuito. backend: "
          "auto, qemu_gpio (código máquina con pines; ESP32 y ESP32-C3), qemu (código "
          "máquina sin pines) o host (simulador propio, todas las variantes).",
          {"project": {"type": "string", "description": "Carpeta del proyecto o sketch"},
           "target": _target,
           "backend": {"type": "string", "enum": ["auto", "qemu_gpio", "qemu", "host"]},
           "schematic": _schematic,
           "mcu_ref": {"type": "string", "description": "Referencia del ESP32, p. ej. U1"},
           "timeout_ms": {"type": "integer", "description": "Tiempo de simulación en ms"},
           "expect_text": {"type": "string", "description": "Termina bien al ver este texto"},
           "inputs": {"type": "array", "description":
                      "Entradas desde el circuito: [t_us, 'D' o 'A', gpio, nivel o valor de 12 bits]",
                      "items": {"type": "array"}}},
          ["project", "target"])
    def _(args):
        stimulus = [(float(t), str(k), int(g), int(v)) for t, k, g, v in args.get("inputs") or []]
        with tempfile.TemporaryDirectory(prefix="kicad_ai_") as tmp:
            sheet = args.get("schematic")
            result = firmware.simulate(Path(args["project"]), args["target"],
                                       args.get("backend", "auto"),
                                       Path(on_screen(sheet, editor, project, tmp)) if sheet else None,
                                       args.get("mcu_ref"), timeout_ms=int(args.get("timeout_ms", 10_000)),
                                       expect_text=args.get("expect_text"), stimulus=stimulus)
            return result.to_dict()

    _wifi_fix = {"type": "object", "description":
                 "Corrige lo que no se leyó del código: ssid, password, static_ip, gateway, "
                 "netmask, ports (lista), channel",
                 "properties": {"ssid": {"type": "string"}, "password": {"type": "string"},
                                "static_ip": {"type": "string"}, "gateway": {"type": "string"},
                                "netmask": {"type": "string"}, "channel": {"type": "integer"},
                                "ports": {"type": "array", "items": {"type": "integer"}}}}
    _share = {"type": "string", "enum": ["auto", "local", "lan"], "description":
              "auto: en la IP del código si la PC la tiene como alias, si no en localhost; "
              "local: solo localhost; lan: también desde otros equipos de la red de la PC"}

    @tool("firmware_network_plan",
          "Lee del código la red Wi-Fi que espera el firmware (SSID, si tiene contraseña, "
          "IP fija, puertos del servidor) y dice en qué dirección de la PC se abrirá su "
          "página. Si la PC no tiene la IP del ESP32, trae los comandos para añadirla como "
          "alias; esos los corre la persona como administrador, nunca tú. No enciende nada.",
          {"project": {"type": "string", "description": "Carpeta del proyecto"},
           "target": _target, "share": _share, "wifi": _wifi_fix},
          ["project", "target"])
    def _(args):
        return firmware.network_plan(Path(args["project"]), args["target"],
                                     args.get("share", "auto"), args.get("wifi"))

    @tool("firmware_live_start",
          "Compila, sube y deja encendida la placa simulada en tiempo real, con cualquier ESP32. "
          "Le escribes en la consola con firmware_live_serial. Con el QEMU con GPIO (ESP32 y "
          "ESP32-C3), si el firmware se conecta al Wi-Fi, un router simulado con el "
          "SSID y la contraseña del código (WPA2 real) le da red, y su servidor web se abre "
          "desde el navegador de la PC: los botones mueven los pines de verdad. Devuelve el "
          "id, las URL y el estado. Con 'router' simulas tu red de casa: si su nombre o "
          "clave no coinciden con el código, el ESP32 no conecta, como en la vida real.",
          {"project": {"type": "string", "description": "Carpeta del proyecto"},
           "target": _target, "schematic": _schematic,
           "mcu_ref": {"type": "string", "description": "Referencia del ESP32, p. ej. U1"},
           "share": _share, "wifi": _wifi_fix,
           "router": {"type": "object", "description": "ssid, password y channel del router",
                      "properties": {"ssid": {"type": "string"},
                                     "password": {"type": "string"},
                                     "channel": {"type": "integer"}}},
           "wait_s": {"type": "number", "description": "Espera hasta que la página conteste "
                      "(60 por defecto)"}},
          ["project", "target"])
    def _(args):
        session = firmware.start_live(
            Path(args["project"]), args["target"],
            Path(args["schematic"]) if args.get("schematic") else None, args.get("mcu_ref"),
            share=args.get("share", "auto"), wifi=args.get("wifi"), router=args.get("router"),
            wait_s=float(args.get("wait_s", 60)))
        return session.status()

    @tool("firmware_live_status",
          "Estado de una placa encendida: consola serie reciente, nivel de cada pin, Wi-Fi, "
          "IP que tomó y URL. Sin id, lista todas.",
          {"id": {"type": "string"}})
    def _(args):
        return firmware.live_status(args.get("id"))

    @tool("firmware_live_serial",
          "Escribe en la consola serie de una placa encendida, como quien teclea en el monitor "
          "serie. Pon el final de línea que espere el programa (casi siempre \\n).",
          {"id": {"type": "string"}, "text": {"type": "string"}}, ["id", "text"])
    def _(args):
        firmware.write_live(args["id"], args["text"])
        return {"sent": len(args["text"].encode("utf-8"))}

    @tool("firmware_live_stop",
          "Apaga una placa encendida (o todas, sin id) y libera sus puertos.",
          {"id": {"type": "string"}})
    def _(args):
        return {"stopped": firmware.stop_live(args.get("id"))}

    @tool("firmware_devices",
          "Las placas de verdad enchufadas por USB: puerto y adaptador. Solo mira: no abre el puerto ni reinicia nada. El chip que "
          "lleva cada una se sabe al grabarla.")
    def _(args):
        return {"devices": firmware.devices()}

    @tool("firmware_flash",
          "Graba el programa en una placa física enchufada por USB y deja abierta su consola. La reinicia y borra el programa que "
          "tuviera, así que solo se usa cuando la persona pide grabar su placa; con varias enchufadas, pregunta en cuál. Compila "
          "solo (la primera vez descarga el compilador, unos 400 MB), comprueba que el chip sea el del proyecto y no graba si no lo es. "
          "Sigue la consola con firmware_live_status y ciérrala con firmware_live_stop.",
          {"project": {"type": "string", "description": "Carpeta del proyecto o sketch"}, "target": _target,
           "port": {"type": "string", "description": "Puerto, tal como lo da firmware_devices"}}, ["project", "target", "port"])
    def _(args):
        session = firmware.flash_device(Path(args["project"]), args["target"], args["port"])
        told = ""
        while session.running() and not session.flashed:
            stage = session.status(0)["device"]["stage"]
            if editor is not None and stage != told:
                editor.progress(stage)
                told = stage
            time.sleep(0.3)
        out = session.status()
        if out.get("error"):
            firmware.stop_live(session.id)
            raise RuntimeError(out["error"])
        time.sleep(2.0)                     # lo primero que escribe el programa
        return session.status()
    if projects is not None:
        projects(tool)
    if editor is not None:
        from .draw.tools import register_draw_tools
        register_draw_tools(tool, editor, project)
        from .pcb.tools import register_pcb_tools
        maker = register_pcb_tools(tool, editor)
        if words is not None:
            from .pcb.outline_tool import register_outline_tool
            register_outline_tool(tool, maker, topic or project, words, desk.plan_view if desk is not None else None)
        from .projects import register_block_tools
        register_block_tools(tool, editor, project)
    if live is not None:
        from .live.tools import register_live_tools
        register_live_tools(tool, live)
    # Fabricación (kicad_ai/fab): reglas y tolerancias de la fábrica, BOM, CPL, stock.
    from .fab.agent_tools import register_fab_tools
    register_fab_tools(tool, bridge, editor)
    # Auditoría contra la matriz del manual y datos para la carcasa (kicad_ai/audit).
    from .audit import register_audit_tools
    register_audit_tools(tool, bridge)
    # Módulos ya hechos (ESC, BEC...) acoplados a la placa (kicad_ai/modules).
    from .layout.tools import register_layout_tools
    register_layout_tools(tool, bridge)
    # Con cuánta tensión trabaja y cuánta aguanta cada chip (kicad_ai/fichas).
    from .fichas.tools import register_ficha_tools
    register_ficha_tools(tool)

    from .route.tools import register_route_tools
    register_route_tools(tool, bridge)

    from .modules.tools import register_module_tools
    register_module_tools(tool, bridge)

    def execute(name: str, args: dict) -> Any:
        handler = handlers.get(name)
        if handler is None:
            raise KeyError(f"Herramienta desconocida: {name}")
        return handler(args)

    return specs, execute
