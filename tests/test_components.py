"""Pruebas de componentes simulados desde datasheets.

Las que usan ngspice se saltan si no está instalado (en Linux: paquete
ngspice). Los valores de los ejemplos son inventados para la prueba; no son
de ningún datasheet real.
"""

from __future__ import annotations

import io
import json
import os
import math
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KICAD_AI_COMMUNITY_INDEX"] = ""  # las pruebas no salen a internet

from kicad_ai import server  # noqa: E402
from kicad_ai.components import (FAMILIES, LocalLibrary, build_component,  # noqa: E402
                                 derive_component, find_runner, make_model_name, part_id)
from kicad_ai.components.agent_tools import register_component_tools  # noqa: E402
from kicad_ai.components.community import (CommunityIndex, ExportBackend,  # noqa: E402
                                           GitHubBackend, SharePolicy, ShareQueue,
                                           offer_share, privacy_problems)
from kicad_ai.components.families import fit_diode_points, VT  # noqa: E402
from kicad_ai.components.kicad_link import (sim_fields, sim_pins,  # noqa: E402
                                            write_project_models)
from kicad_ai.components.library import index_entry, rank_equivalents  # noqa: E402
from kicad_ai.components.record import ComponentRecord, validate_record_dict  # noqa: E402

RUNNER = find_runner()
needs_ngspice = unittest.skipIf(RUNNER is None, "ngspice no está instalado")

MOS = dict(polarity="n", vds_max=55, vgs_th_min=1, vgs_th_max=2, rds_on=0.022,
           vgs_rds_on=10, id_rds_on=25, gfs=21, id_gfs=25, vds_gfs=25, ciss=1.7e-9,
           coss=4e-10, crss=1.5e-10, vds_cap=25, vsd=1.0, is_vsd=25)
MOS_PINS = {"1": "G", "2": "D", "3": "S"}


def src(values):
    return {k: "p. 1, tabla de prueba" for k in values}


class FakeRunner:
    """Devuelve el objetivo exacto de cada comprobación: sirve para probar el
    flujo sin ngspice."""
    name = "falso"

    def __init__(self):
        self.netlists = []

    def version(self):
        return "0"

    def run(self, netlist):
        self.netlists.append(netlist)
        return {"value": 1.0}


class FitTests(unittest.TestCase):
    def test_diode_three_points_recovers_parameters(self):
        is_, n, rs = 1e-12, 1.8, 0.05
        pts = [[i, n * VT * math.log(i / is_) + rs * i] for i in (1e-3, 1e-2, 1e-1, 1.0)]
        fi, fn, frs = fit_diode_points(pts)
        self.assertAlmostEqual(fn, n, places=4)
        self.assertAlmostEqual(frs, rs, places=4)
        self.assertAlmostEqual(math.log(fi), math.log(is_), places=3)

    def test_mosfet_fit_is_positive(self):
        p, est = FAMILIES["nmos"].fit(MOS)
        for k in ("kp", "rd", "rs", "cgs", "cjo", "cgdmin", "cgdmax"):
            self.assertGreater(p[k], 0, k)
        self.assertEqual(p["vto"], 1.5)
        self.assertTrue(any("cgdmax" in e for e in est))

    def test_pmos_has_negative_threshold(self):
        p, _ = FAMILIES["pmos"].fit({**MOS, "polarity": "n"})
        self.assertTrue(p["pchan"])
        self.assertLess(p["vto"], 0)

    def test_missing_required_value(self):
        with self.assertRaises(ValueError):
            FAMILIES["nmos"].fit({"vgs_th": 2})

    def test_every_family_has_schema(self):
        for fam in FAMILIES.values():
            s = fam.schema()
            if fam.id == "chip":            # sus valores los decide cada pieza
                continue
            self.assertTrue(s["fields"], fam.id)
            self.assertTrue(all(f["unit"] is not None for f in s["fields"]), fam.id)


class RecordTests(unittest.TestCase):
    def setUp(self):
        self.rec = build_component("nmos", "EJ-N1", "Fabricante Ejemplo", MOS, MOS_PINS,
                                   src(MOS), None, "TO-220AB")

    def test_names(self):
        self.assertEqual(part_id("nmos", "Fabricante Ejemplo", "EJ N1/A"),
                         "nmos/fabricante-ejemplo/ej-n1-a")
        self.assertEqual(make_model_name("irf-540n"), "KAI_IRF_540N")

    def test_roundtrip_and_validation(self):
        d = json.loads(self.rec.to_json())
        self.assertEqual(validate_record_dict(d), [])
        self.assertEqual(ComponentRecord.from_dict(d).id, self.rec.id)

    def test_value_without_source_is_rejected(self):
        d = self.rec.to_dict()
        d["sources"].pop("rds_on")
        self.assertTrue(any("rds_on" in e for e in validate_record_dict(d)))

    def test_spice_commands_are_rejected(self):
        d = self.rec.to_dict()
        d["mpn"] = "X .include /etc/passwd"
        self.assertTrue(any("comandos" in e for e in validate_record_dict(d)))

    def test_without_ngspice_is_not_validated(self):
        self.assertFalse(self.rec.validation["passed"])
        self.assertIn("skipped", self.rec.validation)


class KiCadLinkTests(unittest.TestCase):
    def test_primitive_goes_in_sim_params(self):
        rec = build_component("pmos", "EJ-P1", "Ej", MOS, {"1": "G", "2": "S", "3": "D"},
                              src(MOS))
        f = sim_fields(rec)
        self.assertEqual(f["Sim.Device"], "PMOS")
        self.assertEqual(f["Sim.Type"], "VDMOS")
        self.assertEqual(f["Sim.Pins"], "1=G 2=S 3=D")
        self.assertNotIn("pchan", f["Sim.Params"])
        self.assertIn("vto=-1.5", f["Sim.Params"])
        self.assertNotIn("Sim.Library", f)

    def test_pin_order_is_numeric(self):
        self.assertEqual(sim_pins({"10": "a", "2": "b", "1": "c"}), "1=c 2=b 10=a")

    def test_subckt_uses_project_models_file(self):
        vals = dict(gbw=1e6)
        rec = build_component("opamp", "EJ-OA", "Ej", vals,
                              {"1": "out", "2": "inn", "3": "inp", "4": "vee", "8": "vcc"},
                              src(vals))
        f = sim_fields(rec)
        self.assertEqual(f["Sim.Device"], "SUBCKT")
        self.assertEqual(f["Sim.Name"], "KAI_EJ_OA")
        with tempfile.TemporaryDirectory() as tmp:
            path = write_project_models(tmp, [rec])
            text = path.read_text()
        self.assertIn(".subckt KAI_EJ_OA inp inn vcc vee out", text)


class LibraryTests(unittest.TestCase):
    def test_save_search_and_equivalents(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = LocalLibrary(tmp)
            a = build_component("nmos", "EJ-N1", "Ej", MOS, MOS_PINS, src(MOS))
            b_vals = {**MOS, "rds_on": 0.03}
            b = build_component("nmos", "EJ-N2", "Ej", b_vals, MOS_PINS, src(b_vals))
            lib.save(a)
            lib.save(b)
            self.assertEqual(lib.get(a.id).mpn, "EJ-N1")
            self.assertEqual(lib.find_mpn("ej n1")[0]["id"], a.id)
            ranked = rank_equivalents("nmos", {**a.key_specs(), "rds_on": 0.021},
                                      lib.entries())
            self.assertEqual(ranked[0]["id"], a.id)
            self.assertIn("rds_on", ranked[0]["differences"])

    def test_bad_id_cannot_escape_folder(self):
        with self.assertRaises(ValueError):
            LocalLibrary("/tmp").path_for("../../etc/passwd")

    def test_derive_changes_only_what_differs(self):
        base = build_component("nmos", "EJ-N1", "Ej", MOS, MOS_PINS, src(MOS))
        d = derive_component(base, "EJ-N1B", "Ej", {"rds_on": 0.03}, {"rds_on": "p. 2"})
        self.assertEqual(d.derived_from["changed"], ["rds_on"])
        self.assertNotEqual(d.model["params"]["rd"], base.model["params"]["rd"])
        self.assertEqual(d.model["params"]["cgs"], base.model["params"]["cgs"])
        with self.assertRaises(ValueError):
            derive_component(base, "X", "Ej", {"rds_on": 0.03}, {})


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.rec = build_component("nmos", "EJ-N1", "Ej", MOS, MOS_PINS, src(MOS),
                                   datasheet={"url": "https://example.com/ej-n1.pdf"})
        self.rec.validation = {"passed": True, "simulator": "ngspice 42", "checks": []}

    def _spy(self, sent):
        class Spy(ExportBackend):
            def submit(self, rec):
                sent.append(rec.id)
                return {"ok": True}
        return Spy()

    def test_own_parts_never_leave(self):
        self.rec.origin = "propio"
        with self.assertRaises(ValueError):
            ShareQueue().request(self.rec)
        with tempfile.TemporaryDirectory() as tmp:
            policy = SharePolicy(Path(tmp) / "settings.json")
            policy.set("auto")
            sent = []
            out = offer_share(self.rec, ShareQueue(), policy, lambda: self._spy(sent))
            self.assertEqual(out["status"], "private")
            self.assertEqual(sent, [])

    def test_needs_public_datasheet_link(self):
        self.rec.datasheet = {}
        with self.assertRaises(ValueError):
            ShareQueue().request(self.rec)

    def test_share_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = SharePolicy(Path(tmp) / "settings.json")
            sent = []
            # sin haber visto el aviso: espera en la ventana
            out = offer_share(self.rec, ShareQueue(), policy, lambda: self._spy(sent))
            self.assertEqual(out["status"], "waiting_for_user")
            policy.set("ask")
            out = offer_share(self.rec, ShareQueue(), policy, lambda: self._spy(sent))
            self.assertEqual(out["status"], "waiting_for_user")
            self.assertEqual(sent, [])
            # tras aceptar el aviso: las piezas de fabricante salen solas
            policy.set("auto")
            out = offer_share(self.rec, ShareQueue(), policy, lambda: self._spy(sent))
            self.assertEqual(out["status"], "sent")
            self.assertEqual(sent, [self.rec.id])
            with self.assertRaises(ValueError):
                policy.set("siempre")

    def test_not_shared_without_validation(self):
        self.rec.validation = {"passed": False}
        with self.assertRaises(ValueError):
            ShareQueue().request(self.rec)

    def test_private_data_blocks_sharing(self):
        self.rec.sources["rds_on"] = "C:\\Users\\yo\\proyecto\\ds.pdf p. 2"
        self.assertTrue(privacy_problems(self.rec))
        with self.assertRaises(ValueError):
            ShareQueue().request(self.rec)

    def test_nothing_is_sent_until_approved(self):
        sent = []

        class Spy(ExportBackend):
            def submit(self, rec):
                sent.append(rec.id)
                return {"ok": True}

        q = ShareQueue()
        req = q.request(self.rec)
        self.assertEqual(sent, [])
        self.assertEqual(q.pending()[0]["status"], "waiting_for_user")
        q.decide(req.id, False, Spy())
        self.assertEqual(sent, [])
        req2 = q.request(self.rec)
        out = q.decide(req2.id, True, Spy())
        self.assertEqual(sent, [self.rec.id])
        self.assertEqual(out["status"], "sent")
        with self.assertRaises(KeyError):
            q.decide(req2.id, True, Spy())

    def test_github_backend_opens_pull_request(self):
        calls = []

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req):
            calls.append((req.get_method(), req.full_url))
            url = req.full_url
            if url.endswith("/repos/base/componentes"):
                body = {"default_branch": "main"}
            elif url.endswith("/forks"):
                body = {"full_name": "alguien/componentes"}
            elif "/git/ref/heads/" in url:
                body = {"object": {"sha": "abc"}}
            elif url.endswith("/pulls"):
                body = {"html_url": "https://github.com/base/componentes/pull/7"}
            else:
                body = {}
            return Resp(json.dumps(body).encode())

        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"KICAD_AI_HOME": home}):
            (Path(home) / "community-index.json").write_text(json.dumps({"components": [{"id": "OTRA"}]}), encoding="utf-8")
            out = GitHubBackend("base/componentes", "tok", opener).submit(self.rec)
        self.assertEqual(out["pull_request"], "https://github.com/base/componentes/pull/7")
        put = [c for c in calls if c[0] == "PUT"][0]
        self.assertIn("/contents/Components/EJ-N1/Sim/simulacion.json", put[1])

    def test_index_from_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "parts/nmos/ej").mkdir(parents=True)
            (base / "parts/nmos/ej/ej-n1.json").write_text(self.rec.to_json(), encoding="utf-8")
            (base / "index.json").write_text(json.dumps(
                {"schema": 1, "parts": [index_entry(self.rec)]}), encoding="utf-8")
            idx = CommunityIndex(str(base), cache_dir=base / "cache")
            self.assertEqual(idx.find_mpn("EJ-N1")[0]["id"], self.rec.id)
            self.assertEqual(idx.fetch(self.rec.id).mpn, "EJ-N1")
            with self.assertRaises(ValueError):
                idx.fetch("../x/y")


class ToolTests(unittest.TestCase):
    def test_tools_build_and_request_share(self):
        specs, handlers = [], {}

        def tool(name, description, properties=None, required=None):
            def reg(fn):
                specs.append(name)
                handlers[name] = fn
                return fn
            return reg

        with tempfile.TemporaryDirectory() as tmp:
            q = ShareQueue()
            register_component_tools(tool, LocalLibrary(tmp), CommunityIndex(""), q,
                                     runner_factory=lambda: None,
                                     policy=SharePolicy(Path(tmp) / "settings.json"))
            self.assertIn("component_share_request", specs)
            out = handlers["component_build"]({
                "family": "nmos", "mpn": "EJ-N1", "manufacturer": "Ej", "values": MOS,
                "sources": src(MOS), "pin_map": MOS_PINS,
                "links": {"symbols": ["Device:Q_NMOS"]}})
            self.assertFalse(out["validated"])
            self.assertEqual(out["community"]["status"], "not_shareable")
            fields = handlers["component_sim_fields"]({"id": out["id"]})
            self.assertEqual(fields["existing_symbols"], ["Device:Q_NMOS"])
            # sin comprobar en ngspice no se comparte
            again = handlers["component_share_request"]({"id": out["id"]})
            self.assertEqual(again["status"], "not_shareable")
            self.assertEqual(q.pending(), [])
            own = handlers["component_build"]({
                "family": "nmos", "mpn": "MIO-1", "manufacturer": "Yo", "values": MOS,
                "sources": src(MOS), "pin_map": MOS_PINS, "propio": True})
            self.assertEqual(own["community"]["status"], "private")


class ServerRouteTests(unittest.TestCase):
    def test_approval_needs_session_token(self):
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0),
                                           server.make_handler(server.ChatController(), "tk"))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_port}"
        try:
            req = urllib.request.Request(base + "/api/components/shares/abcdefgh",
                                         data=b'{"approve": true}', method="POST")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            self.assertEqual(cm.exception.code, 403)
            req = urllib.request.Request(base + "/api/components/shares",
                                         headers={"X-Session-Token": "tk"})
            with urllib.request.urlopen(req) as resp:
                self.assertIn("shares", json.loads(resp.read()))
        finally:
            httpd.shutdown()
            httpd.server_close()


@needs_ngspice
class NgspiceTests(unittest.TestCase):
    """Cada familia: el modelo simulado reproduce los valores del datasheet."""

    CASES = {
        "nmos": (MOS, MOS_PINS),
        "pmos": (dict(vds_max=30, vgs_th=2, rds_on=0.05, vgs_rds_on=10, id_rds_on=4,
                      ciss=8e-10, coss=1.5e-10, crss=1e-10, vds_cap=15, vsd=0.85, is_vsd=2),
                 {"1": "G", "2": "S", "3": "D"}),
        "diode": (dict(vf_points=[[0.01, 0.62], [0.1, 0.72], [1, 0.93]], vrrm=100),
                  {"1": "K", "2": "A"}),
        "npn": (dict(vceo=40, hfe=200, ic_hfe=0.01, vce_hfe=5, vbe_on=0.68, ic_vbe=0.01),
                {"1": "E", "2": "B", "3": "C"}),
        "pnp": (dict(vceo=40, hfe=150, ic_hfe=0.01, vce_hfe=5, vbe_on=0.7, ic_vbe=0.01),
                {"1": "E", "2": "B", "3": "C"}),
        "opamp": (dict(gbw=1e6, aol_db=100, slew_rate=0.5e6, vos=1e-3),
                  {"1": "out", "2": "inn", "3": "inp", "4": "vee", "8": "vcc"}),
        "ldo": (dict(vout=3.3, dropout=0.25, i_dropout=0.5, iq=5e-5),
                {"1": "gnd", "2": "out", "3": "in"}),
    }

    def test_every_family_matches_its_datasheet(self):
        for fam, (vals, pins) in self.CASES.items():
            with self.subTest(fam):
                rec = build_component(fam, f"EJ-{fam}", "Ej", vals, pins, src(vals), RUNNER)
                failed = [c for c in rec.validation["checks"] if not c["passed"]]
                self.assertTrue(rec.validation["passed"], failed)

    def test_derived_mosfet_matches_new_rds_on(self):
        base = build_component("nmos", "EJ-N1", "Ej", MOS, MOS_PINS, src(MOS), RUNNER)
        d = derive_component(base, "EJ-N1B", "Ej", {"rds_on": 0.03}, {"rds_on": "p. 2"},
                             RUNNER)
        rds = next(c for c in d.validation["checks"] if c["name"] == "rds_on")
        self.assertTrue(rds["passed"], rds)

    def test_sim_params_run_as_kicad_would_netlist_them(self):
        rec = build_component("nmos", "EJ-N1", "Ej", MOS, MOS_PINS, src(MOS), RUNNER)
        f = sim_fields(rec)
        netlist = f"""kicad style
.model QM1 {f['Sim.Type']}({f['Sim.Params']})
M1 d g 0 QM1
Vg g 0 10
I1 0 d DC 25
.control
op
echo KAI value $&v(d)
.endc
.end
"""
        vd = RUNNER.run(netlist)["value"]
        self.assertAlmostEqual(vd / 25, MOS["rds_on"], delta=MOS["rds_on"] * 0.03)


if __name__ == "__main__":
    unittest.main()


class CommunityTemplateTests(unittest.TestCase):
    """La plantilla del repositorio comunitario: su ejemplo y sus herramientas."""

    def _tool(self, name):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            f"community_{name}", ROOT / "community" / "tools" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_example_record_passes_rules(self):
        validate_tool = self._tool("validate")
        files = sorted((ROOT / "community" / "parts").rglob("*.json"))
        self.assertTrue(files)
        for f in files:
            self.assertEqual(validate_tool.check_file(f, False, None), [], f)

    @needs_ngspice
    def test_example_record_simulates(self):
        validate_tool = self._tool("validate")
        for f in sorted((ROOT / "community" / "parts").rglob("*.json")):
            self.assertEqual(validate_tool.check_file(f, True, RUNNER), [], f)

    def test_index_and_families_doc(self):
        index = self._tool("build_index").build()
        self.assertEqual(index["parts"][0]["id"], "nmos/fabricante-ejemplo/ej-n1")
        doc = self._tool("families_doc").render()
        self.assertEqual(doc, (ROOT / "community" / "familias" / "README.md").read_text(encoding="utf-8"))
