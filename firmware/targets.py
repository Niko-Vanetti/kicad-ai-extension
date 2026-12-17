"""Catálogo de variantes ESP32: qué se compila y en qué emulador corre cada una."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).with_name("targets.json")


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    arch: str
    idf: str                      # "stable" | "preview"
    arduino_fqbn: str | None
    wokwi: dict[str, Any] | None  # {"status", "board"}
    qemu: dict[str, Any] | None   # {"status", "machine", "binary"}

    @property
    def can_simulate_pins(self) -> bool:
        return self.wokwi is not None

    @property
    def can_run_locally(self) -> bool:
        return self.qemu is not None

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "arch": self.arch,
            "esp_idf": self.idf,
            "arduino": bool(self.arduino_fqbn),
            "wokwi": self.wokwi["status"] if self.wokwi else "no",
            "qemu": self.qemu["status"] if self.qemu else "no",
        }


@lru_cache(maxsize=1)
def _raw() -> dict[str, Any]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def all_targets() -> list[Target]:
    return [
        Target(t["id"], t["name"], t["arch"], t["idf"], t.get("arduino"),
               t.get("wokwi"), t.get("qemu"))
        for t in _raw()["targets"]
    ]


def get_target(target_id: str) -> Target:
    key = target_id.strip().lower().replace("-", "").replace("_", "")
    for target in all_targets():
        if target.id == key:
            return target
    known = ", ".join(t.id for t in all_targets())
    raise KeyError(f"Variante desconocida: {target_id}. Conocidas: {known}")


def recommended_idf_version() -> str:
    return _raw()["idf_version"]


def wokwi_settings() -> dict[str, Any]:
    return dict(_raw()["wokwi"])
