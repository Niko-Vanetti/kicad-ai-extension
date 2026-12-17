"""Tolerancias de la fábrica de placas y cuentas de ajuste mecánico.

Las cuentas usan el margen que publica la fábrica a la que se manda la
placa (por defecto JLCPCB), no estimaciones. Si un dato no está publicado,
se dice cuál falta y se usa el valor publicado más holgado, marcado como tal.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class FabProfile:
    id: str
    name: str
    source: str
    read_on: str
    # tamaño de agujero: (más, menos) en mm sobre el nominal
    pth_hole_tol: tuple[float, float]
    npth_hole_tol: tuple[float, float] | None
    hole_position_tol: float          # ± mm
    outline_tol: float                # ± mm, fresado normal
    outline_tol_precision: float      # ± mm, fresado de precisión (opción de pago)
    vcut_tol: float                   # ± mm
    drill_min: float
    drill_max: float
    annular_min_2l: float
    annular_min_ml: float
    pad_hole_to_hole: float
    copper_to_routed_edge: float
    copper_to_vcut_edge: float
    thickness_tol_rel: float          # placas de 1,0 mm o más
    thickness_tol_abs_thin: float     # placas de menos de 1,0 mm
    notes: tuple[str, ...] = field(default_factory=tuple)

    def hole_tol(self, plated: bool) -> tuple[tuple[float, float], str | None]:
        if plated or self.npth_hole_tol is not None:
            return (self.pth_hole_tol if plated else self.npth_hole_tol), None
        return self.pth_hole_tol, (f"{self.name} no publica la tolerancia de agujeros sin "
                                   "metalizar; uso la de los metalizados, que es la más holgada")

    def to_dict(self) -> dict:
        return asdict(self)


def from_shared(fab_id: str) -> FabProfile:
    """Construye el perfil a partir del mismo archivo que usa la fabricación
    (kicad_ai/fab/fabs/<fábrica>.json), para que los números estén en un solo sitio."""
    from ..fab.profile import _raw
    d = _raw(fab_id)
    r, t = d["rules"], d["tolerances"]
    return FabProfile(
        id=d["id"], name=d["name"], source=d["sources"]["capabilities"],
        read_on=d.get("checked_on", ""),
        pth_hole_tol=(t["pth_hole_plus"], t["pth_hole_minus"]),
        npth_hole_tol=((t["npth_hole_plus"], t["npth_hole_minus"])
                       if "npth_hole_plus" in t else None),
        hole_position_tol=t["hole_position"],
        outline_tol=max(t["outline"], t.get("outline_cnc_regular", t["outline"])),
        outline_tol_precision=min(t["outline"], t.get("outline_cnc_regular", t["outline"])),
        vcut_tol=t["vscore"],
        drill_min=r["pth_min_drill"], drill_max=r["max_drill"],
        annular_min_2l=r["annular_ring"]["two_layer_1oz"]["min"],
        annular_min_ml=r["annular_ring"]["multilayer_1oz"]["min"],
        pad_hole_to_hole=r["hole_to_hole_pad"],
        copper_to_routed_edge=r["copper_to_edge"], copper_to_vcut_edge=r["copper_to_vcut"],
        thickness_tol_rel=t["board_thickness_pct_ge_1mm"] / 100,
        thickness_tol_abs_thin=t["board_thickness_abs_lt_1mm"],
        notes=(f"Ranuras sin metalizar: ±{t['npth_slot']} mm.",) if "npth_slot" in t else (),
    )


JLCPCB = from_shared("jlcpcb")
PROFILES = {JLCPCB.id: JLCPCB}


def get_profile(profile_id: str | None) -> FabProfile:
    key = (profile_id or "jlcpcb").lower()
    if key not in PROFILES:
        try:
            PROFILES[key] = from_shared(key)
        except (ValueError, KeyError) as exc:
            raise KeyError(f"No tengo las tolerancias de {profile_id}: {exc}") from None
    return PROFILES[key]


# --------------------------------------------------------------- ajustes ----

def screw_fit(screw_d: float, board_hole: float, board_plated: bool,
              module_hole: float, module_hole_tol: float | None,
              module_pos_tol: float | None, fab: FabProfile) -> dict[str, Any]:
    """¿Pasa el tornillo por el agujero de la placa y el del módulo a la vez
    en el peor caso? Juego disponible = la mitad del sobrante de cada agujero
    en su tamaño mínimo. Desalineación posible = tolerancia de posición de la
    fábrica + la del módulo."""
    (_, minus), note = fab.hole_tol(board_plated)
    missing = []
    b_min = board_hole - minus
    m_min = module_hole - (module_hole_tol or 0.0)
    if module_hole_tol is None:
        missing.append("tolerancia del diámetro del agujero del módulo")
    if module_pos_tol is None:
        missing.append("tolerancia de posición de los agujeros del módulo")
    play = (b_min - screw_d) / 2 + (m_min - screw_d) / 2
    shift = fab.hole_position_tol + (module_pos_tol or 0.0)
    result = {
        "screw_d": screw_d,
        "board_hole_min": round(b_min, 3),
        "module_hole_min": round(m_min, 3),
        "play_mm": round(play, 3),
        "worst_shift_mm": round(shift, 3),
        "margin_mm": round(play - shift, 3),
        "ok": play - shift >= 0 and b_min > screw_d and m_min > screw_d,
        "missing": missing,
    }
    if note:
        result["note"] = note
    return result


def pin_fit(board_hole: float, lead: float | None, module_pos_tol: float | None,
            mate_float: float | None, fab: FabProfile) -> dict[str, Any]:
    """Desalineación de un conector soldado en la placa respecto a donde lo
    espera el módulo. Cuenta la posición del agujero (fábrica), el juego de la
    pata dentro del agujero en su tamaño máximo y la tolerancia del módulo.
    Se compara con el juego de acople que da el datasheet del conector."""
    plus, _ = fab.pth_hole_tol
    missing = []
    play_in_hole = 0.0
    if lead is None:
        missing.append("diámetro o diagonal de la pata del conector")
    else:
        play_in_hole = max(0.0, (board_hole + plus - lead) / 2)
    if module_pos_tol is None:
        missing.append("tolerancia de posición de los pines del módulo")
    if mate_float is None:
        missing.append("juego de acople del conector (datasheet del conector)")
    shift = fab.hole_position_tol + play_in_hole + (module_pos_tol or 0.0)
    return {
        "worst_shift_mm": round(shift, 3),
        "allowed_mm": mate_float,
        "margin_mm": None if mate_float is None else round(mate_float - shift, 3),
        "ok": None if mate_float is None or missing else mate_float - shift >= 0,
        "missing": missing,
    }


def edge_check(distance_to_edge: float, copper_radius: float, fab: FabProfile,
               vcut: bool = False) -> dict[str, Any]:
    need = fab.copper_to_vcut_edge if vcut else fab.copper_to_routed_edge
    gap = distance_to_edge - copper_radius
    return {"copper_to_edge_mm": round(gap, 3), "required_mm": need, "ok": gap >= need}


def drill_check(drill: float, fab: FabProfile) -> dict[str, Any]:
    ok = fab.drill_min <= drill <= fab.drill_max
    return {"drill_mm": drill, "ok": ok,
            "range_mm": [fab.drill_min, fab.drill_max]}
