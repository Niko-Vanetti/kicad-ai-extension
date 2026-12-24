"""Pruebas de los pasos que cuenta el chat (kicad_ai/activity.py)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kicad_ai.activity import Narrator, describe, summarize  # noqa: E402
from kicad_ai.agent import ChatController  # noqa: E402

ACTIVITIES = {"web", "parts", "sheet", "calc", "sim", "route", "check", "read", "fab", "firmware",
              "draw"}


class DescribeTests(unittest.TestCase):
    def test_every_tool_has_its_own_kind_of_work(self):
        for tool in ChatController()._tools:
            self.assertIn(describe(tool.name, {})["activity"], ACTIVITIES, tool.name)

    def test_it_says_what_is_being_looked_for(self):
        self.assertEqual(describe("search_web", {"query": "1N4148 datasheet"}),
                         {"activity": "web", "label": "Buscando en internet",
                          "detail": "«1N4148 datasheet»"})
        self.assertEqual(describe("WebFetch", {"url": "https://www.ti.com/lit/ds/x.pdf"})["detail"],
                         "ti.com")
        self.assertEqual(describe("datasheet_read", {"path": "C:\\d\\esp32.pdf", "first_page": 3,
                                                     "last_page": 5})["detail"],
                         "esp32.pdf, páginas 3 a 5")
        self.assertEqual(describe("calc_led_resistor", {"supply_v": 5, "led_vf": 2, "led_ma": 10})
                         ["detail"], "5 V · 10 mA")
        self.assertEqual(describe("sch_draw", {"steps": [1, 2]})["detail"], "2 pasos")

    def test_odd_arguments_do_not_break_it(self):
        for args in (None, [], "x", {"query": 3, "steps": 4}):
            self.assertIn("label", describe("sch_draw", args))


class SummaryTests(unittest.TestCase):
    def test_only_what_the_tool_returned_is_told(self):
        self.assertEqual(summarize("sch_find_symbol", {}, {"matches": [1, 2, 3]}), "3 resultados")
        self.assertEqual(summarize("sch_check", {}, {"violations": []}), "sin avisos")
        self.assertEqual(summarize("calc_i2c_pullup", {"vdd": 3.3}, {"r_ohm": 4700.0}), "4,7 kΩ")
        self.assertEqual(summarize("rules_list", {}, {"otra": 1}), "")
        self.assertEqual(summarize("sch_draw", {}, {"done": 2}), "2 pasos hechos")
        self.assertEqual(summarize("sch_draw", {}, {"done": 0, "failed": [1, 2]}),
                         "no salió ningún paso")
        self.assertEqual(summarize("sch_draw", {}, {"done": 1, "failed": [1]}),
                         "1 paso hecho · 1 sin hacer")

    def test_a_part_that_is_not_ready_does_not_look_done(self):
        for result, wanted in (
                ({"saved": False, "missing": ["a", "b"], "checks": []}, "aún no vale: 2 puntos del datasheet sin hacer"),
                ({"saved": False, "checks": [{"passed": True}, {"passed": False}]}, "aún no vale: 1 prueba no pasa")):
            self.assertEqual(summarize("component_build", {}, result), wanted)

    def test_steps_are_numbered_and_closed_in_order(self):
        story = Narrator()
        story.begin()
        one = story.follow({"type": "tool_call", "name": "sch_look", "input": {}})
        two = story.follow({"type": "tool_call", "name": "sch_check", "input": {}})
        self.assertEqual((one["step"], two["step"], story.current), (1, 2, 2))
        story.finished("sch_look", {}, {"parts": [1]})
        end = story.follow({"type": "tool_result", "name": "sch_look", "ok": True})
        self.assertEqual((end["step"], end["summary"]), (1, "1 pieza"))
        self.assertEqual([e["step"] for e in story.close()], [2])
        self.assertIsNone(story.current)


if __name__ == "__main__":
    unittest.main()
