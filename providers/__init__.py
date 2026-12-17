"""Capa de proveedores de IA, separable del resto de la extensión.

Este paquete no importa nada de KiCad ni de kicad_ai: recibe herramientas
neutrales (ToolSpec) y una función que las ejecuta, y devuelve eventos
neutrales. Así se puede copiar tal cual dentro de TraceAgent más adelante.

Uso:
    from providers import get_catalog, create_session
    session = create_session("anthropic", system_prompt, tools, execute_tool)
    for event in session.send("Diseña un cargador de baterías"):
        ...
"""

from .base import ProviderError, Session, ToolSpec
from .registry import create_session, get_catalog, get_entry

__all__ = [
    "ProviderError",
    "Session",
    "ToolSpec",
    "create_session",
    "get_catalog",
    "get_entry",
]
