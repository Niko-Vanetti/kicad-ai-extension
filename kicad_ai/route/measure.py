"""Avisos de una placa como JSON, en un proceso aparte para medir varias a la vez:
python -m kicad_ai.route.measure placa.kicad_pcb salida.json"""

from __future__ import annotations

import json
import sys

from ..problems import board_problems
from ..sim.board import Board


def main(argv: list[str]) -> int:
    out = board_problems(Board.from_pcb_file(argv[0]))
    with open(argv[1], "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
