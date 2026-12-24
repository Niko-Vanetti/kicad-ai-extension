"""Piezas que KiCad no trae: símbolo, huella, 3D y simulación creados con las herramientas de la IA."""

import json
import subprocess
import urllib.error
import urllib.parse

import pytest

from kicad_ai.components import chip
from kicad_ai.components.agent_tools import register_component_tools
from kicad_ai.components.community import (MAX_LINK, CommunityIndex, GhCli, LinkBackend, SharePolicy,
                                           ShareQueue, offer_share)
from kicad_ai.components.kicad_link import MODELS_FILE, ensure_models, spice_of
from kicad_ai.components.library import LocalLibrary
from kicad_ai.components.record import ComponentRecord, validate_record_dict
from kicad_ai.draw.tools import draw_steps
from kicad_ai.modules import sexpr
from kicad_ai.modules.kicad_libs import LibIndex
from kicad_ai.parts import shelf
from kicad_ai.parts.tools import register_part_tools
from kicad_ai.sim.engine import find_library

from fakesheet import FakeEditor

PINS = [{"num": "1", "name": "IN", "type": "input"}, {"num": "2", "name": "VM", "type": "power_in"},
        {"num": "3,4", "name": "OUT", "type": "output"}, {"num": "5", "name": "GND", "type": "power_in"},
        {"num": "6", "name": "~{SLEEP}", "type": "input"}]
PADS = [{"row": {"first": 1, "count": 3, "x": -1.5, "y": -0.65, "dx": 0, "dy": 0.65}, "w": 0.6, "h": 0.3},
        {"row": {"first": 4, "count": 3, "x": 1.5, "y": 0.65, "dx": 0, "dy": -0.65}, "w": 0.6, "h": 0.3}]
MEASURES = [{"pads": ["1", "2"], "dx": 0, "dy": 0.65, "source": "p. 9"},
            {"pads": ["1", "6"], "dx": 3.0, "source": "p. 9"},
            {"pad": "1", "w": 0.6, "h": 0.3, "source": "p. 9"}]
def pdf_file(folder, *texts) -> str:
    """Un PDF de verdad con una página por texto."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    w = PdfWriter()
    for text in texts:
        page = w.add_blank_page(600, 800)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})})
        body = DecodedStreamObject()
        lines = "".join(f"({line}) Tj 0 -14 Td " for line in text.splitlines())
        body.set_data(f"BT /F1 10 Tf 40 760 Td {lines}ET".encode("latin-1"))
        page[NameObject("/Contents")] = w._add_object(body)
    path = folder / "hoja.pdf"
    w.write(str(path))
    return str(path)


PART = {"mpn": "MB-1", "description": "Medio puente", "pins": PINS, "footprint": {"pads": PADS},
        "measures": MEASURES, "body": {"w": 2.6, "l": 2.4, "h": 0.9},
        "datasheet_url": "https://www.ti.com/lit/gpn/mb-1"}
VALUES = {"ron_hs": 0.01, "ron_ls": 0.012, "vih": 1.5}
BODY = ["Bc c GND V={v(IN,GND)>{vih} && v(nSLEEP,GND)>{vih} ? 1 : 0}", "Rc c d 1k", "Cc d GND 10p",
        "Bh VM OUT I={v(VM,OUT)*(v(d,GND)>0.5 ? 1/{ron_hs} : 1n)}",
        "Bl OUT GND I={v(OUT,GND)*(v(d,GND)>0.5 ? 1n : 1/{ron_ls})}"]
TESTS = [
    {"name": "umbral", "drive": {"VM": 12, "GND": 0, "IN": "PWL(0 0 3m 3)", "nSLEEP": 3.3}, "loads": ["R1 OUT GND 2.4"],
     "stop": 0.003, "measure": "v(OUT,GND)", "take": "cross", "level": 6, "expect": "vih/1000", "tol_pct": 3, "source": "p. 1"},
    {"name": "alto", "drive": {"VM": 12, "GND": 0, "IN": 3.3, "nSLEEP": 3.3}, "loads": ["R1 OUT GND 2.4"],
     "measure": "v(OUT,GND)", "expect": "12*2.4/(2.4+ron_hs)", "tol_pct": 1, "source": "p. 1"},
    {"name": "bajo", "drive": {"VM": 12, "GND": 0, "IN": 0, "nSLEEP": 3.3}, "loads": ["R1 VM OUT 2.4"],
     "measure": "v(OUT,GND)", "expect": "12*ron_ls/(2.4+ron_ls)", "tol_pct": 2, "source": "p. 1"},
    {"name": "corriente", "drive": {"VM": 12, "GND": 0, "IN": 3.3, "nSLEEP": 3.3},
     "loads": ["R1 OUT GND 2.4"], "measure": "i(R1)", "expect": "12/(2.4+ron_hs)", "tol_pct": 2,
     "source": "p. 1"}]
CHIP = {"family": "chip", "mpn": "MB-1", "manufacturer": "Ej", "values": VALUES,
        "sources": {k: "p. 1" for k in VALUES}, "function": "medio puente para motor",
        "body": BODY, "tests": TESTS, "datasheet_url": "https://www.ti.com/lit/gpn/mb-1"}
needs_spice = pytest.mark.skipif(not find_library(), reason="no hay ngspice")


@pytest.fixture
def kit(tmp_path, monkeypatch):
    """Las herramientas con una carpeta de datos vacía y un editor de mentira."""
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "datos"))
    monkeypatch.setenv("KICAD_AI_GH", "0")
    for d in (PART, CHIP):
        monkeypatch.setitem(d, "datasheet_path", pdf_file(tmp_path, "MB-1 half bridge"))
    handlers = {}

    def tool(name, description, properties=None, required=None):
        return lambda fn: handlers.setdefault(name, fn)
    editor = FakeEditor()
    queue = ShareQueue()
    register_part_tools(tool, editor.link)
    register_component_tools(tool, LocalLibrary(), CommunityIndex(""), queue, lambda: None,
                             SharePolicy(), lambda: LinkBackend("a/b"),
                             refresh=lambda: "")
    return handlers, editor, queue


def test_part_make_creates_everything(kit):
    handlers, editor, _ = kit
    out = handlers["part_make"](PART)
    assert out["ok"] and out["symbol"] == "KiCad_AI:MB-1" and len(out["checked"]) >= 3
    assert out["_images"][0]["media_type"] == "image/png"
    assert out["model_pins"] == {"1": "IN", "2": "VM", "3": "OUT", "4": "OUT", "5": "GND", "6": "nSLEEP"}
    assert [o for o in editor.log if o["op"] == "library"][0]["name"] == "KiCad_AI"
    libs = LibIndex(use_global=False)
    assert {str(p["number"]) for p in libs.footprint("KiCad_AI:MB-1").pads} == set("123456")
    assert libs.symbol("KiCad_AI:MB-1")
    assert (shelf.models_dir() / "MB-1.wrl").read_text(encoding="utf-8").startswith("#VRML")


def test_part_make_rejects_what_does_not_match(kit):
    handlers, _, _ = kit
    wrong = handlers["part_make"]({**PART, "measures": [{**MEASURES[0], "dy": 0.5}, *MEASURES[1:]]})
    assert not wrong["ok"] and "0.500" in wrong["errors"][0]
    assert not handlers["part_make"]({**PART, "measures": MEASURES[:1]})["ok"]
    assert not handlers["part_make"]({**PART, "pins": PINS[:-1]})["ok"]
    assert not shelf.symbols_file().exists()


def test_symbols_do_not_step_on_each_other(kit):
    handlers, _, _ = kit
    handlers["part_make"](PART)
    handlers["part_make"]({**PART, "mpn": "MB-2"})
    handlers["part_make"]({**PART, "description": "Corregido"})
    tree = sexpr.parse(shelf.symbols_file().read_text(encoding="utf-8"))
    assert sorted(str(s[1]) for s in sexpr.children(tree, "symbol")) == ["MB-1", "MB-2"]


@needs_spice
def test_chip_is_simulated_shared_and_reused(kit, tmp_path):
    handlers, _, queue = kit
    handlers["part_make"](PART)
    out = handlers["component_build"]({**CHIP, "body": ["* comentario", *BODY]})
    assert out["validated"] and out["symbol"] == "KiCad_AI:MB-1"
    text = shelf.symbols_file().read_text(encoding="utf-8")
    assert "Sim.Library" in text and "1=p_1 2=p_2" in text
    [item] = queue.pending()
    assert item["status"] == "ready" and item["content"]["cad"]["pins"]

    found = handlers["component_search"]({"function": "medio puente", "pins": ["IN", "OUT", "VM", "GND"]})
    assert found["similar"][0]["id"] == "chip/ej/mb-1"
    assert handlers["component_get"]({"id": "chip/ej/mb-1"})["model"]["body"] == BODY
    handlers["part_make"]({**PART, "mpn": "MB-2"})
    other = handlers["component_build"]({
        "family": "chip", "mpn": "MB-2", "manufacturer": "Ej", "base_id": "chip/ej/mb-1",
        "values": {**VALUES, "ron_hs": 0.05}, "sources": {k: "p. 2" for k in VALUES},
        "datasheet_url": "https://www.ti.com/lit/gpn/mb-2", "datasheet_path": CHIP["datasheet_path"]})
    assert other["validated"] and other["derived_from"]["changed"] == ["ron_hs"]
    cites = [t["source"] for t in handlers["component_get"]({"id": "chip/ej/mb-2"})["model"]["tests"]]
    assert all("p. 2" in c or "MB-1" in c for c in cites) and any("p. 2" in c for c in cites)

    folder = tmp_path / "proyecto"
    folder.mkdir()
    ensure_models(folder, {"KAI_MB_1"}, LocalLibrary())
    ensure_models(folder, {"KAI_MB_2"}, LocalLibrary())
    models = (folder / MODELS_FILE).read_text(encoding="utf-8")
    assert models.count(".subckt KAI_MB_1 ") == models.count(".subckt KAI_MB_2 ") == 1


@needs_spice
def test_a_failing_model_is_not_kept(kit):
    handlers, _, queue = kit
    handlers["part_make"](PART)
    bad = [{**TESTS[0], "expect": 6}, *TESTS[1:]]
    out = handlers["component_build"]({**CHIP, "tests": bad})
    assert out["saved"] is False and not out["checks"][0]["passed"]
    assert LocalLibrary().all() == [] and queue.pending() == []


@needs_spice
def test_community_part_brings_its_symbol(kit, tmp_path, monkeypatch):
    handlers, _, _ = kit
    handlers["part_make"](PART)
    handlers["component_build"](CHIP)
    rec = LocalLibrary().get("chip/ej/mb-1")
    base = tmp_path / "base/parts/chip/ej"
    base.mkdir(parents=True)
    (base / "mb-1.json").write_text(rec.to_json(), encoding="utf-8")
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "otro"))
    other = {}
    register_component_tools(lambda name, *_: lambda fn: other.setdefault(name, fn), LocalLibrary(),
                             CommunityIndex(str(tmp_path / "base")), ShareQueue(), lambda: None)
    out = other["component_use_community"]({"id": "chip/ej/mb-1"})
    assert out["symbol"] == "KiCad_AI:MB-1" and shelf.symbols_file().is_file()
    assert "Sim.Name" in shelf.symbols_file().read_text(encoding="utf-8")


@pytest.mark.parametrize("line", [
    ".include /etc/passwd", ".control", "B1 a b V={system(1)}", "R1 a b 1k\n.lib x", "Xa a b otro",
    ".model m1 d file=x", "A1 a b leer"])
def test_chip_body_only_takes_elements_that_calculate(line):
    model = {"name": "KAI_X", "pins": ["a", "b"], "params": {}, "body": [line], "tests": [],
             "function": "x"}
    assert any("no permitida" in p for p in chip.problems(model, {}, {"1": "a"}))


def test_chip_formula_is_not_code():
    assert chip.number("12-5*ron", {"ron": 0.1}) == 11.5
    for text in ("__import__('os')", "ron.real", "[1][0]", "9**9**9"):
        with pytest.raises(ValueError):
            chip.number(text, {"ron": 1})


def _record() -> ComponentRecord:
    rec = ComponentRecord(
        family="chip", mpn="MB-1", manufacturer="Ej", values=VALUES,
        model={"name": "KAI_MB_1", "kind": "subckt", "spice_type": "SUBCKT", "function": "medio puente",
               "pins": ["IN", "VM", "OUT", "GND", "nSLEEP"], "params": VALUES, "body": BODY,
               "tests": TESTS, "estimates": []},
        kicad={"sim_device": "SUBCKT", "sim_type": "",
               "pin_map": {"1": "IN", "2": "VM", "3": "OUT", "4": "OUT", "5": "GND", "6": "nSLEEP"}},
        sources={k: "p. 1" for k in VALUES}, datasheet={"url": "https://www.ti.com/x"},
        validation={"passed": True, "simulator": "ngspice", "checks": []})
    assert validate_record_dict(rec.to_dict()) == []
    return rec


def test_link_carries_the_model_or_leaves_it_to_paste():
    rec = _record()
    out = LinkBackend("a/b").submit(rec)
    assert out["publish"].startswith("https://github.com/a/b/new/main/parts/chip/ej?")
    if "paste" not in out:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(out["publish"]).query)
        assert json.loads(query["value"][0])["id"] == rec.id
    rec.model["estimates"] = ["x" * MAX_LINK]
    out = LinkBackend("a/b").submit(rec)
    assert len(out["publish"]) < 300 and json.loads(out["paste"])["id"] == rec.id


def _gh(calls, push):
    def run(args, stdin=None):
        method, path = args[2], args[3]
        calls.append((method, path, json.loads(stdin) if stdin else None))
        done = {"returncode": 0, "stderr": ""}
        if path == "repos/a/b":
            body = {"default_branch": "main", "permissions": {"push": push}}
        elif path.endswith("/forks"):
            body = {"full_name": "yo/b"}
        elif "/git/ref/" in path:
            body = {"object": {"sha": "abc"}}
        elif method == "GET":
            return subprocess.CompletedProcess(args, 1, "", "gh: Not Found (HTTP 404)")
        else:
            body = {"html_url": "https://github.com/a/b/pull/1"}
        return subprocess.CompletedProcess(args, stdout=json.dumps(body), **done)
    return run


@pytest.mark.parametrize("push,where", [(True, "a/b"), (False, "yo/b")])
def test_upload_with_the_github_session(tmp_path, push, where):
    calls = []
    policy, queue = SharePolicy(tmp_path / "s.json"), ShareQueue()
    backend = GhCli("a/b", _gh(calls, push))
    waiting = offer_share(_record(), queue, policy, lambda: backend)
    assert waiting["status"] == "waiting_for_user" and calls == []      # sin su permiso no sale nada
    policy.set("auto")
    sent = offer_share(_record(), queue, policy, lambda: backend)
    assert sent["shared"] and sent["result"]["pull_request"].endswith("/pull/1")
    assert any(p.startswith(f"repos/{where}/contents/parts/chip/") for m, p, _ in calls if m == "PUT")
    head = next(b["head"] for m, p, b in calls if p == "repos/a/b/pulls")
    assert head.startswith(where.split("/")[0] + ":componente/")
    assert any(p.endswith("/forks") for _, p, _ in calls) is not push


def test_gh_error_keeps_its_code():
    backend = GhCli("a/b", lambda args, stdin=None: subprocess.CompletedProcess(
        args, 1, "", "gh: Forbidden (HTTP 403)"))
    with pytest.raises(urllib.error.HTTPError) as err:
        backend.submit(_record())
    assert err.value.code == 403


def test_drawing_brings_the_models_to_the_project(kit, tmp_path):
    _, editor, _ = kit
    LocalLibrary().save(_record())
    state = editor.state

    def with_file():
        out = state()
        out["file"] = str(tmp_path / "x.kicad_sch")
        return out
    editor.state = with_file
    draw_steps(editor.link, [{"do": "place", "lib": "Device:R", "ref": "R1", "x": 50, "y": 50, "fields": {
        "Sim.Library": MODELS_FILE, "Sim.Name": "KAI_MB_1"}}], pause_s=0)
    assert spice_of(_record()) in (tmp_path / MODELS_FILE).read_text(encoding="utf-8")


def test_a_model_that_never_ends_is_cut(monkeypatch):
    import subprocess as sp

    def slow(*args, **kwargs):
        raise sp.TimeoutExpired("ngspice", 25)
    monkeypatch.setattr(chip.subprocess, "run", slow)
    rows = chip.run_tests(_record().model, VALUES)
    assert len(rows) == len(TESTS) and all("no convergió" in r["error"] and not r["passed"] for r in rows)
