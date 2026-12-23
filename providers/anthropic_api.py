"""Adaptador para la API de Claude con el SDK oficial de Anthropic.

Credenciales: el cliente sin argumentos usa la sesión de `ant auth login`
(cuenta de Claude Console) o la variable ANTHROPIC_API_KEY. Nunca usa ni
guarda credenciales de claude.ai: Anthropic no lo permite a apps de terceros.
"""

from __future__ import annotations

from typing import Iterator

from .base import Event, ProviderError, Session, ToolExecutor, ToolSpec, run_tool

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
SERVER_TOOLS = [
    {"type": "web_search_20260318", "name": "web_search"},
    {"type": "web_fetch_20260318", "name": "web_fetch"},
]
MAX_STEPS = 40


class AnthropicSession(Session):
    def __init__(self, system_prompt: str, tools: list[ToolSpec], executor: ToolExecutor,
                 api_key: str | None = None, model: str | None = None,
                 client=None, effort: str = "high") -> None:
        if client is None:
            try:
                import anthropic
            except ImportError as exc:
                raise ProviderError("Falta el paquete 'anthropic' en el entorno del plugin.") from exc
            client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        self._client = client
        self._model = model or DEFAULT_MODEL
        self._system = system_prompt
        self._specs = {t.name: t for t in tools}
        self._executor = executor
        self._effort = effort
        self._messages: list[dict] = []
        self._tools = [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
                "eager_input_streaming": True,
            }
            for t in tools
        ] + SERVER_TOOLS

    def reset(self) -> None:
        self._messages = []

    def send(self, user_text: str) -> Iterator[Event]:
        self._messages.append({"role": "user", "content": user_text})
        for _ in range(MAX_STEPS):
            final = yield from self._stream_once()
            self._messages.append({"role": "assistant", "content": final.content})
            stop = final.stop_reason

            if stop == "pause_turn":  # una herramienta del servidor sigue trabajando
                continue
            if stop == "refusal":
                yield {"type": "error", "text": "El modelo rechazó esta petición."}
                break
            if stop == "max_tokens":
                yield {"type": "notice", "text": "La respuesta llegó al límite de longitud."}
                break
            if stop == "tool_use":
                results = []
                for block in final.content:
                    if getattr(block, "type", None) != "tool_use":
                        continue
                    spec = self._specs.get(block.name)
                    yield {"type": "tool_call", "name": block.name, "input": block.input}
                    if spec is None:
                        ok, text, images = False, '{"error": "UNKNOWN_TOOL"}', []
                    else:
                        ok, text, images = run_tool(spec, block.input, self._executor)
                    yield {"type": "tool_result", "name": block.name, "ok": ok}
                    content = text if not images else [
                        {"type": "text", "text": text},
                        *({"type": "image", "source": {"type": "base64", **i}} for i in images)]
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "content": content, "is_error": not ok})
                # todos los resultados van juntos en un solo mensaje del usuario
                self._messages.append({"role": "user", "content": results})
                continue
            break
        else:
            yield {"type": "notice", "text": "Paré tras demasiados pasos seguidos."}
        yield {"type": "done"}

    def _stream_once(self):
        with self._client.beta.messages.stream(
            model=self._model,
            max_tokens=64000,
            system=self._system,
            messages=self._messages,
            tools=self._tools,
            thinking={"type": "adaptive"},
            output_config={"effort": self._effort},
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            for event in stream:
                etype = getattr(event, "type", None)
                if etype == "content_block_start":
                    block = event.content_block
                    if getattr(block, "type", None) == "server_tool_use":
                        label = "Busco en internet" if block.name == "web_search" else "Leo una página"
                        yield {"type": "notice", "text": f"{label}…"}
                elif etype == "content_block_delta":
                    delta = event.delta
                    if getattr(delta, "type", None) == "text_delta":
                        yield {"type": "text", "text": delta.text}
            return stream.get_final_message()
