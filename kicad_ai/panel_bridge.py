"""Puente entre el panel nativo «Trace PCB» de KiCad AI y el motor.

KiCad AI arranca este módulo como proceso hijo (python -m kicad_ai.panel_bridge)
y le habla por la entrada y la salida estándar: un objeto JSON por línea, en
UTF-8. No abre puertos ni ventanas.

Peticiones (entrada):
    {"id": 1, "cmd": "hello"}
    {"id": 2, "cmd": "configure", "provider": "openai", "model": "...", "api_key": "..."}
    {"id": 3, "cmd": "models", "provider": "openai", "api_key": "..."}
    {"id": 18, "cmd": "login", "new_account": false}     (ChatGPT, por el navegador)
    {"id": 19, "cmd": "logout"}
    {"id": 4, "cmd": "send", "text": "Revisa la placa", "board_path": "proyecto.kicad_pcb",
     "schematic_path": "proyecto.kicad_sch"}
    {"id": 5, "cmd": "reset"}
    {"id": 22, "cmd": "chat", "project": "proyecto.kicad_pro"}   (lo hablado en ese proyecto, ver kicad_ai/chats.py)
    {"id": 20, "cmd": "stop"}                            (para la respuesta en marcha)
    {"id": 21, "cmd": "interrupt"}   (la corta sin dejar un paso a medias, para enviar otro mensaje)
    {"id": 6, "cmd": "problems", "board_path": "proyecto.kicad_pcb"}
    {"id": 7, "cmd": "simulate", "schematic": "proyecto.kicad_sch", "analysis": "auto",
     "probes": ["/salida"], "auto": false, "kicad_cli": "ruta/a/kicad-cli", "source": "original.kicad_sch"}
    {"id": 16, "cmd": "sim_live", "action": "start", "schematic": "...", "window": 0.005}
    {"id": 17, "cmd": "sim_live", "action": "set", "control": "V1", "change": {"freq": 500}}
    {"id": 18, "cmd": "real", "action": "start", "project": "carro.kicad_pro"}
    {"id": 8, "cmd": "components", "query": "diodo tvs", "project_dir": "carpeta"}
    {"id": 9, "cmd": "component", "lib_id": "Device:D_TVS", "project_dir": "carpeta"}
    {"id": 10, "cmd": "shares"}
    {"id": 11, "cmd": "share_decide", "request_id": "...", "approve": true}
    {"id": 12, "cmd": "share_policy", "value": "ask"}
    {"id": 13, "cmd": "fab", "action": "overview", "board_path": "proyecto.kicad_pcb"}
    {"id": 14, "cmd": "firmware", "action": "overview", "board_path": "proyecto.kicad_pcb",
     "schematic_path": "proyecto.kicad_sch", "editor": "pcbnew"}
    {"id": 15, "cmd": "modules", "action": "overview", "board_path": "proyecto.kicad_pcb",
     "schematic_path": "proyecto.kicad_sch", "editor": "pcbnew", "instance": "..."}
    {"id": 25, "cmd": "libraries", "action": "contents", "library": "SOIC", "query": ""}
    {"id": 24, "cmd": "page", "path": "hoja.pdf", "page": 4}   (la imagen de esa página y cuántas hay)
    {"id": 22, "cmd": "permit", "permit": "p1-1", "answer": "Permitir"}   (contesta a un "ask" que traía "permit")
    {"id": 23, "cmd": "account", "mode": "ask", "link": false, "unlink": false}          (cuenta de GitHub y permiso para escribir)
    {"id": 24, "cmd": "ideas", "goal": "proyecto", "mode": "copilot"}      (sugerencias de la conversación vacía; mode, solo para cambiarlo)
    {"cmd": "canvas_result", "call": 3, "result": {"ok": true}}
    {"cmd": "quit"}

Respuestas (salida): cada línea lleva el "id" de la petición a la que
responde. "send" devuelve los eventos del proveedor (text, tool_call,
tool_progress, tool_result, notice, error) y termina siempre con {"type": "done"}; las demás
devuelven un solo evento (hello, configured, models, problems, simulation, ok
o error). Cada paso lleva "step", y al empezar "activity" (el tipo de trabajo, que el panel
anima), "label" y "detail"; al acabar, "summary" (ver kicad_ai/activity.py). Mientras responde, la IA puede pedir cambios en el lienzo: llega un
evento {"type": "canvas", "call": 3, "order": {...}} y el panel lo hace y contesta
con "canvas_result" (ver kicad_ai/draw). Solo si "send" trae "canvas": true.
Con "pictures": true, al acabar un esquema o una placa sale una copia como "result" (what, path, first).
"goal" es para qué lo usa la persona (agent.GOALS). Lo que la IA consulta sale como "ask" (questions).
Mientras tanto salen también "plan" (steps: la lista de tareas de la IA), "progress" (part: cuánto lleva la que está en
marcha, de 0 a 1), "show" (title, page, image: la página del datasheet que lee) y, al acabar, "made" (what: "sch" o "pcb").
"chat_news" devuelve la conversación («chat») si otra ventana del mismo proyecto escribió algo, y si no "ok". "follow" con
"on": false quita las pausas del dibujo.
Con "window": "manager" en la primera petición es el chat de la ventana principal, cuyas
órdenes crean y abren proyectos (ver kicad_ai/projects.py).
"problems" revisa la placa abierta en KiCad (o el archivo si KiCad no la
tiene abierta) en otro hilo, así que puede llegar mientras el chat responde.
"simulate" corre el esquemático con ngspice, también en otro hilo, y devuelve
las curvas ya reducidas (ver kicad_ai/sim/panel.py). "source" es el esquemático original
cuando "schematic" es una copia de lo que hay en pantalla. Con "auto": false solo se miden las
sondas pedidas en "probes" (o las del banco si no viene); si no, las redes con nombre.
"sim_live" lleva la simulación viva (ver kicad_ai/sim/live.py): "start" devuelve sim_start,
sim_state, sim_data y sim_serial sin parar y termina con {"type": "done"}; pause, resume, step,
speed (value), set (control, change), probes y stop contestan "ok". Solo hay una a la vez.
"real" lleva la simulación real, con todas las placas del proyecto a la vez (ver kicad_ai/sim/real.py): "scene" devuelve la
mesa guardada, "save" (scene) la guarda y "view" manda el modelo 3D y las piezas de cada placa (real_board) y de cada
módulo o carcasa (real_thing), y termina con {"type": "done"}; las demás son las de "sim_live", y manda además real_state con motores, LED y radio.
"libraries" es la ventana Bibliotecas (ver kicad_ai/bibliotecas.py): "browse" (query, here), "contents" (library, query),
"download" y "remove" (ids), "state", "cancel", "keep" (days) y "clean".
"components" busca piezas en las bibliotecas que ya tiene el usuario y
"component" da la ficha de una (ver kicad_ai/components/panel.py); las dos
corren en otro hilo. "shares", "share_decide" y "share_policy" llevan la cola
de subidas a la base comunitaria: solo el panel las manda, cuando la persona
pulsa Subir, Descartar o elige qué hacer con sus piezas; el modelo de IA no
puede aprobar una subida.
"fab" lleva la pestaña Fabricación (ver kicad_ai/fab/panel.py) con "action":
overview, option (key, value), folder (path), stock (boards), substitutes (part, needed),
use_substitute (part, candidate), decide (proposal, approve), revert (refs) y
prepare (boards, kicad_cli). Todo corre en otro hilo; prepare, de uno en uno.
Nada de esto sube archivos ni hace pedidos.
"modules" lleva la pestaña Módulos (ver kicad_ai/modules/panel.py) con "action":
overview (instance) y place (instance, x, y, rotation, side). place mueve las
piezas del módulo en la PCB abierta por la API de KiCad, en un solo paso de
deshacer; corre en otro hilo y de una en una.

Las claves de API llegan del panel, que las guarda en el almacén seguro del
sistema; aquí solo viven en memoria. Nada de lo que imprima el motor se mezcla
con el protocolo: la salida estándar normal se desvía a la de errores.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, TextIO

from .chat_log import ChatLog

PROTOCOL_VERSION = 1
WARM_DELAY_S = 4.0


class PanelBridge:
    """Atiende las peticiones del panel. Las respuestas salen por ``write``,
    que debe ser seguro entre hilos."""

    def __init__(self, write: Callable[[dict], None], controller=None,
                 kicad_status: Callable[[], dict] | None = None) -> None:
        self._write = write
        self._controller = controller
        self._kicad_status = kicad_status or _kicad_status
        self._worker: threading.Thread | None = None
        self._turn: object | None = None        # la respuesta que se está enviando
        self._turn_id: Any = None
        self._turn_lock = threading.Lock()
        self._checker: threading.Thread | None = None
        self._simulator: threading.Thread | None = None
        self._live = None                       # la simulación viva en marcha
        self._live_thread: threading.Thread | None = None
        self._live_token: object | None = None
        self._lookups: list[threading.Thread] = []
        self._views: dict[str, list] = {}   # vistas de una pestaña pedidas mientras se lee otra
        self._preparer: threading.Thread | None = None
        self._flasher: threading.Thread | None = None
        self._placer: threading.Thread | None = None
        self._board_loader = None
        self._manager = False                   # el chat de la ventana principal de KiCad

    # ---- utilidades -------------------------------------------------------

    def controller(self):
        if self._controller is None:
            from .agent import ChatController
            self._controller = ChatController(manager=self._manager)
        return self._controller

    def _reply(self, request_id: Any, event: dict) -> None:
        self._write({"id": request_id, **event})

    def busy(self) -> bool:
        return self._turn is not None and self._worker is not None and self._worker.is_alive()

    # ---- peticiones -------------------------------------------------------

    def handle(self, request: dict) -> bool:
        """Atiende una petición. Devuelve False cuando hay que terminar."""
        cmd = request.get("cmd")
        rid = request.get("id")
        self._manager = self._manager or request.get("window") == "manager"

        if cmd == "quit":
            self._stop_live()
            return False

        try:
            if cmd == "hello":
                self._hello(rid)
            elif cmd == "update":
                from .updater import handle
                if request.get("action") in ("get", "state", "cancel", "skip"):
                    self._reply(rid, handle(request))
                else:                           # consultar y lanzar el ayudante tardan
                    threading.Thread(target=lambda: self._reply(rid, handle(request)), daemon=True).start()
            elif cmd == "configure":
                self._configure(rid, request)
            elif cmd == "models":
                self._models(rid, request)
            elif cmd in ("login", "logout"):
                self._login(rid, cmd, bool(request.get("new_account")))
            elif cmd == "send":
                self._send(rid, str(request.get("text", "")).strip(), request)
            elif cmd == "stop":
                self._stop_send()
                self._reply(rid, {"type": "ok"})
            elif cmd == "interrupt":
                self._interrupt_send()
                self._reply(rid, {"type": "ok"})
            elif cmd == "permit":               # la persona contestó a una tarjeta de permiso
                self.controller().permits.answer(str(request.get("permit") or ""), str(request.get("answer") or ""))
                self._reply(rid, {"type": "ok"})
            elif cmd == "account":              # la cuenta de GitHub y el permiso, para Preferencias
                from . import bibliotecas, github, permisos
                if request.get("link"):
                    self._link(rid)
                    return True
                if request.get("unlink"):
                    github.unlink()
                if request.get("mode"):
                    permisos.set_mode(str(request["mode"]))
                self._reply(rid, {"type": "account", "github": github.who(), "ready": github.ready(), "mode": permisos.mode(), "keep": bibliotecas.keep_days()})
            elif cmd == "ideas":                # las sugerencias de la conversación vacía
                self._ideas(rid, request)
            elif cmd == "canvas_result":
                editor = getattr(self.controller(), "editor", None)
                if editor is not None:
                    editor.answer(int(request.get("call") or 0), dict(request.get("result") or {}))
            elif cmd == "problems":
                self._problems(rid, request)
            elif cmd == "simulate":
                self._simulate(rid, request)
            elif cmd == "sim_live":
                self._sim_live(rid, request)
            elif cmd == "real":
                self._real(rid, request)
            elif cmd == "libraries":
                self._libraries(rid, request)
            elif cmd == "fab":
                self._fab(rid, request)
            elif cmd == "firmware":
                self._firmware(rid, request)
            elif cmd == "modules":
                self._modules(rid, request)
            elif cmd == "projects":
                self._projects(rid, request)
            elif cmd in ("components", "component", "component_offer", "shares", "share_decide", "share_policy"):
                self._components(rid, cmd, request)
            elif cmd == "chat_news":            # ¿dijo algo la otra ventana de este proyecto?
                chat = None if self.busy() else getattr(self.controller(), "chat", None)
                news = chat.news() if chat and chat.project == request.get("project") else None
                self._reply(rid, {"type": "chat", **news} if news else {"type": "ok"})
            elif cmd == "page":                 # la persona hojea el PDF que leyó la IA
                from .desk import page_of
                self._reply(rid, page_of(str(request.get("path") or ""), int(request.get("page") or 1)))
            elif cmd == "follow":               # «Seguir trabajando»: sin pausas para mirar
                if (editor := getattr(self.controller(), "editor", None)) is not None:
                    editor.fast = not request.get("on")
                self._reply(rid, {"type": "ok"})
            elif cmd == "chat":
                if self.busy():
                    raise RuntimeError("Espera a que termine la respuesta anterior.")
                self._set_project(request)
                chat = getattr(self.controller(), "chat", None)
                self._reply(rid, {"type": "chat", **(chat.view() if chat else {"rows": [], "cut": False})})
                if chat:
                    chat.keep_view()
            elif cmd == "reset":
                if self.busy():
                    raise RuntimeError("Espera a que termine la respuesta anterior.")
                self._set_project(request)
                self.controller().reset()
                self._reply(rid, {"type": "ok"})
            else:
                self._reply(rid, {"type": "error", "text": f"Orden desconocida: {cmd}"})
        except Exception as exc:  # el panel siempre recibe una respuesta
            self._reply(rid, _error(exc))
        return True

    def _set_project(self, request: dict) -> None:
        if (use := getattr(self.controller(), "set_project", None)) is not None:
            use(str(request.get("project") or ""))

    def _hello(self, rid) -> None:
        from providers import get_catalog
        providers = [
            {key: entry.get(key) for key in
             ("id", "name", "kind", "auth", "status", "default_model", "env_key", "has_env_key",
              "description", "key_url", "signed_in")}
            for entry in get_catalog()
        ]
        self._reply(rid, {
            "type": "hello",
            "protocol": PROTOCOL_VERSION,
            "providers": providers,
            "active": self.controller().provider_id,
            "kicad": self._kicad_status(),
        })

    def _configure(self, rid, request: dict) -> None:
        if self.busy():
            raise RuntimeError("Espera a que termine la respuesta anterior.")
        provider = str(request.get("provider", ""))
        self.controller().configure(provider, request.get("model") or None,
                                    request.get("api_key") or None)
        self._reply(rid, {"type": "configured", "provider": provider,
                          "model": request.get("model") or None})

    def _models(self, rid, request: dict) -> None:
        """En su propio hilo: un proveedor lento no deja esperando al chat ni a los demás."""
        def ask() -> None:
            from providers.registry import list_models
            try:
                models = list_models(str(request.get("provider", "")), request.get("api_key") or None)
                self._reply(rid, {"type": "models", "models": list(models)})
            except Exception as exc:  # noqa: BLE001  (el fallo se enseña en el selector)
                self._reply(rid, _error(exc))
        threading.Thread(target=ask, daemon=True, name="modelos").start()

    def _login(self, rid, cmd: str, new_account: bool) -> None:
        """Entra en ChatGPT por el navegador, o sale. Va en su hilo: espera a la persona."""
        def run() -> None:
            from providers import chatgpt_login
            try:
                if cmd == "logout":
                    self._reply(rid, {"type": "logout", "confirmed": chatgpt_login.logout()})
                else:
                    self._reply(rid, {"type": "login", **chatgpt_login.login(new_account)})
            except Exception as exc:
                self._reply(rid, _error(exc))
        threading.Thread(target=run, name=f"kicad-ai-{cmd}", daemon=True).start()

    def _link(self, rid) -> None:
        """Conecta GitHub por el navegador, desde Preferencias. Va en su hilo: espera a la persona."""
        def run() -> None:
            from . import github
            try:
                self._reply(rid, {"type": "account", "github": github.GitHub().link(None)["linked"]})
            except Exception as exc:  # noqa: BLE001
                self._reply(rid, _error(exc))
        threading.Thread(target=run, name="kicad-ai-github", daemon=True).start()

    def _ideas(self, rid, request: dict) -> None:
        def run() -> None:
            from . import ideas
            try:
                if request.get("mode"):
                    ideas.set_mode(str(request["mode"]))
                self._reply(rid, {"type": "ideas", **ideas.ideas(str(request.get("goal") or ""))})
            except Exception as exc:  # noqa: BLE001
                self._reply(rid, _error(exc))
        threading.Thread(target=run, name="kicad-ai-ideas", daemon=True).start()

    def _send(self, rid, text: str, request: dict) -> None:
        if not text:
            raise ValueError("Mensaje vacío")
        if self.busy():
            raise RuntimeError("Espera a que termine la respuesta anterior.")
        self.controller().set_open_files(str(request.get("board_path") or ""),
                                         str(request.get("schematic_path") or ""))
        self._set_project(request)
        if request.get("layout") and hasattr(self.controller(), "set_layout"):
            self.controller().set_layout(str(request["layout"]))
        if request.get("goal") and hasattr(self.controller(), "set_goal"):
            self.controller().set_goal(str(request["goal"]))
        editor = getattr(self.controller(), "editor", None)
        turn = object()
        self._turn, self._turn_id = turn, rid
        log = ChatLog(text, str(request.get("schematic_path") or request.get("board_path") or ""))
        chat = getattr(self.controller(), "chat", None)
        if chat is not None:
            self.controller().said(text)

        def say(event: dict) -> None:
            with self._turn_lock:               # tras «stop» no sale nada más de esta respuesta
                if self._turn is turn:
                    self._reply(rid, event)
                    log.add(event)
                    if chat is not None:
                        self.controller().chat.add(event)       # puede haber pasado al del proyecto recién creado

        if editor is not None:
            editor.new_turn()
            editor.name = _first_name()
            editor.attach((lambda call, order: self._reply(
                rid, {"type": "canvas", "call": call, "order": order}))
                if request.get("canvas") else None)
            narrator = getattr(self.controller(), "narrator", None)
            desk = getattr(self.controller(), "desk", None)

            def progress(detail: str) -> None:
                say({"type": "tool_progress", "detail": detail, "step": getattr(narrator, "current", None) or 0})
                if desk is not None:
                    desk.progress(detail)
            editor.on_progress = progress
            if desk is not None:
                desk.say = say

        def run() -> None:
            try:
                for event in self.controller().send(text):
                    if event.get("type") == "done":
                        continue
                    say(_plain(event))
                if editor is not None and editor.ready and editor.dirty:
                    from .draw.arrange import settle
                    settle(editor)          # nadie tiene que pedir que el dibujo quede ordenado
                self._made(editor, say, bool(request.get("pictures")))
            except Exception as exc:
                say({**_error(exc), **self._retire_model(exc)})
            finally:
                with self._turn_lock:
                    if self._turn is turn:      # libre antes del «done»: el panel puede enviar ya el siguiente
                        self._turn = None
                        log.add({"type": "done"})
                        if chat is not None:
                            self.controller().chat.add({"type": "done"})
                        self._reply(rid, {"type": "done"})

        self._worker = threading.Thread(target=run, name="kicad-ai-chat", daemon=True)
        self._worker.start()

    def _made(self, editor, say: Callable[[dict], None], pictures: bool = False) -> None:
        """Se acabó un esquema o una placa: suena, y la placa se abre en 3D. Con pictures no se abre nada: se ve al lado del chat."""
        made = getattr(getattr(self.controller(), "desk", None), "made", None)
        if not made:
            return
        say({"type": "made", "what": "pcb" if "pcb" in made else "sch"})
        if editor is None or not editor.ready:
            return
        if pictures:
            from .pictures import take
            take(editor, made, getattr(getattr(self.controller(), "chat", None), "project", "") or "", say)
        elif "pcb" in made:
            try:
                editor.do("view3d", editor="pcbnew")
            except RuntimeError:
                pass                            # es un extra: sin visor 3D la placa está igual de hecha

    def _retire_model(self, exc: BaseException) -> dict:
        """Si la API negó el modelo, lo quita de la lista y se lo dice al panel."""
        from providers.registry import get_entry, retire
        model = getattr(getattr(self.controller(), "_session", None), "_model", "")
        provider = self.controller().provider_id
        if getattr(exc, "status", 0) != 404 or not model or not provider \
                or get_entry(provider).get("auth") not in ("api_key", "chatgpt_login"):
            return {}                       # uno local se puede instalar después
        retire(provider, model)
        return {"retired": model}

    def _interrupt_send(self) -> None:
        """La persona envía algo ya: se corta la espera, pero un paso en marcha se deja acabar."""
        from .agent import INTERRUPTED
        if (ask := getattr(self.controller(), "interrupt", None)) is None or not ask():
            self._stop_send(INTERRUPTED)

    def _stop_send(self, *note: str) -> None:
        """Para la respuesta: el panel recibe su «done» ya, aunque la red siga ocupada."""
        with self._turn_lock:
            if self._turn is None or not self.busy():
                return
            self._turn, self._worker = None, None
            if (desk := getattr(self.controller(), "desk", None)) is not None:
                desk.halt()
            if (chat := getattr(self.controller(), "chat", None)) is not None:
                chat.add({"type": "done"})
            self._reply(self._turn_id, {"type": "done"})
        if stop := getattr(self.controller(), "stop", None):
            stop(*note)

    def _problems(self, rid, request: dict) -> None:
        if self._checker is not None and self._checker.is_alive():
            raise RuntimeError("Ya estoy revisando la placa.")
        path = str(request.get("board_path") or "")
        checks = request.get("checks")
        schematic = str(request.get("schematic") or "")

        def run() -> None:
            try:
                from .problems import board_problems, merge, no_board, schematic_problems
                drawn = schematic_problems(schematic, request.get("kicad_cli") or None) \
                    if schematic else []
                if schematic and not (path and os.path.isfile(path)):
                    out = no_board(drawn, schematic)
                else:
                    board = (self._board_loader or _load_board)(path)
                    out = merge(board_problems(board, checks=checks, board_path=path or None),
                                drawn)
                self._reply(rid, {"type": "problems", **out})
            except Exception as exc:
                self._reply(rid, {"type": "error", "text": _message(exc)})

        self._checker = threading.Thread(target=run, name="kicad-ai-problemas", daemon=True)
        self._checker.start()

    def _simulate(self, rid, request: dict) -> None:
        if self._simulator is not None and self._simulator.is_alive():
            raise RuntimeError("Ya estoy simulando; espera a que termine.")
        args = {
            "schematic": str(request.get("schematic") or ""),
            "kind": str(request.get("analysis") or "auto"),
            "probes": _wanted_probes(request),
            "auto": request.get("auto") is not False,
            "kicad_cli": request.get("kicad_cli") or None,
            "source": request.get("source") or None,
        }

        def run() -> None:
            try:
                from .sim.panel import simulate_schematic
                out = simulate_schematic(**args)
                self._reply(rid, _plain({"type": "simulation", **out}))
            except Exception as exc:
                self._reply(rid, {"type": "error", "text": _message(exc)})

        self._simulator = threading.Thread(target=run, name="kicad-ai-simulador",
                                           daemon=True)
        self._simulator.start()

    def _sim_live(self, rid, request: dict) -> None:
        action = str(request.get("action") or "start")
        if action == "stop":
            self._stop_live()
            self._reply(rid, {"type": "ok"})
            return
        if action != "start":
            if self._live is None:
                raise RuntimeError("No hay ninguna simulación en marcha.")
            self._live.command(action, request)
            self._reply(rid, {"type": "ok"})
            return

        def make(say) -> tuple:
            from .sim.live import LiveSim
            from .sim.live_firmware import start_program
            from .sim.panel import prepare
            schematic = str(request.get("schematic") or "")
            source = request.get("source") or None
            ready = prepare(schematic, _wanted_probes(request), request.get("kicad_cli") or None, source)
            program, about = start_program(schematic, source, ready.session.circuit, request.get("kicad_cli") or None, say)
            live = LiveSim(ready, lambda event: self._reply(rid, event),
                           float(request["window"]) if request.get("window") else None,
                           Path(source or schematic).stem, program and program[:2], about,
                           request.get("auto") is not False)
            return live, [program.folder] if program else []

        self._start_live(rid, make)

    def _real(self, rid, request: dict) -> None:
        from .sim import real
        action, project = str(request.get("action") or "start"), str(request.get("project") or "")
        if action == "scene":
            self._reply(rid, _plain({"type": "real_scene", **real.load_scene(project)}))
        elif action == "save":
            real.save_scene(project, dict(request.get("scene") or {}))
            self._reply(rid, {"type": "ok"})
        elif action == "view":
            threading.Thread(target=self._bench_view, args=(rid, project, request), name="kicad-ai-mesa", daemon=True).start()
        elif action == "start":
            self._start_live(rid, lambda say: real.build(
                project, lambda event: self._reply(rid, _plain(event)), request.get("scene") or None,
                request.get("kicad_cli") or None, say))
        else:
            self._sim_live(rid, request)

    def _bench_view(self, rid, project: str, request: dict) -> None:
        """Lo que hay que dibujar de cada placa y de cada módulo, según está listo. Con `only`, solo esas placas."""
        from .sim import bench_view, real
        cli, only = request.get("kicad_cli") or None, request.get("only")
        try:
            scene = request.get("scene") or real.load_scene(project)
            jobs = [("real_board", b["name"], lambda b=b: bench_view.board_view(b["path"], cli)) for b in scene.get("boards") or []]
            jobs += [("real_thing", t["name"], lambda t=t: {"glb": bench_view.thing_model(t["file"], cli)})
                     for t in scene.get("things") or []]
            for kind, name, make in jobs:
                if only and name not in only:
                    continue
                try:
                    self._reply(rid, _plain({"type": kind, "name": name, **make()}))
                except Exception as exc:        # una placa que falla no deja sin ver las demás
                    self._reply(rid, {"type": kind, "name": name, "glb": "", "parts": [], "note": _message(exc)})
        except Exception as exc:
            self._reply(rid, {"type": "error", "text": _message(exc)})
        finally:
            self._reply(rid, {"type": "done"})

    def _start_live(self, rid, make: Callable[[Callable[[str], None]], tuple]) -> None:
        """Prepara con `make` (la simulación y sus carpetas de trabajo) y corre, en su hilo, hasta que se pare."""
        before = self._stop_live()
        token = object()
        self._live_token = token

        def run() -> None:
            folders: list = []
            live = None
            try:
                if before is not None:
                    before.join(10)
                live, folders = make(lambda text: self._reply(rid, {"type": "sim_wait", "text": text}))
                if self._live_token is not token:    # se paró mientras se preparaba
                    return
                self._live = live
                live.run()
            except Exception as exc:
                self._reply(rid, {"type": "error", "text": _message(exc)})
            finally:
                if live is not None:
                    live._stop_programs()
                for folder in folders:
                    import shutil
                    shutil.rmtree(folder, ignore_errors=True)
                if self._live_token is token:
                    self._live = None
                self._reply(rid, {"type": "done"})

        self._live_thread = threading.Thread(target=run, name="kicad-ai-sim-viva", daemon=True)
        self._live_thread.start()

    def _stop_live(self) -> threading.Thread | None:
        self._live_token = None
        live, self._live = self._live, None
        if live is not None:
            live.stop()
        return self._live_thread

    def _components(self, rid, cmd: str, request: dict) -> None:
        from .components import panel
        project = request.get("project_dir") or None

        def job() -> dict:
            if cmd == "components":
                return {"type": "components", **panel.search(
                    str(request.get("query", "")), project,
                    limit=int(request.get("limit") or 60),
                    include_power=bool(request.get("include_power")))}
            if cmd == "component":
                return {"type": "component", **panel.detail(str(request.get("lib_id", "")), project)}
            if cmd == "component_offer":
                return {"type": "component_offer", **panel.offer(str(request.get("lib_id", "")))}
            if cmd == "shares":
                return {"type": "shares", **panel.shares()}
            if cmd == "share_decide":
                return {"type": "share", "share": panel.decide(
                    str(request.get("request_id", "")), request.get("approve") is True)}
            return {"type": "share_policy", **panel.set_policy(str(request.get("value", "")))}

        def run() -> None:
            try:
                self._reply(rid, _plain(job()))
            except Exception as exc:
                self._reply(rid, {"type": "error", "text": _message(exc)})

        # Cada búsqueda va en su hilo: son rápidas y el panel descarta las
        # respuestas viejas mientras se escribe.
        self._lookups = [t for t in self._lookups if t.is_alive()]
        thread = threading.Thread(target=run, name=f"kicad-ai-{cmd}", daemon=True)
        self._lookups.append(thread)
        thread.start()

    def _view(self, page: str, rid, answer: Callable[[], dict]) -> None:
        """La vista de una pestaña. Ir y venir entre pestañas pide lo mismo muchas veces, y leer
        una placa grande cuesta segundos: mientras una lectura va en marcha solo se apunta la
        última petición, y su respuesta vale para todas las que esperaban."""
        with self._turn_lock:
            waiting = self._views.get(page)
            if waiting is not None:
                waiting.append((rid, answer))
                return
            self._views[page] = [(rid, answer)]

        def run() -> None:
            while True:
                with self._turn_lock:
                    batch = self._views[page]
                    if not batch:
                        del self._views[page]
                        return
                    self._views[page] = []
                out = batch[-1][1]()
                for one, _ in batch:
                    self._reply(one, out)

        thread = threading.Thread(target=run, name=f"kicad-ai-{page}", daemon=True)
        self._lookups = [t for t in self._lookups if t.is_alive()]
        self._lookups.append(thread)
        thread.start()

    def _libraries(self, rid, request: dict) -> None:
        """La ventana Bibliotecas (ver kicad_ai/bibliotecas.py)."""
        from . import bibliotecas
        action = str(request.get("action") or "browse")

        def run() -> None:
            try:
                self._reply(rid, {"type": "libraries", "action": action, **bibliotecas.panel(action, request)})
            except Exception as exc:
                self._reply(rid, {"type": "error", "text": _message(exc)})

        thread = threading.Thread(target=run, name=f"kicad-ai-bibliotecas-{action}", daemon=True)
        self._lookups = [t for t in self._lookups if t.is_alive()] + [thread]
        thread.start()

    def _fab(self, rid, request: dict) -> None:
        from .fab import panel as fab
        action = str(request.get("action") or "overview")
        board = str(request.get("board_path") or "")
        if action == "prepare" and self._preparer is not None and self._preparer.is_alive():
            raise RuntimeError("Ya estoy preparando los archivos; espera a que termine.")

        def job() -> dict:
            if action == "overview":
                out = fab.overview(board)
            elif action == "open":
                out = fab.open_file(board)
            elif action == "option":
                out = fab.set_option(board, str(request.get("key", "")), request.get("value"))
            elif action == "stock":
                out = fab.stock(board, int(request.get("boards") or 5))
            elif action == "substitutes":
                out = fab.substitutes(board, str(request.get("part", "")),
                                      int(request.get("needed") or 0))
            elif action == "use_substitute":
                out = fab.use_substitute(board, str(request.get("part", "")),
                                         str(request.get("candidate", "")))
            elif action == "decide":
                out = fab.decide(board, str(request.get("proposal", "")),
                                 request.get("approve") is True)
            elif action == "revert":
                out = fab.revert(board, [str(r) for r in request.get("refs") or []])
            elif action == "folder":
                out = fab.set_folder(board, str(request.get("path") or ""))
            elif action == "prepare":
                shot = request.get("shot") or None
                try:
                    out = fab.prepare(board, int(request.get("boards") or 5), request.get("kicad_cli") or None, shot=shot)
                finally:
                    folder = Path(shot["path"]).parent if shot else None
                    if folder and folder.name.startswith("kicad-ai-fab-"):
                        shutil.rmtree(folder, ignore_errors=True)
            else:
                raise ValueError(f"Acción desconocida: {action}")
            return {"type": "fab", "action": action, **out}

        def answer() -> dict:
            try:
                return _plain(job())
            except Exception as exc:  # noqa: BLE001  (el fallo se enseña en la pestaña)
                return {"type": "error", "action": action, "text": _message(exc)}

        if action == "overview":
            self._view("fab", rid, answer)
            return
        thread = threading.Thread(target=lambda: self._reply(rid, answer()),
                                  name=f"kicad-ai-fab-{action}", daemon=True)
        if action == "prepare":
            self._preparer = thread
        else:
            self._lookups = [t for t in self._lookups if t.is_alive()]
            self._lookups.append(thread)
        thread.start()

    def _firmware(self, rid, request: dict) -> None:
        from . import firmware_panel as fw
        action = str(request.get("action") or "overview")
        where = (str(request.get("board_path") or ""), str(request.get("schematic_path") or ""),
                 str(request.get("editor") or "pcbnew"))
        cli = request.get("kicad_cli") or None
        slow = action in ("live_start", "device_start")
        if slow and self._flasher is not None and self._flasher.is_alive():
            raise RuntimeError("Ya estoy subiendo el firmware; espera a que termine.")

        def job() -> dict:
            if action == "overview":
                out = fw.overview(*where, kicad_cli=cli)
            elif action == "set":
                out = fw.set_value(*where, str(request.get("key", "")), request.get("value"),
                                   kicad_cli=cli)
            elif action == "plug":
                out = fw.plug(*where, str(request.get("kind") or ""), str(request.get("ref") or ""),
                              kicad_cli=cli)
            elif action == "new_project":
                gpio = request.get("gpio")
                out = fw.new_project(*where, int(gpio) if gpio is not None else None,
                                     kicad_cli=cli)
            elif action == "live_start":
                out = fw.live_start(*where, kicad_cli=cli)
            elif action == "devices":
                out = fw.devices()
            elif action == "device_start":
                out = fw.device_start(*where, str(request.get("port") or ""), kicad_cli=cli)
            elif action == "live_status":
                out = fw.live_status(str(request.get("session", "")))
            elif action == "live_serial":
                out = fw.live_serial(str(request.get("session", "")), str(request.get("text") or ""))
            elif action == "live_stop":
                out = fw.live_stop(str(request.get("session") or "") or None)
            else:
                raise ValueError(f"Acción desconocida: {action}")
            return {"type": "firmware", "action": action, **out}

        def answer() -> dict:
            try:
                return _plain(job())
            except Exception as exc:  # noqa: BLE001  (el fallo se enseña en la pestaña)
                return {"type": "error", "action": action, "text": _message(exc)}

        if action == "overview":
            self._view("firmware", rid, answer)
            return
        thread = threading.Thread(target=lambda: self._reply(rid, answer()),
                                  name=f"kicad-ai-firmware-{action}", daemon=True)
        if slow:
            self._flasher = thread
        else:
            self._lookups = [t for t in self._lookups if t.is_alive()]
            self._lookups.append(thread)
        thread.start()

    def _modules(self, rid, request: dict) -> None:
        from .modules import panel as mod
        action = str(request.get("action") or "overview")
        where = (str(request.get("board_path") or ""), str(request.get("schematic_path") or ""),
                 str(request.get("editor") or "pcbnew"))
        instance = str(request.get("instance") or "") or None
        if action == "place" and self._placer is not None and self._placer.is_alive():
            raise RuntimeError("Ya estoy colocando un módulo; espera a que termine.")

        def job() -> dict:
            if action == "overview":
                out = mod.overview(*where, instance=instance)
            elif action == "place":
                if not instance:
                    raise ValueError("Falta decir qué módulo colocar.")
                out = mod.place(*where, instance, float(request.get("x", 0)),
                                float(request.get("y", 0)),
                                float(request.get("rotation") or 0),
                                str(request.get("side") or "top"))
            else:
                raise ValueError(f"Acción desconocida: {action}")
            return {"type": "modules", "action": action, **out}

        def answer() -> dict:
            try:
                return _plain(job())
            except Exception as exc:  # noqa: BLE001  (el fallo se enseña en la pestaña)
                return {"type": "error", "action": action, "text": _message(exc)}

        if action == "overview":
            self._view("modules", rid, answer)
            return
        thread = threading.Thread(target=lambda: self._reply(rid, answer()),
                                  name=f"kicad-ai-modules-{action}", daemon=True)
        if action == "place":
            self._placer = thread
        else:
            self._lookups = [t for t in self._lookups if t.is_alive()]
            self._lookups.append(thread)
        thread.start()

    def _projects(self, rid, request: dict) -> None:
        """La lista de proyectos de la ventana principal."""
        from . import proyectos as own
        action = str(request.get("action") or "list")
        path, name = str(request.get("path") or ""), str(request.get("name") or "")
        paths = [str(p) for p in request.get("paths") or []]
        whole = bool(request.get("whole", True))        # el proyecto con todas sus placas, o solo esa

        def job() -> dict:
            out: dict = {}
            if action == "blocks":
                return {"path": path, "blocks": own.blocks(path)}
            if action == "files":
                return {"path": path, **own.files(path)}
            if action == "search":
                return {"blocks": own.search(name)}
            if action == "removal":
                return {"plan": own.removal(paths, whole)}
            if action == "take_out":
                own.sweep(os.path.dirname(str(request.get("into") or "")))
                return own.take_out(path, str(request.get("block") or ""), str(request.get("into") or ""))
            if action == "rename":
                out["path"] = own.rename(path, name, whole)
            elif action == "duplicate":
                out["path"] = own.duplicate(path, name)
            elif action == "join":
                out["path"] = own.join(path, paths)
            elif action == "part":
                own.part(path)
            elif action == "removed":
                own.forget(paths)
            elif action != "list":
                own.organize(action, paths)
            return out | own.listing(str(request.get("root") or ""), [str(p) for p in request.get("recent") or []])

        def run() -> None:
            try:
                self._reply(rid, _plain({"type": "projects", "action": action, **job()}))
            except Exception as exc:  # noqa: BLE001  (el fallo se enseña en el panel)
                self._reply(rid, {"type": "error", "action": action, "text": _message(exc)})

        self._lookups = [t for t in self._lookups if t.is_alive()]
        thread = threading.Thread(target=run, name=f"kicad-ai-projects-{action}", daemon=True)
        self._lookups.append(thread)
        thread.start()

    def wait(self, timeout: float | None = None) -> None:
        for thread in (self._worker, self._checker, self._simulator, self._preparer,
                       self._flasher, self._placer, *self._lookups):
            if thread is not None:
                thread.join(timeout)


def _wanted_probes(request: dict) -> list[str] | None:
    """Las sondas del panel; None si la persona no ha tocado ninguna y valen las del banco."""
    probes = request.get("probes")
    return [str(p) for p in probes] if isinstance(probes, list) else None


def _plain(event: dict) -> dict:
    """Deja el evento listo para JSON: lo que no se pueda serializar pasa a texto."""
    return json.loads(json.dumps(event, ensure_ascii=False, default=str))


def _message(exc: BaseException) -> str:
    from providers import ProviderError
    if isinstance(exc, (ProviderError, ValueError, RuntimeError, FileNotFoundError)):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


def _first_name() -> str:
    """El nombre de la persona en su PC, solo para enseñarlo en el chat."""
    name = re.split(r"[\s._-]", (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip())[0]
    return name.capitalize() if name.isalpha() else "La persona"


def _error(exc: BaseException) -> dict:
    from providers.base import LoginRequired
    event = {"type": "error", "text": _message(exc)}
    if isinstance(exc, LoginRequired):
        event["login"] = True               # el panel vuelve a pedir la entrada
    return event


def _load_board(path: str):
    """La placa abierta en KiCad (con lo no guardado) o, si no hay, el archivo."""
    import os
    from .sim.board import Board
    if os.environ.get("KICAD_API_SOCKET"):
        try:
            from .kicad_bridge import KiCadBridge
            kicad = KiCadBridge()
            name = kicad.board_name()
            live = Board.from_pcb_text(kicad.board_text(), source="KiCad (placa abierta)")
            # Mientras carga el proyecto, KiCad ya contesta pero con una placa en blanco:
            # revisarla daría «sin problemas» sin haber mirado nada. Lo mismo si la placa
            # abierta es otra. En esos casos vale el archivo.
            saved = bool(path) and os.path.isfile(path)
            other = bool(name and path) and name.lower() != os.path.basename(path).lower()
            if not saved or (not other and (live.parts or live.segs)):
                return live
        except Exception as exc:
            # Sin ruta, el editor aún está abriendo el proyecto. Con una ruta
            # que no existe, el proyecto no tiene placa (p. ej. solo esquema).
            if not path:
                raise RuntimeError("KiCad todavía no responde; vuelvo a intentarlo en unos segundos.") from exc
    if path and os.path.isfile(path):
        return Board.from_pcb_file(path)
    raise RuntimeError("No hay placa que revisar: abre la PCB del proyecto o guárdala.")


def _kicad_status() -> dict:
    """Si el motor puede hablar con el KiCad que lo arrancó."""
    import os
    if not os.environ.get("KICAD_API_SOCKET"):
        return {"connected": False,
                "detail": "El servidor de API de KiCad está apagado. Actívalo en "
                          "Preferencias > Plugins > Habilitar servidor de API."}
    try:
        from .kicad_bridge import KiCadBridge
        return {"connected": True, "detail": KiCadBridge().version()}
    except Exception as exc:
        return {"connected": False, "detail": str(exc)}


def serve(lines: Iterable[str], out: TextIO, bridge_factory=PanelBridge) -> None:
    """Lee peticiones línea a línea hasta "quit" o el fin de la entrada."""
    lock = threading.Lock()

    def write(event: dict) -> None:
        data = json.dumps(event, ensure_ascii=False, default=str)
        with lock:
            out.write(data + "\n")
            out.flush()

    bridge = bridge_factory(write)

    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            request = json.loads(raw)
            if not isinstance(request, dict):
                raise ValueError("Se esperaba un objeto JSON")
        except ValueError as exc:
            write({"id": None, "type": "error", "text": f"Petición no válida: {exc}"})
            continue
        if not bridge.handle(request):
            break


def main() -> None:
    from .quiet import no_windows
    no_windows()
    # El protocolo usa la salida estándar real; cualquier print del motor va a
    # la salida de errores para no romper las líneas JSON.
    protocol_out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n",
                                    line_buffering=True)
    sys.stdout = sys.stderr
    stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")

    def warm() -> None:
        from .components import panel
        panel.warm()
        from . import fichas
        from .fichas import hojas
        hojas.prune()               # los datasheets de ayer ya no hacen falta
        try:
            fichas.refresh()        # las que otros publicaron desde ayer
        except (OSError, ValueError):
            pass                    # sin red valen las que hay
        from .components import sync
        sync.keep_running()         # sube lo de aquí y trae lo corregido, cada media hora

    # Cuando el editor ya terminó de abrir: la primera búsqueda sale al momento.
    timer = threading.Timer(WARM_DELAY_S, warm)
    timer.daemon = True
    timer.start()
    serve(stdin, protocol_out)


if __name__ == "__main__":
    main()
