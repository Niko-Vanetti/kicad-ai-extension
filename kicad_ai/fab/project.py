"""El archivo de fabricación, <placa>.kicad_fab, junto al .kicad_pcb: fábrica elegida,
opciones del pedido, sustitutos propuestos y los que la persona aprobó.

La BOM usa los sustitutos aprobados en lugar del número de pieza original.
El archivo es texto simple para guardarlo en git junto al proyecto.
Solo el archivo de Fabricación abierto (un clic de la persona) aprueba un cambio;
el agente puede proponer, nunca aprobar.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path

from .profile import FabOptions


class FabProject:
    def __init__(self, board_path: str | Path) -> None:
        self.board_path = Path(board_path)
        self.path = self.board_path.with_name(self.board_path.stem + ".kicad_fab")
        self._before = self.board_path.with_name(self.board_path.stem + ".fab.json")    # hasta la 1.0.0
        self.data = self._load()

    def _load(self) -> dict:
        file = self.path if self.path.is_file() else self._before
        data = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}
        data.setdefault("configured", file.is_file())
        data.setdefault("version", 1)
        data.setdefault("fab", "jlcpcb")
        data.setdefault("options", FabOptions().to_dict())
        data.setdefault("approved", {})
        data.setdefault("proposals", {})
        return data

    def save(self) -> None:
        tmp = self.path.with_suffix(".kicad_fab.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)
        self._before.unlink(missing_ok=True)

    # ---------------------------------------------------------------- opciones
    @property
    def configured(self) -> bool:
        """La persona o la IA ya eligió algo; si no, las opciones siguen a la placa."""
        return self.data["configured"]

    @property
    def fab_id(self) -> str:
        return self.data["fab"]

    @property
    def options(self) -> FabOptions:
        return FabOptions.from_dict(self.data["options"])

    def set_fab(self, fab_id: str, options: FabOptions) -> None:
        self.data["fab"] = fab_id
        self.data["options"] = options.to_dict()
        self.data["configured"] = True
        self.save()

    @property
    def out_dir(self) -> Path:
        """Donde se dejan los tres archivos: la carpeta que eligió la persona o la del proyecto."""
        chosen = self.data.get("folder")
        return Path(chosen) if chosen else self.board_path.parent / "fabricacion" / self.fab_id

    def set_out_dir(self, folder: str) -> None:
        """Vacío, la del proyecto."""
        if folder and not Path(folder).is_dir():
            raise ValueError("Esa carpeta no existe.")
        self.data.pop("folder", None)
        if folder:
            self.data["folder"] = str(Path(folder))
        self.save()

    # ---------------------------------------------------------------- sustitutos
    def overrides(self) -> dict[str, str]:
        return {ref: v["lcsc"] for ref, v in self.data["approved"].items()}

    def propose(self, refs: list[str], original: str, candidate: dict, checks: list[dict],
                needs_datasheet_review: bool, review_notes: str = "", reason: str = "") -> str:
        pid = "p" + secrets.token_hex(4)
        self.data["proposals"][pid] = {
            "refs": list(refs), "original": original, "candidate": candidate,
            "checks": checks, "needs_datasheet_review": needs_datasheet_review,
            "review_notes": review_notes, "reason": reason, "status": "pending",
            "created": time.strftime("%Y-%m-%d %H:%M"),
        }
        self.save()
        return pid

    def pending(self) -> dict[str, dict]:
        return {k: v for k, v in self.data["proposals"].items() if v["status"] == "pending"}

    def approve(self, pid: str) -> dict:
        prop = self.data["proposals"].get(pid)
        if not prop or prop["status"] != "pending":
            raise KeyError("Esa propuesta no existe o ya se decidió.")
        prop["status"] = "approved"
        prop["decided"] = time.strftime("%Y-%m-%d %H:%M")
        for ref in prop["refs"]:
            self.data["approved"][ref] = {"lcsc": prop["candidate"]["lcsc"],
                                          "original": prop["original"],
                                          "approved": prop["decided"], "proposal": pid}
        self.save()
        return prop

    def reject(self, pid: str) -> dict:
        prop = self.data["proposals"].get(pid)
        if not prop or prop["status"] != "pending":
            raise KeyError("Esa propuesta no existe o ya se decidió.")
        prop["status"] = "rejected"
        prop["decided"] = time.strftime("%Y-%m-%d %H:%M")
        self.save()
        return prop

    def revert(self, ref: str) -> None:
        """Vuelve a la pieza original de una referencia."""
        self.data["approved"].pop(ref, None)
        self.save()
