"""Vincula un modelo con su símbolo de KiCad 10, sea de KiCad o creado por kicad_ai/parts.

Calcula los campos de simulación que KiCad 10 lee del símbolo colocado en el esquemático:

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

import re
from pathlib import Path

from .families import fmt, get_family
from .record import ComponentRecord

MODELS_FILE = "kicad-ai-models.lib"
_HEADER = ("* Modelos de simulación generados por KiCad AI a partir de datasheets.\n"
           "* Se regenera solo; no lo edites a mano.\n")


def sim_pins(pin_map: dict[str, str], chip: bool = False) -> str:
    if chip:                        # un nodo por pin del encapsulado: p_1, p_2...
        pin_map = {n: f"p_{n}" for n in pin_map}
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
    fields = {"Sim.Device": fam.sim_device, "Sim.Pins": sim_pins(pin_map, record.family == "chip")}
    if fam.kind == "model":
        if fam.sim_type:
            fields["Sim.Type"] = fam.sim_type
        fields["Sim.Params"] = sim_params(record.model["params"])
    else:
        fields["Sim.Library"] = models_file
        fields["Sim.Name"] = record.model["name"]
    return fields


def spice_of(rec: ComponentRecord) -> str:
    """El subcircuito de un registro, tal como lo conecta su símbolo."""
    if rec.family == "chip":
        from .chip import spice_text
        return spice_text(rec.model, rec.kicad["pin_map"])
    return get_family(rec.family).spice_text(rec.model["name"], rec.model["params"])


def _block(rec: ComponentRecord) -> str:
    return f"* {rec.manufacturer} {rec.mpn} ({rec.id} v{rec.version})\n" + spice_of(rec)


def update_model(folder: str | Path, rec: ComponentRecord) -> None:
    """Pone o cambia un subcircuito en el archivo del proyecto; los demás se quedan como están."""
    path = Path(folder) / MODELS_FILE
    if get_family(rec.family).kind != "subckt":
        return
    text = path.read_text(encoding="utf-8") if path.is_file() else _HEADER
    kept = [b for b in re.split(r"(?m)^(?=\* .*\([a-z]+/[a-z0-9-]+/[a-z0-9-]+ v[\d.]+\)$)", text)
            if f"({rec.id} v" not in b.split("\n", 1)[0]]
    new = "".join(kept).rstrip("\n") + "\n" + _block(rec)
    if new != text:
        path.write_text(new, encoding="utf-8")


def ensure_models(folder: str | Path, names: set[str], library) -> None:
    """Deja en la carpeta del proyecto los subcircuitos que usa su esquema y que aún no están."""
    path = Path(folder) / MODELS_FILE
    have = path.read_text(encoding="utf-8") if path.is_file() else ""
    if missing := {n for n in names if f".subckt {n} " not in have}:
        for rec in library.all():
            if rec.model["name"] in missing:
                update_model(folder, rec)


def write_project_models(project_dir: str | Path, records: list[ComponentRecord],
                         models_file: str = MODELS_FILE) -> Path | None:
    """Escribe los subcircuitos usados en el proyecto en un solo archivo de
    modelos SPICE. Devuelve None si ningún componente lo necesita."""
    fam_text = []
    for rec in records:
        fam = get_family(rec.family)
        if fam.kind == "subckt":
            fam_text.append(_block(rec))
    if not fam_text:
        return None
    path = Path(project_dir) / models_file
    path.write_text(_HEADER + "\n".join(fam_text), encoding="utf-8")
    return path
