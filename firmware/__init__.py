"""Gestor de firmware para la familia ESP32.

Compila con las herramientas oficiales de Espressif (ESP-IDF, o Arduino-ESP32
con arduino-cli), arma la imagen de flash como si se subiera al chip, la
ejecuta en un emulador (Wokwi para ver pines, QEMU de Espressif para correr en
local) y entrega las señales de los pines por `pin_bridge` al simulador del
circuito.

Como `providers/`, este paquete no importa nada de KiCad.
"""

from .manager import FirmwareError, FirmwareManager
from .pin_bridge import PinBridge, PinEdge, PinProbe, PinSink, PinTrace
from .targets import Target, all_targets, get_target

__all__ = ["FirmwareError", "FirmwareManager", "PinBridge", "PinEdge", "PinProbe",
           "PinSink", "PinTrace", "Target", "all_targets", "get_target"]
