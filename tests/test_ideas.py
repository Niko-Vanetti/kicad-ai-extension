import base64
import hashlib
import io
import subprocess
import sys
import tarfile
from types import SimpleNamespace

import pytest

from kicad_ai import github, ideas


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))
    monkeypatch.setattr(github, "who", lambda: "ana")
    monkeypatch.setattr(github, "ready", lambda: True)
    monkeypatch.setattr(ideas, "_names", lambda: ["Dron", "Telégrafo"])
    return tmp_path


def test_solo_pregunta_si_la_persona_eligio_copilot(monkeypatch):
    monkeypatch.setattr(ideas, "_ask", lambda prompt: pytest.fail("gastó créditos"))
    assert ideas.ideas("proyecto")["items"] == []
    ideas.set_mode("none")
    assert ideas.ideas("proyecto")["mode"] == "none"
    ideas.set_mode("copilot")
    monkeypatch.setattr(github, "who", lambda: "")
    assert ideas.ideas("proyecto")["items"] == []


def test_una_pregunta_al_dia_por_objetivo(monkeypatch):
    asked = []
    monkeypatch.setattr(ideas, "_ask", lambda prompt: asked.append(prompt) or "1. Un mando de radio para el dron\n- Un cargador de baterías LiPo\n")
    ideas.set_mode("copilot")
    first = ideas.ideas("proyecto")["items"]
    assert first == ["Un mando de radio para el dron", "Un cargador de baterías LiPo"] == ideas.ideas("proyecto")["items"]
    assert len(asked) == 1 and "Dron" in asked[0]
    ideas.ideas("producto")
    assert len(asked) == 2
    later = ideas.time.time() + ideas.FRESH_S + 5
    monkeypatch.setattr(ideas.time, "time", lambda: later)
    ideas.ideas("proyecto")
    assert len(asked) == 3


def test_si_falla_quedan_las_de_antes_y_no_insiste(monkeypatch):
    ideas.set_mode("copilot")
    calls = []

    def bad(prompt):
        calls.append(1)
        raise RuntimeError("sin créditos")
    monkeypatch.setattr(ideas, "_ask", bad)
    assert ideas.ideas("proyecto") == {"mode": "copilot", "items": [], "ready": True, "github": "ana", "why": "sin créditos"}
    assert ideas.ideas("proyecto")["why"] == "sin créditos" and len(calls) == 1
    ideas.set_mode("copilot")           # elegirlo otra vez sí vuelve a probar
    ideas.ideas("proyecto")
    assert len(calls) == 2


def test_copilot_solo_usa_la_cuenta_conectada_aqui(monkeypatch, home):
    monkeypatch.setattr(github.GitHub, "token", lambda self: "ghu_deaqui")
    monkeypatch.setattr(ideas, "_program", lambda: home / "copilot.exe")
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN"):
        monkeypatch.setenv(name, "otra")
    seen = {}

    def run(args, **kw):
        seen.update(kw, args=args)
        return SimpleNamespace(returncode=0, stdout="Una placa de prueba".encode())
    assert ideas._ask("hola", run) == "Una placa de prueba"
    env = seen["env"]
    assert "--no-auto-login" in seen["args"] and "ghu_deaqui" not in " ".join(seen["args"])
    assert env[seen["args"][seen["args"].index("--auth-token-env") + 1]] == "ghu_deaqui" and "otra" not in env.values()

    monkeypatch.setattr(github.GitHub, "token", lambda self: "ghu_deaqui")
    with pytest.raises(RuntimeError, match="créditos"):
        ideas._ask("hola", lambda *a, **k: SimpleNamespace(returncode=1, stdout=b""))
    with pytest.raises(RuntimeError, match="no contestó"):
        ideas._ask("hola", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 1)))


def test_descarga_con_huella(monkeypatch, home):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        info = tarfile.TarInfo("package/copi")
        info.size = 4
        tar.addfile(info, io.BytesIO(b"hola"))
    raw = data.getvalue()
    good = base64.b64encode(hashlib.sha512(raw).digest()).decode()
    monkeypatch.setitem(ideas.BUILDS, sys.platform, ("copi", "copi", "mal"))
    with pytest.raises(RuntimeError, match="huella"):
        ideas._program(lambda url, timeout: io.BytesIO(raw))
    monkeypatch.setitem(ideas.BUILDS, sys.platform, ("copi", "copi", good))
    program = ideas._program(lambda url, timeout: io.BytesIO(raw))
    assert program.read_bytes() == b"hola" and [p.name for p in program.parent.parent.iterdir()] == [program.parent.name]


def test_lo_que_no_es_una_sugerencia_se_cae():
    assert ideas._parse("Aquí tienes cuatro ideas:\n\n* Un sensor de gas con alarma\nno\n«Un sensor de gas con alarma»\n" + "x" * 300) == ["Un sensor de gas con alarma"]
