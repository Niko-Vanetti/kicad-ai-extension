# KiCad AI - asistente de diseño electrónico para KiCad
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lo que la persona coloca a mano se queda como lo dejó."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

from fakesheet import FakeEditor  # noqa: E402
from kicad_ai.draw import compact  # noqa: E402
from kicad_ai.draw.link import EditorLink  # noqa: E402
from kicad_ai.draw.sheet import LiveSheet, SheetError  # noqa: E402
from kicad_ai.draw.tools import draw_steps  # noqa: E402


def put(lib, ref, x, y):
    return {"do": "place", "lib": lib, "ref": ref, "x": x, "y": y, "value": "1k"}


class ByHandTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = mock.patch.dict(os.environ, KICAD_AI_HOME=home.name)
        env.start()
        self.addCleanup(env.stop)
        self.ed = FakeEditor()
        out = draw_steps(self.ed.link, [put("Test:Chip", "U1", 60, 80), put("Test:Chip", "U2", 200, 120),
                                        {"do": "connect", "from": "U1.OUT", "to": "U2.VDD"}], pause_s=0)
        self.assertNotIn("failed", out)

    def where(self):
        return {s["ref"]: tuple(s["at"]) for s in self.ed.state()["symbols"]}

    def test_tidying_leaves_it_where_it_was_put(self):
        self.ed.person_moves("U2", 0, 25.4)
        was = self.where()
        compact.tidy(LiveSheet(self.ed.link, 0))
        self.assertEqual(self.where(), was)

    def test_the_assistant_needs_to_be_asked_to_move_it(self):
        self.ed.person_moves("U2", 0, 25.4)
        was = self.where()
        out = draw_steps(self.ed.link, [{"do": "compact", "refs": ["U1", "U2"]}], pause_s=0)
        self.assertIn("a mano", str(out["failed"]))
        self.assertEqual(self.where(), was)
        out = draw_steps(self.ed.link, [{"do": "compact", "refs": ["U1", "U2"], "force": True}], pause_s=0)
        self.assertNotIn("failed", out)
        self.assertNotEqual(self.where(), was)

    def test_what_changes_during_a_touch_up_is_not_put_back(self):
        for turn in range(2):       # la segunda vez la pieza ya constaba como suya
            with self.subTest(turn=turn):
                sheet = LiveSheet(self.ed.link, 0)
                sheet.refresh()

                def work():
                    self.ed.person_moves("U2", 0, 12.7)
                    raise SheetError("no salió")

                was = self.where()["U2"]
                with self.assertRaises(SheetError):
                    sheet.keeping_nets(work, lambda: False)
                self.assertAlmostEqual(self.where()["U2"][1], was[1] + 12.7)

    def test_it_is_remembered_another_day(self):
        self.ed.person_moves("U2", 0, 25.4)
        hand = LiveSheet(self.ed.link, 0).refresh()["hand"]
        self.assertTrue(hand)
        self.assertEqual(EditorLink().keep_hand("C:/p/demo.kicad_sch", []), hand)
        self.assertEqual(EditorLink().keep_hand("C:/p/otra.kicad_sch", []), set())


if __name__ == "__main__":
    unittest.main()
