"""Lo terminado, para quien trabaja desde el chat."""
from kicad_ai import pictures


class Editor:
    def __init__(self, broken=()):
        self.broken = broken

    def do(self, op, **order):
        assert op == "snapshot"
        if order["editor"] in self.broken:
            raise RuntimeError("cerrado")
        return {"path": order["dir"] + "/x"}


def test_la_placa_primero(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))
    said = []
    pictures.take(Editor(), {"sch", "pcb"}, "C:/x/Robot.kicad_pro", said.append)
    assert [(s["what"], s["first"]) for s in said] == [("pcb", True), ("sch", False)]
    assert said[0]["path"] != said[1]["path"]


def test_si_un_editor_no_contesta_sale_el_otro(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))
    said = []
    pictures.take(Editor({"pcbnew"}), {"sch", "pcb"}, "", said.append)
    assert [(s["what"], s["first"]) for s in said] == [("sch", True)]
