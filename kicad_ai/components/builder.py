"""Del datasheet al componente simulado: ajuste, afinado con ngspice y
comprobación contra los valores del datasheet."""

from __future__ import annotations

import math
import re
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
    if fam.id == "chip":
        raise ValueError("La familia chip se comprueba con validate_record")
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


def validate_record(d: dict, runner: SpiceRunner | None) -> dict:
    """Vuelve a comprobar un registro ya hecho, sea de la familia que sea."""
    if d["family"] != "chip":
        return validate(get_family(d["family"]), d["model"]["params"], d["values"], runner)
    from .chip import run_tests
    rows = run_tests(d["model"], d["values"])
    return {"simulator": "ngspice", "checks": rows, "passed": all(r["passed"] for r in rows),
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")}


def build_chip(mpn: str, manufacturer: str, values: dict, pin_map: dict[str, str], sources: dict,
               function: str, body: list[str], tests: list[dict], package: str = "",
               datasheet: dict | None = None, assumed: dict | None = None,
               estimates: list[str] | None = None, base: ComponentRecord | None = None,
               cad: dict | None = None, origin: str = "fabricante",
               coverage: list[dict] | None = None) -> ComponentRecord:
    """Un integrado cualquiera: el cuerpo y las pruebas los escribe la IA. Con base, reutiliza
    los de una pieza que funciona igual y solo cambian los valores (y los pines, si difieren)."""
    from .chip import expand, problems, weak_tests
    from .record import validate_record_dict
    values = _clean_values(values)
    numbers = {k: v for k, v in values.items()
               if isinstance(v, (int, float)) and not isinstance(v, bool)}
    derived = None
    if base is not None:
        if base.family != "chip":
            raise ValueError(f"{base.id} no es de la familia chip")
        given = set(assumed or {}) | set(values)
        lost = sorted((set(base.values) | set(base.model["params"])) - set(values) - set(assumed or {}))
        assumed = {**{k: base.model["params"][k] for k in lost
                      if k in base.model["params"] and k not in base.values}, **(assumed or {})}
        if lost := [k for k in lost if k not in assumed]:
            raise ValueError("Da también, del nuevo datasheet, los valores que usa la pieza base: "
                             + ", ".join(lost))
        body, tests = body or base.model["body"], tests or _tests_from(base, sources)
        function = function or base.model["function"]
        coverage = coverage or [c for c in base.model.get("coverage", []) if not c.get("skip")]
        estimates = list(estimates or base.model.get("estimates", []))
        if same := sorted(k for k in assumed if k not in given):
            estimates.append(f"Supuestos tomados de {base.mpn}, sin comprobar en este datasheet: "
                             + ", ".join(same) + ".")
        derived = {"id": base.id, "version": base.version,
                   "changed": sorted(k for k, v in values.items() if base.values.get(k) != v)}
    if missing := [k for k in values if k not in sources]:
        raise ValueError("Falta la página del datasheet de: " + ", ".join(missing))
    pin_map = {str(k): str(v) for k, v in pin_map.items()}
    tests, cases = expand(tests)
    coverage = [{**c, **({"tests": [n for t in c["tests"] for n in cases.get(t, [t])]} if c.get("tests") else {})}
                for c in coverage or []]
    model = {"name": make_model_name(mpn), "kind": "subckt", "spice_type": "SUBCKT",
             "function": function, "pins": list(dict.fromkeys(pin_map.values())),
             "params": {**{k: float(v) for k, v in (assumed or {}).items()}, **numbers},
             "body": [b for b in body or [] if not str(b).lstrip().startswith("*")], "tests": list(tests or []), "estimates": list(estimates or []),
             **({"coverage": [dict(c) for c in coverage]} if coverage else {})}
    if base is not None:            # un pin que la nueva no saca sigue siendo nodo del cuerpo
        model["pins"] += [p for p in base.model["pins"] if p not in model["pins"]]
    if found := problems(model, values, pin_map) + weak_tests(model["tests"]):
        raise ValueError("El modelo no se puede usar: " + "; ".join(found))
    rec = ComponentRecord(
        family="chip", mpn=mpn, manufacturer=manufacturer, values=values, model=model,
        kicad={"sim_device": "SUBCKT", "sim_type": "", "pin_map": pin_map}, sources=dict(sources),
        datasheet=dict(datasheet or {}), package=package, derived_from=derived, origin=origin, cad=cad)
    if found := validate_record_dict(rec.to_dict()):
        raise ValueError("; ".join(found))
    rec.validation = validate_record(rec.to_dict(), None)
    return rec


def _tests_from(base: ComponentRecord, sources: dict) -> list[dict]:
    """Las pruebas de la pieza base con las citas de la nueva: sus páginas son de otro datasheet."""
    out = []
    for test in base.model["tests"]:
        used = [k for k in dict.fromkeys(re.findall(r"[A-Za-z_]\w*", str(test.get("expect", ""))))
                if k in sources]
        cite = ("; ".join(f"{k}: {sources[k]}" for k in used) if used
                else f"mismo comportamiento que {base.mpn}")
        out.append({**test, "source": cite})
    return out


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
