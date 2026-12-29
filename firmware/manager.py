"""Gestor de firmware: compila, revisa que el esquema permita subir el código,
lo "sube" a la placa simulada, la ejecuta y pasa los pines al simulador del circuito.

    manager = FirmwareManager()
    manager.status("esp32c6")                        # qué hay y qué falta
    report = manager.check_upload("placa.kicad_sch")  # ¿está cableada la subida?
    report = manager.check_upload("placa.kicad_pcb")  # ¿y en el cobre de la PCB hecha?
    result = manager.simulate("mi_proyecto", "esp32c6", schematic="placa.kicad_pcb")
    # los pines van solos a manager.pins (PinBridge)

Niveles (ver targets.LEVEL_*): QEMU con GPIO (código máquina, con pines),
QEMU de Espressif (código máquina, sin pines) y el simulador propio (código
fuente en la PC, con pines, todas las variantes). Todos son libres y locales.
"""

from __future__ import annotations

import atexit
import dataclasses
import itertools
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from . import build as build_mod
from . import device, esp_tools
from .backends import (HostBackend, QemuBackend, QemuGpioBackend, SimBackend, SimResult,
                       SimRun, SimulationError)
from .live import LiveSession, start_process
from .live_host import HostSession
from .live_mcu import LiveMcu
from .netlist import export_netlist_command, find_esp32_refs, parse_netlist
from .pin_bridge import PinBridge, PinProbe, pin_aliases, probes_from_nodes
from .network import NetworkPlan, WifiNetwork, detect_network, is_soft_ap, plan_network
from .project import create_idf_project, create_webctl_project
from .targets import Target, all_targets, get_target
from .toolchain import LineSink, ToolStatus, detect_tools, install_plan
from .pcb import is_pcb_text, read_pcb
from .upload import Board, UploadReport, check_upload, find_mcus


class FirmwareError(RuntimeError):
    pass


class FirmwareManager:
    def __init__(self, workdir: Path | None = None,
                 detect: Callable[[], ToolStatus] = detect_tools,
                 pins: PinBridge | None = None) -> None:
        self.workdir = Path(workdir or Path(tempfile.gettempdir()) / "kicad-ai-firmware")
        self._detect = detect
        self._tools: ToolStatus | None = None
        self.pins = pins or PinBridge()
        self.live: dict[str, LiveSession | HostSession | device.DeviceSession] = {}
        self._live_ids = itertools.count(1)

    # ---- herramientas ----------------------------------------------------

    def tools(self, refresh: bool = False) -> ToolStatus:
        if self._tools is None or refresh:
            self._tools = self._detect()
        return self._tools

    def targets(self) -> list[dict]:
        return [t.summary() for t in all_targets()]

    def status(self, target_id: str) -> dict:
        target = get_target(target_id)
        tools = self.tools(refresh=True)
        backends = {b.name: b.unavailable_reason(target, tools) or "listo"
                    for b in self._backends()}
        return {"target": target.summary(), "tools": tools.to_dict(),
                "backends": backends, "missing": install_plan(target, tools)}

    # ---- proyecto y compilación -----------------------------------------

    def new_project(self, path: Path, name: str = "firmware", blink_gpio: int = 2,
                    template: str = "blink", wifi: dict | None = None) -> list[str]:
        """template: "blink" o "webctl" (página con botones por Wi-Fi e IP fija)."""
        if template == "webctl":
            return [str(p) for p in create_webctl_project(Path(path), name, blink_gpio,
                                                          **(wifi or {}))]
        return [str(p) for p in create_idf_project(Path(path), name, blink_gpio)]

    def build(self, project: Path, target_id: str, kind: str = "auto",
              on_line: LineSink | None = None) -> build_mod.BuildResult:
        """kind: "idf", "arduino" o "auto" (Arduino si hay un .ino en la carpeta)."""
        target = get_target(target_id)
        project = Path(project)
        tools = self.tools()
        if kind == "auto":
            kind = "arduino" if any(project.glob("*.ino")) else "idf"
        if kind == "arduino":
            if not tools.arduino_cli:
                raise FirmwareError("Falta arduino-cli para compilar el sketch.")
            return build_mod.build_arduino(tools.arduino_cli, project, target, on_line)
        if tools.idf is None:
            steps = install_plan(target, tools, want_qemu=False)
            raise FirmwareError("ESP-IDF no está instalado. Pasos: "
                                + "; ".join(s["what"] for s in steps))
        return build_mod.build_idf(tools.idf, project, target, on_line)

    def flash(self, build: build_mod.BuildResult, out: Path | None = None) -> Path:
        """"Sube" el firmware: arma la imagen de flash que carga la placa simulada."""
        out = Path(out or build.build_dir / f"flash_{build.target}.bin")
        return build_mod.merge_flash_image(build, out)

    # ---- pines del esquema ------------------------------------------------

    def netlist_text(self, path: Path) -> str:
        """Texto de la netlist; si `path` es un .kicad_sch, la exporta con kicad-cli.
        Un .kicad_pcb se devuelve tal cual: sus redes salen del cobre (pcb.py)."""
        path = Path(path)
        if path.suffix != ".kicad_sch":
            return path.read_text(encoding="utf-8")
        tools = self.tools()
        if not tools.kicad_cli:
            raise FirmwareError("Falta kicad-cli (viene con KiCad) para leer el esquemático.")
        out = self.workdir / (path.stem + ".net")
        out.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(export_netlist_command(tools.kicad_cli, path, out),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        if done.returncode != 0:
            raise FirmwareError("kicad-cli no pudo exportar la netlist:\n" + done.stderr[-2000:])
        return out.read_text(encoding="utf-8")

    def probes_from_netlist(self, netlist: Path, mcu_ref: str | None = None,
                            target_id: str | None = None) -> list[PinProbe]:
        text = self.netlist_text(Path(netlist))
        if is_pcb_text(text):
            data = read_pcb(text)
            board, nodes = Board.from_nodes(data.comps, data.nodes), data.nodes
        else:
            board, nodes = Board.from_text(text), parse_netlist(text)
        if mcu_ref is None:
            refs = find_mcus(board) or find_esp32_refs(nodes)
            if not refs:
                raise FirmwareError("No encontré un ESP32 en la netlist.")
            mcu_ref = refs[0]
        aliases = pin_aliases(get_target(target_id).program) if target_id else None
        return probes_from_nodes(nodes, mcu_ref, aliases)

    probes_from_schematic = probes_from_netlist

    def check_upload(self, netlist: Path, target_id: str | None = None,
                     mcu_ref: str | None = None, plug: dict | None = None) -> UploadReport:
        """Revisa que el código se pueda subir como en la placa real: en el esquema
        (.kicad_sch o .net) o en el cobre de la PCB terminada (.kicad_pcb)."""
        try:
            return check_upload(self.netlist_text(Path(netlist)), target_id, mcu_ref, plug)
        except (KeyError, ValueError) as exc:
            raise FirmwareError(str(exc)) from exc

    # ---- red Wi-Fi simulada ----------------------------------------------

    def detect_network(self, project: Path, overrides: dict | None = None) -> WifiNetwork | None:
        """Red que el código espera (SSID, contraseña, IP fija, puertos). `overrides`
        corrige lo que no se pudo leer: static_ip, gateway, netmask, ports, channel."""
        net = detect_network(Path(project))
        overrides = {k: v for k, v in (overrides or {}).items() if v not in (None, "", [])}
        if net is None:
            if "ssid" not in overrides:
                return None
            net = WifiNetwork(ssid=overrides["ssid"])
        fields = {f.name for f in dataclasses.fields(WifiNetwork)}
        return dataclasses.replace(net, **{k: v for k, v in overrides.items() if k in fields})

    def _network_for(self, target: Target, project: Path, workdir: Path, share: str,
                     wifi: dict | None, router: dict | None) -> NetworkPlan | None:
        wifi_dev = (target.qemu_gpio or {}).get("wifi")
        net = self.detect_network(project, wifi)
        if net is None:
            if is_soft_ap(project):
                raise FirmwareError("El código arma su propio punto de acceso (modo AP). La "
                                    "red simulada todavía solo cubre el modo estación.")
            return None
        if not wifi_dev:
            return None
        if router:
            # El router simulado es tu red de casa: si su nombre o clave no coinciden con
            # los del código, el ESP32 no conecta, igual que en la vida real.
            net = dataclasses.replace(net, ssid=router.get("ssid") or net.ssid,
                                      password=router.get("password", net.password),
                                      channel=int(router.get("channel") or net.channel))
        return plan_network(net, wifi_dev, workdir, project, share)

    def network_plan(self, project: Path, target_id: str, share: str = "auto",
                     wifi: dict | None = None) -> dict:
        """Lo que pasaría con la red al encender la placa, sin encenderla."""
        target = get_target(target_id)
        net = self.detect_network(Path(project), wifi)
        if net is None:
            return {"wifi": False, "note": "El código no conecta a una red Wi-Fi como estación."}
        wifi_dev = (target.qemu_gpio or {}).get("wifi")
        if not wifi_dev:
            return {"wifi": True, "network": net.to_dict(), "supported": False,
                    "note": f"El QEMU con GPIO todavía no emula el radio Wi-Fi de {target.name}; "
                            "hoy la red simulada corre en ESP32 y ESP32-C3."}
        plan = plan_network(net, wifi_dev, self.workdir / "plan", Path(project), share)
        return {"wifi": True, "supported": True, **plan.to_dict()}

    def start_live(self, project: Path, target_id: str, schematic: Path | None = None,
                   mcu_ref: str | None = None, plug: dict | None = None, share: str = "auto", wifi: dict | None = None,
                   router: dict | None = None, kind: str = "auto",
                   on_line: LineSink | None = None, wait_s: float = 0.0) -> LiveSession | HostSession:
        """Compila, sube y deja la placa encendida en tiempo real.

        Si el firmware conecta al Wi-Fi, su servidor queda abierto en la PC: en la IP
        del código si la PC la tiene como alias, o en http://localhost:<puerto>/."""
        target = get_target(target_id)
        project = Path(project)
        backend = QemuGpioBackend()
        # El código máquina con su red Wi-Fi, si están sus programas y el código la usa;
        # en lo demás, el simulador propio, que no necesita instalar nada.
        machine = (backend.unavailable_reason(target, self.tools()) is None
                   and self.tools().idf is not None and self.detect_network(project, wifi) is not None)
        probes: list[PinProbe] = []
        note = ""
        if schematic is not None:
            upload = self.check_upload(Path(schematic), target.id, mcu_ref, plug)
            if not upload.ok:
                raise FirmwareError("La subida falló: " + upload.summary())
            probes = self.probes_from_netlist(Path(schematic), upload.mcu_ref, target.id)
            note = upload.summary()
        session_id = f"{target.id}-{next(self._live_ids)}"
        workdir = self.workdir / "live" / session_id
        workdir.mkdir(parents=True, exist_ok=True)
        if not machine:
            return self._start_own(session_id, project, target, workdir, probes, note)
        plan = self._network_for(target, project, workdir, share, wifi, router)
        build = self.build(project, target.id, kind, on_line)
        sim = SimRun(target, workdir, flash_image=self.flash(build), elf=build.elf,
                     project=project, probes=probes, timeout_ms=0, network=plan,
                     realtime=True)
        try:
            config = backend.write_config(sim, self.tools())
        except SimulationError as exc:
            raise FirmwareError(str(exc)) from exc
        process = start_process(backend.command(config), workdir)
        session = LiveSession(session_id, target.id, workdir, process, plan, probes, note=note)
        if not self.live:
            atexit.register(self.stop_live)   # no deja placas encendidas al cerrar
        self.live[session_id] = session
        if wait_s and plan is not None:
            session.wait_ready(wait_s)
        return session

    def _start_own(self, session_id: str, project: Path, target: Target, workdir: Path,
                   probes: list[PinProbe], note: str) -> HostSession:
        try:
            mcu = LiveMcu.start(project, target, workdir, self.tools())
        except SimulationError as exc:
            raise FirmwareError(str(exc)) from exc
        session = HostSession(session_id, target.id, workdir, mcu, probes, note)
        if not self.live:
            atexit.register(self.stop_live)
        self.live[session_id] = session
        return session

    # ---- una placa de verdad ----------------------------------------------

    @staticmethod
    def devices() -> list[dict]:
        """Las placas enchufadas por USB. Mirarlo no abre ningún puerto."""
        return [p.to_dict() for p in device.ports()]

    def flash_device(self, project: Path, target_id: str, port: str) -> device.DeviceSession:
        """Compila y graba en la placa de ese puerto, y deja abierta su consola. No espera a que acabe."""
        target, project = get_target(target_id), Path(project)
        if port not in {p.name for p in device.ports()}:
            raise FirmwareError(f"En {port} no hay ninguna placa enchufada.")
        kind = "arduino" if any(project.glob("*.ino")) else "idf"
        native = None
        if kind == "idf" and self.tools().idf is not None:      # con ESP-IDF instalado, el suyo
            native = lambda folder, one, fqbn, say, halt: (say("Compilando el código", None), self.build(folder, one.id, "idf"))[1]
        elif target.id not in esp_tools.chips():
            raise FirmwareError(f"Todavía no sé grabar un {target.name}: el núcleo de Espressif para Arduino no lo cubre.")
        session = device.DeviceSession(project, target, port, native)
        if not self.live:
            atexit.register(self.stop_live)
        self.live[session.id] = session
        return session

    def write_live(self, session_id: str, text: str) -> None:
        """Lo que la persona escribe en la consola de una placa encendida."""
        session = self.live.get(session_id)
        if session is None:
            raise FirmwareError("La placa está apagada: enciéndela para escribirle.")
        try:
            session.write(text)
        except RuntimeError as exc:
            raise FirmwareError(str(exc)) from exc

    def live_status(self, session_id: str | None = None, max_lines: int = 40) -> dict:
        if session_id is None:
            return {"sessions": [s.status(max_lines=5) for s in self.live.values()]}
        session = self.live.get(session_id)
        if session is None:
            raise FirmwareError(f"No hay una placa encendida con id {session_id}.")
        return session.status(max_lines)

    def stop_live(self, session_id: str | None = None) -> list[str]:
        ids = [session_id] if session_id else list(self.live)
        stopped = []
        for sid in ids:
            session = self.live.pop(sid, None)
            if session is not None:
                session.stop()
                stopped.append(sid)
        return stopped

    # ---- ejecución --------------------------------------------------------

    def _backends(self, project: Path | None = None,
                  build_dir: Path | None = None) -> list[SimBackend]:
        return [QemuGpioBackend(), HostBackend(), QemuBackend(project, build_dir)]

    def pick_backend(self, target: Target, want_pins: bool, backend: str = "auto",
                     project: Path | None = None, build_dir: Path | None = None) -> SimBackend:
        """auto: QEMU con GPIO si está; si no, el QEMU de Espressif cuando no hacen falta
        pines; si no, el simulador propio, que cubre todas las variantes."""
        tools = self.tools()
        options = {b.name: b for b in self._backends(project, build_dir)}
        if backend != "auto":
            chosen = options.get(backend)
            if chosen is None:
                raise FirmwareError(f"Emulador desconocido: {backend}")
            reason = chosen.unavailable_reason(target, tools)
            if reason:
                raise FirmwareError(reason)
            return chosen
        order = ["qemu_gpio", "host", "qemu"] if want_pins else ["qemu_gpio", "qemu", "host"]
        reasons = []
        for name in order:
            b = options[name]
            if b.needs_image and tools.idf is None and not (project and any(Path(project).glob("*.ino"))
                                                             and tools.arduino_cli):
                reasons.append(f"{name}: hace falta ESP-IDF para compilar el código máquina.")
                continue
            reason = b.unavailable_reason(target, tools)
            if reason is None:
                return b
            reasons.append(f"{name}: {reason}")
        raise FirmwareError(f"No hay simulador listo para {target.name}. " + " ".join(reasons))

    def simulate(self, project: Path, target_id: str, backend: str = "auto",
                 schematic: Path | None = None, mcu_ref: str | None = None,
                 plug: dict | None = None, probes: list[PinProbe] | None = None, timeout_ms: int = 10_000,
                 expect_text: str | None = None, fail_text: str | None = None,
                 stimulus: list[tuple[float, str, int, int]] | None = None,
                 kind: str = "auto", on_line: LineSink | None = None,
                 wifi: dict | None = None, router: dict | None = None,
                 share: str = "local") -> SimResult:
        """Sube el firmware de `project` a la placa simulada y la ejecuta.

        Con `schematic` (un .kicad_sch, una netlist .net o un .kicad_pcb) primero
        revisa que haya un camino de subida bien cableado; con la PCB cuenta el
        cobre real, desde el conector o los pads de programación de la placa. Si
        no lo hay, la subida falla como en la placa real. Sin archivo la corrida
        es solo una prueba del firmware."""
        target = get_target(target_id)
        project = Path(project)
        upload: UploadReport | None = None
        if schematic is not None:
            upload = self.check_upload(Path(schematic), target.id, mcu_ref, plug)
            if not upload.ok:
                raise FirmwareError("La subida falló: " + upload.summary())
            mcu_ref = upload.mcu_ref
            if probes is None:
                probes = self.probes_from_netlist(Path(schematic), mcu_ref, target.id)
        probes = probes or []
        chosen = self.pick_backend(target, bool(probes), backend, project)
        workdir = self.workdir / f"{chosen.name}_{target.id}"
        workdir.mkdir(parents=True, exist_ok=True)
        sim = SimRun(target, workdir, project=project, probes=probes, timeout_ms=timeout_ms,
                     expect_text=expect_text, fail_text=fail_text, stimulus=list(stimulus or []))
        if isinstance(chosen, QemuGpioBackend):
            # Con Wi-Fi en el código, la placa arranca con su router simulado al lado.
            sim.network = self._network_for(target, project, workdir, share, wifi, router)
        if chosen.needs_image:
            build = self.build(project, target.id, kind, on_line)
            sim.flash_image = self.flash(build)
            sim.elf = build.elf
            if isinstance(chosen, QemuBackend):
                chosen.build_dir = build.build_dir
        try:
            result = chosen.run(sim, self.tools(), on_line)
        except SimulationError as exc:
            raise FirmwareError(str(exc)) from exc
        if upload is not None:
            result.upload = upload.to_dict()
            result.note = (upload.summary() + " " + result.note).strip()
            result.warnings = upload.warnings + result.warnings
        else:
            result.note = ("Sin esquema: es solo una prueba del firmware, sin placa. "
                           + result.note).strip()
        if sim.network is not None:
            result.network = sim.network.to_dict()
        if result.trace is not None:
            self.pins.publish(result.trace)
        elif probes:
            result.note += " Este nivel no ve los pines; usa host o qemu_gpio para verlos."
        return result
