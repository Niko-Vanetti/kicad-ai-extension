"""Qué piezas pone nuestra placa para recibir el módulo: zócalos, conectores
y agujeros de montaje, todos tomados de las bibliotecas de KiCad que ya
existen. Si una pieza no existe, se dice cuál falta y no se inventa.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from . import fab as fabmod
from .geometry import Pad, Placement, fit_footprint
from .kicad_libs import LibIndex
from .spec import SCREW_CLEARANCE, SCREW_DIAMETER, Connector, ModuleSpec

PITCH_TXT = {2.54: "2.54", 2.0: "2.00", 1.27: "1.27"}

# Nombre de los footprints de JST en KiCad 10 según serie y orientación.
JST = {
    ("jst_sh", "horizontal"): ("Connector_JST", "JST_SH_SM{n:02d}B-SRSS-TB_1x{n:02d}-1MP_P1.00mm_Horizontal"),
    ("jst_sh", "vertical"): ("Connector_JST", "JST_SH_BM{n:02d}B-SRSS-TB_1x{n:02d}-1MP_P1.00mm_Vertical"),
    ("jst_gh", "horizontal"): ("Connector_JST", "JST_GH_SM{n:02d}B-GHS-TB_1x{n:02d}-1MP_P1.25mm_Horizontal"),
    ("jst_gh", "vertical"): ("Connector_JST", "JST_GH_BM{n:02d}B-GHS-TBT_1x{n:02d}-1MP_P1.25mm_Vertical"),
    ("jst_ph", "horizontal"): ("Connector_JST", "JST_PH_S{n}B-PH-K_1x{n:02d}_P2.00mm_Horizontal"),
    ("jst_ph", "vertical"): ("Connector_JST", "JST_PH_B{n}B-PH-K_1x{n:02d}_P2.00mm_Vertical"),
    ("jst_xh", "horizontal"): ("Connector_JST", "JST_XH_S{n}B-XH-A_1x{n:02d}_P2.50mm_Horizontal"),
    ("jst_xh", "vertical"): ("Connector_JST", "JST_XH_B{n}B-XH-A_1x{n:02d}_P2.50mm_Vertical"),
}


@dataclass
class Part:
    key: str                         # id del conector o del agujero en el módulo
    kind: str                        # connector o hole
    footprint: str
    symbol: str
    pad_signal: dict[str, str]       # pad de nuestra pieza -> señal del módulo
    pad_pin: dict[str, str] = field(default_factory=dict)   # pad -> pin del módulo
    aligned: bool = True             # sus pads deben caer bajo el módulo
    checks: dict[str, Any] = field(default_factory=dict)
    footprint_found: bool = True


@dataclass
class Plan:
    parts: list[Part]
    problems: list[str]
    notes: list[str]
    fab: str

    def to_dict(self) -> dict[str, Any]:
        return {"fab": self.fab, "problems": self.problems, "notes": self.notes,
                "parts": [p.__dict__ for p in self.parts]}


def _pitch_txt(p: float) -> str | None:
    for k, v in PITCH_TXT.items():
        if abs(k - p) < 0.01:
            return v
    return None


def connector_footprint(c: Connector) -> tuple[str | None, str]:
    """Footprint de nuestra placa para este conector, o None con el motivo."""
    n = c.count
    if c.mate in ("board_socket", "board_header") or (c.mate == "cable" and c.type in ("pin_header", "pin_socket")):
        p = _pitch_txt(c.pitch)
        if not p:
            return None, f"no hay tiras de pines de paso {c.pitch} mm en KiCad"
        if c.mate == "cable":
            kind = "PinHeader"
        else:
            kind = "PinSocket" if c.mate == "board_socket" else "PinHeader"
        per_row = n // c.rows
        return f"Connector_{kind}_{p}mm:{kind}_{c.rows}x{per_row:02d}_P{p}mm_Vertical", ""
    if c.mate == "cable":
        entry = JST.get((c.type, c.orientation))
        if not entry:
            return None, f"no sé qué conector de KiCad usar para {c.type} {c.orientation}"
        lib, name = entry
        return f"{lib}:{name.format(n=n)}", ""
    return None, ""


def hole_footprint(h) -> tuple[str | None, str]:
    screw = h.screw
    if not screw:
        # sin tornillo indicado, buscamos el tornillo métrico que entra
        fitting = [s for s, d in SCREW_DIAMETER.items() if d < h.diameter]
        if not fitting:
            return None, f"el agujero {h.id} ({h.diameter} mm) no admite ni un M2"
        screw = max(fitting, key=lambda s: SCREW_DIAMETER[s])
    clear = SCREW_CLEARANCE[screw]
    suffix = "_Pad_Via" if h.signal else ""
    return f"MountingHole:MountingHole_{clear}mm_{screw}{suffix}", screw


def connector_symbol(c: Connector, has_mp: bool) -> str:
    per_row = c.count // c.rows
    if c.rows == 2:
        return f"Connector_Generic:Conn_02x{per_row:02d}_Odd_Even"
    if has_mp:
        return f"Connector_Generic_MountingPin:Conn_01x{c.count:02d}_MountingPin"
    return f"Connector_Generic:Conn_01x{c.count:02d}"


def _alternatives(index: LibIndex, lib_id: str) -> list[str]:
    lib, _, name = lib_id.partition(":")
    stem = name.split("_P")[0]
    return [f"{lib}:{n}" for n in index.footprint_names(lib) if n.startswith(stem)][:8]


def plan(spec: ModuleSpec, index: LibIndex, fab: fabmod.FabProfile = fabmod.JLCPCB) -> Plan:
    parts: list[Part] = []
    problems: list[str] = []
    notes: list[str] = []
    for c in spec.connectors:
        if c.mate in ("wire", "none"):
            notes.append(f"{c.id}: va con cables soldados o no se conecta; no pongo nada en la placa")
            continue
        if c.type == "pads":
            problems.append(f"{c.id}: los módulos que se sueldan por pads o bordes almenados "
                            "todavía no están soportados")
            continue
        fp_id, why = connector_footprint(c)
        if not fp_id:
            problems.append(f"{c.id}: {why}")
            continue
        fp = index.footprint(fp_id)
        if fp is None:
            alt = _alternatives(index, fp_id)
            problems.append(f"{c.id}: no encuentro {fp_id} en tus bibliotecas"
                            + (f"; hay {', '.join(alt)}" if alt else ""))
            parts.append(Part(c.id, "connector", fp_id, "", {}, footprint_found=False))
            continue
        numbered = [p for p in fp.pads if p["number"] and p["number"] != "MP"]
        has_mp = any(p["number"] == "MP" for p in fp.pads)
        aligned = c.mate in ("board_socket", "board_header")
        if aligned:
            pads = [Pad(p["number"], p["x"], p["y"], p["drill"]) for p in numbered]
            targets = {p.number: (p.x, p.y) for p in c.pins}
            try:
                f = fit_footprint(pads, targets)
            except ValueError as e:
                problems.append(f"{c.id}: {e}")
                continue
            if f.residual > 0.01:
                problems.append(f"{c.id}: los pads de {fp_id} no coinciden con los pines del "
                                f"módulo (diferencia {f.residual} mm); revisa paso y cotas")
                continue
            pad_pin = f.mapping
        else:
            nums = [p.number for p in c.pins]
            if len(numbered) != len(nums):
                problems.append(f"{c.id}: {fp_id} tiene {len(numbered)} pines y el módulo {len(nums)}")
                continue
            order = sorted(nums, key=lambda s: int(s) if s.isdigit() else s)
            if c.cable in ("invertido", "reversed"):
                pad_pin = {str(i + 1): order[len(order) - 1 - i] for i in range(len(order))}
            else:
                pad_pin = {str(i + 1): order[i] for i in range(len(order))}
        pin_sig = {p.number: p.signal for p in c.pins}
        pad_signal = {pad: pin_sig[pin] for pad, pin in pad_pin.items()}
        if has_mp:
            gnd = next((s for s, v in spec.signals.items() if v.get("role") == "gnd"), None)
            if gnd:
                pad_signal["MP"] = gnd
        checks: dict[str, Any] = {}
        if aligned:
            drill = next((p["drill"] for p in numbered if p["drill"]), None)
            if drill:
                checks["drill"] = fabmod.drill_check(drill, fab)
                checks["alignment"] = fabmod.pin_fit(drill, c.lead, spec.position_tol,
                                                     c.mate_float, fab)
        parts.append(Part(c.id, "connector", fp_id, connector_symbol(c, has_mp), pad_signal,
                          pad_pin, aligned, checks))

    for h in spec.holes:
        fp_id, screw = hole_footprint(h)
        if not fp_id:
            problems.append(screw)
            continue
        if index.footprint(fp_id) is None:
            problems.append(f"{h.id}: no encuentro {fp_id} en tus bibliotecas")
            parts.append(Part(h.id, "hole", fp_id, "", {}, footprint_found=False))
            continue
        board_hole = SCREW_CLEARANCE[screw]
        fit = fabmod.screw_fit(SCREW_DIAMETER[screw], board_hole, bool(h.signal),
                               h.diameter, spec.hole_tol, spec.position_tol, fab)
        checks: dict[str, Any] = {"screw": fit, "screw_name": screw}
        if fit["ok"] is False:
            # agujero de la placa que sí deja pasar el tornillo en el peor caso,
            # redondeado hacia arriba a 0,05 mm; solo se cambia en esta placa
            (_, minus), _ = fab.hole_tol(bool(h.signal))
            d = SCREW_DIAMETER[screw]
            need = d + 2 * (fit["worst_shift_mm"] - (fit["module_hole_min"] - d) / 2) + minus
            need = math.ceil(need / 0.05 - 1e-9) * 0.05
            refit = fabmod.screw_fit(d, need, bool(h.signal), h.diameter, spec.hole_tol,
                                     spec.position_tol, fab)
            if refit["ok"] and need <= fab.drill_max:
                checks["board_drill"] = round(need, 2)
                checks["screw_with_board_drill"] = refit
                notes.append(f"{h.id}: con {board_hole} mm el tornillo {screw} queda justo en el "
                             f"peor caso de {fab.name}; agrando ese agujero a {need:.2f} mm "
                             "solo en esta placa")
            else:
                problems.append(f"{h.id}: el tornillo {screw} no entra en el peor caso "
                                f"(faltan {abs(fit['margin_mm'])} mm)")
        sym = "Mechanical:MountingHole_Pad" if h.signal else "Mechanical:MountingHole"
        parts.append(Part(h.id, "hole", fp_id, sym, {"1": h.signal} if h.signal else {}, {},
                          True, checks))
    return Plan(parts, problems, notes, fab.id)
