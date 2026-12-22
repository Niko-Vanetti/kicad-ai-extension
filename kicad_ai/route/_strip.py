"""Quita las pistas y vías sin bloquear de unas redes. Corre con el Python de KiCad:
python _strip.py placa.kicad_pcb redes.json"""

import json
import sys

import pcbnew

board = pcbnew.LoadBoard(sys.argv[1])
with open(sys.argv[2], encoding="utf-8") as fh:
    nets = set(json.load(fh))
for item in list(board.GetTracks()):
    if item.GetNetname() in nets and not item.IsLocked():
        board.Delete(item)
board.Save(sys.argv[1])
