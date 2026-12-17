"""Adaptadores para agentes oficiales de línea de comandos.

Es la única forma permitida de usar una suscripción (Claude Pro/Max/Ultra o
Google Antigravity) desde una app de terceros: la persona inicia sesión en el
CLI oficial sin modificar, y la extensión solo le pasa mensajes. La extensión
nunca ve, copia ni guarda los tokens de esas cuentas.

En la fase 2 las herramientas de KiCad llegarán a estos CLIs como servidor MCP.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from typing import Iterator

from .base import Event, ProviderError, Session, ToolExecutor, ToolSpec


class ClaudeCodeSession(Session):
    def __init__(self, system_prompt: str, tools: list[ToolSpec], executor: ToolExecutor,
                 model: str | None = None, mcp_config: str | None = None,
                 binary: str | None = None, runner=subprocess.Popen) -> None:
        self._binary = binary or shutil.which("claude")
        if not self._binary:
            raise ProviderError(
                "No encontré Claude Code. Instálalo y ejecuta `claude` una vez para "
                "iniciar sesión con tu cuenta de Claude."
            )
        self._system = system_prompt
        self._model = model
        self._mcp_config = mcp_config
        self._runner = runner
        self._session_id = str(uuid.uuid4())
        self._started = False

    def reset(self) -> None:
        self._session_id = str(uuid.uuid4())
        self._started = False

    def _command(self, user_text: str) -> list[str]:
        cmd = [self._binary, "-p", user_text, "--output-format", "stream-json", "--verbose",
               "--append-system-prompt", self._system,
               "--tools", "WebSearch,WebFetch", "--strict-mcp-config"]
        if self._mcp_config:
            cmd += ["--mcp-config", self._mcp_config]
        if self._model:
            cmd += ["--model", self._model]
        cmd += ["--resume", self._session_id] if self._started else ["--session-id", self._session_id]
        return cmd

    def send(self, user_text: str) -> Iterator[Event]:
        proc = self._runner(self._command(user_text), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
        self._started = True
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("type") == "assistant":
                for block in item.get("message", {}).get("content", []):
                    if block.get("type") == "text":
                        yield {"type": "text", "text": block.get("text", "")}
                    elif block.get("type") == "tool_use":
                        yield {"type": "tool_call", "name": block.get("name"),
                               "input": block.get("input")}
            elif item.get("type") == "result" and item.get("is_error"):
                yield {"type": "error", "text": str(item.get("result") or "Claude Code falló")}
        code = proc.wait()
        if code not in (0, None):
            err = proc.stderr.read() if proc.stderr else ""
            yield {"type": "error", "text": f"Claude Code terminó con código {code}. {err[:300]}"}
        yield {"type": "done"}
