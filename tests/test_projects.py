"""El chat de la ventana principal: crea y abre proyectos y pasa el encargo al editor."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kicad_ai.activity import describe, summarize  # noqa: E402
from kicad_ai.agent import ChatController, system_prompt  # noqa: E402
from kicad_ai.draw.link import EditorError  # noqa: E402
from kicad_ai.panel_bridge import PanelBridge  # noqa: E402


class FakeWindow:
    """La ventana principal: contesta a las órdenes como ai_project_hands.cpp."""

    def __init__(self, controller, folder):
        self.open = None
        self.controller, self.folder, self.orders = controller, Path(folder), []
        controller.editor.attach(self.order)

    def order(self, call, order):
        self.orders.append(order)
        out = {"ok": True}
        if order["op"] == "project_create":
            home = Path(order.get("folder") or self.folder) / order["name"]
            if home.exists():
                out = {"ok": False, "error": "Ya existe"}
            else:
                home.mkdir()
                sch, pcb = home / "p.kicad_sch", home / "p.kicad_pcb"
                sch.write_text("(kicad_sch)")
                pcb.write_text("(kicad_pcb)")
                (home / "p.kicad_pro").write_text("{}")
                self.open = {"schematic": str(sch)}
                out |= {"name": order["name"], "folder": str(home), "schematic": str(sch),
                        "board": str(pcb)}
        elif order["op"] == "project_list":
            out["open"] = self.open
        elif order["op"] == "project_editor":
            out["task"] = "started"
        threading.Thread(target=self.controller.editor.answer, args=(call, out)).start()


class ManagerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.chat = ChatController(manager=True)
        self.window = FakeWindow(self.chat, folder.name)

    def test_cada_ventana_tiene_sus_herramientas(self):
        manager = {t.name for t in self.chat._tools}
        editor = {t.name for t in ChatController()._tools}
        self.assertLessEqual({"project_create", "project_open", "project_list", "project_editor"},
                             manager)
        self.assertFalse([n for n in manager if n.startswith(("sch_", "live_"))])
        self.assertEqual([n for n in editor if n.startswith("project_")], ["project_blocks"])
        self.assertIn("sch_reuse", editor)
        self.assertIn("project_blocks", manager)
        self.assertIn("sch_draw", editor)

    def test_las_instrucciones_no_mezclan_ventanas(self):
        self.assertIn("project_create", system_prompt(True))
        self.assertNotIn("sch_draw", system_prompt(True))
        self.assertIn("sch_draw", system_prompt())
        self.assertNotIn("project_create", system_prompt())

    def test_the_layout_is_a_mode_told_once(self):
        chat, heard = ChatController(bridge=object()), []
        chat._session = mock.Mock()
        chat._session.send = lambda text: heard.append(text) or iter([{"type": "done"}])
        self.assertNotIn("sch_hierarchy es", chat._prompt)
        for layout in ("", "", "bloques", "raro"):
            chat.set_layout(layout)
            list(chat.send("hola"))
        self.assertEqual(["hojas jerárquicas]" in t for t in heard], [True, False, False, False])
        self.assertEqual(["bloques en una hoja]" in t for t in heard], [False, False, True, False])
        with self.assertRaisesRegex(Exception, "Bloques en una hoja|abierto|editor"):
            chat._run("sch_hierarchy", {"outside": []})

    def test_crear_abre_y_recuerda_el_proyecto(self):
        out = self.chat.execute_tool("project_create", {"name": "Sensor"})
        self.assertNotIn("ok", out)
        self.assertEqual(self.chat._open_files["Esquema"], out["schematic"])
        self.assertEqual(self.chat._open_files["Placa"], out["board"])
        with self.assertRaisesRegex(EditorError, "Ya existe"):
            self.chat.execute_tool("project_create", {"name": "Sensor"})

    def test_otra_placa_en_el_mismo_proyecto(self):
        first = self.chat.execute_tool("project_create", {"name": "Carro"})
        out = self.chat.execute_tool("project_add_board", {"name": "Control"})
        self.assertEqual(Path(out["folder"]).parent, Path(first["folder"]))
        self.assertEqual((out["project"], out["boards"]), ("p", ["p", "p"]))

    def test_pasa_el_encargo_entero(self):
        out = self.chat.execute_tool("project_editor", {"editor": "schematic", "task": "Un ESP32"})
        self.assertEqual(self.window.orders[-1],
                         {"op": "project_editor", "editor": "schematic", "task": "Un ESP32"})
        self.assertEqual(out, {"task": "started"})

    def test_one_board_at_a_time(self):
        self.chat.execute_tool("project_create", {"name": "Carro"})
        self.chat.execute_tool("project_add_board", {"name": "Control"})
        self.chat.execute_tool("project_editor", {"editor": "schematic", "task": "El control"})
        sent = len(self.window.orders)
        for name, args in (("project_open", {"project": "Carro"}), ("project_editor", {"editor": "schematic", "task": "El carro"})):
            with self.assertRaisesRegex(ValueError, "encargo"):
                self.chat.execute_tool(name, args)
        self.assertFalse([o for o in self.window.orders[sent:] if o["op"] != "project_list"])
        self.chat.editor.new_turn()
        self.chat.execute_tool("project_editor", {"editor": "schematic", "task": "El carro"})

    def test_se_cuenta_lo_que_hace(self):
        self.assertEqual(describe("project_create", {"name": "Sensor"}),
                         {"activity": "draw", "label": "Creando el proyecto", "detail": "Sensor"})
        self.assertEqual(describe("project_editor", {"editor": "board"})["detail"], "Placa")
        self.assertEqual(summarize("project_editor", {}, {"task": "started"}),
                         "encargo pasado a su chat")
        self.assertEqual(summarize("project_create", {}, {"folder": r"C:\Users\x\projects\Sensor"}),
                         "en …/projects/Sensor")

    def test_el_puente_sabe_en_que_ventana_esta(self):
        for window, expected in (("manager", True), ("editor", False)):
            bridge = PanelBridge(lambda event: None, kicad_status=dict)
            bridge.handle({"id": 1, "cmd": "hello", "window": window})
            names = {t.name for t in bridge.controller()._tools}
            self.assertEqual("project_create" in names, expected)


if __name__ == "__main__":
    unittest.main()
