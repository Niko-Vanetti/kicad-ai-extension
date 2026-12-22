"""Perfil de una fábrica: reglas mínimas, tolerancias, materiales y stackups.

Los números salen tal cual de las páginas de la fábrica (ver "sources" en el
JSON). Nada se inventa: donde la fábrica no publica un dato, el perfil lo
marca como supuesto y el resultado lo dice.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

FABS_DIR = Path(__file__).resolve().parent / "fabs"


def available_fabs() -> list[dict[str, str]]:
    out = []
    for path in sorted(FABS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        out.append({"id": data["id"], "name": data["name"], "checked_on": data.get("checked_on", "")})
    return out


@lru_cache(maxsize=None)
def _raw(fab_id: str) -> dict:
    path = FABS_DIR / f"{fab_id.lower()}.json"
    if not path.is_file():
        known = ", ".join(f["id"] for f in available_fabs())
        raise ValueError(f"No tengo el perfil de la fábrica '{fab_id}'. Hay: {known}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_fab(fab_id: str = "jlcpcb") -> "FabProfile":
    return FabProfile(_raw(fab_id))


@dataclass
class FabOptions:
    """Lo que se elige al pedir la placa."""
    layers: int = 2
    copper_oz: int = 1                   # cobre exterior
    board_thickness: float = 1.6
    stackup: str | None = None           # None = el que toque por capas
    surface: str = "HASL"                # HASL, LeadFree HASL, ENIG, OSP
    impedance_control: bool = False      # pedir control de impedancia (±10 %)
    mask_color: str = "green"

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: dict | None) -> "FabOptions":
        data = dict(data or {})
        allowed = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in allowed})


@dataclass
class FabProfile:
    data: dict = field(repr=False)

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def name(self) -> str:
        return self.data["name"]

    @property
    def assembly(self) -> dict:
        return self.data["assembly"]

    # ---------------------------------------------------------------- opciones
    def check_options(self, opts: FabOptions) -> list[str]:
        """Problemas de la combinación elegida (vacío si se puede pedir)."""
        problems = []
        if opts.layers not in (1, 2, 4, 6) and opts.layers < 8:
            problems.append(f"{self.name} no hace placas de {opts.layers} capas en este perfil.")
        if opts.layers > 2 and opts.copper_oz not in (1, 2):
            problems.append("En multicapa el cobre exterior es de 1 o 2 oz.")
        stack = self.stackup_name(opts)
        if stack and stack not in self.data["stackups"]:
            problems.append(f"Stackup desconocido: {stack}")
        elif stack:
            layers = self.data["stackups"][stack]["layers"]
            if layers != opts.layers:
                problems.append(f"El stackup {stack} es de {layers} capas, no de {opts.layers}.")
        return problems

    def stackup_name(self, opts: FabOptions) -> str | None:
        if opts.stackup:
            return opts.stackup
        if opts.layers <= 2:
            return "2L"
        if opts.layers == 4:
            return "JLC7628"
        if opts.layers == 6:
            return "JLC6L2313"
        return None

    # ---------------------------------------------------------------- reglas
    def rules(self, opts: FabOptions) -> dict[str, Any]:
        """Mínimos que aplican a esta placa (en mm)."""
        r = self.data["rules"]
        multi = opts.layers > 2
        oz = "2oz" if opts.copper_oz >= 2 else "1oz"
        tw = r["by_copper"][oz]["multilayer" if multi else "two_layer"]
        thin_enig = opts.board_thickness <= 1.0 and opts.surface.upper() in ("ENIG", "OSP")
        ring_key = f"{'multilayer' if multi else 'two_layer'}_{oz}"
        black_white = opts.mask_color.lower() in ("black", "white", "negro", "blanco")
        dam = r["mask_dam"]["2oz"] if oz == "2oz" else (
            r["mask_dam"]["1oz_black_white"] if black_white else r["mask_dam"]["1oz"])
        return {
            "track_width": tw["track_width"],
            "clearance": tw["clearance"],
            "via_hole": r["via_hole_thin_enig"] if thin_enig else r["via_hole"],
            "via_diameter": r["via_diameter_thin_enig"] if thin_enig else r["via_diameter"],
            "via_annular": r["via_annular"]["min"],
            "via_annular_recommended": r["via_annular"]["recommended"],
            "annular_ring": r["annular_ring"][ring_key]["min"],
            "annular_ring_recommended": r["annular_ring"][ring_key]["recommended"],
            "pth_min_drill": r["pth_min_drill"],
            "plated_slot_min": r["plated_slot_min"]["multilayer" if multi else "two_layer"],
            "copper_to_edge": r["copper_to_edge"],
            "smd_pad_to_pad": r["smd_pad_to_pad"],
            "hole_to_hole": r["hole_to_hole_via"],
            "hole_to_hole_pad": r["hole_to_hole_pad"],
            "hole_to_copper": r["via_hole_to_track"],
            "pth_hole_to_track": r["pth_hole_to_track"]["min"],
            "silk_line_width": r["silk_line_width"],
            "silk_text_height": r["silk_text_height"],
            "silk_to_pad": r["silk_to_pad"],
            "mask_dam": dam,
            "npth_annular": r["npth_annular"],
        }

    # ---------------------------------------------------------------- tolerancias
    def tolerances(self, opts: FabOptions) -> dict[str, Any]:
        t = self.data["tolerances"]
        if opts.board_thickness >= 1.0:
            thick = opts.board_thickness * t["board_thickness_pct_ge_1mm"] / 100
        else:
            thick = t["board_thickness_abs_lt_1mm"]
        return {
            "track_width_pct": t["track_width_pct"],
            "pth_hole": [-t["pth_hole_minus"], t["pth_hole_plus"]],
            "outline": t["outline"],
            "board_thickness": [round(opts.board_thickness - thick, 4),
                                round(opts.board_thickness + thick, 4)],
            "impedance_pct": t["impedance_pct"] if opts.impedance_control else None,
            "impedance_note": (f"Con control de impedancia la fábrica garantiza ±{t['impedance_pct']} %."
                               if opts.impedance_control else
                               "Sin control de impedancia la fábrica no garantiza el valor; "
                               "el rango sale del ancho de pista (±%d %%) y del dieléctrico."
                               % t["track_width_pct"]),
        }

    # ---------------------------------------------------------------- stackup
    def stackup(self, opts: FabOptions) -> dict[str, Any]:
        """Stackup con espesores reales. Para 2 capas el núcleo es la placa menos el cobre."""
        name = self.stackup_name(opts)
        if name is None:
            raise ValueError(f"No hay stackup publicado para {opts.layers} capas.")
        st = self.data["stackups"][name]
        cu = self.data["copper_thickness"]
        outer = cu["2oz"] if opts.copper_oz >= 2 else cu["1oz"]
        inner = cu["inner_0.5oz"]
        mats = self.data["materials"]
        dielectrics = []
        for d in st["dielectrics"]:
            mat = mats[d["material"]]
            thickness = d["thickness"]
            if thickness == "board":
                thickness = round(opts.board_thickness - 2 * outer, 4)
            er_values = [mat["er"]] + ([mat["er_alt"]] if "er_alt" in mat else [])
            dielectrics.append({
                "between": d["between"], "material": d["material"], "thickness": thickness,
                "er": mat["er"], "er_range": [min(er_values), max(er_values)],
                "assumed": bool(mat.get("assumed")),
            })
        return {"name": name, "layers": st["layers"], "outer_copper": outer,
                "inner_copper": inner, "dielectrics": dielectrics,
                "solder_mask_er": mats["solder_mask"]["er"]}

    def summary(self, opts: FabOptions) -> dict[str, Any]:
        return {"fab": self.id, "name": self.name, "checked_on": self.data.get("checked_on"),
                "options": opts.to_dict(), "problems": self.check_options(opts),
                "rules_mm": self.rules(opts), "tolerances": self.tolerances(opts),
                "stackup": self.stackup(opts) if opts.layers in (2, 4, 6) else None,
                "sources": self.data["sources"]}
