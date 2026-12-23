"""Catálogo de proveedores y fábrica de sesiones."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from .base import ProviderError, Session, ToolExecutor, ToolSpec

CATALOG_PATH = Path(__file__).with_name("catalog.json")


@lru_cache(maxsize=1)
def _load() -> tuple[dict, ...]:
    data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    return tuple(data["providers"])


def get_catalog() -> list[dict]:
    """Lista para la galería del chat, con si hay clave en el entorno."""
    items = []
    for entry in _load():
        item = dict(entry)
        env_key = entry.get("env_key")
        item["has_env_key"] = bool(env_key and os.environ.get(env_key))
        items.append(item)
    return items


def get_entry(provider_id: str) -> dict:
    for entry in _load():
        if entry["id"] == provider_id:
            return entry
    raise ProviderError(f"Proveedor desconocido: {provider_id}")


def create_session(provider_id: str, system_prompt: str, tools: list[ToolSpec],
                   executor: ToolExecutor, api_key: str | None = None,
                   model: str | None = None, **options) -> Session:
    entry = get_entry(provider_id)
    if entry.get("status") == "planned":
        raise ProviderError(f"{entry['name']} todavía no está disponible en esta versión.")
    key = api_key or (os.environ.get(entry["env_key"]) if entry.get("env_key") else None)
    kind = entry["kind"]

    if kind == "anthropic":
        from .anthropic_api import AnthropicSession
        return AnthropicSession(system_prompt, tools, executor, api_key=key,
                                model=model or entry.get("default_model"), **options)
    if kind == "openai_compat":
        from .openai_compat import OpenAICompatSession
        if entry.get("auth") == "api_key" and not key:
            raise ProviderError(f"Falta la clave de API de {entry['name']}.")
        return OpenAICompatSession(system_prompt, tools, executor, base_url=entry["base_url"],
                                   model=model or entry.get("default_model", ""),
                                   api_key=key, **options)
    if kind == "claude_code_cli":
        from .cli_agents import ClaudeCodeSession
        return ClaudeCodeSession(system_prompt, tools, executor, model=model, **options)
    if kind == "antigravity_cli":
        from .cli_agents import AntigravitySession
        return AntigravitySession(system_prompt, tools, executor, model=model, **options)
    raise ProviderError(f"Tipo de proveedor no soportado: {kind}")


def list_models(provider_id: str, api_key: str | None = None) -> list[str]:
    entry = get_entry(provider_id)
    if entry["kind"] == "antigravity_cli":
        from .cli_agents import antigravity_models
        return antigravity_models()
    if entry["kind"] == "claude_code_cli":
        return ["haiku", "opus", "sonnet"]      # el programa usa la versión más nueva de cada uno
    if entry["kind"] != "openai_compat":
        return [entry["default_model"]] if entry.get("default_model") else []
    from .openai_compat import list_models as _list
    key = api_key or (os.environ.get(entry["env_key"]) if entry.get("env_key") else None)
    url = entry.get("models_url") or entry["base_url"].rstrip("/") + "/models"
    return _list(url, key)
