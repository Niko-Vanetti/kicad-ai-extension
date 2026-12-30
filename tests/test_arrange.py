# KiCad AI - asistente de diseño electrónico para KiCad
# SPDX-License-Identifier: GPL-3.0-or-later
"""Los bloques quedan juntos y alineados sin que nadie lo pida, y sin cambiar conexiones."""

import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

from fakesheet import FakeEditor  # noqa: E402
from kicad_ai.draw import arrange, tree  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet  # noqa: E402
from kicad_ai.draw.tools import draw_steps  # noqa: E402

PAGE = (297.0, 210.0)


def apart(boxes):
    return not any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
                   for i, a in enumerate(boxes) for b in boxes[:i])


class PlanTests(unittest.TestCase):
    def moved(self, boxes, fixed=()):
        moves = arrange.plan(boxes, PAGE, list(fixed))
        return moves and [(b[0] + m[0], b[1] + m[1], b[2] + m[0], b[3] + m[1]) for b, m in zip(boxes, moves)]

    def test_scattered_blocks_come_together(self):
        boxes = [(15, 15, 55, 45), (120, 80, 200, 160), (240, 20, 280, 60), (20, 160, 60, 190)]
        new = self.moved(boxes)
        self.assertTrue(apart(new))
        self.assertLess(arrange._room(new), 0.6 * arrange._room(boxes))
        self.assertIsNone(self.moved(new))              # y ahí se quedan

    def test_they_go_to_the_top_left_corner(self):
        new = self.moved([(150, 100, 190, 130), (192, 100, 240, 130)])
        self.assertLess(min(b[0] for b in new), 16)
        self.assertLess(min(b[1] for b in new), 16)

    def test_nothing_lands_on_what_stays(self):
        stays = (100, 60, 190, 140)
        new = self.moved([(15, 15, 40, 35), (250, 15, 280, 35), (15, 170, 40, 190)], [stays])
        self.assertTrue(new is None or apart([*new, stays]))


class SettleTests(unittest.TestCase):
    def setUp(self):
        self.ed = FakeEditor()

    def blocks(self):
        steps = []
        for i, (x, y) in enumerate(((40, 40), (250, 40), (40, 150), (150, 150)), 1):
            steps += [{"do": "place", "lib": "Device:R", "ref": f"R{i}", "x": x, "y": y, "value": "1k"},
                      {"do": "power", "name": "+5V", "pin": f"R{i}.1"}, {"do": "label", "pin": f"R{i}.2", "text": f"N{i}"},
                      {"do": "block", "title": f"Bloque {i}", "refs": [f"R{i}"]}]
        self.assertNotIn("failed", draw_steps(self.ed.link, steps, pause_s=0))

    def frames(self):
        return [o["box"] for o in self.ed.state()["others"] if o["kind"] == "frame"]

    def test_the_sheet_ends_ordered(self):
        self.blocks()
        before, nets = self.frames(), LiveSheet.pins_joined(self.ed.state())
        self.assertEqual(self.ed.link.dirty, {"/"})
        self.assertEqual(arrange.settle(self.ed.link, 0), ["/"])
        after = self.frames()
        self.assertEqual((len(after), self.ed.link.dirty), (4, set()))
        self.assertTrue(apart(after))
        self.assertLess(arrange._room(after), 0.5 * arrange._room(before))
        self.assertEqual(LiveSheet.pins_joined(self.ed.state()), nets)
        self.assertEqual({t: r for t, r in tree.titles_of(self.ed.state()).items()}, {f"Bloque {i}": [f"R{i}"] for i in range(1, 5)})
        self.assertEqual(arrange.settle(self.ed.link, 0), [])

    def test_blocks_from_before_do_not_move(self):
        self.blocks()
        self.ed.link.blocks.clear()
        before = self.frames()
        arrange.settle(self.ed.link, 0)
        self.assertEqual(self.frames(), before)

    def test_a_later_touch_up_is_ordered_too(self):
        self.blocks()
        arrange.settle(self.ed.link, 0)
        draw_steps(self.ed.link, [{"do": "compact"}], pause_s=0)
        self.assertEqual(self.ed.link.dirty, {"/"})

    def test_a_renamed_block_leaves_no_empty_frame(self):
        self.blocks()
        self.ed.link.do("block", x0=100, y0=80, x1=140, y1=100, text="Viejo")
        arrange.settle(self.ed.link, 0)
        self.assertNotIn("Viejo", tree.titles_of(self.ed.state()))


if __name__ == "__main__":
    unittest.main()
