"""Tipos comunes a todos los proveedores.

Eventos que devuelve Session.send(), todos son diccionarios:
    {"type": "text", "text": "..."}              trozo de respuesta
    {"type": "tool_call", "name": "...", "input": {...}}
    {"type": "tool_result", "name": "...", "ok": True}
    {"type": "notice", "text": "..."}            aviso para la persona
    {"type": "error", "text": "..."}
    {"type": "done"}
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

ToolExecutor = Callable[[str, dict], Any]
Event = dict[str, Any]


class ProviderError(RuntimeError):
    """Error de configuración o de conexión con un proveedor."""


class LoginRequired(ProviderError):
    """Hay que entrar (otra vez) en la cuenta del proveedor."""


class HttpError(ProviderError):
    """La API contestó con un error."""

    def __init__(self, status: int, code: str, text: str) -> None:
        super().__init__(text)
        self.status, self.code = status, code


def explain(name: str, status: int, body: str) -> str:
    """El error de una API dicho para la persona, con el detalle técnico al final."""
    low = body.lower()
    if status in (401, 403) or (status == 400 and "api key" in low):
        text = (f"{name} no aceptó la clave de API. Comprueba que esté completa y activa: en el "
                "botón del modelo puedes olvidarla y pegar otra.")
    elif status == 402 or "insufficient_quota" in low or "credit balance" in low:
        text = f"Tu cuenta de {name} no tiene saldo. Una suscripción de chat no incluye la API."
    elif status == 429:
        text = f"Llegaste al límite de uso de {name}. Espera un momento y prueba otra vez."
    elif status == 404:
        text = f"{name} no tiene ese modelo o tu cuenta no puede usarlo. Elige otro modelo."
    elif status >= 500:
        text = f"{name} tiene un problema ahora mismo. Prueba en unos minutos."
    else:
        text = f"{name} no aceptó la petición."
    return f"{text}\nDetalle ({status}): {body.strip()[:300]}"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict = field(default_factory=lambda: {"type": "object", "properties": {}})


def validate_input(spec: ToolSpec, data: Any) -> str | None:
    """Comprobación ligera contra el JSON Schema de la herramienta.

    Devuelve None si es válido, o un mensaje de error. Cubre lo que usamos:
    objeto, campos obligatorios y tipos básicos.
    """
    if not isinstance(data, dict):
        return "La entrada debe ser un objeto JSON"
    schema = spec.input_schema
    for name in schema.get("required", []):
        if name not in data:
            return f"Falta el campo obligatorio '{name}'"
    types = {"string": str, "number": (int, float), "integer": int,
             "boolean": bool, "object": dict, "array": list}
    for name, value in data.items():
        prop = schema.get("properties", {}).get(name)
        if prop is None:
            if schema.get("additionalProperties") is False:
                return f"Campo desconocido '{name}'"
            continue
        expected = types.get(prop.get("type", ""))
        if expected and (not isinstance(value, expected) or
                         (prop.get("type") in ("number", "integer") and isinstance(value, bool))):
            return f"El campo '{name}' debe ser de tipo {prop['type']}"
    return None


def run_tool(spec: ToolSpec, data: Any, executor: ToolExecutor) -> tuple[bool, str, list[dict]]:
    """Valida y ejecuta una herramienta. Devuelve (ok, texto para el modelo, imágenes).

    Una herramienta entrega imágenes en la clave «_images» de su resultado, cada una con
    «media_type» y «data» en base64."""
    problem = validate_input(spec, data)
    if problem:
        return False, json.dumps({"error": "INVALID_INPUT", "detail": problem}, ensure_ascii=False), []
    try:
        result = executor(spec.name, data)
    except Exception as exc:  # el modelo recibe el error y puede corregirse
        return False, json.dumps({"error": type(exc).__name__, "detail": str(exc)}, ensure_ascii=False), []
    if isinstance(result, str):
        return True, result, []
    images = []
    if isinstance(result, dict) and "_images" in result:
        images = result["_images"]
        result = {k: v for k, v in result.items() if k != "_images"}
    return True, json.dumps(result, ensure_ascii=False, default=str), images


STOPPED = json.dumps({"error": "STOPPED", "detail": "La persona paró la respuesta. Lo que ya se "
                      "hizo sigue hecho y esto pudo quedar a medias: míralo antes de seguir."},
                     ensure_ascii=False)


class Session:
    """Una conversación con un proveedor. Cada adaptador guarda su historial."""

    def send(self, user_text: str) -> Iterator[Event]:  # pragma: no cover - interfaz
        raise NotImplementedError

    def reset(self) -> None:  # pragma: no cover - interfaz
        raise NotImplementedError

    def stopped(self) -> "Session":
        """La misma conversación en otra sesión, lista para seguir tras parar la respuesta.

        La parada puede seguir esperando a la red en su hilo; lo que escriba ya no cuenta."""
        other = copy.copy(self)
        other._mend()
        return other

    def _mend(self) -> None:
        """Copia el historial y cierra lo que quedó sin resultado."""

    def close(self) -> None:
        """Libera lo que tenga abierto la sesión. Casi ninguna tiene nada."""
