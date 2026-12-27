"""Adaptador para cualquier API compatible con OpenAI Chat Completions
(OpenCode, OpenRouter, Groq, DeepSeek, Mistral, Ollama, LM Studio...).

Solo usa la biblioteca estándar. La clave llega por variable de entorno o
desde la ventana del chat, y se queda en memoria: no se escribe en disco.
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterator

from .base import (STOPPED, Event, HttpError, ProviderError, Session, ToolExecutor, ToolSpec,
                   Unreachable, explain, passing, run_tool, unreachable)

MAX_STEPS = 80
WAITS = (3, 10, 30)                         # segundos entre intentos si el servicio tropieza
EMPTY = 3                                   # veces que se pide una respuesta que llega vacía
NUDGE = "[Tu respuesta anterior llegó vacía. Sigue con lo que te pedí: usa las herramientas o contesta.]"
NAMES = {"generativelanguage.googleapis.com": "Gemini", "api.openai.com": "OpenAI"}


def _request(url: str, api_key: str | None, payload: dict | None = None, timeout: int = 300) -> dict:
    headers = {"Content-Type": "application/json", "User-Agent": "kicad-ai"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = json.dumps(payload).encode() if payload is not None else None
    host = urllib.parse.urlparse(url).hostname or "El proveedor"
    name = NAMES.get(host, host)
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        raise HttpError(exc.code, "", explain(name, exc.code, body)) from exc
    except (OSError, http.client.HTTPException) as exc:         # URLError, corte a media respuesta, espera
        raise unreachable(name, getattr(exc, "reason", exc),
                          host in ("localhost", "127.0.0.1")) from exc


def list_models(models_url: str, api_key: str | None) -> list[str]:
    data = _request(models_url, api_key)
    # Gemini los da como «models/gemini-…» y los pide sin ese prefijo.
    return sorted(m["id"].removeprefix("models/") for m in data.get("data", []) if m.get("id"))


class OpenAICompatSession(Session):
    def __init__(self, system_prompt: str, tools: list[ToolSpec], executor: ToolExecutor,
                 base_url: str, model: str, api_key: str | None = None,
                 transport=_request) -> None:
        if not model:
            raise ProviderError("Elige un modelo para este proveedor.")
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._model = model
        self._key = api_key
        self._transport = transport
        self._specs = {t.name: t for t in tools}
        self._executor = executor
        self._system = system_prompt
        self._messages: list[dict] = [{"role": "system", "content": system_prompt}]
        self._tools = [
            {"type": "function",
             "function": {"name": t.name, "description": t.description,
                          "parameters": t.input_schema}}
            for t in tools
        ]

    def reset(self) -> None:
        self._messages = [{"role": "system", "content": self._system}]

    def _mend(self) -> None:
        self._messages = list(self._messages)
        at = next((i for i in range(len(self._messages) - 1, -1, -1)
                   if self._messages[i].get("role") == "assistant"), None)
        if at is None:
            return
        done = {m.get("tool_call_id") for m in self._messages[at + 1:]}
        if self._messages[at + 1:] and self._messages[-1].get("role") == "user":
            return                          # ya pasó a otra pregunta
        self._messages += [{"role": "tool", "tool_call_id": c.get("id"), "content": STOPPED}
                           for c in self._messages[at].get("tool_calls") or []
                           if c.get("id") not in done]

    def _drop_images(self) -> bool:
        """Cambia las imágenes del historial por un aviso. Devuelve si había alguna."""
        found = False
        for message in self._messages:
            if message.get("role") == "user" and isinstance(message.get("content"), list):
                message["content"] = ("[La imagen no se pudo entregar: este modelo no ve imágenes. "
                                      "No describas la figura ni saques reglas de ella.]")
                found = True
        return found

    def _ask(self, payload: dict, step: int) -> Iterator[Event]:
        """Pide la respuesta. Un tropiezo del servicio no tira un trabajo de muchos pasos."""
        for wait in WAITS:
            try:
                return self._transport(self._url, self._key, payload)
            except ProviderError as exc:
                # Sin conexión al empezar se dice ya; a mitad de un trabajo se espera a que vuelva.
                if not passing(exc) or (step == 0 and isinstance(exc, Unreachable)):
                    raise
                yield {"type": "notice", "text": f"{str(exc).split('. ')[0]}. Lo intento otra vez en {wait} s."}
                time.sleep(wait)
        return self._transport(self._url, self._key, payload)

    def send(self, user_text: str) -> Iterator[Event]:
        self._messages.append({"role": "user", "content": user_text})
        empty = 0
        for step in range(MAX_STEPS):
            payload = {"model": self._model, "messages": self._messages}
            if self._tools:
                payload["tools"] = self._tools
            try:
                data = yield from self._ask(payload, step)
            except HttpError as exc:
                # Un modelo sin visión rechaza la petición entera: se sigue sin las imágenes.
                if exc.status not in (400, 404, 415, 422) or not self._drop_images():
                    raise
                yield {"type": "notice", "text": "Este modelo no acepta imágenes; sigo con el "
                                                 "texto del datasheet."}
                data = yield from self._ask(payload, step)
            choice = (data.get("choices") or [{}])[0]
            message = choice.get("message") or {}
            if not message.get("content") and not message.get("tool_calls"):
                # Pasa de vez en cuando (Gemini, al equivocarse escribiendo una llamada). Sin esto el chat acababa callado.
                empty += 1
                why = str(choice.get("finish_reason") or "")
                if empty >= EMPTY or "filter" in why:
                    raise ProviderError("El modelo contestó vacío" + (f" ({why})" if why not in ("", "stop") else "")
                                        + ". Vuelve a enviar el mensaje o elige otro modelo.")
                if self._messages[-1] != {"role": "user", "content": NUDGE}:
                    self._messages.append({"role": "user", "content": NUDGE})
                continue
            empty = 0
            self._messages.append(message)
            if message.get("content"):
                yield {"type": "text", "text": message["content"]}
            calls = message.get("tool_calls") or []
            if not calls:
                break
            pictures: list[dict] = []
            for call in calls:
                fn = call.get("function", {})
                name = fn.get("name", "")
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = None
                yield {"type": "tool_call", "name": name, "input": args}
                spec = self._specs.get(name)
                if spec is None:
                    ok, text, images = False, '{"error": "UNKNOWN_TOOL"}', []
                elif args is None:
                    ok, text, images = False, '{"error": "INVALID_JSON"}', []
                else:
                    ok, text, images = run_tool(spec, args, self._executor)
                yield {"type": "tool_result", "name": name, "ok": ok}
                self._messages.append({"role": "tool", "tool_call_id": call.get("id"),
                                       "content": text})
                pictures += images
            if pictures:  # el papel «tool» solo admite texto
                self._messages.append({"role": "user", "content": [
                    {"type": "text", "text": "Imagen que devolvió la herramienta:"},
                    *({"type": "image_url", "image_url": {
                        "url": f"data:{i['media_type']};base64,{i['data']}"}} for i in pictures)]})
            yield {"type": "round"}      # todo lo hecho ya está en el historial: aquí se puede interrumpir
        else:
            yield {"type": "notice", "text": "Paré tras demasiados pasos seguidos."}
        yield {"type": "done"}
