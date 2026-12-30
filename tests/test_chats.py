"""La conversación de cada proyecto sobrevive a cerrar KiCad, a un apagón y a cambiar de IA."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kicad_ai import chats
from kicad_ai.agent import ChatController
from test_panel_bridge import run


class Session:
    """Una IA que solo apunta lo que le llega."""

    def __init__(self, events=()):
        self.heard, self.events = [], events

    def send(self, text):
        self.heard.append(text)
        yield from self.events
        yield {"type": "text", "text": "Uso el AMS1117."}
        yield {"type": "done"}

    def reset(self):
        pass

    def close(self):
        pass


STEP = [{"type": "tool_call", "name": "sch_look", "input": {}}, {"type": "tool_result", "name": "sch_look", "ok": True}]


class ChatsTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = mock.patch.dict(os.environ, KICAD_AI_HOME=str(Path(home.name, "datos")))
        env.start()
        self.addCleanup(env.stop)
        self.project = Path(home.name, "Radio", "Radio.kicad_pro")
        self.project.parent.mkdir()
        self.project.write_text("{}")

    def window(self, events=()):
        controller = ChatController(bridge=object())
        controller._session = Session(events)
        return controller

    def say(self, controller, text, project=None):
        return run([{"id": 1, "cmd": "send", "text": text, "project": str(project or self.project)}], controller)

    def view(self, controller, project=None):
        [out] = run([{"id": 1, "cmd": "chat", "project": str(project or self.project)}], controller)
        return out

    def test_the_ai_is_told_once_what_it_is_for(self):
        controller = self.window()
        for goal, text in (("", "Hola"), ("aprender", "Hazme una radio"), ("aprender", "Sigue"), ("raro", "Sigue"),
                           ("producto", "Acaba tú")):
            controller.set_goal(goal)
            self.say(controller, text)
        told = ["aprender" if "usa: aprender]" in t else "producto" if "usa: un producto" in t else "" for t in controller._session.heard]
        self.assertEqual(told, ["", "aprender", "", "", "producto"])

    def test_it_comes_back_and_the_new_ai_knows_it(self):
        self.say(self.window(STEP), "Hazme una radio")
        later = self.window()
        shown = self.view(later)
        self.assertEqual([r["role"] for r in shown["rows"]], ["user", "tool", "ai"])
        self.assertTrue(shown["rows"][1]["ok"])
        self.assertFalse(shown["cut"])
        self.say(later, "¿Qué regulador usaste?")
        self.say(later, "Gracias")
        first, second = later._session.heard
        self.assertIn("Persona: Hazme una radio", first)
        self.assertIn("Tú: Uso el AMS1117.", first)
        self.assertEqual(first.count("¿Qué regulador usaste?"), 1)
        self.assertTrue(second.startswith("Gracias"))       # lo sabe ya: no se repite ni se paga dos veces

    def test_changing_the_model_keeps_what_was_said(self):
        window = self.window()
        self.say(window, "Hazme una radio")
        fresh = Session()
        with mock.patch("kicad_ai.agent.create_session", return_value=fresh):
            window.configure("openai", "otro")
        self.say(window, "Sigue")
        self.assertIn("Persona: Hazme una radio", fresh.heard[0])

    def test_a_power_cut_leaves_the_steps_and_says_it(self):
        code = ("import os, sys; sys.path.insert(0, sys.argv[2])\n"
                "from kicad_ai.chats import Chat\n"
                "c = Chat(sys.argv[1]); c.said('Haz la placa')\n"
                "c.add({'type': 'tool_call', 'step': 1, 'label': 'Colocando las piezas'}); os._exit(1)")
        subprocess.run([sys.executable, "-c", code, str(self.project), str(Path(__file__).parent.parent)], check=False)
        with chats._path(str(self.project)).open("ab") as out:
            out.write(b'{"type": "text", "te')       # la línea que se estaba escribiendo
        later = self.window()
        shown = self.view(later)
        self.assertTrue(shown["cut"])
        self.assertIsNone(shown["rows"][1]["ok"])
        self.say(later, "sigue")
        self.assertIn("se cortó", later._session.heard[0])
        self.assertIn("Colocando las piezas (sin terminar)", later._session.heard[0])
        self.assertFalse(self.view(later)["cut"])
        self.assertEqual(self.view(later)["rows"][-1]["text"], "Uso el AMS1117.")

    def test_each_project_has_its_own_and_the_two_windows_share_it(self):
        other = self.project.with_name("Dron.kicad_pro")
        sch, pcb = self.window(), self.window()
        self.say(sch, "Hazme una radio")
        self.say(pcb, "Haz la placa")
        self.assertIn("Hazme una radio", pcb._session.heard[0])
        self.say(sch, "¿Cómo va?")
        self.assertIn("Persona: Haz la placa", sch._session.heard[1])
        self.assertNotIn("Persona: Hazme una radio", sch._session.heard[1])
        self.assertEqual(self.view(sch, other)["rows"], [])
        self.say(sch, "Hazme un dron", other)
        self.assertNotIn("radio", sch._session.heard[2])

    def news(self, controller):
        return run([{"id": 1, "cmd": "chat_news", "project": str(self.project)}], controller)[-1]

    def test_what_is_said_in_one_window_appears_in_the_other(self):
        sch, pcb = self.window(), self.window()
        self.view(sch), self.view(pcb)
        self.say(sch, "Hazme una radio")
        self.assertEqual(self.news(sch)["type"], "ok")          # lo suyo ya lo tiene
        got = self.news(pcb)
        self.assertEqual((got["type"], got["rows"][0]["text"]), ("chat", "Hazme una radio"))
        self.assertEqual(self.news(pcb)["type"], "ok")
        self.say(pcb, "Haz la placa")
        self.assertEqual(self.news(sch)["rows"][-2]["text"], "Haz la placa")

    def test_the_talk_of_the_main_window_goes_with_the_new_project(self):
        main = chats.Chat(chats.MANAGER)
        main.said("Quiero un puente H")
        main.add({"type": "tool_call", "step": 1, "label": "Creando el proyecto"})
        moved = main.carry(str(self.project))
        moved.add({"type": "tool_result", "step": 1, "ok": True, "summary": "en Radio"})
        moved.add({"type": "done"})
        rows = self.view(self.window())["rows"]
        self.assertEqual([r["text"] for r in rows], ["Quiero un puente H", "Creando el proyecto"])
        self.assertTrue(rows[1]["ok"])
        self.assertEqual(chats.Chat(chats.MANAGER).entries(), [])
        # Desde un proyecto abierto solo pasa el encargo de ahora: lo demás es de aquel.
        moved.said("Y ahora un dron")
        self.assertEqual([e["text"] for e in moved.carry(str(self.project.with_name("Dron.kicad_pro"))).entries()
                          if e["type"] == "user"], ["Y ahora un dron"])

    def test_the_task_list_comes_back(self):
        chat = chats.Chat(str(self.project))
        chat.said("Hazme una radio")
        chat.add({"type": "plan", "steps": [{"text": "Dibujar", "state": "done"}, {"text": "Revisar", "state": "doing"}]})
        chat.add({"type": "done"})
        self.assertEqual(self.view(self.window())["plan"][1]["text"], "Revisar")
        self.assertIn("Revisar [falta]", chats.Chat(str(self.project)).recall(True))
        # Acabada se queda hasta el encargo siguiente.
        chat.add({"type": "plan", "steps": [{"text": "Dibujar", "state": "done"}]})
        self.assertEqual(len(self.view(self.window())["plan"]), 1)
        chat.said("¿Y cuánto cuesta?")
        self.assertEqual(self.view(self.window())["plan"], [])

    def test_new_chat_starts_from_zero(self):
        window = self.window()
        self.say(window, "Hazme una radio")
        run([{"id": 1, "cmd": "reset", "project": str(self.project)}], window)
        self.assertEqual(self.view(self.window())["rows"], [])
        self.say(window, "Hola")
        self.assertNotIn("radio", window._session.heard[-1])

    def test_it_follows_the_project(self):
        self.say(self.window(), "Hazme una radio")
        renamed = self.project.with_name("Emisora.kicad_pro")
        self.project.rename(renamed)
        chats.moved(self.project, renamed)
        self.assertEqual(len(self.view(self.window(), renamed)["rows"]), 2)
        moved = self.project.parent.parent / "Otra carpeta" / "Emisora.kicad_pro"      # desde el explorador
        renamed.parent.rename(moved.parent)
        self.assertEqual(len(self.view(self.window(), moved)["rows"]), 2)

    def test_talk_before_the_first_save_is_kept(self):
        window = self.window()
        run([{"id": 1, "cmd": "send", "text": "Hazme una radio"}], window)
        self.say(window, "Ya la guardé")
        self.assertEqual(self.view(self.window())["rows"][0]["text"], "Hazme una radio")
        self.assertNotIn("Persona:", window._session.heard[1])

    def test_a_long_chat_fits_and_keeps_the_order(self):
        chat = chats.Chat(str(self.project))
        chat.said("El primer encargo")
        for k in range(300):
            chat.add({"type": "text", "text": f"{k} " + "x" * 400})
            chat.add({"type": "done"})
        told = chats.Chat(str(self.project)).recall(True)
        self.assertLess(len(told), chats.TOLD + 1500)
        self.assertIn("Persona: El primer encargo\n[…]", told)
        self.assertIn("299 x", told)
        with mock.patch.object(chats, "MAX_BYTES", 40_000):
            chat.said("Último")
        rows = chat.view()["rows"]
        self.assertEqual(rows[-1]["text"], "Último")
        self.assertLess(chats._path(str(self.project)).stat().st_size, 41_000)

    def test_the_copy_to_paint_at_once_matches_the_chat(self):
        window = self.window(STEP)
        self.say(window, "Hazme una radio")
        shown = self.view(window)
        path = chats._path(str(self.project))
        kept = json.loads(path.with_suffix(".vista").read_text(encoding="utf-8"))
        self.assertEqual(kept["rows"], shown["rows"])
        self.assertEqual(kept["size"], path.stat().st_size)         # si no coincide, el panel no la usa


if __name__ == "__main__":
    unittest.main()
