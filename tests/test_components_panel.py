"""Pruebas de la pestaña Componentes: búsqueda, ficha y cola de subidas."""

import pytest
import json

from kicad_ai.components import LocalLibrary, build_component, panel
from kicad_ai.components.catalog import SymbolCatalog
from kicad_ai.components.community import ExportBackend, SharePolicy, ShareQueue
from kicad_ai.modules.kicad_libs import LibIndex
from test_catalog import _libs
from test_components import MOS, MOS_PINS, src


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    """Las piezas que la persona tenga en su biblioteca KiCad_AI no cuentan aquí."""
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "home"))


def _cat(tmp_path):
    index = LibIndex(None, variables={"KICAD10_SYMBOL_DIR": str(_libs(tmp_path))},
                     use_global=False)
    return SymbolCatalog(cache_dir=tmp_path / "cache", index=index).load()


def _record(mpn="AMS1117-3.3"):
    rec = build_component("nmos", mpn, "Ej", MOS, MOS_PINS, src(MOS),
                          datasheet={"url": "https://example.com/ej.pdf"})
    rec.validation = {"passed": True, "simulator": "ngspice 42", "checks": []}
    return rec


class Community:
    configured = True

    def __init__(self, parts=None, fail=False):
        self.parts, self.fail, self.calls = parts or [], fail, 0

    def find_mpn(self, mpn):
        self.calls += 1
        if isinstance(self.fail, BaseException):
            raise self.fail
        if self.fail:
            raise OSError("sin red")
        return [p for p in self.parts if p["mpn"] == mpn]


def test_search_marks_what_can_be_simulated(tmp_path):
    lib = LocalLibrary(tmp_path / "piezas")
    lib.save(_record())
    out = panel.search("regulador", cat=_cat(tmp_path), library=lib)
    sims = {h["name"]: h["sim"] for h in out["hits"]}
    assert sims == {"AMS1117-3.3": "ia", "AZ1117-3.3": ""}
    assert out["symbols"] == 5 and out["libraries"] == 3 and out["total"] == 2
    assert panel.search("regulador", cat=_cat(tmp_path), library=lib, limit=1)["total"] == 2
    r = panel.search("resistencia", cat=_cat(tmp_path), library=lib)["hits"][0]
    assert r["sim"] == "simbolo"
    assert set(r) == {"lib_id", "lib", "name", "value", "description", "keywords",
                      "footprint", "fp_filters", "datasheet", "source", "sim"}


def test_detail_lists_models_and_community(tmp_path):
    lib = LocalLibrary(tmp_path / "piezas")
    lib.save(_record())
    community = Community([{"id": "ldo/ams/ams1117-3-3", "mpn": "AMS1117-3.3"}])
    d = panel.detail("Regulator_Linear:AMS1117-3.3", cat=_cat(tmp_path), library=lib,
                     community=community)
    assert d["sim"] == "ia"
    assert [m["mpn"] for m in d["ai_models"]] == ["AMS1117-3.3"]
    assert d["community"] == community.parts and d["community_error"] == ""
    assert d["footprint"] == "Package_TO_SOT_SMD:SOT-223-3_TabPin2"


def test_detail_without_network_still_answers(tmp_path):
    d = panel.detail("Device:D_TVS", cat=_cat(tmp_path), library=LocalLibrary(tmp_path / "x"),
                     community=Community(fail=True))
    assert d["lib_id"] == "Device:D_TVS"
    assert "base comunitaria" in d["community_error"]


def test_unpublished_community_index_reads_as_not_published(tmp_path):
    import urllib.error
    missing = urllib.error.HTTPError("https://x/index.json", 404, "Not Found", {}, None)
    d = panel.detail("Device:D_TVS", cat=_cat(tmp_path), library=LocalLibrary(tmp_path / "x"),
                     community=Community(fail=missing))
    assert d["community_error"] == "La base comunitaria todavía no tiene su índice publicado"


def test_default_community_is_not_asked_again_after_a_failure(tmp_path, monkeypatch):
    shared = Community(fail=True)
    monkeypatch.setattr(panel, "_community", shared)
    monkeypatch.setattr(panel, "_community_failed", None)
    for _ in range(3):
        d = panel.detail("Device:D_TVS", cat=_cat(tmp_path),
                         library=LocalLibrary(tmp_path / "x"))
        assert "no responde" in d["community_error"]
    assert shared.calls == 1


def test_detail_carries_footprint_filters(tmp_path):
    d = panel.detail("Device:D_TVS", cat=_cat(tmp_path), library=LocalLibrary(tmp_path / "x"),
                     community=Community())
    assert d["fp_filters"] == "TO-???* *_Diode_* *SingleDiode* D_*"


def test_detail_of_unknown_symbol_is_an_error(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        panel.detail("Device:NO_EXISTE", cat=_cat(tmp_path), community=Community())


def _spy(sent):
    class Spy(ExportBackend):
        def submit(self, rec):
            sent.append(rec.id)
            return {"ok": True}
    return Spy


def test_share_queue_only_moves_on_the_panel_decision(tmp_path):
    queue, policy, sent = ShareQueue(), SharePolicy(tmp_path / "settings.json"), []
    req = queue.request(_record("EJ-N1"))
    listed = panel.shares(queue, policy)
    assert listed["policy"] is None
    [item] = listed["shares"]
    assert item["title"] == "Ej EJ-N1" and item["status"] == "waiting_for_user"
    assert "content" not in item and item["what_is_not_sent"]
    assert sent == []
    out = panel.decide(req.id, True, queue, _spy(sent))
    assert out["status"] == "sent" and sent == [_record("EJ-N1").id]
    import pytest
    with pytest.raises(ValueError):
        panel.decide(req.id, True, queue, _spy(sent))


def test_saved_locally_is_not_called_uploaded(tmp_path, monkeypatch):
    home = tmp_path / "casa"
    monkeypatch.setattr(panel.Path, "home", staticmethod(lambda: home))
    queue, policy = ShareQueue(), SharePolicy(tmp_path / "settings.json")
    req = queue.request(_record("EJ-N2"))
    folder = tmp_path / "para-subir"
    panel.decide(req.id, True, queue, lambda: ExportBackend(folder))
    [item] = panel.shares(queue, policy)["shares"]
    assert item["state"] == "saved" and folder.as_posix() in item["note"]
    assert item["saved"].endswith("ej-n2.json")
    short = panel._short_folder(home / ".kicad-ai" / "para-subir" / "parts" / "x.json")
    assert short == "~/.kicad-ai/para-subir"


def test_choosing_auto_sends_what_was_waiting(tmp_path):
    queue, policy, sent = ShareQueue(), SharePolicy(tmp_path / "settings.json"), []
    queue.request(_record("EJ-N1"))
    assert panel.set_policy("ask", queue, policy, _spy(sent)) == {"policy": "ask", "sent": 0}
    assert sent == []
    assert panel.set_policy("auto", queue, policy, _spy(sent)) == {"policy": "auto", "sent": 1}
    assert json.loads((tmp_path / "settings.json").read_text())["share_public_parts"] == "auto"


def test_bridge_answers_component_commands(tmp_path, monkeypatch):
    from test_panel_bridge import run
    cat = _cat(tmp_path)
    monkeypatch.setattr(panel, "catalog", lambda project_dir, **kw: cat)
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(panel, "LocalLibrary", lambda: LocalLibrary(tmp_path / "vacia"))
    events = run([{"id": 1, "cmd": "components", "query": "diodo tvs"},
                  {"id": 2, "cmd": "share_decide", "request_id": "nada", "approve": True}])
    first, second = sorted(events, key=lambda e: e["id"])
    assert first["type"] == "components"
    assert [h["lib_id"] for h in first["hits"]] == ["Device:D_TVS"]
    assert second["type"] == "error"


def test_offer_is_the_cheapest_with_stock():
    from types import SimpleNamespace as NS
    from kicad_ai.components import panel

    def part(mfr, lcsc, stock, price):
        return NS(mfr=mfr, lcsc=lcsc, package="SOT-223", stock=stock, unit_price=lambda n: price)
    shop = NS(search=lambda q: [part("AMS1117-3.3", "C1", 0, 0.01), part("AMS1117-3.3", "C2", 900, 0.034), part("AMS1117-3.3", "C3", 50, 0.2),
                                part("LM1117", "C4", 900, 0.001)])
    assert panel.offer("Regulator_Linear:AMS1117-3.3", shop) == {"lcsc": "C2", "mfr": "AMS1117-3.3", "package": "SOT-223", "stock": 900, "price": "0,034 USD"}
    assert panel.offer("Device:R", shop) == {}          # una resistencia cualquiera no es una pieza de la tienda
