"""Casos que reproducen los fallos de kicad_ai/draw/ descritos en docs/relevo-duet.md.

Se corre desde la raíz del repositorio, con el código de la rama del PC:
    python docs/revision-draw/casos.py
Usa el editor de mentira de tests/fakesheet.py. Los casos 3 y 4 fuerzan que no haya
camino o hueco libre (es lo que pasa en una zona llena); los demás son tal cual.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from fakesheet import FakeEditor
from kicad_ai.draw.tools import draw_steps
from kicad_ai.draw import wiring

def draw(ed, *steps):
    return draw_steps(ed.link, list(steps), pause_s=0)

def net(ed, pin):
    return sorted(p for p in ed.nets()[pin])

print("== 1. Etiqueta en medio de un cable: al mover la pieza se pierde el nombre de red")
ed = FakeEditor()
draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100},
         {"do": "place", "lib": "Device:R", "ref": "R2", "x": 130, "y": 100},
         {"do": "place", "lib": "Device:R", "ref": "R3", "x": 160, "y": 140},
         {"do": "connect", "from": "R1.1", "to": "R2.1"},
         {"do": "label", "pin": "R3.1", "text": "SDA"})
# La persona pone la etiqueta SDA en medio del cable R1.1-R2.1 (KiCad no parte el cable ahí).
w = max(ed.wires.values(), key=lambda w: abs(w["a"][0] - w["b"][0]) + abs(w["a"][1] - w["b"][1]))
mid = wiring.mm(wiring.cell(((w["a"][0] + w["b"][0]) / 2, (w["a"][1] + w["b"][1]) / 2)))
ed.do({"op": "label", "text": "SDA", "kind": "local", "x": mid[0], "y": mid[1]})
print("  antes :", net(ed, "R1.1"))
out = draw(ed, {"do": "move", "ref": "R1", "x": 100, "y": 115})
print("  después de mover R1:", net(ed, "R1.1"), "| R3.1:", net(ed, "R3.1"), "| fallos:", out.get("failed"))

print("== 2. Dos pines de la misma pieza unidos entre sí: al moverla quedan sueltos")
ed = FakeEditor()
draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100},
         {"do": "place", "lib": "Device:C", "ref": "C1", "x": 130, "y": 100},
         {"do": "connect", "from": "R1.1", "to": "R1.2"},
         {"do": "connect", "from": "R1.2", "to": "C1.1"})
print("  antes :", net(ed, "R1.1"))
out = draw(ed, {"do": "move", "ref": "R1", "x": 100, "y": 125})
print("  después de mover R1:", net(ed, "R1.1"), "| R1.2:", net(ed, "R1.2"), "| C1.1:", net(ed, "C1.1"))
print("  resultado:", {k: v for k, v in out.items() if k in ("failed", "unconnected_pins", "loose")})
ends = [tuple(p) for w in ed.wires.values() for p in (w["a"], w["b"])]
pins = [tuple(p["at"]) for s in ed.state()["symbols"] for p in s["pins"]]
print("  extremos de cable sueltos:", [e for e in ends if ends.count(e) == 1 and e not in pins])

print("== 3. Unión por etiqueta cuando no cabe el cable: dos pines con el mismo nombre")
import kicad_ai.draw.sheet as sheet_mod
from fakesheet import LIBS
LIBS["Test:DOBLE"] = ((-2.54, -2.54, 2.54, 2.54),
                      {"1": ("IN", -5.08, -1.27), "2": ("IN", -5.08, 1.27)}, "U")
real = wiring.find_path
wiring.find_path = lambda *a, **k: None          # como si no hubiera camino limpio
try:
    ed = FakeEditor()
    out = draw(ed, {"do": "place", "lib": "Test:DOBLE", "ref": "U1", "x": 100, "y": 100},
                   {"do": "place", "lib": "Device:R", "ref": "R1", "x": 70, "y": 80},
                   {"do": "place", "lib": "Device:R", "ref": "R2", "x": 70, "y": 120},
                   {"do": "connect", "from": "U1.1", "to": "R1.1"},
                   {"do": "connect", "from": "U1.2", "to": "R2.1"})
finally:
    wiring.find_path = real
print("  etiquetas:", sorted(la["text"] for la in ed.labels.values()))
print("  red de R1.1:", net(ed, "R1.1"), "(se pidió R1.1-U1.1 y R2.1-U1.2 por separado)")

print("== 1b. La misma etiqueta en medio del cable, pero borrando R2")
ed = FakeEditor()
draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100},
         {"do": "place", "lib": "Device:R", "ref": "R2", "x": 130, "y": 100},
         {"do": "place", "lib": "Device:R", "ref": "R3", "x": 160, "y": 140},
         {"do": "connect", "from": "R1.1", "to": "R2.1"},
         {"do": "label", "pin": "R3.1", "text": "SDA"})
w = max(ed.wires.values(), key=lambda w: abs(w["a"][0] - w["b"][0]) + abs(w["a"][1] - w["b"][1]))
mid = wiring.mm(wiring.cell(((w["a"][0] + w["b"][0]) / 2, (w["a"][1] + w["b"][1]) / 2)))
ed.do({"op": "label", "text": "SDA", "kind": "local", "x": mid[0], "y": mid[1]})
print("  antes :", net(ed, "R1.1"))
out = draw(ed, {"do": "delete", "refs": ["R2"]})
print("  después de borrar R2:", net(ed, "R1.1"), "| R3.1:", net(ed, "R3.1"))

print("== 4. Símbolo de alimentación sin hueco: se pone en un sitio fijo sin mirar")
ed = FakeEditor()
draw(ed, {"do": "place", "lib": "Device:R", "ref": "R1", "x": 100, "y": 100},
         {"do": "place", "lib": "Device:R", "ref": "R5", "x": 80, "y": 120},
         {"do": "place", "lib": "Device:R", "ref": "R6", "x": 120, "y": 120})
s = next(x for x in ed.state()["symbols"] if x["ref"] == "R1")
px, py = next(p["at"] for p in s["pins"] if p["num"] == "2")
y = round(py + 4 * wiring.GRID, 4)
r5 = next(x for x in ed.state()["symbols"] if x["ref"] == "R5")
r6 = next(x for x in ed.state()["symbols"] if x["ref"] == "R6")
a5 = next(p["at"] for p in r5["pins"] if p["num"] == "1")
a6 = next(p["at"] for p in r6["pins"] if p["num"] == "1")
# Otra red (R5.1-R6.1) pasa por debajo de R1, justo por el sitio fijo.
ed.do({"op": "wire", "points": [a5, [a5[0], y], [a6[0], y], a6]})
real = sheet_mod._touch
sheet_mod._touch = lambda a, b: True            # zona llena: ningún hueco libre
try:
    out = draw(ed, {"do": "power", "name": "GND", "pin": "R1.2"})
finally:
    sheet_mod._touch = real
print("  red de R5.1:", net(ed, "R5.1"))
