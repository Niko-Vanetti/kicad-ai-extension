"""Adaptadores para agentes oficiales de línea de comandos.

Es la única forma permitida de usar una suscripción (Claude Pro/Max/Ultra o
Google Antigravity) desde una app de terceros: la persona inicia sesión en el
CLI oficial sin modificar, y la extensión solo le pasa mensajes. La extensión
nunca ve, copia ni guarda los tokens de esas cuentas.

Google lo permite en sus términos de Antigravity (sección 6): usar el programa oficial sin
modificar, sin ventana o dentro de otra interfaz. Lo que prohíbe es sacar las credenciales.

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


def find_antigravity(home: Path | None = None) -> str | None:
    """El CLI oficial de Google Antigravity: en el PATH o donde lo deja su instalador."""
    found = shutil.which("agy")
    if found:
        return found
    exe = "agy.exe" if os.name == "nt" else "agy"
    home = home or Path.home()
    for folder in (home / ".gemini" / "bin", home / ".local" / "bin"):
        if (folder / exe).is_file():
            return str(folder / exe)
    return None


def _no_window() -> dict:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


class CliSession(Session):
    """Una conversación con un programa oficial: se abre en cada mensaje y se reanuda."""

    label = ""
    missing = ""

    def __init__(self, system_prompt: str, tools: list[ToolSpec], executor: ToolExecutor,
                 model: str | None = None, binary: str | None = None,
                 runner=subprocess.Popen) -> None:
        self._binary = binary or self._find()
        if not self._binary:
            raise ProviderError(self.missing)
        self._model = model
        self._runner = runner
        self._mcp = McpServer(tools, executor)
        # Carpeta propia: así no se mezclan las instrucciones de otro proyecto.
        self._dir = tempfile.TemporaryDirectory(prefix="kicad-ai-", ignore_cleanup_errors=True)
        self._prepare(Path(self._dir.name), system_prompt)
        self.reset()

    def close(self) -> None:
        self._mcp.close()
        self._dir.cleanup()

    def send(self, user_text: str) -> Iterator[Event]:
        names: dict = {}
        failed = False
        with tempfile.TemporaryFile() as errors:
            proc = self._runner(self._command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=errors, encoding="utf-8", errors="replace",
                                cwd=self._dir.name, env=self._env(), **_no_window())
            try:
                try:
                    proc.stdin.write(self._message(user_text))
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
                    for event in self._events(item, names):
                        failed = failed or event["type"] == "error"
                        yield event
                code = proc.wait()
            finally:
                if proc.poll() is None:  # la persona cerró el chat a mitad
                    proc.kill()
            if code and not failed:
                errors.seek(0)
                detail = errors.read().decode("utf-8", "replace").strip()[:300]
                yield {"type": "error", "text": f"{self.label} terminó con código {code}. {detail}"}
        yield {"type": "done"}

    def _message(self, user_text: str) -> str:
        return user_text


_LIMIT = re.compile(r"hit your .*limit|usage limit|rate.?limit|quota|resource.?exhausted", re.I)


def friendly_error(label: str, text: str) -> str:
    """El límite de uso del plan, en español y con qué hacer; lo demás queda como llega."""
    if not _LIMIT.search(text):
        return text
    when = re.search(r"resets?\s+(?:at\s+)?([^·|\n]+)", text, re.I)
    renews = f" Se renueva: {when.group(1).strip().rstrip('.')}." if when else ""
    return (f"Llegaste al límite de uso de tu plan de {label}.{renews} Mientras tanto puedes "
            "elegir otra IA en el botón del modelo, arriba del chat.")


class ClaudeCodeSession(CliSession):
    label = "Claude Code"
    missing = ("No encontré Claude Code. Instálalo y ejecuta `claude` una vez para "
               "iniciar sesión con tu cuenta de Claude.")

    def _find(self) -> str | None:
        return find_claude()

    def _prepare(self, folder: Path, system_prompt: str) -> None:
        self._prompt_file = folder / "sistema.md"
        self._prompt_file.write_text(system_prompt, encoding="utf-8")
        self._mcp_file = folder / "mcp.json"
        # La clave viaja por el entorno del proceso; el archivo solo la nombra.
        self._mcp_file.write_text(json.dumps({"mcpServers": {SERVER_NAME: {
            "type": "http", "url": self._mcp.url,
            "headers": {"Authorization": "Bearer ${KICAD_AI_MCP_TOKEN}"}}}}), encoding="utf-8")

    def reset(self) -> None:
        self._session_id = str(uuid.uuid4())
        self._started = False
        self._streamed = False

    def _command(self) -> list[str]:
        """El mensaje va por la entrada estándar: en Windows la línea de comandos es corta."""
        cmd = [self._binary, "-p", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages",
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

    def _events(self, item: dict, names: dict[str, str]) -> Iterator[Event]:
        kind = item.get("type")
        if kind == "system" and item.get("subtype") == "init":
            self._started = True
            for server in item.get("mcp_servers") or []:
                if server.get("name") == SERVER_NAME and server.get("status") == "failed":
                    yield {"type": "notice", "text": "Claude Code no pudo conectar con las "
                                                     "herramientas de KiCad."}
        elif kind == "stream_event":
            # El texto llega mientras se escribe; el mensaje completo de después se repite.
            event = item.get("event") or {}
            delta = event.get("delta") or {}
            if item.get("parent_tool_use_id"):
                return
            if event.get("type") == "message_start":
                self._streamed = False
            elif delta.get("type") == "text_delta" and delta.get("text"):
                self._streamed = True
                yield {"type": "text", "text": delta["text"]}
        elif kind == "result" and item.get("is_error"):
            yield {"type": "error", "text": friendly_error(
                self.label, str(item.get("result") or "Claude Code falló"))}
        elif kind in ("assistant", "user"):
            message = item.get("message") or {}
            # Los errores llegan también como un mensaje fabricado: ya los cuenta «result».
            if message.get("model") == "<synthetic>":
                return
            content = message.get("content")
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "text" and kind == "assistant":
                    if self._streamed:
                        continue
                    yield {"type": "text", "text": block.get("text", "")}
                elif block.get("type") == "tool_use":
                    name = str(block.get("name", "")).removeprefix(PREFIX)
                    names[block.get("id", "")] = name
                    yield {"type": "tool_call", "name": name, "input": block.get("input")}
                elif block.get("type") == "tool_result":
                    yield {"type": "tool_result", "ok": not block.get("is_error"),
                           "name": names.get(block.get("tool_use_id", ""), "")}


class AntigravitySession(CliSession):
    """El CLI oficial de Google Antigravity, con la sesión de Google que ya tiene abierta."""

    label = "Antigravity"
    missing = ("No encontré el programa de Google Antigravity (`agy`). Instálalo desde "
               "antigravity.google y ejecuta `agy login` una vez para iniciar sesión.")
    # Solo las herramientas de KiCad: ni comandos ni archivos de la PC.
    SETTINGS = {"permissions": {"allow": [f"mcp({SERVER_NAME}/*)"],
                                "deny": ["command(*)", "write_file(*)", "execute_url(*)"]}}

    def _find(self) -> str | None:
        return find_antigravity()

    def _prepare(self, folder: Path, system_prompt: str) -> None:
        (folder / "AGENTS.md").write_text(system_prompt, encoding="utf-8")
        (folder / ".agents").mkdir()
        # No sustituye variables en la configuración: la clave va en esta carpeta temporal,
        # solo sirve en esta PC y caduca al cerrar el chat.
        (folder / ".agents" / "mcp_config.json").write_text(json.dumps({"mcpServers": {
            SERVER_NAME: {"serverUrl": self._mcp.url, "timeoutSeconds": 900,
                          "headers": {"Authorization": f"Bearer {self._mcp.token}"}}}}),
            encoding="utf-8")

    def reset(self) -> None:
        self._conversation = ""

    def _command(self) -> list[str]:
        cmd = [self._binary, "--input-format", "stream-json", "--output-format", "stream-json",
               "--no-server", "--disable-slash-commands", "--settings", json.dumps(self.SETTINGS)]
        if self._model:
            cmd += ["--model", self._model]
        if self._conversation:
            cmd += ["--conversation", self._conversation]
        return cmd

    def _env(self) -> dict[str, str]:
        return dict(os.environ)

    def _message(self, user_text: str) -> str:
        return json.dumps({"event": "user", "message": {"content": user_text}},
                          ensure_ascii=False) + "\n"

    def _events(self, item: dict, names: dict) -> Iterator[Event]:
        if item.get("event") == "result":
            result = item.get("result") or {}
            if result.get("status") == "SUCCESS":
                self._conversation = result.get("conversation_id") or self._conversation
            else:
                yield {"type": "error", "text": friendly_error(self.label, str(
                    result.get("error") or "Antigravity no terminó la respuesta."))}
            return
        step = item.get("step_update") or {}
        if step.get("text_delta") and step.get("step_type") == "agent_response":
            yield {"type": "text", "text": step["text_delta"]}
        if step.get("step_type") != "tool":
            return
        info = step.get("tool_info") or {}
        params = info.get("parameters") or {}
        name = step.get("tool_name", "")
        if name == "call_mcp_tool":
            name, params = params.get("ToolName", name), params.get("Arguments")
        elif name in ("read_file", "view_file"):
            return      # lee la ficha de cada herramienta antes de usarla: no aporta nada
        index = step.get("step_index")
        if index not in names:
            names[index] = name
            yield {"type": "tool_call", "name": name, "input": params}
        if step.get("state") in ("DONE", "ERROR"):
            yield {"type": "tool_result", "ok": step["state"] == "DONE", "name": names[index]}


def antigravity_models(binary: str | None = None) -> list[str]:
    """Los modelos que ofrece la cuenta, tal como los llama el programa."""
    binary = binary or find_antigravity()
    if not binary:
        raise ProviderError(AntigravitySession.missing)
    try:
        out = subprocess.run([binary, "models"], capture_output=True, encoding="utf-8",
                             errors="replace", timeout=40, stdin=subprocess.DEVNULL,
                             **_no_window())
    except subprocess.TimeoutExpired as err:
        raise ProviderError("Antigravity tardó demasiado en dar sus modelos.") from err
    models = [line.split("\t")[0].strip() for line in out.stdout.splitlines() if "\t" in line]
    if not models:
        raise ProviderError("Antigravity no dio sus modelos. Ejecuta `agy login` e inténtalo "
                            "de nuevo.")
    return models
