"""La sincronización con la base compartida: lo que sale, lo que entra y lo que no se repite."""

import io
import json
import os
import urllib.error
from pathlib import Path

import pytest

os.environ["KICAD_AI_COMMUNITY_INDEX"] = ""
from kicad_ai.components import community, sync  # noqa: E402
from kicad_ai.components.agent_tools import register_component_tools, shared_already  # noqa: E402
from kicad_ai.components.community import (CommunityIndex, GhCli, LinkBackend, RelayBackend, SharePolicy,  # noqa: E402
                                           ShareQueue, TryLater, backend_from_env, folder_name, repo_path)
from kicad_ai.components.library import LocalLibrary, index_entry  # noqa: E402
from kicad_ai.components.record import ComponentRecord  # noqa: E402

EXAMPLE = Path(__file__).parent.parent / "community/parts/nmos/fabricante-ejemplo/ej-n1.json"


def record(mpn="EJ-N1", version="1.0.0", **change):
    d = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    d.pop("id")
    rec = ComponentRecord.from_dict({**d, "mpn": mpn, "version": version, **change})
    rec.validation = {"passed": True, "simulator": "ngspice", "checks": []}
    rec.datasheet = {"url": "https://www.ti.com/x.pdf"}
    return rec


def base(folder: Path, *recs) -> CommunityIndex:
    for rec in recs:
        path = folder / "parts" / f"{rec.id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rec.to_json(), encoding="utf-8")
    folder.mkdir(exist_ok=True)
    (folder / "index.json").write_text(json.dumps({"parts": [index_entry(r) for r in recs]}), encoding="utf-8")
    return CommunityIndex(str(folder), cache_dir=folder / "cache")


class Relay(RelayBackend):
    def __init__(self, fail=None):
        super().__init__("https://servicio.example")
        self.got, self.fail = [], fail

    def submit(self, rec):
        if self.fail:
            raise self.fail
        self.got.append((rec.id, rec.version))
        return {"status": "received", "pull_request": "https://github.com/x/pull/1"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path / "datos"))
    monkeypatch.setenv("KICAD_AI_GH", "0")
    monkeypatch.delenv("KICAD_AI_NO_UPDATES", raising=False)
    policy = SharePolicy()
    policy.set("auto")
    return tmp_path, LocalLibrary(), ShareQueue(tmp_path / "cola"), policy


def go(home, index, relay):
    tmp, library, queue, policy = home
    stamp = tmp / "turno"
    stamp.unlink(missing_ok=True)
    return sync.run(library, index, queue, policy, lambda: relay, stamp)


def test_what_was_made_here_goes_out_once(home):
    tmp, library, queue, _ = home
    library.save(record("EJ-N1"))
    library.save(record("EJ-N2"))
    library.save(record("MIO", origin="propio"))
    index, relay = base(tmp / "base", record("EJ-N2")), Relay()
    assert go(home, index, relay) == {"received": [], "sent": 1}
    assert [i for i, _v in relay.got] == [record("EJ-N1").id]        # ni la propia ni la que ya estaba
    assert go(home, index, relay)["sent"] == 0


def test_without_network_it_waits_and_survives_closing(home):
    tmp, library, queue, _ = home
    library.save(record())
    index = base(tmp / "base")
    assert go(home, index, Relay(TryLater("no hay conexión con la base")))["sent"] == 0
    again = ShareQueue(tmp / "cola")                                # otra ventana, u otro día
    assert [i["status"] for i in again.pending()] == ["retry"]
    relay = Relay()
    home = (tmp, library, again, home[3])
    assert go(home, index, relay)["sent"] == 1 and len(relay.got) == 1
    assert ShareQueue(tmp / "cola").pending()[0]["status"] == "sent"


def test_nothing_leaves_without_permission_or_after_discarding(home):
    tmp, library, queue, policy = home
    index, relay = base(tmp / "base"), Relay()
    library.save(record())
    policy.set("ask")
    assert go(home, index, relay)["sent"] == 0 and queue.pending() == []
    req = queue.request(record())
    queue.decide(req.id, False, None)
    policy.set("auto")
    assert go(home, index, relay)["sent"] == 0 and relay.got == []


def test_corrected_parts_come_in_and_the_old_one_stays_beside(home):
    tmp, library, _, _ = home
    library.save(record(version="1.0.9"))
    index = base(tmp / "base", record(version="1.0.10"), record("OTRA"))
    assert go(home, index, Relay())["received"] == [record().id]
    assert library.get(record().id).version == "1.0.10"
    assert '"1.0.9"' in library.path_for(record().id).with_suffix(".anterior").read_text(encoding="utf-8")
    assert len(library.all()) == 1                                  # lo que no se usa no se baja


def test_windows_take_turns(home):
    tmp, library, queue, policy = home
    index, stamp = base(tmp / "base"), tmp / "turno"
    first = sync.run(library, index, queue, policy, Relay, stamp)
    assert "sent" in first and sync.run(library, index, queue, policy, Relay, stamp) == {"skipped": True}


def test_the_ai_does_not_repeat_a_shared_part(home):
    tmp, library, queue, policy = home
    index, handlers = base(tmp / "base", record()), {}

    def tool(name, *_a, **_k):
        return lambda fn: handlers.setdefault(name, fn)
    relay = Relay()
    register_component_tools(tool, library, index, queue, lambda: None, policy, lambda: relay)
    rec = record()
    args = {"family": "nmos", "mpn": "EJ-N1", "manufacturer": rec.manufacturer, "values": rec.values,
            "sources": rec.sources, "pin_map": rec.kicad["pin_map"], "datasheet_url": "https://www.ti.com/x.pdf"}
    out = handlers["component_build"](args)
    assert out["already_shared"] == [rec.id] and "component_use_community" in out["next"] and library.all() == []
    handlers["component_build"]({**args, "rehacer": "el rds_on está mal"})
    assert library.get(rec.id).version == "1.0.1"                   # una corrección no pisa: sube de versión
    assert shared_already(index, "NO-ESTA") is None and shared_already(CommunityIndex(""), "EJ-N1") is None


def folders(folder: Path, *pieces) -> CommunityIndex:
    """La base con una carpeta por pieza: (carpeta, registro). Sin copia en parts/, para ver de dónde se lee."""
    for name, rec in pieces:
        path = folder / "Components" / name / "Sim/simulacion.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rec.to_json(), encoding="utf-8")
    folder.mkdir(exist_ok=True)
    (folder / "index.json").write_text(json.dumps({
        "parts": [index_entry(r) for _n, r in pieces],
        "components": [{"id": n, "simulation": r.id} for n, r in pieces] + [{"id": "MG90S"}, {"id": "../fuera"}, "x"]}),
        encoding="utf-8")
    return CommunityIndex(str(folder))


def test_each_part_is_read_from_its_folder(home):
    tmp, rec = home[0], record()
    index = folders(tmp / "base", ("EJ-N1", rec))
    assert index.fetch(rec.id).mpn == "EJ-N1" and index.find_mpn("ej-n1")[0]["id"] == rec.id
    assert [c["id"] for c in index.components()] == ["EJ-N1", "MG90S"]      # lo que no es una carpeta no cuenta
    base(tmp / "base", record(version="2.0.0"))                             # la base cambió después de leer el índice
    (tmp / "base/Components/EJ-N1/Sim/simulacion.json").unlink()
    assert index.fetch(rec.id).version == "2.0.0"


def test_uploads_go_to_the_folder_of_the_part(home):
    tmp, rec = home[0], record()
    assert repo_path(rec) == f"parts/{rec.id}.json"                         # sin índice, la ruta que siempre vale
    base(tmp / "vieja", rec)
    CommunityIndex(str(tmp / "vieja")).entries()
    assert repo_path(rec) == f"parts/{rec.id}.json"                         # un índice guardado de antes del cambio
    folders(tmp / "base", ("EJ-N1-Otra", rec)).entries()
    assert repo_path(rec) == "Components/EJ-N1-Otra/Sim/simulacion.json"    # la que ya tiene
    assert repo_path(record("LM317T/NOPB")) == "Components/LM317T-NOPB/Sim/simulacion.json"
    assert repo_path(record("mg90s")) == "parts/nmos/fabricante-ejemplo/mg90s.json"     # ese nombre ya es de otra
    seen = []
    RelayBackend("https://s.example", lambda req: (seen.append(json.loads(req.data)), io.BytesIO(b"{}"))[1]).submit(rec)
    assert list(seen[0]["files"]) == ["Components/EJ-N1-Otra/Sim/simulacion.json"]
    assert "/new/main/Components/EJ-N1-Otra/Sim?filename=simulacion.json" in LinkBackend("a/b").submit(rec)["publish"]


def test_folder_names_are_the_ones_the_base_accepts():
    for mpn, name in {"LM317": "LM317", "AMS1117-3.3": "AMS1117-3.3", "MAX3232ECAE+": "MAX3232ECAE", "Módulo L298N": "Modulo-L298N",
                      "a. - b.": "a-b"}.items():
        assert folder_name(mpn) == name


def test_relay_speaks_like_the_service(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))
    (tmp_path / "community-index.json").write_text(json.dumps({"components": [{"id": "OTRA"}]}), encoding="utf-8")
    seen = []

    def opener(req):
        seen.append((req.full_url, json.loads(req.data)))
        return io.BytesIO(b'{"status": "received", "pull_request": "https://github.com/x/pull/1"}')
    out = RelayBackend("https://s.example/", opener).submit(record())
    assert out["status"] == "received" and seen[0][0] == "https://s.example/v1/piezas"
    assert list(seen[0][1]["files"]) == ["Components/EJ-N1/Sim/simulacion.json"]

    def failing(code, body=b'{"error": "motivo"}'):
        def opener(req):
            raise urllib.error.HTTPError(req.full_url, code, "", None, io.BytesIO(body))
        return RelayBackend("https://s.example", opener)
    for code in (429, 500, 503):
        with pytest.raises(TryLater):
            failing(code).submit(record())
    with pytest.raises(ValueError, match="motivo"):
        failing(409).submit(record())
    with pytest.raises(TryLater):
        RelayBackend("https://s.example", lambda req: (_ for _ in ()).throw(OSError())).submit(record())
    with pytest.raises(ValueError):
        RelayBackend("http://s.example")


def test_the_service_is_found_in_the_base(home, monkeypatch):
    tmp = home[0]
    monkeypatch.delenv("KICAD_AI_UPLOAD_URL", raising=False)
    monkeypatch.setattr(community, "SERVICE", community._Service())
    monkeypatch.setenv("KICAD_AI_COMMUNITY_INDEX", str(tmp / "base"))
    base(tmp / "base")
    assert isinstance(backend_from_env(), LinkBackend)
    (tmp / "base/servicio.json").write_text('{"subidas": "https://s.example"}', encoding="utf-8")
    monkeypatch.setattr(community, "SERVICE", community._Service())
    assert backend_from_env().url == "https://s.example"
    monkeypatch.setenv("KICAD_AI_GH", "1")
    monkeypatch.setattr(GhCli, "signed_in", classmethod(lambda cls: True))
    monkeypatch.setattr(GhCli, "maintains", classmethod(lambda cls, repo: True))
    assert isinstance(backend_from_env(), GhCli)                    # quien mantiene la base, directo
    monkeypatch.setattr(GhCli, "maintains", classmethod(lambda cls, repo: False))
    assert isinstance(backend_from_env(), RelayBackend)             # con cuenta pero sin permiso, por el servicio


def test_own_limits_card_goes_through_the_service(home):
    from kicad_ai import fichas
    sent, policy = [], home[3]
    path = fichas.own_dir() / "lm358.json"
    path.parent.mkdir(parents=True)
    path.write_text("{}", encoding="utf-8")
    relay = RelayBackend("https://s.example", lambda req: (sent.append(json.loads(req.data)), io.BytesIO(b"{}"))[1])
    assert fichas.share(path, policy, lambda: relay)["shared"] == "sent"
    assert list(sent[0]["files"]) == ["kicad_ai/fichas/datos/lm358.json"]
    assert fichas.share(path, policy, lambda: relay) == {} and len(sent) == 1
    path.write_text('{"a": 1}', encoding="utf-8")
    policy.set("ask")
    assert fichas.share(path, policy, lambda: relay) == {} and len(sent) == 1
