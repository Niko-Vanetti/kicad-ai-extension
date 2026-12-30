# KiCad AI - asistente de diseño electrónico para KiCad
# SPDX-License-Identifier: GPL-3.0-or-later
"""Varias cuentas del mismo proveedor: «gemini#2» es Gemini con otra clave."""
import re
from pathlib import Path

import pytest

from providers import ProviderError, get_catalog
from providers.registry import create_session, get_entry

LOGOS = Path(__file__).parents[1] / "kicad" / "ai_dock" / "ai_provider_logos.h"


def test_another_account_is_the_same_provider(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert get_entry("gemini#2") is get_entry("gemini")
    with pytest.raises(ProviderError, match="clave"):
        create_session("gemini#2", "", [], lambda *a: None)
    with pytest.raises(ProviderError):
        get_entry("nadie#2")


def test_every_provider_has_a_logo():
    have = set(re.findall(r'\{ "(\w+)",', LOGOS.read_text(encoding="utf-8")))
    assert {p["id"] for p in get_catalog()} - {"chatgpt"} <= have
