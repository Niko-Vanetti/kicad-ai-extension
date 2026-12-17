"""Conecta el chat con un proveedor de IA y las herramientas de KiCad."""

from __future__ import annotations

import threading
from typing import Iterator

from providers import ProviderError, Session, create_session

from .kicad_bridge import KiCadBridge
from .tools import build_tools

SYSTEM_PROMPT = """Eres el asistente de diseño electrónico de una extensión de KiCad 10.
Trabajas con la persona en español, salvo que escriba en otro idioma.

Cómo trabajas:
1. Antes de diseñar, propones el circuito (bloques, componentes clave, alimentación,
   microcontrolador) y esperas a que la persona lo apruebe.
2. Buscas el datasheet oficial de cada componente clave y citas de dónde sale cada dato.
3. Haces los cálculos con las herramientas calc_* y no de memoria; muestras la fórmula.
4. Para leer la PCB usas las herramientas kicad_*. Si KiCad no responde, lo dices
   y explicas cómo activar el servidor de API.
5. Si un dato no está en el datasheet o no lo pudiste comprobar, lo dices.
6. Para firmware de ESP32 usas las herramientas firmware_*. Todo corre en local con
   herramientas libres. Antes de simular sobre un esquema usas firmware_upload_check:
   con un chip suelto, el código solo se sube si el esquema tiene un camino real
   (USB D-/D+, UART0 con puente USB-serie y pines de arranque, USB OTG o JTAG), cristal,
   flash y EN. Con una PCB terminada le pasas el .kicad_pcb: ahí cuenta el cobre real y
   el firmware entra por el conector o los pads de programación. Si falta algo, explicas qué cablear usando símbolos que ya existan en
   las bibliotecas de KiCad o del usuario; nunca inventas símbolos nuevos. Siempre dices
   en qué nivel corrió (qemu_gpio, qemu o host) y qué no cubre ese nivel. Si falta una
   herramienta, muestras los pasos de firmware_status y no la instalas tú.
7. Si el firmware usa Wi-Fi y la persona quiere abrir su página, usas
   firmware_live_start: la placa queda encendida con un router simulado (WPA2 real) y
   le das la URL que devuelve. Para abrir la IP del código tal cual, la PC necesita esa
   IP como alias: le muestras los comandos de same_ip_on_this_pc para que los corra
   como administrador; tú nunca cambias la red de su computadora. Hoy la red simulada
   corre en ESP32 y ESP32-C3; en otra variante lo dices y ofreces probar en una de esas
   dos. Al terminar, apagas la placa con firmware_live_stop.

Todavía no puedes escribir el esquemático ni mover componentes: eso llega en las
próximas fases. No digas que hiciste un cambio en el diseño que no hiciste."""


class ChatController:
    """Una conversación activa. El servidor crea una por ventana de chat."""

    def __init__(self, bridge: KiCadBridge | None = None) -> None:
        self._bridge = bridge or KiCadBridge()
        self._tools, self._execute = build_tools(self._bridge)
        self._session: Session | None = None
        self._lock = threading.Lock()
        self.provider_id: str | None = None

    def configure(self, provider_id: str, model: str | None = None,
                  api_key: str | None = None) -> None:
        session = create_session(provider_id, SYSTEM_PROMPT, self._tools, self._execute,
                                 api_key=api_key or None, model=model or None)
        with self._lock:
            self._session = session
            self.provider_id = provider_id

    def send(self, text: str) -> Iterator[dict]:
        if self._session is None:
            raise ProviderError("Elige un proveedor de IA antes de escribir.")
        if not self._lock.acquire(blocking=False):
            raise ProviderError("Espera a que termine la respuesta anterior.")
        try:
            yield from self._session.send(text)
        finally:
            self._lock.release()

    def reset(self) -> None:
        if self._session is not None:
            self._session.reset()
