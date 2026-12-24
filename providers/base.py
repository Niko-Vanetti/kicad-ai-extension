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
import math
import re
import ssl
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
        # Muchas veces la propia API dice cuál usar en su lugar.
        other = re.search(r"\b(?:use|try|migrate to|switch to) (?:models/)?(?=[\w.-]*\d)([a-z][\w.]*-[\w.-]*\w)", _message(body))
        advice = f"Su sustituto es {other[1]}: elígelo" if other else "Elige otro modelo"
        text = f"{name} ya no tiene ese modelo o tu cuenta no puede usarlo. {advice} en el botón del modelo."
    elif status >= 500:
        text = f"{name} tiene un problema ahora mismo. Prueba en unos minutos."
    else:
        text = f"{name} no aceptó la petición."
    if status == 404 and other:
        return text                         # el resto solo repite lo mismo en inglés
    return f"{text}\nDetalle ({status}): {_message(body)[:300]}"


class Unreachable(ProviderError):
    """No se llegó a la API o se cortó a media respuesta."""


def passing(exc: ProviderError) -> bool:
    """Si es un tropiezo del servicio que se pasa solo: vale la pena repetir en unos segundos."""
    if isinstance(exc, HttpError):
        low = str(exc).lower().replace(" ", "")
        return exc.status in (408, 429, 500, 502, 503, 504, 529) and "saldo" not in low and "perday" not in low
    return isinstance(exc, Unreachable)


def unreachable(name: str, reason: Any, local: bool = False) -> ProviderError:
    """No se llegó a la API: qué mirar, sin el mensaje del sistema operativo."""
    if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
        return Unreachable(f"{name} tardó demasiado en contestar. Prueba otra vez.")
    if isinstance(reason, ssl.SSLError):
        return Unreachable(f"No pude conectar de forma segura con {name}. Mira la fecha del equipo y si un "
                           f"antivirus o la red revisa las conexiones.\nDetalle: {reason}")
    return Unreachable(f"No pude conectar con {name}. " + (
        "¿Está abierto en este equipo?" if local else "Revisa tu conexión a internet y vuelve a enviarlo."))


def _message(body: str) -> str:
    """La frase de un error de API: cada una la envuelve a su manera en JSON."""
    try:
        data = json.loads(body)
    except ValueError:
        return " ".join(re.sub(r"<[^>]*>", " ", body).split())
    while isinstance(data, (list, dict)) and data:
        if isinstance(data, list):
            data = data[0]
        else:
            data = next((data[k] for k in ("error", "message", "detail", "code") if data.get(k)), None)
    return data if isinstance(data, str) else " ".join(body.split())


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict = field(default_factory=lambda: {"type": "object", "properties": {}})


_TYPES = {"string": str, "number": (int, float), "integer": int,
          "boolean": bool, "object": dict, "array": list}


def _invalid(value: Any, schema: dict, where: str) -> str | None:
    """Primer desacuerdo entre un valor y su esquema, con el sitio exacto, o None."""
    kind = schema.get("type", "")
    expected = _TYPES.get(kind) if isinstance(kind, str) else None
    label = f"El campo '{where}'" if where else "La entrada"
    if expected and (not isinstance(value, expected) or
                     (kind in ("number", "integer") and isinstance(value, bool))):
        return f"{label} debe ser de tipo {kind}"
    if isinstance(value, float) and not math.isfinite(value):
        return f"{label} debe ser un número finito"
    options = schema.get("enum")
    if options and value not in options and value != "":
        return f"{label} debe ser uno de: {', '.join(map(str, options))}"
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                return f"Falta el campo obligatorio '{where + '.' if where else ''}{name}'"
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties")
        for name, item in value.items():
            inner = f"{where}.{name}" if where else str(name)
            if name not in props and extra is False:
                return f"Campo desconocido '{inner}'"
            sub = props.get(name, extra if isinstance(extra, dict) else {})
            problem = _invalid(item, sub, inner)
            if problem:
                return problem
    elif isinstance(value, list):
        items = schema.get("items")
        for index, item in enumerate(value):
            problem = _invalid(item, items if isinstance(items, dict) else {}, f"{where}[{index}]")
            if problem:
                return problem
    return None


def validate_input(spec: ToolSpec, data: Any) -> str | None:
    """Comprueba la entrada contra el JSON Schema de la herramienta, también por dentro.

    Devuelve None si es válida, o un mensaje que dice qué campo está mal. Cubre lo que
    usamos: tipos, obligatorios, opciones cerradas, campos desconocidos y números finitos."""
    if not isinstance(data, dict):
        return "La entrada debe ser un objeto JSON"
    return _invalid(data, spec.input_schema, "")


def tool_error(exc: Exception) -> str:
    """El error dicho de forma que quien llamó pueda corregirlo."""
    text = str(exc.args[0]) if isinstance(exc, KeyError) and exc.args else str(exc)
    if isinstance(exc, KeyError) and " " not in text:
        return f"Falta o no existe '{text}'"
    if isinstance(exc, (ZeroDivisionError, OverflowError)) or "math domain" in text \
            or "type complex" in text:
        return ("Con esos números no hay resultado: alguno es cero, negativo o demasiado "
                "grande para lo que representa. Revisa los valores y sus unidades")
    return text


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
        return False, json.dumps({"error": type(exc).__name__, "detail": tool_error(exc)}, ensure_ascii=False), []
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
