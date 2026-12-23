"""Prueba al azar del ruteo a la vista: kicad_ai/route/steps.py y kicad_ai/live/route_play.py.

Cada semilla inventa una placa con pads, una ruta de partida (con tramos que sobran) y una
ruta nueva, con vías donde cambia de capa. Se comprueba:
- que aplicar el plan entero deja exactamente el cobre de la ruta nueva;
- que cada operación de una red sale de un pad o de cobre ya puesto;
- que un grupo nunca mezcla redes;
- que, con pasos, «Atrás», pausas, paradas y KiCad ocupado al azar, la placa tiene siempre el
  cobre de partida más los grupos puestos, y que deshacerlo todo devuelve la de partida.
"""

from __future__ import annotations

import json
import random
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from kicad_ai.live.route_play import BUSY, CONFLICT, DONE, STOPPED
from kicad_ai.live.session import LiveSession
from kicad_ai.route.steps import copper_keys, route_plan, snapshot_key
from kicad_ai.sim.board import Board

from test_route_play import fake_copper, fake_from_pcb
from test_route_steps import apply_plan

G = 1.27            # rejilla de la placa inventada, en mm


def _seg(a, b, net, layer, w):
    return (f'(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {w}) (layer "{layer}") '
            f'(net "{net}"))\n')


def _via(p, net):
    return f'(via (at {p[0]} {p[1]}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "{net}"))\n'


def _path(rnd, a, b):
    """Un camino en L o en escalera de a a b, en puntos de la rejilla."""
    pts = [a]
    x, y = a
    for _ in range(rnd.randint(0, 2)):
        if rnd.random() < 0.5:
            x = rnd.randint(min(x, b[0]), max(x, b[0]))
        else:
            y = rnd.randint(min(y, b[1]), max(y, b[1]))
        if (x, y) != pts[-1]:
            pts.append((x, y))
    for p in ((b[0], y), b):
        if p != pts[-1]:
            pts.append(p)
    # Quita tramos que no son rectos (al moverse en x e y a la vez no puede pasar aquí).
    return pts


def _route(rnd, net, pads, width):
    """Tramos y vías que unen los pads de una red, en cadena; a veces baja a B.Cu."""
    segs, vias = [], []
    for a, b in zip(pads, pads[1:]):
        pts = _path(rnd, a, b)
        layer = "F.Cu"
        for i, (p, q) in enumerate(zip(pts, pts[1:])):
            if i and rnd.random() < 0.3:          # cambio de capa en la esquina, con vía
                vias.append(p)
                layer = "B.Cu" if layer == "F.Cu" else "F.Cu"
            segs.append((p, q, layer))
        if layer == "B.Cu":                       # el pad es de F.Cu: se vuelve con otra vía
            vias.append(pts[-1])
    mm = lambda p: (round(p[0] * G, 3), round(p[1] * G, 3))
    # Un camino puede pisarse a sí mismo; el ruteo no pone dos veces el mismo tramo.
    once = {(*sorted((a, b)), layer): (a, b, layer) for a, b, layer in segs}
    text = "".join(_seg(mm(a), mm(b), net, layer, width) for a, b, layer in once.values())
    text += "".join(_via(mm(p), net) for p in dict.fromkeys(vias))
    return text


def random_boards(rnd: random.Random) -> tuple[str, str]:
    nets = [f"/N{i}" for i in range(rnd.randint(2, 5))] + rnd.sample(["+3V3", "/SW", "GND"], 2)
    used: set = set()
    pads: dict[str, list] = {}
    for net in nets:
        pads[net] = []
        while len(pads[net]) < rnd.randint(2, 4):
            p = (rnd.randint(2, 60), rnd.randint(2, 40))
            if p not in used:
                used.add(p)
                pads[net].append(p)
    fps = "".join(
        f'(footprint "P" (layer "F.Cu") (at 0 0) (property "Reference" "P{k}" (at 0 0 0) '
        f'(layer "F.SilkS")) (pad "1" smd rect (at {round(p[0] * G, 3)} {round(p[1] * G, 3)}) '
        f'(size 0.6 0.6) (layers "F.Cu") (net "{net}")))\n'
        for k, (net, p) in enumerate((n, p) for n in nets for p in pads[n]))
    before, after = "", ""
    for net in nets:
        width = rnd.choice([0.2, 0.25, 0.5])
        new = _route(rnd, net, pads[net], width)
        old = _route(rnd, net, list(reversed(pads[net])), width)
        choice = rnd.random()
        if choice < 0.3:            # sin ruta antes: completar
            after += new
        elif choice < 0.6:          # ruta vieja que se cambia por otra
            before += old
            after += new
        elif choice < 0.8:          # se queda igual
            before += new
            after += new
        else:                       # media ruta antes y se completa
            lines = new.splitlines(keepends=True)
            before += "".join(lines[: len(lines) // 2])
            after += new
    head = '(kicad_pcb (version 20250901) (generator "pcbnew")\n  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
    return head + fps + before + ")\n", head + fps + after + ")\n"


class RandomRouteTests(unittest.TestCase):
    SEEDS = 60

    def files(self, tmp: Path, seed: int) -> tuple[Path, Path]:
        before, after = random_boards(random.Random(seed))
        src = tmp / f"placa{seed}.kicad_pcb"
        src.write_text(before, encoding="utf-8")
        dest = tmp / f"ruteo{seed}"
        dest.mkdir()
        proposal = dest / src.name
        proposal.write_text(after, encoding="utf-8")
        (dest / "informe.json").write_text(json.dumps({"origen": str(src)}), encoding="utf-8")
        return src, proposal

    def test_random_plans_rebuild_the_route_exactly(self):
        with tempfile.TemporaryDirectory() as name:
            tmp = Path(name)
            for seed in range(self.SEEDS):
                src, proposal = self.files(tmp, seed)
                size = random.Random(seed).randint(1, 5)
                plan = route_plan(str(src), str(proposal), group_size=size)
                before = Board.from_pcb_file(str(src))
                target = copper_keys(Board.from_pcb_file(str(proposal)))
                self.assertEqual(apply_plan(before, plan), target, seed)
                for g in plan["grupos"]:
                    self.assertLessEqual(len(g["ops"]), size, seed)
                    nets = {op["args"].get("net") for op in g["ops"] if op["op"] != "delete_copper"}
                    nets |= {i["net"] for op in g["ops"] if op["op"] == "delete_copper"
                             for i in op["args"]["items"]}
                    self.assertEqual(nets, {g["red"]}, seed)
                self.check_growth(before, plan, seed)

    def check_growth(self, before: Board, plan: dict, seed: int) -> None:
        """Cada pista o vía nueva toca un pad, cobre que se queda o algo ya puesto."""
        removed = Counter()
        for g in plan["grupos"]:
            for op in g["ops"]:
                if op["op"] == "delete_copper":
                    removed.update(snapshot_key(i) for i in op["args"]["items"])
        for net in {g["red"] for g in plan["grupos"]}:
            reached = {(round(p.x, 3), round(p.y, 3)) for p in before.pads_of(net)}
            for key, n in (copper_keys(before) - removed).items():
                if key[1] == net:
                    reached |= ({key[2]} if key[0] == "via" else {key[3], key[4]})
            for g in plan["grupos"]:
                if g["red"] != net:
                    continue
                for op in g["ops"]:
                    a = op["args"]
                    if op["op"] == "add_track":
                        pts = {tuple(p) for p in a["points"]}
                    elif op["op"] == "add_via":
                        pts = {(a["x_mm"], a["y_mm"])}
                    else:
                        continue
                    # Una pista de varios puntos puede tocar lo alcanzado en cualquiera de ellos.
                    self.assertTrue(pts & reached, (seed, net, op))
                    reached |= pts

    def test_random_controls_keep_the_board_consistent(self):
        with tempfile.TemporaryDirectory() as name:
            tmp = Path(name)
            for seed in range(self.SEEDS):
                rnd = random.Random(1000 + seed)
                src, proposal = self.files(tmp, seed)
                board = fake_from_pcb(src)
                session = LiveSession(board)
                session.refresh()
                player = session.load_route(str(proposal), group_size=rnd.randint(1, 4),
                                            delay_s=0.0)
                session.approve_plan(player.plan_id)
                start = fake_copper(board)
                plan = player.plan
                for _ in range(rnd.randint(5, 40)):
                    action = rnd.choice(["step"] * 5 + ["back", "back", "pause", "busy", "stop"])
                    if action == "step":
                        player.step()
                    elif action == "back":
                        player.back()
                    elif action == "pause":
                        player.pause()
                        player.resume()
                        player.pause()
                    elif action == "busy":
                        board.busy = True
                        open_ = player.next < len(plan["grupos"]) and player.state not in (DONE, STOPPED)
                        self.assertFalse(player.step())
                        if open_:
                            self.assertEqual(player.state, BUSY)
                        board.busy = False
                    else:
                        player.stop()
                    self.assertNotIn(player.state, (CONFLICT,), seed)
                    partial = dict(plan, grupos=plan["grupos"][:player.next])
                    expected = apply_plan(Board.from_pcb_file(str(src)), partial)
                    self.assertEqual(fake_copper(board), expected, (seed, action, player.next))
                    if player.state == STOPPED:
                        self.assertFalse(player.step())
                        self.assertEqual(player.state, STOPPED)
                        break
                if player.state != STOPPED:
                    while player.step():
                        pass
                    self.assertEqual(player.state, DONE, seed)
                    self.assertEqual(fake_copper(board),
                                     copper_keys(Board.from_pcb_file(str(proposal))), seed)
                while player.applied:
                    self.assertTrue(player.back()["ok"], seed)
                self.assertEqual(fake_copper(board), start, seed)


if __name__ == "__main__":
    unittest.main()
