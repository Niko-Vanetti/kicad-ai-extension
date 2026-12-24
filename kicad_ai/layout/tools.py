"""Herramientas del chat para las reglas de layout de los datasheets."""

from __future__ import annotations

import re

from ..components.datasheet import read_pdf_text
from ..fab.service import board_path_from
from ..sim.board import Board
from .rules import PLACEMENT, ROUTING, evaluate, rules_of, save_rules

LAYOUT_RE = re.compile(
    r"layout|land pattern|footprint|placement|place the|as close as|thermal (via|pad)|exposed pad|"
    r"keep-?out|ground plane|board edge|pcb edge|recommended pcb|decoupling|bypass|antenna", re.I)

# Renglón de índice: «8.4 Layout Guidelines ........ 41»
INDEX_LINE_RE = re.compile(r"(?:\.[ \t]?){5,}[ \t]*\d+")


def layout_pages(path: str, limit: int = 8) -> dict:
    """Páginas del PDF que hablan de layout, con su texto."""
    doc = read_pdf_text(path, max_chars=2_000_000)
    scored = []
    for p in doc["pages"]:
        if len(INDEX_LINE_RE.findall(p["text"])) >= 5:
            continue  # el índice nombra los apartados, pero no trae ninguna regla
        words = {m.group(0).lower() for m in LAYOUT_RE.finditer(p["text"])}
        if words:
            strong = bool(re.search(r"layout (guid|consider|recommend|example)|land pattern|"
                                    r"recommended pcb|pcb layout", p["text"], re.I))
            scored.append((not strong, -len(words), p["page"], p["text"], sorted(words)))
    top = sorted(sorted(scored)[:limit], key=lambda t: t[2])
    return {"file": doc["file"], "page_count": doc["page_count"],
            "pages": [{"page": n, "words": w, "text": t[:6000]} for _, _, n, t, w in top],
            "hint": "Los dibujos (vías, cobre, ejemplo de layout) no salen como texto. Mira con "
                    "datasheet_page_image las páginas que tengan una figura de layout; no "
                    "deduzcas el dibujo por el texto."}


def register_layout_tools(tool, bridge) -> None:
    pcb = {"pcb_path": {"type": "string",
                        "description": "Ruta del .kicad_pcb. Vacío = la placa abierta en KiCad."}}

    @tool("datasheet_layout_pages",
          "Busca en un datasheet (PDF) las páginas con reglas de layout: colocación, borde de "
          "placa, antena, vías térmicas, anchos y distancias. Úsala antes de colocar o rutear "
          "una pieza.", {"path": {"type": "string", "description": "Ruta del PDF"}}, ["path"])
    def _(args):
        return layout_pages(args["path"])

    @tool("layout_rules_save",
          "Guarda junto a la placa las reglas de layout que leíste en un datasheet, con su cita "
          "literal. Con pdf y page se comprueba que la cita esté en esa página; si no está, se "
          "rechaza. No inventes números: si dice «lo más cerca posible», guarda near sin value y "
          "layout_check dará la distancia actual. Si cuentas vías en una figura, la cita es el "
          "título de la figura y marcas figure. Los demás tipos necesitan su número. "
          "Colocación: near (value = mm máximos de ref a to/to_pad), far (mm mínimos), same_side, edge. Ruteo: min_width, "
          "clearance, max_length (mm), max_vias, layer (layers), thermal_vias (pad y value = "
          "vías mínimas).",
          {**pcb, "rules": {"type": "array", "items": {
              "type": "object", "required": ["ref", "kind", "source"], "properties": {
                  "ref": {"type": "string", "description": "Pieza de la placa, p. ej. C5"},
                  "kind": {"type": "string", "enum": sorted(PLACEMENT | ROUTING)},
                  "value": {"type": "number"}, "to": {"type": "string"},
                  "to_pad": {"type": "string"}, "pad": {"type": "string"},
                  "nets": {"type": "array", "items": {"type": "string"}},
                  "layers": {"type": "array", "items": {"type": "string"}},
                  "source": {"type": "object", "required": ["document", "quote"], "properties": {
                      "document": {"type": "string"}, "quote": {"type": "string"},
                      "page": {"type": "integer"}, "pdf": {"type": "string"},
                      "figure": {"type": "boolean", "description": "El valor lo contaste en "
                                 "una figura; en quote va su título literal"}}}}}}}, ["rules"])
    def _(args):
        return save_rules(board_path_from(bridge, args.get("pcb_path")), args["rules"])

    @tool("layout_check",
          "Comprueba la colocación y el ruteo contra las reglas de cada pieza: conectores en el "
          "borde según el plano del fabricante, antena del ESP32, las que trae cada pieza de la "
          "biblioteca y las que guardaste de los datasheets. Donde falla da un sitio sugerido. Hazlo antes de rutear.", pcb)
    def _(args):
        path = board_path_from(bridge, args.get("pcb_path"))
        board = Board.from_pcb_file(path)
        found = evaluate(board, rules_of(board, path))
        return {"fallan": [f.to_dict() for f in found if f.ok is False],
                "cumplen": [f"{f.measured} (pide {f.limit})" for f in found if f.ok],
                "sin_comprobar": [f"{f.ref}: {f.measured}" for f in found if f.ok is None],
                "nota": "Los sitios sugeridos no cambian la placa: márcalos con live_recommend "
                        "(kind move) y la persona aprueba. Si «turns» es verdadero, también hay "
                        "que girar la pieza a rotation_deg y eso lo hace la persona."}
