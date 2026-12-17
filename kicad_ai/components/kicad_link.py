"""Vincula un modelo con un símbolo que ya existe en KiCad 10.

No crea bibliotecas de símbolos ni footprints. Solo calcula los campos de
simulación que KiCad 10 lee del símbolo colocado en el esquemático:

- Sim.Device / Sim.Type: tipo de modelo interno de ngspice (NMOS + VDMOS,
  NPN + GUMMELPOON, D...). Con estos, los parámetros van en Sim.Params y no
  hace falta ningún archivo.
- Sim.Pins: número de pin del símbolo = pin del modelo ("1=D 2=G 3=S",
  "1=K 2=A"), como en las bibliotecas de KiCad.
- Sim.Library / Sim.Name: solo para subcircuitos (opamp, LDO). El archivo es
  un archivo de modelos SPICE en la carpeta del proyecto, no una biblioteca
  de KiCad.
"""

from __future__ import annotations

from pathlib import Path

from .families import fmt, get_family
from .record import ComponentRecord

MODELS_FILE = "kicad-ai-models.lib"


def sim_pins(pin_map: dict[str, str]) -> str:
    def key(n: str):
        return (0, int(n)) if n.isdigit() else (1, n)
    return " ".join(f"{num}={pin_map[num]}" for num in sorted(pin_map, key=key))


def sim_params(params: dict) -> str:
    """Parámetros en el formato de Sim.Params ("vto=1.5 kp=0.68").

    La polaridad (pchan) la da Sim.Device = PMOS, así que no se repite aquí.
    """
    return " ".join(f"{k}={fmt(v)}" for k, v in params.items() if not isinstance(v, bool))


def sim_fields(record: ComponentRecord, symbol_pin_map: dict[str, str] | None = None,
               models_file: str = MODELS_FILE) -> dict[str, str]:
    fam = get_family(record.family)
    pin_map = symbol_pin_map or record.kicad["pin_map"]
    fields = {"Sim.Device": fam.sim_device, "Sim.Pins": sim_pins(pin_map)}
    if fam.kind == "model":
        if fam.sim_type:
            fields["Sim.Type"] = fam.sim_type
        fields["Sim.Params"] = sim_params(record.model["params"])
    else:
        fields["Sim.Library"] = models_file
        fields["Sim.Name"] = record.model["name"]
    return fields


def write_project_models(project_dir: str | Path, records: list[ComponentRecord],
                         models_file: str = MODELS_FILE) -> Path | None:
    """Escribe los subcircuitos usados en el proyecto en un solo archivo de
    modelos SPICE. Devuelve None si ningún componente lo necesita."""
    fam_text = []
    for rec in records:
        fam = get_family(rec.family)
        if fam.kind == "subckt":
            fam_text.append(f"* {rec.manufacturer} {rec.mpn} ({rec.id} v{rec.version})\n"
                            + fam.spice_text(rec.model["name"], rec.model["params"]))
    if not fam_text:
        return None
    path = Path(project_dir) / models_file
    header = ("* Modelos de simulación generados por KiCad AI a partir de datasheets.\n"
              "* Se regenera solo; no lo edites a mano.\n")
    path.write_text(header + "\n".join(fam_text), encoding="utf-8")
    return path
