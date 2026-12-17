"""Simulador del circuito de la extensión.

- engine: ngspice (la biblioteca compartida de KiCad o el programa).
- circuit: netlist SPICE exportado del esquemático, sin crear componentes.
- schematic: componentes, campos Sim.* y mapa de pines del esquemático.
- netprops: longitud y retardo por net como líneas de transmisión.
- instruments: multímetro, osciloscopio, analizador lógico, setup/hold.
- views: modos de vista al estilo de Circuit Wizard.
- esd: descargas electrostáticas y dónde poner el diodo TVS.
- firmware_link: pines del microcontrolador emulado.
- session: estado compartido por el chat y la ventana.
- bench: banco de simulación <proyecto>.sim.json, que se desempaca a ngspice.
"""

from .engine import SimResult, SimulationError, simulate
from .session import DEMOS, SimSession

__all__ = ["DEMOS", "SimResult", "SimSession", "SimulationError", "simulate"]
