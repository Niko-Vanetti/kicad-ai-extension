"""Adaptador para cualquier API compatible con OpenAI Chat Completions
(OpenCode, OpenRouter, Groq, DeepSeek, Mistral, Ollama, LM Studio...).

Solo usa la biblioteca estándar. La clave llega por variable de entorno o
desde la ventana del chat, y se queda en memoria: no se escribe en disco.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Iterator

from .base import Event, ProviderError, Session, ToolExecutor, ToolSpec, run_tool

MAX_STEPS = 40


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
        body = exc.read().decode(errors="replace")[:500]
        raise ProviderError(f"El proveedor respondió {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"No pude conectar con {url}: {exc.reason}") from exc


def list_models(models_url: str, api_key: str | None) -> list[str]:
    data = _request(models_url, api_key)
    return sorted(m.get("id", "") for m in data.get("data", []) if m.get("id"))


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

    def send(self, user_text: str) -> Iterator[Event]:
        self._messages.append({"role": "user", "content": user_text})
        for _ in range(MAX_STEPS):
            payload = {"model": self._model, "messages": self._messages}
            if self._tools:
                payload["tools"] = self._tools
            data = self._transport(self._url, self._key, payload)
            choice = (data.get("choices") or [{}])[0]
            message = choice.get("message") or {}
            self._messages.append(message)
            if message.get("content"):
                yield {"type": "text", "text": message["content"]}
            calls = message.get("tool_calls") or []
            if not calls:
                break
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
                    ok, text = False, '{"error": "UNKNOWN_TOOL"}'
                elif args is None:
                    ok, text = False, '{"error": "INVALID_JSON"}'
                else:
                    ok, text = run_tool(spec, args, self._executor)
                yield {"type": "tool_result", "name": name, "ok": ok}
                self._messages.append({"role": "tool", "tool_call_id": call.get("id"),
                                       "content": text})
        else:
            yield {"type": "notice", "text": "Paré tras demasiados pasos seguidos."}
        yield {"type": "done"}
