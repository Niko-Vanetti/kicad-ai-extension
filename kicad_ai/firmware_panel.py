"""Lo que muestra la pestaña Firmware del panel de abajo de KiCad AI.

El panel en C++ solo dibuja; todo pasa por aquí con órdenes del puente
(kicad_ai/panel_bridge.py, orden "firmware"). El trabajo de verdad lo hace el
gestor de firmware (firmware/manager.py): revisar que la subida esté cableada en
el esquema o en el cobre de la PCB, compilar, "subir" a la placa simulada y
correrla. Todo es local y con herramientas libres; nada se instala solo: si
falta una herramienta, la pestaña muestra los pasos.

Lo que la persona elige en la pestaña (chip, carpeta del código, cómo se
simula y cuánto tiempo) se guarda junto al proyecto en <proyecto>.fw.json.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from firmware import FirmwareManager
from firmware.manager import FirmwareError
from firmware.netlist import export_netlist_command
from firmware.pcb import PcbData, is_pcb_text
from firmware.pin_bridge import PinTrace
from firmware.targets import all_targets, get_target
from firmware.toolchain import ToolStatus, detect_tools, install_plan
from firmware.upload import (CABLES, PATH_NAMES, Board, check_board, check_plug, check_read_pcb, classify,
                             find_mcus, ports, target_from_part)

LEVELS = [("auto", "Automático"), ("qemu_gpio", "QEMU con pines"),
          ("qemu", "QEMU de Espressif"), ("host", "Simulador propio")]
LEVEL_HELP = {
    "qemu_gpio": "Corre el código máquina instrucción a instrucción y ve los pines.",
    "qemu": "Corre el código máquina; solo ve la consola serie.",
    "host": "Compila tu código para la PC y lo corre con los pines; no ve el arranque "
            "ni los periféricos que no están modelados.",
}
DURATIONS = [(1000, "1 s"), (5000, "5 s"), (10000, "10 s"), (30000, "30 s")]
KIND_TEXT = {"board": "placa de desarrollo", "module": "módulo", "sip": "chip con flash",
             "chip": "chip suelto"}

_lock = threading.Lock()
_manager: FirmwareManager | None = None
_cli: str | None = None
_netlists: dict[tuple[str, float], Path] = {}


def _detect() -> ToolStatus:
    tools = detect_tools()
    if _cli and not tools.kicad_cli:
        tools = dataclasses.replace(tools, kicad_cli=_cli)
    return tools


def manager(kicad_cli: str | None = None) -> FirmwareManager:
    """Un solo gestor para la pestaña: guarda las placas encendidas en tiempo real."""
    global _manager, _cli
    with _lock:
        if kicad_cli:
            _cli = kicad_cli
        if _manager is None:
            _manager = FirmwareManager(detect=_detect)
        return _manager


# ---- estado guardado junto al proyecto --------------------------------------

@dataclass
class FwState:
    target: str | None = None
    mcu: str | None = None
    folder: str = "firmware"
    level: str = "auto"
    duration_ms: int = 5000
    plug: dict | None = None        # el cable enchufado: {"kind": "usb" | "serial", "ref": "J1"}


def _state_path(source: Path) -> Path:
    return source.with_suffix(".fw.json")


def _load_state(source: Path) -> FwState:
    path = _state_path(source)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return FwState()
    fields = {f.name for f in dataclasses.fields(FwState)}
    return FwState(**{k: v for k, v in data.items() if k in fields})


def _save_state(source: Path, state: FwState) -> None:
    _state_path(source).write_text(json.dumps(dataclasses.asdict(state), indent=2,
                                              ensure_ascii=False) + "\n", encoding="utf-8")


# ---- de dónde salen las redes -----------------------------------------------

def _source(board_path: str, schematic_path: str, editor: str) -> Path:
    """El archivo del editor abierto; si no está guardado, el otro del proyecto."""
    board = Path(board_path) if board_path else None
    sch = Path(schematic_path) if schematic_path else None
    order = [board, sch] if editor == "pcbnew" else [sch, board]
    for path in order:
        if path is not None and path.is_file():
            return path
    raise FileNotFoundError("Guarda el esquema o la placa para revisar el firmware.")


def _netlist(source: Path, mgr: FirmwareManager) -> Path:
    """La placa se lee tal cual; del esquema se exporta la netlist con kicad-cli (una vez
    por versión guardada del archivo)."""
    if source.suffix != ".kicad_sch":
        return source
    key = (str(source), source.stat().st_mtime)
    cached = _netlists.get(key)
    if cached is not None and cached.is_file():
        return cached
    cli = mgr.tools().kicad_cli
    if not cli:
        raise FirmwareError("Falta kicad-cli (viene con KiCad) para leer el esquemático.")
    out = mgr.workdir / "netlists" / (source.stem + ".net")
    out.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(export_netlist_command(cli, source, out), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)
    if done.returncode != 0:
        raise FirmwareError("kicad-cli no pudo exportar la netlist del esquema:\n"
                            + done.stderr[-1500:])
    _netlists[key] = out
    return out


def _board(text: str) -> tuple[Board, PcbData | None]:
    return Board.from_pcb(text) if is_pcb_text(text) else (Board.from_text(text), None)


def _folder(source: Path, state: FwState) -> Path:
    folder = Path(state.folder)
    return folder if folder.is_absolute() else source.parent / folder


def _folder_info(folder: Path, source: Path) -> dict:
    kind = None
    files: list[str] = []
    if folder.is_dir():
        if any(folder.glob("*.ino")):
            kind = "arduino"
            files = sorted(p.name for p in folder.glob("*.ino"))
        elif (folder / "CMakeLists.txt").is_file():
            kind = "idf"
            files = sorted(str(p.relative_to(folder)) for p in (folder / "main").glob("*.c*")) \
                if (folder / "main").is_dir() else []
    try:
        shown = str(folder.relative_to(source.parent))
    except ValueError:
        shown = str(folder)
    return {"path": str(folder), "shown": shown, "exists": folder.is_dir(), "kind": kind,
            "files": files[:12]}


# ---- herramientas ----------------------------------------------------------

def _tools_rows(tools: ToolStatus) -> list[dict]:
    idf = tools.idf
    qemu = sorted(tools.qemu)
    lib = sorted(tools.libqemu)
    return [
        {"name": "ESP-IDF", "ok": idf is not None,
         "detail": (f"{idf.version or 'instalado'}" + (" (con eim)" if idf.mode == "eim" else ""))
         if idf else "No está: hace falta para compilar el código máquina."},
        {"name": "QEMU de Espressif", "ok": bool(qemu),
         "detail": ", ".join(q.replace("qemu-system-", "") for q in qemu) if qemu
         else "No está: corre el código máquina, solo con consola."},
        {"name": "QEMU con pines", "ok": bool(lib),
         "detail": ", ".join(name.replace("libqemu-", "") for name in lib) if lib
         else "No está: corre el código máquina y ve los pines (ESP32 y ESP32-C3)."},
        {"name": "arduino-cli", "ok": bool(tools.arduino_cli),
         "detail": "listo" if tools.arduino_cli else "No está: solo hace falta para sketches .ino."},
        {"name": "Compilador de la PC", "ok": bool(tools.cc),
         "detail": Path(tools.cc).name if tools.cc
         else "No está: lo usa el simulador propio (gcc o clang)."},
    ]


def _levels(mgr: FirmwareManager, target, folder: Path) -> list[dict]:
    tools = mgr.tools()
    is_sketch = folder.is_dir() and any(folder.glob("*.ino"))
    by_name = {b.name: b for b in mgr._backends(folder)}
    out = [{"id": "auto", "label": "Automático", "available": True,
            "help": "Elige el más fiel que tengas instalado."}]
    for key, label in LEVELS[1:]:
        backend = by_name[key]
        reason = backend.unavailable_reason(target, tools)
        if reason is None and backend.needs_image and tools.idf is None and not (
                is_sketch and tools.arduino_cli):
            reason = "Hace falta ESP-IDF para compilar el código máquina."
        out.append({"id": key, "label": label, "available": reason is None,
                    "help": reason or LEVEL_HELP[key]})
    return out


# ---- vista general -----------------------------------------------------------

def overview(board_path: str = "", schematic_path: str = "", editor: str = "pcbnew",
             kicad_cli: str | None = None, refresh_tools: bool = False) -> dict:
    mgr = manager(kicad_cli)
    if refresh_tools:
        mgr.tools(refresh=True)
    source = _source(board_path, schematic_path, editor)
    state = _load_state(source)
    tools = mgr.tools()
    netlist = _netlist(source, mgr)
    text = netlist.read_text(encoding="utf-8")
    board, copper = _board(text)

    mcus = []
    for ref in find_mcus(board):
        comp = board.comps[ref]
        mcus.append({"ref": ref, "label": board.label(ref), "kind": classify(comp),
                     "kind_text": KIND_TEXT[classify(comp)],
                     "target": target_from_part(comp.get("part", ""), comp.get("value", ""))})
    mcu = next((m for m in mcus if m["ref"] == state.mcu), mcus[0] if mcus else None)
    target_id = state.target or (mcu or {}).get("target") or "esp32"
    target = get_target(target_id)
    folder = _folder(source, state)

    out = {
        "source": {"path": str(source), "name": source.name,
                   "kind": "pcb" if source.suffix == ".kicad_pcb" else "schematic"},
        "mcus": mcus,
        "mcu": mcu,
        "target": {"id": target.id, "name": target.name, "chosen": bool(state.target)},
        "targets": [{"id": t.id, "name": t.name} for t in all_targets()],
        "folder": _folder_info(folder, source),
        "level": state.level,
        "levels": _levels(mgr, target, folder),
        "duration_ms": state.duration_ms,
        "durations": [{"value": v, "label": t} for v, t in DURATIONS],
        "tools": _tools_rows(tools),
        "missing": install_plan(target, tools),
        "live": mgr.live_status()["sessions"],
    }
    if mcu is None:
        where = "la placa" if out["source"]["kind"] == "pcb" else "el esquema"
        out["upload_error"] = (f"No hay un ESP32 en {where}: ningún valor ni símbolo se llama "
                               "ESP32.")
        return out
    try:
        out["ports"] = ports(board)
        out["plug"] = {**state.plug, "name": CABLES.get(state.plug.get("kind", ""), "")} if state.plug else None
        # Una placa de desarrollo trae su USB; en las demás se sube por donde se enchufe el cable.
        out["needs_plug"] = mcu["kind"] != "board" and not state.plug
        report = check_read_pcb(board, copper, target.id, mcu["ref"], state.plug) if copper else \
            check_board(board, target.id, mcu["ref"], plug=state.plug)
        out["upload"] = {**report.to_dict(), "summary": report.summary()}
        for path in out["upload"]["paths"]:
            path["name"] = PATH_NAMES.get(path["path"], path["path"])
    except (KeyError, ValueError) as exc:
        out["upload_error"] = str(exc)
    if out["folder"]["kind"]:
        try:
            out["wifi"] = mgr.network_plan(folder, target.id)
        except (FirmwareError, OSError, ValueError):
            out["wifi"] = None
    return out


def set_value(board_path: str, schematic_path: str, editor: str, key: str, value,
              kicad_cli: str | None = None) -> dict:
    source = _source(board_path, schematic_path, editor)
    state = _load_state(source)
    if key == "target":
        state.target = str(value) if value else None
        if state.target:
            get_target(state.target)           # error si no existe
    elif key == "mcu":
        state.mcu = str(value) if value else None
    elif key == "folder":
        folder = Path(str(value or "firmware"))
        try:
            folder = folder.relative_to(source.parent) if folder.is_absolute() else folder
        except ValueError:
            pass
        state.folder = str(folder).replace("\\", "/")
    elif key == "level":
        if value not in {k for k, _ in LEVELS}:
            raise ValueError(f"Forma de simular desconocida: {value}")
        state.level = str(value)
    elif key == "duration_ms":
        state.duration_ms = max(100, min(120_000, int(value)))
    else:
        raise ValueError(f"Opción desconocida: {key}")
    _save_state(source, state)
    return overview(board_path, schematic_path, editor, kicad_cli)


def plug(board_path: str, schematic_path: str, editor: str, kind: str = "", ref: str = "",
         kicad_cli: str | None = None) -> dict:
    """Enchufa un cable en un conector; sin conector, lo quita."""
    source = _source(board_path, schematic_path, editor)
    state = _load_state(source)
    cable = {"kind": kind, "ref": ref} if ref else None
    if cable:
        board, _copper = _board(_netlist(source, manager(kicad_cli)).read_text(encoding="utf-8"))
        if wrong := check_plug(board, cable):
            raise FirmwareError(wrong)
    state.plug = cable
    _save_state(source, state)
    return overview(board_path, schematic_path, editor, kicad_cli)


def _need_plug(view: dict) -> None:
    if not view.get("needs_plug"):
        return
    usb = [p["ref"] for p in view["ports"] if p["kind"] == "usb"]
    pins = [p["ref"] for p in view["ports"] if p["kind"] == "serial"]
    if usb:
        raise FirmwareError(f"Falta el cable: arrastra «Cable USB» hasta {usb[0]} y vuelve a subir.")
    if pins:
        raise FirmwareError("Falta el cable: arrastra «Adaptador USB-serie» hasta el conector que lleva TX, RX y GND.")
    raise FirmwareError("No hay por dónde subir el código: pon un conector USB, o uno de pines con TX, RX y GND.")


def new_project(board_path: str, schematic_path: str, editor: str, gpio: int | None = None,
                kicad_cli: str | None = None) -> dict:
    """Crea en la carpeta del código un proyecto ESP-IDF que parpadea un GPIO. Sin GPIO
    elegido, usa el que va a una red con LED en el nombre."""
    mgr = manager(kicad_cli)
    source = _source(board_path, schematic_path, editor)
    state = _load_state(source)
    folder = _folder(source, state)
    if gpio is None:
        gpio = 2
        view = overview(board_path, schematic_path, editor, kicad_cli)
        if view.get("mcu"):
            probes = mgr.probes_from_netlist(_netlist(source, mgr), view["mcu"]["ref"],
                                             view["target"]["id"])
            led = next((p for p in probes if "LED" in p.net.upper()), None)
            gpio = led.gpio if led else gpio
    created = mgr.new_project(folder, folder.name if folder.name.isidentifier() else "firmware",
                              blink_gpio=int(gpio))
    out = overview(board_path, schematic_path, editor, kicad_cli)
    out["created"] = [Path(p).relative_to(folder).as_posix() for p in created]
    out["blink_gpio"] = gpio
    return out


# ---- correr ----------------------------------------------------------------------

def _pins(trace: PinTrace) -> list[dict]:
    rows = []
    for probe in trace.probes:
        edges = trace.edges_for(probe.gpio)
        pwm = [p for p in trace.pwm if p.gpio == probe.gpio]
        last = pwm[-1] if pwm and pwm[-1].freq_hz > 0 else None
        rows.append({"gpio": probe.gpio, "net": probe.net, "pin": probe.pin,
                     "level": edges[-1].level if edges else None, "changes": len(edges),
                     "pwm": None if last is None else {"freq_hz": last.freq_hz,
                                                       "duty": last.duty}})
    rows.sort(key=lambda r: (not (r["changes"] or r["pwm"]), r["gpio"]))
    return rows


def run(board_path: str, schematic_path: str, editor: str,
        kicad_cli: str | None = None) -> dict:
    """Revisa la subida, compila, sube a la placa simulada y la corre el tiempo elegido."""
    mgr = manager(kicad_cli)
    source = _source(board_path, schematic_path, editor)
    state = _load_state(source)
    view = overview(board_path, schematic_path, editor, kicad_cli)
    folder = _folder(source, state)
    if not view["folder"]["kind"]:
        raise FirmwareError(f"No hay código en {view['folder']['shown']}: crea un proyecto o "
                            "elige la carpeta de tu firmware.")
    if view.get("mcu") is None:
        raise FirmwareError(view.get("upload_error") or "No hay un ESP32 en el proyecto.")
    _need_plug(view)
    result = mgr.simulate(folder, view["target"]["id"], backend=state.level, plug=state.plug,
                          schematic=_netlist(source, mgr), mcu_ref=view["mcu"]["ref"],
                          timeout_ms=state.duration_ms)
    out = result.to_dict(max_lines=300)
    out["pins"] = _pins(result.trace) if result.trace is not None else None
    out["level_label"] = dict(LEVELS).get(result.backend, result.backend)
    out["duration_ms"] = state.duration_ms
    return {"run": out, **view}


# ---- placa encendida en tiempo real ------------------------------------------------

def live_start(board_path: str, schematic_path: str, editor: str,
               kicad_cli: str | None = None) -> dict:
    mgr = manager(kicad_cli)
    source = _source(board_path, schematic_path, editor)
    state = _load_state(source)
    view = overview(board_path, schematic_path, editor, kicad_cli)
    if view.get("mcu") is None:
        raise FirmwareError(view.get("upload_error") or "No hay un ESP32 en el proyecto.")
    _need_plug(view)
    session = mgr.start_live(_folder(source, state), view["target"]["id"], plug=state.plug,
                             schematic=_netlist(source, mgr), mcu_ref=view["mcu"]["ref"],
                             wait_s=30.0)
    return {"session": session.status(), **view}


def live_status(session_id: str) -> dict:
    return {"session": manager().live_status(session_id)}


def live_stop(session_id: str | None = None) -> dict:
    return {"stopped": manager().stop_live(session_id or None)}
