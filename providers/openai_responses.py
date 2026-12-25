"""Adaptador para la API Responses de OpenAI, con clave de API o con el plan de ChatGPT.

Los modelos nuevos de OpenAI solo aceptan herramientas por esta API, no por Chat Completions.
Con el plan de ChatGPT valen las reglas de
https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations :
sin guardar en el servidor, en directo y con las funciones agrupadas en un «namespace».
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Callable, Iterator

from .base import (Event, HttpError, LoginRequired, ProviderError, Session, ToolExecutor, ToolSpec,
                   explain, run_tool, unreachable)
from .chatgpt_login import AGAIN, USAGE_URL

API = "https://api.openai.com/v1"
MAX_STEPS = 80
NAMESPACE = "kicad"
PLAN_ERRORS = {
    "subscription_sharing_usage_limit_exceeded":
        f"Llegaste al límite de uso de tu plan de ChatGPT o de esta app. Míralo en {USAGE_URL}",
    "subscription_sharing_user_not_eligible":
        "Tu cuenta de ChatGPT no permite usar el plan en otras apps. Usa una clave de API.",
    "subscription_sharing_usage_unavailable":
        "ChatGPT no pudo comprobar tu uso ahora mismo. Prueba en unos minutos.",
    "subscription_sharing_user_unavailable":
        "ChatGPT no responde ahora mismo. Prueba en unos minutos.",
}


def _open(url: str, key: str, payload: dict | None = None):
    headers = {"Authorization": f"Bearer {key}", "User-Agent": "kicad-ai"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    try:
        return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers),
                                      timeout=300)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        try:
            error = json.loads(body).get("error")
        except (ValueError, AttributeError):
            error = None
        code = str(error.get("code") or "") if isinstance(error, dict) else ""
        raise HttpError(exc.code, code, PLAN_ERRORS.get(code)
                        or explain("OpenAI", exc.code, body)) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise unreachable("OpenAI", getattr(exc, "reason", exc)) from exc


def stream(url: str, key: str, payload: dict) -> Iterator[dict]:
    """Los eventos de una respuesta en directo (SSE)."""
    with _open(url, key, payload) as resp:
        lines: list[str] = []
        try:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if line.startswith("data:"):
                    lines.append(line[5:].lstrip())
                elif not line and lines:
                    text, lines = "\n".join(lines), []
                    if text != "[DONE]":
                        yield json.loads(text)
        except OSError as exc:
            raise ProviderError(f"Se cortó la conexión con OpenAI: {exc}") from exc


def plan_models(token: str) -> list[str]:
    """Los modelos que el plan de ChatGPT de la persona puede usar, en el orden de OpenAI."""
    with _open(API + "/models", token) as resp:
        data = json.loads(resp.read())
    return [m["slug"] for m in data.get("models", []) if m.get("visibility") == "list"]


class OpenAIResponsesSession(Session):
    def __init__(self, system_prompt: str, tools: list[ToolSpec], executor: ToolExecutor,
                 model: str, credential: Callable[[str | None], str], plan: bool = False,
                 transport=stream) -> None:
        if not model:
            raise ProviderError("Elige un modelo de ChatGPT.")
        self._system, self._model, self._executor = system_prompt, model, executor
        self._credential, self._transport = credential, transport
        self._specs = {t.name: t for t in tools}
        self._plan = plan
        self._input: list[dict] = []
        functions = [{"type": "function", "name": t.name, "description": t.description,
                      "parameters": t.input_schema, "strict": False} for t in tools]
        if plan and functions:
            functions = [{"type": "namespace", "name": NAMESPACE, "tools": functions,
                          "description": "Lee, revisa y modifica el proyecto abierto en KiCad."}]
        self._tools = functions + [{"type": "web_search"}]

    def reset(self) -> None:
        self._input = []

    def _mend(self) -> None:
        self._input = list(self._input)

    def send(self, user_text: str) -> Iterator[Event]:
        self._input.append({"role": "user", "content": user_text})
        for _ in range(MAX_STEPS):
            items = yield from self._answer()
            calls = [i for i in items if i.get("type") == "function_call"]
            results: list[dict] = []
            for call in calls:
                name = call.get("name", "")
                try:
                    args = json.loads(call.get("arguments") or "{}")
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
                output = text if not images else [
                    {"type": "input_text", "text": text},
                    *({"type": "input_image",
                       "image_url": f"data:{i['media_type']};base64,{i['data']}"} for i in images)]
                results.append({"type": "function_call_output", "call_id": call.get("call_id"),
                                "output": output})
            # Todo junto: una llamada sin su resultado haría rechazar el resto de la conversación.
            self._input += items + results
            if not calls:
                break
            yield {"type": "round"}      # todo lo hecho ya está en el historial: aquí se puede interrumpir
        else:
            yield {"type": "notice", "text": "Paré tras demasiados pasos seguidos."}
        yield {"type": "done"}

    def _answer(self):
        """Una respuesta entera. Si el permiso caducó, lo renueva y repite una vez."""
        key = self._credential(None)
        try:
            return (yield from self._read(key))
        except HttpError as exc:
            if self._plan and exc.status == 401:
                try:
                    return (yield from self._read(self._credential(key)))
                except HttpError as again:
                    if again.status == 401:
                        raise LoginRequired(AGAIN) from again
                    raise
            web = {"type": "web_search"}
            if exc.code == "subscription_sharing_unsupported_capability" and web in self._tools:
                self._tools.remove(web)     # el modelo o la cuenta no dejan buscar en internet
                yield {"type": "notice", "text": "Este modelo no puede buscar en internet con tu plan."}
                return (yield from self._read(self._credential(None)))
            raise

    def _read(self, key: str):
        payload = {"model": self._model, "instructions": self._system, "input": self._input,
                   "tools": self._tools, "store": False, "stream": True}
        items: list[dict] = []
        for event in self._transport(API + "/responses", key, payload):
            kind = event.get("type")
            if kind == "response.output_text.delta":
                yield {"type": "text", "text": event.get("delta", "")}
            elif kind == "response.output_item.added":
                if (event.get("item") or {}).get("type") == "web_search_call":
                    yield {"type": "notice", "text": "Busco en internet…"}
            elif kind == "response.output_item.done":
                items.append(event["item"])
            elif kind == "response.completed":
                return items
            elif kind == "response.incomplete":
                yield {"type": "notice", "text": "La respuesta llegó a su límite y quedó a medias."}
                text = "".join(part.get("text", "") for i in items if i.get("type") == "message"
                               for part in i.get("content") or [])
                return [{"role": "assistant", "content": text}] if text else []
            elif kind in ("response.failed", "error"):
                error = (event.get("response") or event).get("error") or event
                code = str(error.get("code") or "")
                raise ProviderError(PLAN_ERRORS.get(code) or "OpenAI no terminó la respuesta: "
                                    f"{error.get('message') or code or 'sin motivo'}")
        raise ProviderError("La respuesta de OpenAI se cortó antes de terminar. Prueba otra vez.")
