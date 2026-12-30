"""Carpetas y repositorios de contexto: solo lo que la persona escribió, solo leer, sin claves."""

from __future__ import annotations

import io
import struct
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from kicad_ai import contexto  # noqa: E402


@pytest.fixture
def folder(monkeypatch, tmp_path):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "casa"))
    root = tmp_path / "Mi carro"
    (root / "docs").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "README.md").write_text("Lleva dos placas: control y motores", encoding="utf-8")
    (root / "docs" / "pines.txt").write_text("a\nMOTOR en IO5\n", encoding="utf-8")
    (root / ".env").write_text("CLAVE=1", encoding="utf-8")
    (root / ".git" / "config").write_text("x", encoding="utf-8")
    (tmp_path / "fuera.txt").write_text("no", encoding="utf-8")
    return root


def test_only_what_the_person_wrote(folder):
    with pytest.raises(ValueError, match="haya escrito"):
        contexto.add("p", str(folder), "revisa la placa")
    out = contexto.add("p", str(folder), f'mira "{folder}" y dime')
    assert [f[0] for f in out["files"]] == ["README.md", "docs/pines.txt"]
    assert contexto.given("p")[0]["name"] == "Mi carro" and not contexto.given("otro")
    slashes = str(folder).replace("\\", "/")
    assert contexto.add("p", str(folder), f"está en {slashes}")["added"] and len(contexto.given("p")) == 1


def test_a_task_written_by_the_ai_does_not_count(folder):
    contexto.handed(f"usa {folder}\n y sigue")
    assert contexto.typed([f"usa {folder} y sigue", "hola"]) == "hola"


def test_reading_stays_inside_and_away_from_keys(folder):
    contexto.add("p", str(folder), str(folder))
    assert "dos placas" in contexto.read("p", "Mi carro", "README.md")["text"]
    assert contexto.search("p", "io5") == [{"in": "Mi carro", "file": "docs/pines.txt", "line": 2, "text": "MOTOR en IO5"}]
    with pytest.raises(ValueError, match="fuera"):
        contexto.read("p", "Mi carro", "../fuera.txt")
    with pytest.raises(ValueError, match="claves"):
        contexto.read("p", "Mi carro", ".env")
    assert not contexto.search("p", "CLAVE")


def test_too_wide_a_folder_is_refused(folder):
    with pytest.raises(ValueError, match="casi todo"):
        contexto.add("p", str(Path.home()), str(Path.home()))


def test_a_repository_is_brought_whole(folder):
    pack = io.BytesIO()
    with zipfile.ZipFile(pack, "w") as z:
        z.writestr("carro-main/README.md", "hola")
        z.writestr("carro-main/pcb/a.txt", "R1")
    asked = []

    def opener(request, timeout):
        asked.append(request.full_url)
        return io.BytesIO(pack.getvalue())
    out = contexto.add("p", "https://github.com/alguien/carro", "es https://github.com/alguien/carro", opener)
    assert asked == ["https://codeload.github.com/alguien/carro/zip/HEAD"] and out["added"] == "alguien/carro"
    assert contexto.read("p", "alguien/carro", "pcb/a.txt")["text"] == "R1"


def test_what_was_given_before_the_project_goes_with_it(folder):
    contexto.add("gestor", str(folder), str(folder))
    contexto.carry("gestor", "nuevo")
    assert not contexto.given("gestor") and contexto.given("nuevo")


def test_a_mesh_is_measured(folder):
    face = struct.pack("<12f", 0, 0, 1, 0, 0, 0, 60, 0, 0, 60, 40, 12) + b"\0\0"
    (folder / "caja.stl").write_bytes(b"\0" * 80 + struct.pack("<I", 1) + face)
    contexto.add("p", str(folder), str(folder))
    assert contexto.read("p", "Mi carro", "caja.stl")["size"] == [60, 40, 12]
