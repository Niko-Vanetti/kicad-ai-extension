"""Módulos ya hechos (ESC, BEC, GPS, cargadores...) acoplados a la placa.

La IA lee el datasheet del módulo y lo describe (spec.py). Con esa
descripción se eligen las piezas de KiCad que lo reciben (mating.py), se
añade su hoja jerárquica al esquema (schematic.py), se coloca en la PCB con
cada pad bajo su pin (pcb.py) y se simula con un modelo de comportamiento
(sim.py). Las medidas se revisan con las tolerancias de la fábrica (fab.py).
"""
