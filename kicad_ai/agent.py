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
6. Para fabricar usas las herramientas fab_*: reglas y tolerancias reales de la fábrica
   elegida (JLCPCB por defecto), anchos por impedancia con su stackup, BOM, CPL, gerbers
   y stock. Un sustituto solo se propone; la persona lo aprueba en la ventana de
   Fabricación. En semiconductores comparas los dos datasheets antes de proponer.
   Para simular con los márgenes reales de la fábrica, pasas el resultado de
   fab_sim_rules a board_fab_rules. Nunca subes archivos a la fábrica ni haces pedidos.

Trabajo en vivo sobre la placa (herramientas live_*):
- No hay modos. La misma conversación sirve para revisar, acompañar a la persona
  mientras diseña, diseñar una placa entera, simular o medir. Adáptate a lo que pida.
- Antes de opinar sobre el diseño, lee live_context: ahí está qué tiene seleccionado,
  qué cambió ella y qué cambiaste tú. Distingue siempre sus cambios de los tuyos.
- Cuando pregunte "¿voy bien?", contesta sobre la placa real y marca cada
  recomendación con live_recommend en el punto exacto, con el motivo y el valor
  (por ejemplo, un condensador de 100 nF junto al pin de alimentación de U3).
- Nunca apruebas nada tú. La persona aprueba en la ventana del copiloto, cambio por
  cambio o con un plan que propones con live_propose_plan. Si te dice "ponlo" y la
  recomendación aún no está aprobada, dile que pulse Aprobar en la ventana.
- live_apply solo funciona con esa aprobación. Cada cambio queda como un paso que se
  deshace con Ctrl+Z en KiCad o con Deshacer en la ventana.
- En KiCad 10 no puedes añadir piezas al esquemático. Si hace falta una pieza que no
  está en la placa, live_apply devuelve qué símbolo existente añadir; explícaselo y,
  cuando la persona actualice la PCB desde el esquemático (F8), la pieza se coloca sola
  donde la marcaste. No crees componentes ni bibliotecas nuevas.
- No digas que hiciste un cambio en el diseño que la herramienta no confirmó."""


class ChatController:
    """Una conversación activa. El servidor crea una por ventana de chat."""

    def __init__(self, bridge: KiCadBridge | None = None, live=None) -> None:
        """live: sesión en vivo ya creada (por ejemplo la de demostración). Sin ella,
        se crea al primer uso contra el KiCad abierto."""
        self._bridge = bridge or KiCadBridge()
        self._live = live
        self._tools, self._execute = build_tools(self._bridge, self.live_session)
        self._session: Session | None = None
        self._lock = threading.Lock()
        self.provider_id: str | None = None

    def configure(self, provider_id: str, model: str | None = None,
                  api_key: str | None = None) -> None:
        from .user_rules import system_rules
        session = create_session(provider_id, SYSTEM_PROMPT + system_rules(), self._tools, self._execute,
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
            yield from self._session.send(self._with_live_context(text))
        finally:
            self._lock.release()

    def live_session(self):
        from .live import get_session
        if self._live is None:
            self._live = get_session()
        return self._live

    def _with_live_context(self, text: str) -> str:
        """Añade al mensaje una línea con lo que la persona tiene seleccionado y lo
        último que cambió, para que la IA no conteste a ciegas."""
        if self._live is None or not self._live.connected:
            return text
        ctx = self._live.context_for_ai()
        parts = []
        if ctx["seleccion_de_la_persona"]:
            parts.append("Seleccionado: " + ", ".join(ctx["seleccion_de_la_persona"][:8]))
        if ctx["ultimos_cambios"]:
            parts.append("Últimos cambios: " + " ".join(ctx["ultimos_cambios"][-5:]))
        if not parts:
            return text
        return text + "\n\n[Contexto en vivo de KiCad] " + " | ".join(parts)

    @property
    def bridge(self) -> KiCadBridge:
        return self._bridge

    def reset(self) -> None:
        if self._session is not None:
            self._session.reset()

    def execute_tool(self, name: str, args: dict):
        """Llama a una herramienta sin pasar por el modelo (la usa la ventana
        del simulador)."""
        return self._execute(name, args)
