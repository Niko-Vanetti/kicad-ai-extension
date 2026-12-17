"""Componentes simulados a partir de datasheets.

La IA lee el datasheet y entrega valores con su página de origen. Todo lo
matemático (ajuste de parámetros SPICE y comprobación) lo hace este paquete
en Python y ngspice, así el resultado es repetible y revisable por la
comunidad. Nada aquí importa KiCad ni proveedores de IA.
"""

from .families import FAMILIES, get_family
from .record import ComponentRecord, make_model_name, part_id
from .builder import build_component, derive_component
from .library import LocalLibrary
from .runner import NgspiceCLI, find_runner

__all__ = [
    "FAMILIES", "get_family", "ComponentRecord", "make_model_name", "part_id",
    "build_component", "derive_component", "LocalLibrary", "NgspiceCLI", "find_runner",
]
