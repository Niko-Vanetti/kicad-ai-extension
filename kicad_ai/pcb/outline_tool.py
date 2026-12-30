# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
"""pcb_outline: el contorno de una placa que no es un rectángulo, con su plano de medidas."""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from typing import Any, Callable

from . import shape
from .model import Layout, box_of

CENTER = (148.5, 105.0)         # el medio de un A4, donde pcb_make pone las suyas
THIN = 0.5                      # radio mínimo de una esquina hacia dentro: el de la fresa


class Outliner:
    def __init__(self, maker, project: Callable[[], str], words: Callable[[], str], show: Callable[[str, str], None] | None = None) -> None:
        self.maker, self.project, self.words, self.show = maker, project, words, show
        self.plans: dict[str, tuple] = {}

    def plan(self, args: dict) -> dict:
        loop, holes, others, about, asks = self._shape(args)
        if gap := float(args.get("margin") or 0):
            loop = shape.inset(loop, gap)
        wide, tall = shape.span(loop)
        if min(wide, tall) < 5 or max(wide, tall) > 600:
            raise ValueError(f"El contorno saldría de {wide:.1f} x {tall:.1f} mm: revisa la medida o la unidad del archivo.")
        if shape.crosses(loop):
            raise ValueError("El contorno se cruza consigo mismo.")
        x0, y0 = box_of(loop)[:2]
        dx, dy = CENTER[0] - x0 - wide / 2, CENTER[1] - y0 - tall / 2
        put = lambda one: [(round(x + dx, 4), round(y + dy, 4)) for x, y in one]
        name = hashlib.sha1(repr((loop, holes)).encode()).hexdigest()[:8]
        self.plans[name] = put(loop), [put(h) for h in holes], self.words() if asks else None
        out: dict[str, Any] = {"plan": name, "size_mm": [round(wide, 2), round(tall, 2)], "area_cm2": round(abs(shape.area(loop)) / 100, 2),
                               "corners": len(loop), "cutouts": len(holes), **about,
                               "note": f"Las esquinas hacia dentro salen con el radio de la fresa: {THIN} mm o más."}
        try:
            picture = shape.drawing(loop, holes, others, Path(str(args.get("file") or args.get("name") or "Contorno")).name)
            out["_images"] = [shape.as_png(picture)]
            if self.show:
                file = Path(tempfile.gettempdir()) / f"kicad-ai-plano-{name}.pdf"
                picture.save(file, "PDF", resolution=100)
                self.show(str(file), "Plano de la placa")
        except ImportError:
            out["sin_plano"] = "En este equipo falta Pillow: di las medidas por escrito."
        out["next"] = ("Sale de una imagen: enséñale las medidas a la persona y pregúntale con ask_person si están bien. Cuando diga que sí, repite con plan."
                       if asks else "Míralo. Si es el contorno que va, repite con plan para ponerlo en la placa.")
        return out

    def _shape(self, args: dict):
        """(contorno, recortes, los demás para el dibujo, lo que se cuenta, si hay que preguntar)"""
        if args.get("points"):
            points = [(float(x), float(y)) for x, y in args["points"]]
            if len(points) < 3:
                raise ValueError("Hacen falta al menos tres puntos.")
            return points, [], [], {}, False
        if not args.get("name"):
            raise ValueError("Di de dónde sale: name y file de un contexto que dio la persona (context_list), o points.")
        from .. import contexto
        path = contexto._open(self.project(), args["name"], args.get("file") or "")
        kind = path.suffix.lower()
        if kind in shape.IMAGES:
            return shape.from_image(path, args.get("width"), args.get("height")), [], [], {}, True
        if kind == ".dxf":
            loops = shape.from_dxf(path)
        elif kind in shape.SOLIDS:
            mesh = shape.triangles(path)
            low, high = min(p[2] for t in mesh for p in t), max(p[2] for t in mesh for p in t)
            z = args.get("z")
            if z is None:
                told = []
                for k in (0.05, 0.25, 0.5, 0.75, 0.95):
                    at = low + (high - low) * k
                    told.append({"z": round(at, 2), "sizes": [[round(v, 2) for v in shape.span(one)] for one in shape.section(mesh, at)[:6]]})
                raise Choose({"heights": [round(low, 2), round(high, 2)], "sections": told,
                              "next": "Elige z, la altura donde va la placa dentro del 3D, y repite: verás el corte con sus contornos numerados."})
            loops = shape.section(mesh, float(z))
            if not loops:
                raise ValueError(f"A z={z} no hay nada: el 3D va de {low:.2f} a {high:.2f}.")
        else:
            raise ValueError("Vale una imagen, un DXF, un STL o un STEP.")
        pick = int(args.get("pick") or 0)
        if not 0 <= pick < len(loops):
            raise ValueError(f"pick va de 0 a {len(loops) - 1}.")
        box = box_of(loops[pick])
        inside = [one for i, one in enumerate(loops) if i != pick and (b := box_of(one)) and box[0] < b[0] and box[1] < b[1] and b[2] < box[2] and b[3] < box[3]]
        about = {"loops": [{"pick": i, "size_mm": [round(v, 2) for v in shape.span(one)]} for i, one in enumerate(loops[:20])]}
        holes = inside if args.get("cutouts", kind == ".dxf") else []
        return loops[pick], holes, loops[:20], about, False

    def put(self, name: str) -> dict:
        if name not in self.plans:
            raise ValueError("No hay ningún plano con ese nombre en esta conversación: hazlo primero.")
        loop, holes, asked = self.plans[name]
        if asked is not None and self.words() == asked:
            raise ValueError("La persona todavía no contestó sobre ese plano. Pregúntaselo con ask_person y espera su respuesta.")
        maker = self.maker
        layout: Layout = maker.read()
        edges = [{"a": list(a), "b": list(b)} for one in (loop, *holes) for a, b in zip(one, one[1:] + one[:1])]
        maker.start = len(maker.steps)
        try:
            maker._apply("contorno", {"clear": ["edge"], "edge": edges, "what": "poner el contorno"})
            x0, y0, x1, y1 = box_of(loop)
            maker.do("view", x0=x0, y0=y0, x1=x1, y1=y1)
        finally:
            maker.do("finish")
        out = {"size_mm": [round(x1 - x0, 2), round(y1 - y0, 2)], "next": "Ya está en la placa, sin guardar. Sigue con pcb_make sin size: coloca dentro de esa forma."}
        if layout.outline and layout.parts:
            out["ojo"] = "La placa ya tenía contorno y piezas: las piezas no se movieron. Con pcb_make y again se colocan en la forma nueva."
        return out


class Choose(Exception):
    """Falta elegir algo, y esto es lo que hay."""

    def __init__(self, told: dict) -> None:
        super().__init__("Falta elegir.")
        self.told = told


def register_outline_tool(tool, maker, project, words, show=None) -> Outliner:
    made = Outliner(maker, project, words, show)

    @tool("pcb_outline",
          "Placa irregular: saca su contorno de una imagen (la silueta, a la medida que digas), de un plano DXF, de un corte de un 3D (STL o STEP: la caja "
          "o el hueco donde va) o de unos puntos. Primero devuelve un plano con medidas y su nombre en plan, sin tocar nada; después, con solo plan, lo pone "
          "en la placa. Si salió de una imagen, la persona tiene que aprobar antes las medidas. Los archivos son los del contexto que ella dio (context_add).",
          {"name": {"type": "string", "description": "El contexto, como sale en context_list"}, "file": {"type": "string", "description": "El archivo dentro de él"},
           "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}, "description": "[x, y] en mm; y crece hacia abajo"},
           "width": {"type": "number", "description": "Imagen: ancho de la silueta en mm. Lo dice la persona"},
           "height": {"type": "number", "description": "Imagen: alto en mm, en lugar del ancho"},
           "z": {"type": "number", "description": "3D: altura del corte en mm desde el fondo de la pieza. Sin ella devuelve qué hay a varias alturas"},
           "pick": {"type": "integer", "description": "Qué contorno de los que salen: 0 el mayor. En una caja, 0 suele ser la pared de fuera y 1 el hueco"},
           "margin": {"type": "number", "description": "Juego en mm por cada lado para que entre en su hueco (0,3 a 0,5 en una caja impresa)"},
           "cutouts": {"type": "boolean", "description": "Los contornos de dentro son recortes de la placa"},
           "plan": {"type": "string", "description": "Pone en la placa el plano que ya se hizo"}})
    def _(args) -> Any:
        if args.get("plan"):
            return made.put(args["plan"])
        try:
            return made.plan(args)
        except Choose as need:
            return need.told
    return made


__all__ = ["Outliner", "register_outline_tool"]
