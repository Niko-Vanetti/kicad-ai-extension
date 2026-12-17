"""Impedancia y retardo de una pista con el stackup real de la fábrica.

Microcinta (capa exterior): Hammerstad y Jensen, con la corrección por el
espesor del cobre. Error típico frente a un resolvedor de campo: 1 a 3 %.
Línea entre planos (capa interior): fórmulas de IPC-2141 (simétrica y
desplazada). Error típico: 3 a 5 %.
Pares diferenciales: aproximación de IPC-2141 con la separación entre pistas.

El "peor caso" no es un Monte Carlo: son las dos esquinas que salen de las
tolerancias que publica la fábrica (ancho de pista terminado y rango de la
constante dieléctrica). Lo que la fábrica no publica (por ejemplo, la
tolerancia del espesor del prepreg) no se inventa: el resultado lo avisa.
"""

from __future__ import annotations

import math

from .profile import FabOptions, FabProfile

C_MM_PER_PS = 0.299792458


# ----------------------------------------------------------------- fórmulas

def _coth(x: float) -> float:
    return 1 / math.tanh(x)


def microstrip(w: float, h: float, t: float, er: float) -> tuple[float, float]:
    """Devuelve (Z0 en ohm, er efectiva). Todo en mm."""
    u = w / h
    if t > 0:
        dw1 = t / math.pi * math.log(1 + 4 * math.e / (t / h * _coth(math.sqrt(6.517 * u)) ** 2))
        dwr = 0.5 * (1 + 1 / math.cosh(math.sqrt(max(er - 1, 0.0)))) * dw1
        u = (w + dwr) / h
    a = (1 + math.log((u ** 4 + (u / 52) ** 2) / (u ** 4 + 0.432)) / 49
         + math.log(1 + (u / 18.1) ** 3) / 18.7)
    b = 0.564 * ((er - 0.9) / (er + 3)) ** 0.053
    eeff = (er + 1) / 2 + (er - 1) / 2 * (1 + 10 / u) ** (-a * b)
    f = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u) ** 0.7528))
    z_air = 60 * math.log(f / u + math.sqrt(1 + 4 / u ** 2))
    return z_air / math.sqrt(eeff), eeff


def stripline(w: float, h_near: float, h_far: float, t: float, er: float) -> tuple[float, float]:
    """Pista entre dos planos. h_near/h_far: dieléctrico del cobre de la pista a cada plano."""
    if abs(h_near - h_far) < 1e-9:
        b = h_near + h_far + t
        z = 60 / math.sqrt(er) * math.log(4 * b / (0.67 * math.pi * (0.8 * w + t)))
    else:
        h1, h2 = min(h_near, h_far), max(h_near, h_far)
        z = (80 / math.sqrt(er) * math.log(1.9 * (2 * h1 + t) / (0.8 * w + t))
             * (1 - h1 / (4 * (h1 + h2 + t))))
    return z, er


def diff_from_single(z0: float, s: float, h: float, kind: str) -> float:
    if kind == "microstrip":
        return 2 * z0 * (1 - 0.48 * math.exp(-0.96 * s / h))
    return 2 * z0 * (1 - 0.374 * math.exp(-2.9 * s / h))


def delay_ps_per_mm(eeff: float) -> float:
    return math.sqrt(eeff) / C_MM_PER_PS


# ----------------------------------------------------------------- con el stackup

def _layer_geometry(stack: dict, layer: str) -> dict:
    """Busca los dieléctricos que tocan la capa y si es exterior o interior."""
    above = below = None
    for d in stack["dielectrics"]:
        top, bottom = d["between"]
        if bottom == layer:
            above = d
        if top == layer:
            below = d
    if above is None and below is None:
        raise ValueError(f"La capa {layer} no está en el stackup {stack['name']}")
    outer = above is None or below is None
    return {"outer": outer, "above": above, "below": below}


def line_parameters(fab: FabProfile, opts: FabOptions, layer: str, width_mm: float,
                    gap_mm: float | None = None) -> dict:
    """Impedancia y retardo nominales y en las esquinas de la fábrica."""
    stack = fab.stackup(opts)
    geo = _layer_geometry(stack, layer)
    tol = fab.tolerances(opts)
    w_pct = tol["track_width_pct"] / 100
    warnings: list[str] = []

    if geo["outer"]:
        d = geo["below"] or geo["above"]
        t = stack["outer_copper"]
        h, er_nom, er_rng = d["thickness"], d["er"], d["er_range"]
        kind = "microstrip"

        def calc(w, er):
            return microstrip(w, h, t, er)
        diel = [d]
        warnings.append("No se cuenta la máscara de soldadura; suele bajar la impedancia 1 a 3 ohm.")
    else:
        da, db = geo["above"], geo["below"]
        t = stack["inner_copper"]
        tot = da["thickness"] + db["thickness"]
        er_nom = (da["er"] * da["thickness"] + db["er"] * db["thickness"]) / tot
        er_rng = [(da["er_range"][i] * da["thickness"] + db["er_range"][i] * db["thickness"]) / tot
                  for i in (0, 1)]
        h = min(da["thickness"], db["thickness"])
        kind = "stripline"

        def calc(w, er):
            return stripline(w, da["thickness"], db["thickness"], t, er)
        diel = [da, db]
        warnings.append("Capa interior: se supone que las capas vecinas son planos de referencia.")

    for d in diel:
        if d["assumed"]:
            warnings.append(f"La constante del material '{d['material']}' no está publicada "
                            f"por {fab.name}; se usó {d['er']}.")
    warnings.append(f"{fab.name} no publica la tolerancia del espesor del dieléctrico; "
                    "se usa el espesor nominal.")

    def pack(w, er):
        z, eeff = calc(w, er)
        out = {"width_mm": round(w, 4), "er": round(er, 3), "z0_ohm": round(z, 2),
               "eeff": round(eeff, 3), "delay_ps_per_mm": round(delay_ps_per_mm(eeff), 3)}
        if gap_mm is not None:
            out["zdiff_ohm"] = round(diff_from_single(z, gap_mm, h, kind), 2)
        return out

    nominal = pack(width_mm, er_nom)
    low_z = pack(width_mm * (1 + w_pct), er_rng[1])    # pista ancha y er alta
    high_z = pack(width_mm * (1 - w_pct), er_rng[0])   # pista estrecha y er baja
    result = {
        "fab": fab.id, "stackup": stack["name"], "layer": layer, "kind": kind,
        "nominal": nominal,
        "worst_case": {"min_z": low_z, "max_z": high_z},
        "z0_range_ohm": [low_z["z0_ohm"], high_z["z0_ohm"]],
        "delay_range_ps_per_mm": sorted([low_z["delay_ps_per_mm"], high_z["delay_ps_per_mm"]]),
        "track_width_tolerance_pct": tol["track_width_pct"],
        "impedance_guarantee_pct": tol["impedance_pct"],
        "warnings": warnings,
    }
    if gap_mm is not None:
        result["zdiff_range_ohm"] = [low_z["zdiff_ohm"], high_z["zdiff_ohm"]]
    if tol["impedance_pct"]:
        p = tol["impedance_pct"] / 100
        result["fab_guaranteed_z0_ohm"] = [round(nominal["z0_ohm"] * (1 - p), 2),
                                           round(nominal["z0_ohm"] * (1 + p), 2)]
    return result


def width_for_impedance(fab: FabProfile, opts: FabOptions, layer: str, target_ohm: float,
                        gap_mm: float | None = None) -> dict:
    """Ancho que da la impedancia pedida (simple o diferencial si se da gap_mm)."""
    key = "zdiff_ohm" if gap_mm is not None else "z0_ohm"
    lo, hi = 0.02, 5.0
    minimum = fab.rules(opts)["track_width"]
    for _ in range(80):
        mid = (lo + hi) / 2
        z = line_parameters(fab, opts, layer, mid, gap_mm)["nominal"][key]
        if z > target_ohm:
            lo = mid
        else:
            hi = mid
    width = round((lo + hi) / 2, 4)
    params = line_parameters(fab, opts, layer, width, gap_mm)
    params["target_ohm"] = target_ohm
    params["width_mm"] = width
    if width < minimum:
        params["warnings"].append(
            f"El ancho {width} mm es menor que el mínimo de {fab.name} ({minimum} mm).")
    if gap_mm is not None and gap_mm < fab.rules(opts)["clearance"]:
        params["warnings"].append(
            f"La separación {gap_mm} mm es menor que el mínimo de {fab.name}.")
    return params
