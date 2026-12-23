"""Adaptadores para agentes oficiales de línea de comandos.

Es la única forma permitida de usar una suscripción (Claude Pro/Max/Ultra o
Google Antigravity) desde una app de terceros: la persona inicia sesión en el
CLI oficial sin modificar, y la extensión solo le pasa mensajes. La extensión
nunca ve, copia ni guarda los tokens de esas cuentas.

Las herramientas de KiCad le llegan como servidor MCP local (ver mcp_server.py).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Iterator

from .base import Event, ProviderError, Session, ToolExecutor, ToolSpec
from .mcp_server import SERVER_NAME, McpServer

WEB = "WebSearch,WebFetch"
PREFIX = f"mcp__{SERVER_NAME}__"


def find_claude(home: Path | None = None) -> str | None:
    """El CLI oficial: en el PATH, en su carpeta normal o dentro de la extensión de VS Code."""
    found = shutil.which("claude")
    if found:
        return found
    home = home or Path.home()
    exe = "claude.exe" if os.name == "nt" else "claude"
    direct = home / ".local" / "bin" / exe
    if direct.is_file():
        return str(direct)
    bundled = [p for folder in (".vscode", ".vscode-insiders", ".cursor") for p in
               (home / folder / "extensions").glob(
                   f"anthropic.claude-code-*/resources/native-binary/{exe}")]

    def version(p: Path):
        m = re.search(r"claude-code-(\d+)\.(\d+)\.(\d+)", str(p))
        return tuple(map(int, m.groups())) if m else (0, 0, 0)
    return str(max(bundled, key=version)) if bundled else None


class ClaudeCodeSession(Session):
    def __init__(self, system_prompt: str, tools: list[ToolSpec], executor: ToolExecutor,
                 model: str | None = None, binary: str | None = None,
                 runner=subprocess.Popen) -> None:
        self._binary = binary or find_claude()
        if not self._binary:
            raise ProviderError(
                "No encontré Claude Code. Instálalo y ejecuta `claude` una vez para "
                "iniciar sesión con tu cuenta de Claude."
            )
        self._model = model
        self._runner = runner
        self._mcp = McpServer(tools, executor)
        # Carpeta propia: así no se mezclan las instrucciones de otro proyecto.
        self._dir = tempfile.TemporaryDirectory(prefix="kicad-ai-", ignore_cleanup_errors=True)
        folder = Path(self._dir.name)
        self._prompt_file = folder / "sistema.md"
        self._prompt_file.write_text(system_prompt, encoding="utf-8")
        self._mcp_file = folder / "mcp.json"
        # La clave viaja por el entorno del proceso; el archivo solo la nombra.
        self._mcp_file.write_text(json.dumps({"mcpServers": {SERVER_NAME: {
            "type": "http", "url": self._mcp.url,
            "headers": {"Authorization": "Bearer ${KICAD_AI_MCP_TOKEN}"}}}}), encoding="utf-8")
        self.reset()

    def reset(self) -> None:
        self._session_id = str(uuid.uuid4())
        self._started = False

    def close(self) -> None:
        self._mcp.close()
        self._dir.cleanup()

    def _command(self) -> list[str]:
        """El mensaje va por la entrada estándar: en Windows la línea de comandos es corta."""
        cmd = [self._binary, "-p", "--output-format", "stream-json", "--verbose",
               "--append-system-prompt-file", str(self._prompt_file),
               "--tools", WEB, "--strict-mcp-config", "--mcp-config", str(self._mcp_file),
               "--allowedTools", f"mcp__{SERVER_NAME},{WEB}", "--permission-mode", "dontAsk"]
        if self._model:
            cmd += ["--model", self._model]
        return cmd + ["--resume" if self._started else "--session-id", self._session_id]

    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items()
               if k != "CLAUDECODE" and not k.startswith("CLAUDE_CODE_")}
        env.update(KICAD_AI_MCP_TOKEN=self._mcp.token,
                   ENABLE_TOOL_SEARCH="false",          # todas las herramientas a la vista
                   MCP_TOOL_TIMEOUT="900000",           # rutear y simular tardan minutos
                   MAX_MCP_OUTPUT_TOKENS="60000")
        return env

    def send(self, user_text: str) -> Iterator[Event]:
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        names: dict[str, str] = {}
        failed = False
        with tempfile.TemporaryFile() as errors:
            proc = self._runner(self._command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=errors, encoding="utf-8", errors="replace",
                                cwd=self._dir.name, env=self._env(), **flags)
            try:
                try:
                    proc.stdin.write(user_text)
                    proc.stdin.close()
                except OSError:          # terminó antes de leer: el motivo está en errors
                    pass
                for line in proc.stdout:
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(item, dict):
                        continue
                    if item.get("type") == "result" and item.get("is_error"):
                        failed = True
                    yield from self._events(item, names)
                code = proc.wait()
            finally:
                if proc.poll() is None:  # la persona cerró el chat a mitad
                    proc.kill()
            if code and not failed:
                errors.seek(0)
                detail = errors.read().decode("utf-8", "replace").strip()[:300]
                yield {"type": "error", "text": f"Claude Code terminó con código {code}. {detail}"}
        yield {"type": "done"}

    def _events(self, item: dict, names: dict[str, str]) -> Iterator[Event]:
        kind = item.get("type")
        if kind == "system" and item.get("subtype") == "init":
            self._started = True
            for server in item.get("mcp_servers") or []:
                if server.get("name") == SERVER_NAME and server.get("status") == "failed":
                    yield {"type": "notice", "text": "Claude Code no pudo conectar con las "
                                                     "herramientas de KiCad."}
        elif kind == "result" and item.get("is_error"):
            yield {"type": "error", "text": str(item.get("result") or "Claude Code falló")}
        elif kind in ("assistant", "user"):
            content = (item.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "text" and kind == "assistant":
                    yield {"type": "text", "text": block.get("text", "")}
                elif block.get("type") == "tool_use":
                    name = str(block.get("name", "")).removeprefix(PREFIX)
                    names[block.get("id", "")] = name
                    yield {"type": "tool_call", "name": name, "input": block.get("input")}
                elif block.get("type") == "tool_result":
                    yield {"type": "tool_result", "ok": not block.get("is_error"),
                           "name": names.get(block.get("tool_use_id", ""), "")}
