"""Del datasheet al componente simulado: ajuste, afinado con ngspice y
comprobación contra los valores del datasheet."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from .families import Check, Family, get_family
from .record import ComponentRecord, make_model_name
from .runner import SpiceError, SpiceRunner

# Qué parámetro mueve cada comprobación al afinar con el simulador.
# "add": el valor simulado crece 1 a 1 con el parámetro (rd en Rds(on), cgs en Ciss).
# "mul": se corrige en proporción (capacidades, corrientes de saturación).
_TUNING: dict[str, list[tuple[str, str, str]]] = {
    "nmos": [("rds_on", "rd", "add"), ("crss", "cgdmin", "mul"), ("ciss", "cgs", "add"),
             ("coss", "cjo", "mul"), ("vsd", "is", "exp")],
    "pmos": [("rds_on", "rd", "add"), ("crss", "cgdmin", "mul"), ("ciss", "cgs", "add"),
             ("coss", "cjo", "mul"), ("vsd", "is", "exp")],
    "npn": [("hfe", "bf", "mul"), ("vbe_on", "is", "exp")],
    "pnp": [("hfe", "bf", "mul"), ("vbe_on", "is", "exp")],
}

_LINKED = {"cgdmin": "cgdmax"}  # al escalar cgdmin, cgdmax se escala igual


def _dut(fam: Family, params: dict) -> str:
    return fam.spice_text("KAI_DUT", params)


def run_check(runner: SpiceRunner, check: Check) -> float:
    raw = runner.run(check.netlist)
    if "value" not in raw:
        raise SpiceError(f"la comprobación {check.name} no midió nada")
    return check.transform(raw["value"])


def refine(fam: Family, params: dict, values: dict, runner: SpiceRunner,
           rounds: int = 2, max_iter: int = 8) -> tuple[dict, list[str]]:
    """Afina los parámetros con el simulador hasta que cada comprobación
    quede dentro de un cuarto de su tolerancia."""
    params = dict(params)
    log: list[str] = []
    plan = _TUNING.get(fam.id, [])
    for _ in range(rounds):
        for check_name, pname, mode in plan:
            if pname not in params:
                continue
            for _it in range(max_iter):
                checks = {c.name: c for c in fam.checks(_dut(fam, params), params, values)}
                chk = checks.get(check_name)
                if chk is None:
                    break
                try:
                    sim = run_check(runner, chk)
                except SpiceError as exc:
                    log.append(f"{check_name}: no se pudo afinar ({exc})")
                    break
                err = (sim - chk.target) / chk.target
                if abs(err) <= chk.tolerance / 4:
                    break
                old = params[pname]
                if mode == "add":
                    params[pname] = max(old + (chk.target - sim), 1e-6 * abs(chk.target))
                elif mode == "mul":
                    params[pname] = old * chk.target / sim if sim > 0 else old * 2
                    if pname in _LINKED and _LINKED[pname] in params:
                        params[_LINKED[pname]] *= params[pname] / old
                else:  # "exp": V = n·Vt·ln(I/is) -> corregir is en escala logarítmica
                    n = float(params.get("n", params.get("nf", 1.0)))
                    params[pname] = old * math.exp((abs(sim) - abs(chk.target)) / (n * 0.025852))
                log.append(f"{check_name}: {pname} {old:.4g} -> {params[pname]:.4g}")
    return params, log


def validate(fam: Family, params: dict, values: dict, runner: SpiceRunner | None) -> dict:
    if runner is None:
        return {"simulator": None, "passed": False,
                "skipped": "ngspice no está disponible: el modelo no se comprobó"}
    rows = []
    for chk in fam.checks(_dut(fam, params), params, values):
        row: dict[str, Any] = {"name": chk.name, "description": chk.description,
                               "target": chk.target, "tolerance_pct": chk.tolerance * 100}
        try:
            sim = run_check(runner, chk)
            err = (sim - chk.target) / chk.target * 100
            row.update(simulated=sim, error_pct=round(err, 2),
                       passed=abs(err) <= chk.tolerance * 100)
        except SpiceError as exc:
            row.update(simulated=None, error=str(exc), passed=False)
        rows.append(row)
    version = getattr(runner, "version", lambda: "")()
    return {"simulator": f"{runner.name} {version}".strip(), "checks": rows,
            "passed": bool(rows) and all(r["passed"] for r in rows),
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")}


def _clean_values(values: dict) -> dict:
    out = {}
    for k, v in values.items():
        if v is None or v == "":
            continue
        out[k] = v
    return out


def build_component(family: str, mpn: str, manufacturer: str, values: dict,
                    pin_map: dict[str, str], sources: dict | None = None,
                    runner: SpiceRunner | None = None, package: str = "",
                    datasheet: dict | None = None, kicad_links: dict | None = None,
                    derived_from: dict | None = None,
                    origin: str = "fabricante") -> ComponentRecord:
    """Calcula el modelo a partir de los valores del datasheet y lo comprueba.

    pin_map: número de pin del encapsulado/símbolo -> pin del modelo
    ("1": "G", "2": "D", "3": "S"), copiado del pinout del datasheet.
    kicad_links: símbolos y footprints ya existentes que encajan
    ({"symbols": ["Device:Q_NMOS"], "footprints": [...]}).
    """
    fam = get_family(family)
    values = _clean_values(values)
    params, estimates = fam.fit(values)
    tuning: list[str] = []
    if runner is not None and _TUNING.get(fam.id):
        params, tuning = refine(fam, params, values, runner)
    validation = validate(fam, params, values, runner)
    if tuning:
        validation["tuning"] = tuning
    kicad = {"sim_device": fam.sim_device, "sim_type": fam.sim_type,
             "pin_map": {str(k): v for k, v in pin_map.items()}}
    for key in ("symbols", "footprints"):
        if kicad_links and kicad_links.get(key):
            kicad[key] = list(kicad_links[key])
    return ComponentRecord(
        family=fam.id, mpn=mpn, manufacturer=manufacturer, values=values,
        sources=dict(sources or {}), package=package, datasheet=dict(datasheet or {}),
        model={"name": make_model_name(mpn), "kind": fam.kind, "spice_type": fam.spice_type,
               "params": params, "estimates": estimates},
        kicad=kicad, validation=validation, derived_from=derived_from, origin=origin,
    )


def derive_component(base: ComponentRecord, mpn: str, manufacturer: str, changes: dict,
                     sources: dict, runner: SpiceRunner | None = None,
                     pin_map: dict[str, str] | None = None, package: str | None = None,
                     datasheet: dict | None = None,
                     origin: str | None = None) -> ComponentRecord:
    """Pieza equivalente: parte del registro base y cambia solo los valores
    que el nuevo datasheet da distintos (por ejemplo rds_on). El ajuste de la
    familia recalcula únicamente lo que depende de ellos."""
    unknown = set(changes) - {f.name for f in get_family(base.family).fields}
    if unknown:
        raise ValueError("Valores que la familia no conoce: " + ", ".join(sorted(unknown)))
    missing = [k for k in changes if k not in sources]
    if missing:
        raise ValueError("Falta la página del datasheet de: " + ", ".join(missing))
    values = {**base.values, **changes}
    merged_sources = {k: f"heredado de {base.id} v{base.version}" for k in base.values}
    merged_sources.update(sources)
    links = {k: base.kicad.get(k) for k in ("symbols", "footprints")}
    return build_component(
        base.family, mpn, manufacturer, values, pin_map or base.kicad["pin_map"],
        merged_sources, runner, package if package is not None else base.package,
        datasheet, links,
        derived_from={"id": base.id, "version": base.version, "changed": sorted(changes)},
        origin=origin or base.origin,
    )
