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


if __name__ == "__main__":
    unittest.main()
