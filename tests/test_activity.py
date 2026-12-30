"""Pruebas de los pasos que cuenta el chat (kicad_ai/activity.py)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kicad_ai.activity import Narrator, describe, outcome, summarize  # noqa: E402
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
        self.assertEqual(summarize("sch_check", {}, {"errors": [], "warnings": []}), "sin errores")
        self.assertEqual(summarize("sch_check", {}, {"errors": [{}] * 18, "warnings": [{}]}), "18 errores · 1 aviso")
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

    def test_a_drawing_not_saved_yet_is_not_an_unfinished_part(self):
        self.assertNotIn("aún no vale", summarize("sch_draw", {}, {"saved": False, "done": [1, 2]}))

    def test_a_fault_is_not_mixed_with_a_correction_or_a_search(self):
        """Solo es «retry» o «missing» lo que la herramienta dijo a propósito; lo demás es un fallo."""
        from kicad_ai.draw.link import EditorTimeout
        from kicad_ai.layout.rules import __name__ as ours
        space = {"__name__": ours, "EditorTimeout": EditorTimeout}

        def kind(code, name="part_make", args=None, where=ours):
            try:
                exec(code, {**space, "__name__": where})
            except Exception as exc:
                return outcome(name, args or {}, exc)
        self.assertEqual(kind("raise ValueError('«x» no está en la página 33. Vuelve a leerla')"), "retry")
        self.assertEqual(kind("raise KeyError('No encuentro C_9')"), "missing")
        self.assertEqual(kind("raise RuntimeError('No encuentro el proyecto «x».')"), "missing")
        self.assertEqual(kind("raise EditorTimeout('El editor no contestó a tiempo.')"), "error")
        self.assertEqual(kind("raise RuntimeError('KiCad dejó de responder.')"), "error")
        # Un fallo de programación también es ValueError o KeyError, pero nadie lo dijo a propósito.
        self.assertEqual(kind("int('x')"), "error")
        self.assertEqual(kind("{}['x']"), "error")
        self.assertEqual(kind("raise ValueError('x')", where="json.decoder"), "error")
        gone = "raise FileNotFoundError('No encuentro el archivo: C:/d/a.pdf')"
        self.assertEqual(kind(gone, args={"path": "C:/d/a.pdf"}), "missing")
        self.assertEqual(kind("raise FileNotFoundError('No encontré kicad-cli.')", args={"path": "C:/d/a.pdf"}),
                         "error")
        from urllib.error import HTTPError
        for code, how in ((403, "missing"), (404, "missing"), (500, "error")):
            self.assertEqual(outcome("datasheet_download", {}, HTTPError("u", code, "x", None, None)), how)
        self.assertEqual(kind("1/0", name="calc_led_resistor"), "retry")
        self.assertEqual(kind("1/0"), "error")

    def test_a_correction_that_worked_closes_the_earlier_tries(self):
        narrator = Narrator()

        def step(part, result=None, error=None):
            args = {"mpn": part}
            narrator.follow({"type": "tool_call", "name": "part_make", "input": args})
            if error:
                try:
                    exec("raise ValueError(e)", {"__name__": "kicad_ai.x", "e": error})
                except ValueError as exc:
                    narrator.failed("part_make", args, exc)
            elif result is not None:
                narrator.finished("part_make", args, result)
            return narrator.follow({"type": "tool_result", "name": "part_make", "ok": result is not None})
        self.assertEqual(step("P4", error="mal")["outcome"], "retry")
        self.assertEqual(step("P4")["outcome"], "retry")            # no llegó a correr
        self.assertNotIn("fixes", step("C6", {"saved": True}))      # otra pieza no lo arregla
        self.assertEqual(step("P4", {"saved": False, "missing": ["a"]})["outcome"], "retry")
        done = step("P4", {"saved": True})
        self.assertEqual((done["fixes"], "outcome" in done), ([1, 2, 4], False))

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
