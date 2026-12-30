"""Catálogo de proveedores y fábrica de sesiones."""

from __future__ import annotations

import json
import os
import re
import sys
import time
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
        item["has_env_key"] = bool(env_key and os.environ.get(env_key)) \
            or (entry["kind"] == "anthropic" and _console_login())
        if entry.get("auth") == "chatgpt_login":
            from .chatgpt_login import signed_in
            item["signed_in"] = signed_in()
        items.append(item)
    return items


def _console_login() -> bool:
    """Si hay una sesión de Claude Console hecha con `ant auth login`: el SDK la usa solo."""
    folder = os.environ.get("ANTHROPIC_CONFIG_DIR") or (
        Path(os.environ.get("APPDATA", "")) / "Anthropic" if sys.platform == "win32"
        else Path.home() / ".config" / "anthropic")
    return any((Path(folder) / "credentials").glob("*.json"))


def get_entry(provider_id: str) -> dict:
    provider_id = provider_id.partition("#")[0]     # «gemini#2» es otra cuenta de Gemini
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
    if kind == "openai_responses":
        from .openai_responses import OpenAIResponsesSession
        plan = entry.get("auth") == "chatgpt_login"
        if plan:
            from .chatgpt_login import access_token
            access_token()                  # si hay que entrar, se sabe antes de escribir
            credential = access_token
        elif not key:
            raise ProviderError(f"Falta la clave de API de {entry['name']}.")
        else:
            def credential(rejected=None):
                return key
        return OpenAIResponsesSession(system_prompt, tools, executor,
                                      model=model or entry.get("default_model", ""),
                                      credential=credential, plan=plan, **options)
    raise ProviderError(f"Tipo de proveedor no soportado: {kind}")


RETIRED_DAYS = 7                            # después se vuelve a ofrecer, por si la cuenta cambió


def _retired_path() -> Path:
    return Path(os.environ.get("KICAD_AI_HOME") or Path.home() / ".kicad-ai") / "modelos_retirados.json"


def _retired() -> dict[str, float]:
    try:
        data = json.loads(_retired_path().read_text(encoding="utf-8"))
        return {k: v for k, v in data.items() if 0 <= time.time() - v < RETIRED_DAYS * 86400}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def retire(provider_id: str, model: str) -> None:
    """Un modelo que la API ofrece en su lista y luego niega con un 404: no se enseña más."""
    path = _retired_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**_retired(), f"{provider_id}/{model}": time.time()}), encoding="utf-8")
    except OSError:
        pass                                # solo es comodidad: sin disco, se sigue igual


def list_models(provider_id: str, api_key: str | None = None) -> list[str]:
    gone = _retired()
    return [m for m in _all_models(provider_id, api_key) if f"{provider_id}/{m}" not in gone]


def _all_models(provider_id: str, api_key: str | None) -> list[str]:
    entry = get_entry(provider_id)
    key = api_key or (os.environ.get(entry["env_key"]) if entry.get("env_key") else None)
    if entry["kind"] == "anthropic":
        from .anthropic_api import list_models as claude_models
        return claude_models(key)
    if entry.get("auth") == "chatgpt_login":
        from .chatgpt_login import access_token
        from .openai_responses import plan_models
        return plan_models(access_token())
    from .openai_compat import list_models as _list
    url = entry.get("models_url") or entry["base_url"].rstrip("/") + "/models"
    names = _list(url, key)
    if "models_match" not in entry:
        return names
    # Solo los que sirven para el chat, y primero los más nuevos.
    return sorted((n for n in names if re.fullmatch(entry["models_match"], n)), reverse=True)
