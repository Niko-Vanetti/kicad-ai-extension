"""Las fotos del resultado, para quien trabaja solo desde el chat."""
import base64

from kicad_ai import pictures
from kicad_ai.chats import Chat


class Editor:
    def do(self, op, **order):
        assert op == "snapshot"
        return {"path": order["dir"] + "/x"}


def test_la_placa_primero_y_sin_las_fotos_viejas(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))
    monkeypatch.setattr(pictures, "board", lambda e, f: [("Placa", 0, b"placa")])
    monkeypatch.setattr(pictures, "sheets", lambda e, f: [("Robot", 0, b"uno"), ("Motores", 1, b"dos")])
    said = []
    pictures.take(Editor(), {"sch", "pcb"}, "C:/x/Robot.kicad_pro", said.append)
    assert [(s["title"], s["depth"], s["first"]) for s in said] == [("Placa", 0, True), ("Robot", 0, False), ("Motores", 1, False)]
    monkeypatch.setattr(pictures, "sheets", lambda e, f: [("Robot", 0, b"otro")])
    pictures.take(Editor(), {"sch"}, "C:/x/Robot.kicad_pro", said.append)
    assert len(list(pictures.folder_of("C:/x/Robot.kicad_pro").glob("sch-*.png"))) == 1
    assert said[-1]["title"] == "Robot" and said[-1]["first"]


def test_si_no_hay_foto_no_pasa_nada(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))

    def broken(editor, folder):
        raise RuntimeError("cerrado")
    monkeypatch.setattr(pictures, "sheets", broken)
    said = []
    pictures.take(Editor(), {"sch"}, "", said.append)
    assert said == []


def test_al_volver_al_proyecto_siguen_ahi(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))
    project = tmp_path / "Robot.kicad_pro"
    project.write_text("{}")
    photo = tmp_path / "a.png"
    photo.write_bytes(b"x")
    chat = Chat(str(project))
    chat.said("Hazme un robot")
    chat.add({"type": "result", "what": "pcb", "title": "Vieja", "image": str(photo), "first": True})
    chat.add({"type": "result", "what": "pcb", "title": "Placa", "image": str(photo), "first": True})
    chat.add({"type": "result", "what": "sch", "title": "Esquema", "image": str(tmp_path / "no"), "first": False})
    chat.add({"type": "done"})
    assert [r["title"] for r in Chat(str(project)).view()["results"]] == ["Placa"]
