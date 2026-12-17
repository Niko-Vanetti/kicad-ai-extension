"""Gestor de firmware para la familia ESP32.

Compila con las herramientas oficiales de Espressif (ESP-IDF, o Arduino-ESP32
con arduino-cli), revisa en el esquema que el código se pueda subir como en la
placa real (USB-Serial/JTAG, UART0 con pines de arranque, USB OTG o JTAG), lo
ejecuta con herramientas libres y locales (QEMU con GPIO del fork de lcgamboa,
QEMU de Espressif o el simulador propio, que cubre todas las variantes) y
entrega las señales de los pines por `pin_bridge` al simulador del circuito.

Como `providers/`, este paquete no importa nada de KiCad.
"""

from .manager import FirmwareError, FirmwareManager
from .pin_bridge import PinBridge, PinEdge, PinProbe, PinPwm, PinSink, PinTrace
from .targets import Target, all_targets, get_target
from .pcb import PcbData, read_pcb
from .upload import UploadReport, check_upload, check_upload_nodes, check_upload_pcb

__all__ = ["FirmwareError", "FirmwareManager", "PinBridge", "PinEdge", "PinProbe", "PinPwm",
           "PcbData", "PinSink", "PinTrace", "Target", "UploadReport", "all_targets", "check_upload",
           "check_upload_nodes", "check_upload_pcb", "read_pcb",
           "get_target"]
