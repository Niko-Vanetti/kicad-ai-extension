"""Vincular GitHub, subir el proyecto y escribir en carpetas: siempre con el sí de la persona, por un clic."""

from __future__ import annotations

import base64
import io
import json
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kicad_ai import contexto, github, permisos  # noqa: E402


APP = {"client_id": "Iv1.x", "client_secret": "s", "slug": "kicad-ai"}


class Net:
    """Un GitHub de mentira con un repositorio."""

    def __init__(self):
        self.calls, self.repo, self.files, self.installed = [], None, {}, []
        self.tokens = {"access_token": "ghu_uno", "expires_in": 28800, "refresh_token": "ghr_uno", "refresh_token_expires_in": 15897600}

    def __call__(self, ask, timeout=0):
        path, body = ask.full_url, ask.data
        self.calls.append((ask.get_method(), path, ask.unredirected_hdrs.get("Authorization")))
        out = self.answer(ask.get_method(), path, body)
        if isinstance(out, int):
            raise urllib.error.HTTPError(path, out, "", {}, io.BytesIO(b'{"message": "no"}'))
        return io.BytesIO(out if isinstance(out, bytes) else json.dumps(out).encode())

    def answer(self, how, path, body):
        if path.endswith("/access_token"):
            self.form = dict(urllib.parse.parse_qsl(body.decode()))
            assert self.form["client_secret"] == "s"
            return self.tokens
        path = path.removeprefix("https://api.github.com")
        data = json.loads(body) if body else {}
        if path == "/user":
            return {"login": "ana"}
        if path.startswith("/user/installations"):
            return {"installations": self.installed}
        if path == "/user/repos":
            self.repo = {"full_name": f"ana/{data['name']}", "private": data["private"], "default_branch": "main"}
            self.files = {"README.md": github.blob_sha(b"# x\n")}
            return self.repo
        if "/licenses/" in path:
            return {"body": "LICENCIA"}
        if "/contents/" in path:
            return 404
        if "/git/ref/" in path:
            return {"object": {"sha": "c1"}}
        if "/git/commits/" in path:
            return {"tree": {"sha": "t1"}}
        if "/git/trees/" in path:
            return {"tree": [{"path": p, "sha": s, "type": "blob"} for p, s in self.files.items()]}
        if path.endswith("/git/blobs"):
            return {"sha": github.blob_sha(base64.b64decode(data["content"]))}
        if path.endswith("/git/trees"):
            assert data["base_tree"] == "t1"
            self.files.update({e["path"]: e["sha"] for e in data["tree"]})
            return {"sha": "t2"}
        if path.endswith("/git/commits"):
            assert data["parents"] == ["c1"]
            return {"sha": "c2"}
        if "/git/refs/" in path:
            assert data["force"] is False
            return {}
        if path.startswith("/repos/"):
            return self.repo or 404
        raise AssertionError(path)


def permits_that(*clicks):
    """La persona pulsa esas opciones, por orden."""
    left, seen = list(clicks), []

    def say(event):
        if event["questions"]:
            seen.append(event)
            if left:
                threading.Timer(0.01, permits.answer, (event["permit"], left.pop(0))).start()
    permits = permisos.Permits(say)
    permits.seen = seen
    return permits


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    for module in (permisos, github, contexto):
        monkeypatch.setattr(module, "tools_home", lambda: tmp_path / "casa" / "tools")
    from kicad_ai.sim import panel
    monkeypatch.setattr(panel, "find_kicad_cli", lambda hint=None: None)
    return tmp_path


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def browser(net, opened, answer=None, install=True):
    """El navegador de la persona: autoriza y sigue a donde le manden."""
    def visit(url):
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({}), Stay).open(url, timeout=10) as r:
                opened.append(r.read().decode())
        except urllib.error.HTTPError as err:
            opened.append(err.headers.get("Location") or err.code)
            if err.headers.get("Location") and install:
                net.installed = [{"id": 1}]

    def go(page):
        opened.append(page)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(page).query))
        net.asked = q

        def person():
            visit(q["redirect_uri"] + "?code=robado&state=otro")
            visit(q["redirect_uri"] + "?" + urllib.parse.urlencode({"state": q["state"], **(answer or {"code": "c"})}))
        threading.Thread(target=person, daemon=True).start()
    return go


@pytest.mark.parametrize("asked", [True, False])
def test_linking_opens_the_browser_and_comes_back_by_itself(asked):
    net, opened = Net(), []
    permits = permits_that("Conectar") if asked else None
    out = github.GitHub(net, APP).link(permits, "Para subir tu telégrafo.", browser(net, opened), pause=0.02, every=0)
    assert out == {"linked": "ana"} == {"linked": github.who()}
    assert opened[0].startswith("https://github.com/login/oauth/authorize?")
    assert opened[1:] == [404, "https://github.com/apps/kicad-ai/installations/new"]        # con otro state no entra nadie
    assert net.form["code"] == "c" and net.form["redirect_uri"] == net.asked["redirect_uri"]
    digest = github.hashlib.sha256(net.form["code_verifier"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == net.asked["code_challenge"]
    if asked:
        first = permits.seen[0]["questions"][0]
        assert "Para subir tu telégrafo." in first["question"] and "contraseña" in first["options"][0]["about"]
    assert b"ghu_uno" not in github._path().read_bytes() or github.os.name != "nt"
    github.unlink()
    assert github.who() == ""


def test_cancelling_in_the_browser_or_in_the_chat_saves_nothing():
    net, opened = Net(), []
    with pytest.raises(permisos.Denied):
        github.GitHub(net, APP).link(None, "", browser(net, opened, {"error": "access_denied"}), pause=0.02)
    with pytest.raises(permisos.Denied):
        github.GitHub(net, APP).link(permits_that("Conectar", "Cancelar"), "", lambda page: True, pause=0.02)
    assert net.calls == [] and github.who() == ""


def test_the_app_is_registered_with_one_click(monkeypatch, tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kicad"))
    import registrar_github as reg
    monkeypatch.setattr(reg, "APP_FILE", tmp_path / "app.json")
    seen = {}

    def go(home):
        def person():
            page = urllib.request.urlopen(home, timeout=10).read().decode()
            seen["form"] = json.loads(__import__("html").unescape(page.split('value="')[1].split('"')[0]))
            state = page.split("state=")[1].split("'")[0]
            urllib.request.urlopen(f"{seen['form']['redirect_url']}?code=x&state={state}", timeout=10).read()
        threading.Thread(target=person, daemon=True).start()
    made = {"client_id": "i", "client_secret": "s", "slug": "kicad-ai", "pem": "PRIVADA"}
    reg.main(go, lambda ask, timeout: io.BytesIO(json.dumps(made).encode()), wait=20)
    assert seen["form"]["callback_urls"] == [f"http://127.0.0.1:{p}/github" for p in github.PORTS]
    assert "PRIVADA" not in (tmp_path / "app.json").read_text() and "client_secret" in (tmp_path / "app.json").read_text()


def test_saying_no_leaves_everything_as_it_was():
    net = Net()
    with pytest.raises(permisos.Denied):
        github.GitHub(net, APP).link(permits_that("Ahora no"))
    assert net.calls == [] and github.who() == ""


def link(net, **more):
    github._save({**github._token(net.tokens), "login": "ana", **more})
    return github.GitHub(net, APP)


def test_an_old_entry_renews_itself():
    net = Net()
    hub = link(net, token="ghu_viejo", until=0)
    assert hub.token() == "ghu_uno"
    net.tokens = {"error": "bad_refresh_token"}
    github._save({**github._load(), "until": 0})
    with pytest.raises(github.NotLinked):
        hub.token()
    assert github.who() == ""


def project(root: Path) -> Path:
    folder = root / "Telegrafo"
    for name, text in {"Telegrafo.kicad_pro": "{}", "Telegrafo.kicad_sch": "(kicad_sch)", "Telegrafo.kicad_prl": "x", "fabricacion/bom.csv": "a",
                       "firmware/firmware.ino": "void setup() {}", "firmware/secrets.h": '#define PASS "miclave1234"', "Telegrafo-backups/a.zip": "z"}.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    return folder


def tools(hub, permits, folder):
    made = {}

    def tool(name, *_):
        return lambda fn: made.setdefault(name, fn)
    github.register_github_tools(tool, permits, lambda: str(folder / "Telegrafo.kicad_sch"), lambda: "proyecto", hub=hub)
    return made


def test_a_project_goes_up_in_order_and_private(tmp_path):
    net, folder = Net(), project(tmp_path)
    permits = permits_that("Permitir")
    run = tools(link(net), permits, folder)["github_publish"]
    out = run({"repo": "telegrafo", "message": "Primera versión", "readme": "# Telégrafo", "license": "cern-ohl-s-2.0"})
    assert out["private"] and out["fuera"] == ["firmware/secrets.h: puede llevar claves"]
    assert set(net.files) == {"README.md", "LICENSE", ".gitignore", "hardware/Telegrafo.kicad_pro", "hardware/Telegrafo.kicad_sch",
                              "firmware/firmware.ino", "production/bom.csv"}
    assert [o["label"] for o in permits.seen[0]["questions"][0]["options"]] == ["Permitir", "No"]       # crear uno se pregunta siempre
    before = len(net.calls)
    (folder / "firmware/firmware.ino").write_text("void loop() {}", encoding="utf-8")
    permits = permits_that("Permitir siempre en este proyecto")
    run = tools(github.GitHub(net, APP), permits, folder)["github_publish"]
    net.answer = lambda how, path, body, real=net.answer: {"name": ".gitignore"} if "/contents/" in path else real(how, path, body)
    assert run({"repo": "telegrafo", "message": "Arregla el código"})["files"] == 1
    assert "Reemplaza 1: firmware/firmware.ino" in permits.seen[0]["questions"][0]["options"][0]["about"]
    assert len([c for c in net.calls[before:] if c[1].endswith("/git/blobs")]) == 1
    (folder / "firmware/firmware.ino").write_text("void otra() {}", encoding="utf-8")
    quiet = permits_that()
    assert tools(github.GitHub(net, APP), quiet, folder)["github_publish"]({"repo": "telegrafo", "message": "Otra"})["files"] == 1
    assert quiet.seen == []


def test_a_public_one_is_asked_even_with_full_access(tmp_path):
    permisos.set_mode("full")
    net, folder = Net(), project(tmp_path)
    permits = permits_that("No")
    with pytest.raises(permisos.Denied):
        tools(link(net), permits, folder)["github_publish"]({"repo": "telegrafo", "message": "x", "public": True})
    assert "PÚBLICO" in permits.seen[0]["questions"][0]["question"] and net.repo is None


def test_keys_never_go_up(tmp_path):
    net, folder = Net(), project(tmp_path)
    code = folder / "firmware/firmware.ino"
    code.write_text('int a;\nconst char* password = "miclave1234";', encoding="utf-8")
    run = tools(link(net), permits_that("Permitir"), folder)["github_publish"]
    with pytest.raises(ValueError, match="firmware/firmware.ino:2"):
        run({"repo": "telegrafo", "message": "x"})
    code.write_text("ghp_" + "a" * 36, encoding="utf-8")
    with pytest.raises(ValueError, match="firmware.ino:1"):
        run({"repo": "telegrafo", "message": "x", "reviewed": ["firmware/firmware.ino:1"]})
    assert net.repo is None


def test_writing_in_a_folder(tmp_path):
    folder = tmp_path / "Mi codigo"
    folder.mkdir()
    (folder / "a.txt").write_text("viejo", encoding="utf-8")
    contexto.add("p", str(folder), str(folder))
    permits = permits_that("Permitir", "No")
    out = contexto.write("p", "Mi codigo", "a.txt", "nuevo", permits)
    assert (folder / "a.txt").read_text() == "nuevo" and Path(out["before"]).read_text() == "viejo"
    with pytest.raises(permisos.Denied):
        contexto.write("p", "Mi codigo", "b/c.txt", "x", permits)
    assert not (folder / "b").exists()
    permisos.set_mode("full")
    contexto.write("p", "Mi codigo", "b/c.txt", "x", permits)
    assert (folder / "b/c.txt").exists() and len(permits.seen) == 2
    for bad in ("../fuera.txt", ".git/hooks/x", "x.bat", "secrets.h", "", str(tmp_path / "z.txt")):
        with pytest.raises(ValueError):
            contexto.write("p", "Mi codigo", bad, "x", permits)


def test_only_a_listed_answer_counts_and_talking_is_a_no():
    permits = permits_that("Sí, claro")
    threading.Timer(0.1, permits.cancel).start()
    with pytest.raises(permisos.Denied):
        permits.allow("x", "p", "¿Puedo?")
    assert not permits.answer("p-que-no-existe", "Permitir")
