"""Preparación para fabricar: reglas y tolerancias de cada fábrica, BOM y CPL,
gerbers, stock y sustitutos.

- profile: carga el perfil de una fábrica (fabs/<id>.json) y saca las reglas
  y tolerancias que valen para la placa (capas, cobre, stackup).
- drc_rules: escribe esas reglas como reglas propias de KiCad (.kicad_dru).
- impedance: impedancia y retardo de una pista con el stackup real de la
  fábrica, con su peor caso según las tolerancias que ella publica.
- pcbfile: lee las huellas del .kicad_pcb guardado (sin KiCad abierto).
- assembly: BOM y CPL con el formato de la fábrica.
- gerbers: gerbers y taladros con kicad-cli de KiCad 10.
- stock: stock y precio en fuentes gratuitas.
- substitutes: sustitutos equivalentes; el usuario aprueba antes de aplicar.
- project: archivo <placa>.kicad_fab con la fábrica elegida y los cambios aprobados.

Para añadir otra fábrica basta con otro archivo en fabs/ con la misma forma.
"""

from .profile import FabOptions, FabProfile, available_fabs, load_fab

__all__ = ["FabOptions", "FabProfile", "available_fabs", "load_fab"]
