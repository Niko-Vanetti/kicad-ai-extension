"""Enlace con el simulador (kicad_ai/sim, PR del simulador).

El simulador modela cada net como una línea de transmisión (objeto NetLine
con z0_ohm y delay_ps_per_mm). Aquí esos dos valores salen del stackup real
de la fábrica elegida, con el ancho y la capa de la pista, en tres esquinas:

- "nominal": el valor de diseño.
- "min_z" y "max_z": los extremos que permite la fábrica según sus
  tolerancias publicadas (ancho de pista terminado y rango del dieléctrico).

No es un Monte Carlo: son los límites del proceso de fabricación.
No se importa el simulador para no atar los dos PR: basta con que el objeto
tenga los atributos z0_ohm y delay_ps_per_mm.
"""

from __future__ import annotations

from .impedance import line_parameters
from .profile import FabOptions, FabProfile

CORNERS = ("nominal", "min_z", "max_z")


def corner_values(fab: FabProfile, opts: FabOptions, layer: str, width_mm: float,
                  corner: str = "nominal") -> dict:
    if corner not in CORNERS:
        raise ValueError(f"Esquina desconocida: {corner}. Usa {', '.join(CORNERS)}.")
    p = line_parameters(fab, opts, layer, width_mm)
    src = p["nominal"] if corner == "nominal" else p["worst_case"][corner]
    return {"z0_ohm": src["z0_ohm"], "delay_ps_per_mm": src["delay_ps_per_mm"],
            "width_mm": src["width_mm"], "er": src["er"], "corner": corner,
            "fab": fab.id, "stackup": p["stackup"], "warnings": p["warnings"]}


def apply_to_line(line, fab: FabProfile, opts: FabOptions, layer: str, width_mm: float,
                  corner: str = "nominal") -> dict:
    """Pone en un NetLine del simulador la impedancia y el retardo de la fábrica."""
    vals = corner_values(fab, opts, layer, width_mm, corner)
    line.z0_ohm = vals["z0_ohm"]
    line.delay_ps_per_mm = vals["delay_ps_per_mm"]
    if hasattr(line, "source"):
        line.source = f"{line.source}+{fab.id}:{corner}" if line.source else f"{fab.id}:{corner}"
    return vals


def corner_set(fab: FabProfile, opts: FabOptions, layer: str, width_mm: float) -> list[dict]:
    """Las tres esquinas, para correr la misma simulación tres veces y comparar."""
    return [corner_values(fab, opts, layer, width_mm, c) for c in CORNERS]


def sim_rules(fab: FabProfile, opts: FabOptions) -> dict:
    """Reglas en el formato que espera la herramienta board_fab_rules del simulador
    (kicad_ai/sim/board.py, apply_fab_rules). Solo lleva tolerancias que la fábrica
    publica: si no publica la del grosor del dieléctrico, va a 0 y se avisa."""
    st = fab.stackup(opts)
    tol = fab.tolerances(opts)
    names = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, st["layers"] - 1)] + ["B.Cu"]
    diel = st["dielectrics"]
    layers, notes = {}, []
    # El simulador aplica er ± er_tol: cada dieléctrico se centra en la mitad de su
    # rango publicado para no salirse de él (4.4–4.6 pasa a 4.5 ± 0.1).
    er_tol = 0.0
    mid = []
    for d in diel:
        lo, hi = d["er_range"]
        mid.append((lo + hi) / 2)
        er_tol = max(er_tol, (hi - lo) / 2)
        if d["assumed"]:
            notes.append(f"εr de {d['material']} ({'/'.join(d['between'])}) supuesta: {d['er']}")
    for i, name in enumerate(names):
        inner = 0 < i < len(names) - 1
        cu = st["inner_copper"] if inner else st["outer_copper"]
        if not inner:
            k = 0 if i == 0 else len(diel) - 1
            layers[name] = {"copper_mm": cu, "h_mm": diel[k]["thickness"], "er": round(mid[k], 3)}
            continue
        up, down = diel[i - 1], diel[i]
        near = up if up["thickness"] <= down["thickness"] else down
        total = up["thickness"] + down["thickness"]
        er = (mid[i - 1] * up["thickness"] + mid[i] * down["thickness"]) / total
        layers[name] = {"copper_mm": cu, "h_mm": near["thickness"], "er": round(er, 3),
                        "b_mm": round(total + cu, 4)}
    if len({round(d["er_range"][1] - d["er_range"][0], 4) for d in diel}) > 1:
        notes.append("El simulador usa un solo margen de εr; en los dieléctricos con rango "
                     "más estrecho queda algo más ancho que el publicado.")
    if not tol.get("dielectric_thickness_pct"):
        notes.append("La fábrica no publica la tolerancia del grosor de los dieléctricos: va a 0.")
    return {"name": f"{fab.name} {st['name']}", "fab": fab.id, "stackup": st["name"],
            "thickness_mm": opts.board_thickness,
            "width_tol_pct": tol["track_width_pct"],
            "dielectric_tol_pct": tol.get("dielectric_thickness_pct") or 0,
            "er_tol": round(er_tol, 3), "layers": layers, "notes": notes}
