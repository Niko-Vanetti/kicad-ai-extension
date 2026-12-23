"""Catálogo de variantes ESP32: pines, forma de programarlas y dónde corre cada una."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).with_name("targets.json")

# Niveles de simulación, de más a menos fiel.
LEVEL_QEMU_GPIO = "qemu_gpio"   # instrucción a instrucción, con pines (fork libre de lcgamboa)
LEVEL_QEMU = "qemu"             # instrucción a instrucción, solo consola (QEMU de Espressif)
LEVEL_HOST = "host"             # simulador propio: código fuente en la PC, con pines


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    arch: str
    idf: str                         # "stable" | "preview"
    arduino_fqbn: str | None
    gpio: dict[str, Any]             # valid_mask, output_mask, flash_pins
    program: dict[str, Any]          # uart0, download, usb_serial_jtag, usb_otg, jtag
    qemu: dict[str, Any] | None      # QEMU oficial: {"status", "machine", "binary"}
    qemu_gpio: dict[str, Any] | None  # fork con GPIO: {"machine", "lib", "gpio_count"}

    @property
    def valid_mask(self) -> int:
        return int(self.gpio["valid_mask"], 16)

    @property
    def output_mask(self) -> int:
        return int(self.gpio["output_mask"], 16)

    @property
    def gpio_count(self) -> int:
        return self.valid_mask.bit_length()

    @property
    def flash_pins(self) -> list[int]:
        return list(self.gpio.get("flash_pins") or [])

    @property
    def adc(self) -> dict | None:
        """{"bits", "adc1": [gpio por canal], "adc2": [...], "cali"} o None sin ADC."""
        return self.gpio.get("adc")

    @property
    def dac_pins(self) -> list[int]:
        """GPIO de cada canal del DAC, en orden (DAC_CHAN_0, DAC_CHAN_1)."""
        return list(self.gpio.get("dac") or [])

    @property
    def can_run_locally(self) -> bool:
        return self.qemu is not None

    def levels(self) -> list[str]:
        """Niveles de simulación posibles para esta variante, del más fiel al menos."""
        out = []
        if self.qemu_gpio:
            out.append(LEVEL_QEMU_GPIO)
        if self.qemu:
            out.append(LEVEL_QEMU)
        out.append(LEVEL_HOST)
        return out

    def program_paths(self) -> list[str]:
        paths = ["uart0"]
        if self.program.get("usb_serial_jtag"):
            paths.append("usb_serial_jtag")
        if self.program.get("usb_otg"):
            paths.append("usb_otg")
        if self.program.get("jtag"):
            paths.append("jtag")
        return paths

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "arch": self.arch,
            "esp_idf": self.idf,
            "arduino": bool(self.arduino_fqbn),
            "gpio": self.gpio_count,
            "simulation": self.levels(),
            "qemu": self.qemu["status"] if self.qemu else "no",
            "program_paths": self.program_paths(),
        }


@lru_cache(maxsize=1)
def _raw() -> dict[str, Any]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def all_targets() -> list[Target]:
    return [
        Target(t["id"], t["name"], t["arch"], t["idf"], t.get("arduino"),
               t["gpio"], t["program"], t.get("qemu"), t.get("qemu_gpio"))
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
