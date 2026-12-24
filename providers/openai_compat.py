"""Adaptador para cualquier API compatible con OpenAI Chat Completions
(OpenCode, OpenRouter, Groq, DeepSeek, Mistral, Ollama, LM Studio...).

Solo usa la biblioteca estándar. La clave llega por variable de entorno o
desde la ventana del chat, y se queda en memoria: no se escribe en disco.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterator

from .base import (STOPPED, Event, HttpError, ProviderError, Session, ToolExecutor, ToolSpec, explain,
                   run_tool)

MAX_STEPS = 40
NAMES = {"generativelanguage.googleapis.com": "Gemini", "api.openai.com": "OpenAI"}


def _request(url: str, api_key: str | None, payload: dict | None = None, timeout: int = 300) -> dict:
    headers = {"Content-Type": "application/json", "User-Agent": "kicad-ai"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        host = urllib.parse.urlparse(url).hostname or "El proveedor"
        name = NAMES.get(host, host)
        raise HttpError(exc.code, "", explain(name, exc.code, body)) from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"No pude conectar con {url}: {exc.reason}") from exc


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

    def send(self, user_text: str) -> Iterator[Event]:
        self._messages.append({"role": "user", "content": user_text})
        for _ in range(MAX_STEPS):
            payload = {"model": self._model, "messages": self._messages}
            if self._tools:
                payload["tools"] = self._tools
            try:
                data = self._transport(self._url, self._key, payload)
            except ProviderError:
                # Un modelo sin visión rechaza la petición entera: se sigue sin las imágenes.
                if not self._drop_images():
                    raise
                yield {"type": "notice", "text": "Este modelo no acepta imágenes; sigo con el "
                                                 "texto del datasheet."}
                data = self._transport(self._url, self._key, payload)
            choice = (data.get("choices") or [{}])[0]
            message = choice.get("message") or {}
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
        else:
            yield {"type": "notice", "text": "Paré tras demasiados pasos seguidos."}
        yield {"type": "done"}
