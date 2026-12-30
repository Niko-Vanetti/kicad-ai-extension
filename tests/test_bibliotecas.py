"""Las bibliotecas oficiales que se bajan al usarlas (kicad_ai/bibliotecas.py), con un servidor de mentira."""
import io
import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from kicad_ai import bibliotecas as b
from kicad_ai.components.catalog import SymbolCatalog
from kicad_ai.modules.kicad_libs import LibIndex
from kicad_ai.panel_bridge import PanelBridge

HEAD = '(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "kicad_symbol_editor")\n'


def symbol(name: str, extends: str = "") -> bytes:
    inside = f'\t\t(extends "{extends}")\n' if extends else ""
    body = "" if extends else (f'\t\t(symbol "{name}_1_1"\n\t\t\t(pin input line (at 0 0 0) (length 1) (name "A") (number "1"))\n\t\t)\n')
    return (f'{HEAD}\t(symbol "{name}"\n{inside}\t\t(property "Value" "{name}" (at 0 0 0))\n{body}\t)\n)\n').encode()


def pack(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(f"repo-10.0.9/{name}", data)
    return out.getvalue()


SITE = {
    "kicad-symbols/-/archive/10.0.9/x.zip?path=Amp.kicad_symdir": pack({
        "Amp.kicad_symdir/A1.kicad_sym": symbol("A1", "Z9"), "Amp.kicad_symdir/Z9.kicad_sym": symbol("Z9")}),
    "kicad-footprints/-/archive/10.0.9/x.zip?path=SOIC.pretty": pack({
        "SOIC.pretty/SO-8.kicad_mod": b'(footprint "SO-8" (attr smd) (pad "1" smd rect (at 0 0) (size 1 1)))'}),
    "kicad-packages3D/-/raw/10.0.9/SOIC.3dshapes/SO-8.step": b"ISO-10303-21;",
    "kicad-packages3D/-/archive/10.0.9/x.zip?path=SOIC.3dshapes": pack({
        "SOIC.3dshapes/SO-8.step": b"ISO-10303-21;", "SOIC.3dshapes/SO-14.step": b"ISO-10303-21;"})}


class Bibliotecas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        index = root / "indice"
        index.mkdir()
        (index / "version").write_text("10.0.9")
        (index / "simbolos.txt").write_text(
            "@Amp\t2\t900\tAmplificadores\nA1\tDual opamp\topamp\tSOIC:SO-8\t1\td\t\t\thttp://a/a.pdf\tSO*\tZ9\t\t\t\t\n"
            "Z9\tBase\topamp\t\t1\t\t\t\t\t\t\t\t\t\t\n", encoding="utf-8")
        (index / "huellas.txt").write_text("@SOIC\t1\t70\tSmall outline\nSO-8\tSOIC de 8\tSO\t1\n", encoding="utf-8")
        (index / "modelos.txt").write_text("@SOIC\t2\t26\t\nSO-14.step\t13\nSO-8.step\t13\n", encoding="utf-8")
        for name in ("KICAD10_SYMBOL_DIR", "KICAD10_FOOTPRINT_DIR", "KICAD10_3DMODEL_DIR", "KICAD10_3RD_PARTY"):
            os.environ.pop(name, None)
        env = mock.patch.dict(os.environ, {"KICAD_AI_INDICE": str(index), "KICAD_CACHE_HOME": str(root / "cache"),
                                           "KICAD_CONFIG_HOME": str(root / "cfg"), "KICAD_AI_HOME": str(root / "ai")})
        env.start()
        self.addCleanup(env.stop)
        self.asked = []
        b._folded.cache_clear()

        def get(url):
            self.asked.append(url.removeprefix(b.SITE + "/"))
            if self.asked[-1] not in SITE:
                raise b.Unavailable("sin conexión")
            return SITE[self.asked[-1]]
        got = mock.patch.object(b, "_get", get)
        got.start()
        self.addCleanup(got.stop)

    def test_un_simbolo_baja_su_biblioteca_una_vez(self):
        libs = LibIndex()
        self.assertEqual([p["number"] for p in libs.symbol("Amp:A1").pins], ["1"])
        self.assertEqual(len(libs.symbol("Amp:Z9").pins), 1)
        self.assertEqual(len(self.asked), 1)
        text = b.path_of("symbols", "Amp").read_text(encoding="utf-8")
        self.assertLess(text.index('(symbol "Z9"'), text.index('(symbol "A1"'), "la base va antes que su derivado")
        self.assertEqual(text.count("kicad_symbol_lib"), 1)

    def test_buscar_y_listar_no_descarga_nada(self):
        catalog = SymbolCatalog().load()
        self.assertEqual([h.entry.lib_id for h in catalog.search("opamp dual")], ["Amp:A1"])
        self.assertEqual(catalog.get("Amp:A1").entry.footprint, "SOIC:SO-8")
        libs = LibIndex()
        self.assertEqual(libs.footprint_names("SOIC"), ["SO-8"])
        self.assertIsNone(libs.symbol("Amp:NoEsta"))
        self.assertIsNone(libs.footprint("SOIC:NoEsta"))
        self.assertEqual(b.browse("opamp")["rows"][0]["hits"], 2)
        self.assertEqual(b.contents("SOIC")["counts"], {"symbols": 0, "footprints": 1, "models": 2})
        self.assertEqual(self.asked, [])

    def test_la_respuesta_vuelve_a_quien_pregunta(self):
        got = []
        bridge = PanelBridge(got.append, controller=object())
        for action, extra in (("browse", {}), ("contents", {"library": "SOIC"}), ("state", {})):
            bridge.handle({"cmd": "libraries", "id": 7, "action": action, **extra})
        for thread in bridge._lookups:
            thread.join(10)
        self.assertEqual({(e["id"], e["type"], e["action"]) for e in got},
                         {(7, "libraries", a) for a in ("browse", "contents", "state")})

    def test_un_modelo_3d_baja_solo(self):
        path = b.path_of("models", "SOIC") / "SO-8.step"
        self.assertTrue(b.use(path).is_file())
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(b._on_disk("models", "SOIC"), "part")
        self.assertIsNone(b.locate(path.with_name("otro.step")))

    def test_descargar_a_proposito_trae_todo_y_no_se_borra(self):
        b.use(b.path_of("models", "SOIC") / "SO-8.step")
        b.use(b.path_of("symbols", "Amp"))
        down = b.Downloads()
        down.start(["SOIC"])
        down._thread.join(10)
        self.assertEqual({k: down.state()[k] for k in ("running", "error", "done")}, {"running": False, "error": "", "done": 96})
        self.assertEqual({r["id"]: r["state"] for r in b.browse(here=True)["rows"]}, {"SOIC": "kept", "Amp": "used"})
        later = time.time() + 31 * 86400
        self.assertEqual(b.clean(now=later), 1)
        self.assertFalse(b.path_of("symbols", "Amp").exists())
        self.assertTrue(b.path_of("footprints", "SOIC").is_dir())
        b.remove(["SOIC"])
        self.assertEqual(b.browse(here=True)["rows"], [])

    def test_plazos(self):
        self.assertEqual(b.keep_days(), 30)
        b.use(b.path_of("symbols", "Amp"))
        b.set_keep(0)
        self.assertEqual(b.clean(now=time.time() + 400 * 86400), 0)
        b.set_keep(15)
        self.assertEqual(b.clean(now=time.time() + 14 * 86400), 0)
        self.assertEqual(b.clean(now=time.time() + 16 * 86400), 1)
        self.assertRaises(ValueError, b.set_keep, 7)

    def test_sin_conexion_se_dice_y_no_deja_restos(self):
        with mock.patch.dict(SITE, clear=True):
            self.assertRaises(b.Unavailable, LibIndex().symbol, "Amp:A1")
            down = b.Downloads()
            down.start(["SOIC"])
            down._thread.join(10)
            self.assertIn("sin conexión", down.state()["error"])
        self.assertEqual([p for p in b.home().rglob("*") if p.is_file()], [])

    def test_el_antivirus_sujeta_lo_recien_bajado(self):
        real, denied = Path.rename, []

        def rename(this, target):
            if len(denied) < 2:
                denied.append(target)
                raise PermissionError(5, "Acceso denegado")
            return real(this, target)
        with mock.patch.object(Path, "rename", rename), mock.patch.object(b.time, "sleep"):
            path = b.use(b.path_of("footprints", "SOIC"))
        self.assertEqual([f.name for f in path.iterdir()], ["SO-8.kicad_mod"])
        self.assertEqual(len(denied), 2)

    def test_sin_indice_todo_sigue_como_en_kicad(self):
        with mock.patch.dict(os.environ, {"KICAD_AI_INDICE": self.tmp.name}):
            self.assertFalse(b.active())
            self.assertIsNone(b.locate("C:/x/symbols/Amp.kicad_sym"))
            self.assertEqual(b.libraries("symbols"), {})


if __name__ == "__main__":
    unittest.main()
