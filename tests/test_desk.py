"""Lo que la persona ve mientras la IA trabaja: lista de tareas, avance y datasheets."""

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from kicad_ai.desk import Desk

PNG = {"_images": [{"media_type": "image/png", "data": "aGk="}]}


class DeskTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        env = mock.patch.dict(os.environ, KICAD_AI_HOME=str(self.home / "datos"))
        env.start()
        self.addCleanup(env.stop)
        self.desk, self.seen = Desk(), []
        self.desk.say = self.seen.append

    def pages(self):
        for t in threading.enumerate():
            if t.name == "ver-datasheet":
                t.join(5)
        return [(e["title"], e["page"], e["first"]) for e in self.seen if e["type"] == "show"]

    def test_the_person_can_turn_the_pages(self):
        import pypdfium2
        from kicad_ai import desk
        pdf = self.home / "hoja.pdf"
        doc = pypdfium2.PdfDocument.new()
        for _ in range(3):
            doc.new_page(200, 100)
        doc.save(str(pdf))
        doc.close()
        for asked, given in ((2, 2), (9, 3), (0, 1)):
            page = desk.page_of(str(pdf), asked)
            self.assertEqual((page["page"], page["pages"]), (given, 3))
            self.assertTrue(Path(page["image"]).is_file())
        with self.assertRaises(FileNotFoundError):
            desk.page_of(str(self.home / "otra.pdf"), 1)

    def test_the_plan_reaches_the_panel_and_moves(self):
        out = self.desk.set_plan([{"text": " Leer  el datasheet ", "state": "done"}, {"text": "Dibujar", "state": "doing"},
                                  {"text": "", "state": "todo"}, {"text": "Revisar", "state": "raro"}])
        self.assertEqual(out, {"done": 1, "total": 3})
        self.assertEqual([s["text"] for s in self.seen[0]["steps"]], ["Leer el datasheet", "Dibujar", "Revisar"])
        self.assertEqual(self.seen[0]["steps"][2]["state"], "todo")
        self.desk.progress("Uniendo R1 con U2 · 4 de 12")
        self.assertEqual(self.seen[-1], {"type": "progress", "part": 0.25})
        self.desk.progress("Pasando el DRC")
        self.assertEqual(len(self.seen), 2)
        with self.assertRaises(ValueError):
            self.desk.set_plan([])

    def test_it_asks_with_options_to_choose(self):
        good = {"question": " ¿Qué  regulador? ", "options": [{"label": "Buck", "about": "90 %"}, {"label": "LDO"}, {"label": " "}]}
        out = self.desk.ask([good, {"question": "Sin nada que elegir", "options": [{"label": "Sí"}]}])
        self.assertEqual(out["asked"], 1)
        self.assertEqual(self.seen, [{"type": "ask", "questions": [{"question": "¿Qué regulador?", "options": [
            {"label": "Buck", "about": "90 %"}, {"label": "LDO", "about": ""}]}]}])
        with self.assertRaises(ValueError):
            self.desk.ask([])

    def test_an_unfinished_plan_survives_and_a_finished_one_does_not(self):
        self.desk.set_plan([{"text": "Dibujar", "state": "doing"}])
        self.desk.begin()
        self.assertTrue(self.desk.plan)
        self.desk.set_plan([{"text": "Dibujar", "state": "done"}])
        self.desk.begin()
        self.assertFalse(self.desk.plan)

    def test_it_asks_for_the_plan_once(self):
        self.assertIn("work_plan", self.desk.after("sch_look", {}, {"parts": []})["plan"])
        self.assertNotIn("plan", self.desk.after("sch_look", {}, {"parts": []}))

    def test_the_pages_it_reads_are_shown_with_the_name_of_the_part(self):
        pdf = self.home / "589f43.pdf"
        pdf.write_bytes(b"%PDF")
        with mock.patch("kicad_ai.components.pdf_image.page_image", return_value=PNG) as draw, \
                mock.patch("kicad_ai.clips.cut", return_value=[]):
            self.desk.after("datasheet_download", {"part": "AO3400A"}, {"path": str(pdf)})
            self.pages()
            self.desk.before("datasheet_read", {"path": str(pdf), "first_page": 1, "last_page": 40})
            shown = self.pages()
            self.assertEqual(shown[0], ("AO3400A", 1, True))
            self.assertEqual(shown[1:], [("AO3400A", n, n == 1) for n in range(1, 7)])
            self.assertEqual(draw.call_count, 6)        # la 1 ya estaba dibujada
        self.assertTrue(all(Path(e["image"]).is_file() for e in self.seen if e["type"] == "show"))

    def test_a_page_that_does_not_draw_changes_nothing(self):
        pdf = self.home / "malo.pdf"
        pdf.write_bytes(b"no")
        with mock.patch("kicad_ai.components.pdf_image.page_image", side_effect=RuntimeError):
            self.desk.before("datasheet_page_image", {"path": str(pdf), "page": 2})
            self.assertEqual(self.pages(), [])
        self.desk.before("datasheet_read", {"path": "no-existe.pdf"})

    def test_it_knows_what_was_finished(self):
        self.desk.after("sch_draw", {}, {"done": ["R1"]})
        self.desk.after("pcb_make", {}, {"no_cabe": "x", "errores": 0})
        self.assertEqual(self.desk.made, {"sch"})
        self.desk.after("pcb_make", {}, {"errores": 0})
        self.assertEqual(self.desk.made, {"sch", "pcb"})


if __name__ == "__main__":
    unittest.main()
