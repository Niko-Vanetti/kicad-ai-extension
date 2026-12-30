import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from kicad_ai import updater as u

PLUGIN = "bin/scripting/plugins/" if u.WINDOWS else "share/kicad/scripting/plugins/"


def wait_for(condition, seconds=30):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if condition():
            return True
        time.sleep(0.05)
    return False


def make_zip(tag="v1.0.10", extra=(), files=None):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in (files or {f"{u.ROOT}/{u.EXE}": b"nuevo", f"{u.ROOT}/share/kicad/x.txt": b"x",
                                     f"{u.ROOT}/{PLUGIN}{u.MARK}": f"{tag}\n".encode()}).items():
            archive.writestr(name, data)
        for name, data in extra:
            archive.writestr(name, data)
    return out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(
            prefix="kicad ai ñandú ", ignore_cleanup_errors=True))).resolve()
        self.settings = self.root / "ajustes d'Ñoño"
        self.settings.mkdir()
        self.updates = self.settings / "ai-updates"
        self.app = self.root / "KiCad Aí d'aquí"
        for path, text in ((u.EXE, "viejo"), ("share/kicad/x.txt", ""), (PLUGIN + u.MARK, "v1.0.9\n")):
            (self.app / path).parent.mkdir(parents=True, exist_ok=True)
            (self.app / path).write_text(text)
        self.new = self.app.with_name(self.app.name + ".nueva")
        self.enterContext(patch.dict(u.os.environ, KICAD_AI_NO_UPDATES=""))
        self.enterContext(patch.object(u, "BUILD", self.app / (PLUGIN + u.MARK)))
        self.enterContext(patch.object(u.platform, "machine", return_value="AMD64"))
        self.enterContext(patch.object(u, "ASSETS", {sys.platform: "package.zip"}))
        self.config(True)
        self.restart_engine()
        self.latest = dict(tag_name="v1.0.10", draft=False, prerelease=False,
                           body="## Novedades\n- **Rutas** más [rápidas](http://x)\n", assets=[])
        self.publish(make_zip())
        self.network = self.enterContext(patch.object(u, "fetch", side_effect=self.fetch))
        self.addCleanup(self.settle)

    def settle(self):
        for thread in threading.enumerate():
            if thread.name.startswith("kicad-ai-update"):
                thread.join(20)
        self.restart_engine()

    def restart_engine(self):
        u._jobs.clear()
        u._forced.clear()

    def config(self, value):
        (self.settings / "kicad.json").write_text(json.dumps({"system": {"check_for_kicad_updates": value}}))

    def publish(self, package):
        self.package = package
        self.latest["assets"] = [dict(name="package.zip", size=len(package),
                                      digest="sha256:" + hashlib.sha256(package).hexdigest())]

    def fetch(self, url):
        if url.startswith(u.API):
            return io.BytesIO(json.dumps(self.latest).encode())
        self.assertEqual(url, f"https://github.com/{u.REPO}/releases/download/{self.latest['tag_name']}/package.zip")
        return io.BytesIO(self.package)

    def ask(self, action=None, **more):
        answer = u.handle({"cmd": "update", "settings": str(self.settings), **({"action": action} if action else {}),
                           **more})
        self.assertEqual(answer.pop("type"), "update")
        return answer

    def finish(self):
        """El estado cuando acaba el trabajo."""
        self.assertTrue(wait_for(lambda: self.ask("state")["state"] != "working"))
        return self.ask("state")

    def prepare(self):
        self.assertEqual(self.ask("look")["state"], "new")
        self.assertEqual(self.ask("get")["state"], "working")
        self.assertEqual(self.finish()["state"], "ready")

    def assert_clean(self):
        self.settle()
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(self.app.name + ".")], [])
        self.assertEqual([p.name for p in self.updates.iterdir()
                          if p.suffix in (".part", ".zip", ".tmp") or p.name.startswith(("nueva-", "lista-"))], [])


class LookTests(Base):
    def test_new(self):
        self.assertEqual(self.ask(), {"state": "new", "version": "1.0.10", "current": "1.0.9", "mb": 1,
                                      "notes": "Rutas más rápidas"})
        self.assertEqual(self.ask("state")["state"], "new")
        self.assertFalse(self.new.exists())         # mirar no descarga nada

    def test_none(self):
        for change in (dict(tag_name="v1.0.9"), dict(tag_name="v1.0.8"), dict(tag_name="v2.0"),
                       dict(draft=True), dict(prerelease=True), dict(assets=[])):
            with self.subTest(change), patch.dict(self.latest, change):
                shutil.rmtree(self.updates, ignore_errors=True)
                self.assertEqual(self.ask("look"), {"state": "none", "current": "1.0.9"})

    def test_cache(self):
        self.ask("look")
        self.network.reset_mock()
        self.assertEqual(self.ask("look")["state"], "new")
        self.network.assert_not_called()
        with patch.object(u.time, "time", return_value=time.time() + 6 * 3600 + 1):
            self.ask("look")
        self.network.assert_called_once()

    def test_cache_already_installed(self):
        self.ask("look")
        u.BUILD.write_text("v1.0.10")
        self.assertEqual(self.ask("look"), {"state": "none", "current": "1.0.10"})

    def test_corrupt_cache(self):
        self.updates.mkdir()
        for text in ("{", "[]", '{"consultado":"x","release":3}', '{"consultado":9e99,"release":{"tag":"v9.9.9"}}'):
            with self.subTest(text):
                (self.updates / "estado.json").write_text(text)
                self.assertEqual(self.ask("state")["state"], "none")
                self.assertEqual(self.ask("look")["state"], "new")

    def test_disabled(self):
        self.config(False)
        self.assertEqual(self.ask("look"), {"state": "none", "current": "1.0.9"})
        (self.settings / "kicad.json").unlink()
        self.assertEqual(self.ask("look")["state"], "none")
        self.config(True)
        with patch.dict(os.environ, KICAD_AI_NO_UPDATES="1"):
            self.assertEqual(self.ask("look", force=True)["state"], "none")
        with patch.object(u, "ASSETS", {}):
            self.assertEqual(self.ask("look", force=True)["state"], "none")
        u.BUILD.unlink()
        self.assertEqual(self.ask("look", force=True), {"state": "none", "current": ""})
        self.network.assert_not_called()

    def test_skip(self):
        self.ask("look")
        self.assertEqual(self.ask("skip", version="1.0.10"), {"state": "none", "current": "1.0.9"})
        self.assertEqual(self.ask("look")["state"], "none")
        self.latest["tag_name"] = "v1.0.11"
        (self.updates / "estado.json").unlink()
        self.assertEqual(self.ask("look")["version"], "1.0.11")

    def test_force(self):
        self.ask("look")
        self.ask("skip", version="1.0.10")
        self.config(False)
        self.network.reset_mock()
        self.assertEqual(self.ask("look", force=True)["state"], "new")
        self.network.assert_called_once()
        self.ask("get")
        self.assertEqual(self.finish()["state"], "ready")

    def test_offline(self):
        self.network.side_effect = URLError("sin red")
        self.assertEqual(self.ask("look"), {"state": "none", "current": "1.0.9"})
        answer = self.ask("look", force=True)
        self.assertEqual(answer["state"], "error")
        self.assertIn("conexión", answer["text"])

    def test_server_error_waits(self):
        self.network.side_effect = HTTPError("", 403, "límite", {}, None)
        self.ask("look")
        self.ask("look")
        self.network.assert_called_once()

    def test_two_at_once(self):
        answers = []
        threads = [threading.Thread(target=lambda: answers.append(self.ask("look")["state"])) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(answers, ["new"] * 6)
        self.network.assert_called_once()


class GetTests(Base):
    def test_ready_survives_restart(self):
        self.prepare()
        self.assertEqual((self.new / u.EXE).read_bytes(), b"nuevo")
        self.assertEqual((self.app / u.EXE).read_text(), "viejo")
        self.settle()                               # motor nuevo: solo cuenta lo guardado
        self.network.side_effect = URLError("sin red")
        self.assertEqual(self.ask("look"), {"state": "ready", "version": "1.0.10", "current": "1.0.9"})
        self.assertEqual(self.ask("get")["state"], "ready")
        self.assertFalse(list(self.updates.glob("*.zip")) + list(self.updates.glob("*.part")))

    def test_newer_replaces_ready(self):
        self.prepare()
        self.latest["tag_name"] = "v1.0.11"
        self.publish(make_zip("v1.0.11"))
        self.assertEqual(self.ask("look", force=True)["version"], "1.0.11")
        self.ask("get")
        self.assertEqual(self.finish()["version"], "1.0.11")

    def test_cancel(self):
        go = threading.Event()

        class Slow(io.BytesIO):
            def read(self, size=-1):
                go.wait(20)
                return super().read(10)

        plain = self.fetch
        self.network.side_effect = lambda url: plain(url) if url.startswith(u.API) else Slow(self.package)
        self.ask("look")
        self.assertEqual(self.ask("get")["text"], "Descargando")
        self.assertTrue(wait_for(self.new.exists))
        self.assertEqual(self.ask("cancel")["state"], "new")
        self.assertEqual(self.ask("state")["state"], "new")     # aunque la red siga ocupada
        go.set()
        self.assert_clean()
        self.network.side_effect = plain
        self.ask("get")
        self.assertEqual(self.finish()["state"], "ready")
        self.assertEqual(self.ask("cancel")["state"], "new")
        self.assert_clean()

    def test_other_window(self):
        """Otra ventana ve el trabajo y lo puede cortar."""
        self.ask("look")
        updater = u.Updater(self.settings)
        with u._lock(updater.work_lock):
            u._write(updater.progress_file, {"id": "abc", "percent": 40, "text": "Descargando"})
            self.assertEqual(self.ask("get"), {"state": "working", "percent": 40, "text": "Descargando"})
            self.assertEqual(self.ask("cancel")["state"], "new")
            job = u.Job("v1.0.10")
            job.id = "abc"
            with self.assertRaises(u.Cancelled):
                updater._step(job, 41, "Descargando")

    def test_progress(self):
        seen = []
        original = u.Updater._step

        def step(updater, job, percent, text):
            original(updater, job, percent, text)
            seen.append((job.percent, text))
        with patch.object(u.Updater, "_step", step):
            self.prepare()
        self.assertEqual(seen, sorted(seen, key=lambda s: s[0]))
        self.assertEqual({t for p, t in seen if p < 70}, {"Descargando"})
        self.assertIn((99, "Preparando"), seen)

    def fails(self, words):
        self.ask("look")
        self.ask("get")
        answer = self.finish()
        self.assertEqual((answer["state"], answer["version"]), ("error", "1.0.10"))
        self.assertIn(words, answer["text"])
        self.assertNotIn("Traceback", answer["text"])
        self.assert_clean()

    def test_corrupt_download(self):
        self.latest["assets"][0]["digest"] = "sha256:" + "0" * 64
        self.fails("dañada")

    def test_short_download(self):
        self.latest["assets"][0]["size"] += 1
        self.fails("incompleta")

    def test_bad_packages(self):
        root = u.ROOT
        link = zipfile.ZipInfo(f"{root}/enlace")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        names = [f"{root}/../fuera.txt", "../fuera.txt", "/fuera.txt", "otra/fuera.txt", f"{root}/a/../../fuera.txt", link]
        if u.WINDOWS:
            names += [f"{root}\\..\\fuera.txt", f"{root}/C:/fuera.txt", f"{root}/bin/kicad.exe:x"]
        for name in names:
            with self.subTest(str(name)):
                self.settle()
                shutil.rmtree(self.updates, ignore_errors=True)
                self.publish(make_zip(extra=[(name, b"malo")]))
                self.fails("no es válido")
                self.assertFalse(list(self.root.rglob("fuera.txt")))

    def test_wrong_version(self):
        self.publish(make_zip("v1.0.11"))
        self.fails("no es válido")

    def test_not_a_zip(self):
        self.publish(b"abc")
        self.fails("no es válido")

    def test_no_permission(self):
        with patch.object(Path, "mkdir", autospec=True, side_effect=self.no_mkdir(Path.mkdir)):
            self.ask("look")
            self.ask("get")
            self.assertIn(u.PAGE, self.finish()["text"])
            self.fails("No hay permiso")

    @staticmethod
    def no_mkdir(real):
        def mkdir(path, *args, **kw):
            if ".nueva" in path.name:
                raise PermissionError(13, "no")
            return real(path, *args, **kw)
        return mkdir

    def test_not_a_distribution(self):
        shutil.rmtree(self.app / "share/kicad" if u.WINDOWS else self.app / "bin")
        self.fails("propia carpeta")

    def test_no_space(self):
        with patch.object(u.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(1, 1, 1)):
            self.fails("espacio")

    def test_foreign_folder_is_kept(self):
        self.new.mkdir()
        (self.new / "mío.txt").write_text("mío")
        self.prepare()
        self.assertEqual(self.ask("cancel")["state"], "new")
        self.settle()
        self.assertEqual((self.new / "mío.txt").read_text(), "mío")
        self.assertFalse(self.new.with_name(self.new.name + "-2").exists())

    def test_leftovers(self):
        """Un corte a medias se limpia; una carpeta ajena con el mismo nombre, no."""
        updater = u.Updater(self.settings)
        self.updates.mkdir()
        (updater._make_folder("v1.0.10") / "resto").write_text("x")
        (self.updates / f"{updater.key}-package.zipabc.part").write_text("x")
        updater._clean()
        self.assert_clean()
        updater._make_folder("v1.0.10")
        data = u._read(updater.pending)
        u._write(updater.pending, {**data, "huella": 1})
        updater._clean()
        self.assertTrue(self.new.is_dir())

    def test_forget_old(self):
        updater = u.Updater(self.settings)
        self.updates.mkdir()
        old = self.app.with_name(self.app.name + ".anterior")
        for mark, stays in (("1", True), (None, False)):
            old.mkdir(exist_ok=True)
            updater.old.write_text(f"{old}\n{mark or os.lstat(old).st_ino}\n", encoding="utf-8")
            self.ask("look")
            self.assertEqual(old.exists(), stays)

    def test_restart_needs_ready(self):
        self.ask("look")
        self.assertEqual(self.ask("restart")["state"], "error")


class TarTests(unittest.TestCase):
    def extract(self, *members):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with tarfile.open(root / "p.tar.gz", "w:gz") as archive:
            for name, kind, value in members:
                info = tarfile.TarInfo(name)
                info.type = kind
                if kind == tarfile.REGTYPE:
                    info.size, info.mode = len(value), 0o755
                    archive.addfile(info, io.BytesIO(value))
                else:
                    info.linkname = value
                    archive.addfile(info)
        base = root / "a" / "b"
        base.mkdir(parents=True)
        parts = []
        u._untar(root / "p.tar.gz", str(base), lambda size: None, parts.append)
        self.assertTrue(all(0 <= p <= 1 for p in parts))
        return base

    def test_good(self):
        base = self.extract((u.ROOT, tarfile.DIRTYPE, ""), (f"{u.ROOT}/lib/a.so.1", tarfile.REGTYPE, b"abc"),
                            (f"{u.ROOT}/lib/b.so", tarfile.LNKTYPE, f"{u.ROOT}/lib/a.so.1"))
        self.assertEqual((base / "lib/b.so").read_bytes(), b"abc")

    def test_symlink(self):
        with patch.object(u.os, "symlink") as link:
            base = self.extract((f"{u.ROOT}/lib/x/a.so", tarfile.SYMTYPE, "../a.so.1"))
        link.assert_called_once_with("../a.so.1", os.path.join(str(base), "lib", "x", "a.so"))

    def test_bad(self):
        r, sym, reg = u.ROOT, tarfile.SYMTYPE, tarfile.REGTYPE
        for members in ([(f"{r}/../x", reg, b"")], [("/x", reg, b"")], [("otra/x", reg, b"")],
                        [(f"{r}/l", sym, "/etc")], [(f"{r}/l", sym, "../x")], [(f"{r}/l", sym, "a/../../x")],
                        [(f"{r}/l", sym, "lib"), (f"{r}/l/x", reg, b"")], [(f"{r}/l", sym, "x"), (f"{r}/l", reg, b"")],
                        [(f"{r}/l", tarfile.LNKTYPE, f"{r}/nada")], [(f"{r}/l", tarfile.LNKTYPE, "../x")],
                        [(f"{r}/l", tarfile.FIFOTYPE, "")]):
            with self.subTest(members), patch.object(u.os, "symlink"), self.assertRaises(ValueError):
                self.extract(*members)


class HelperBase(Base):
    """El ayudante de verdad, con una aplicación falsa."""

    def setUp(self):
        super().setUp()
        self.trace = self.root / "arranques.txt"
        for name, value in dict(WATCH_S=2, POLL_S=0.2 if u.WINDOWS else 1, LIMIT_S=60).items():
            self.enterContext(patch.object(u, name, value))
        self.anterior = self.app.with_name(self.app.name + ".anterior")

    def started(self):
        return self.trace.read_text(encoding="utf-8").split() if self.trace.exists() else []

    def log(self):
        path = self.updates / "ayudante.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def done(self, helper):
        if helper:
            helper.wait(60)
        self.assertTrue(wait_for(self.quiet, 20), self.log())

    def success(self, helper):
        self.done(helper)
        self.assertIn("Anterior borrada", self.log())
        self.assertEqual(self.started()[-1], "nuevo")
        self.assertEqual((self.app / (PLUGIN + u.MARK)).read_text().strip(), "v1.0.10")
        self.assertEqual((self.app / "mis cosas ñ/nota.txt").read_text(), "mía")
        self.assertEqual((self.app / ".oculto").read_text(), "mío")
        self.assertFalse(self.new.exists())
        self.assertFalse((self.app / "bin/viejo.txt").exists())
        self.assertFalse(list(self.updates.glob("anterior-*")) + list(self.updates.glob("*a-*.json")))

    def belongings(self):
        (self.app / "mis cosas ñ").mkdir()
        (self.app / "mis cosas ñ/nota.txt").write_text("mía")
        (self.app / ".oculto").write_text("mío")
        (self.app / "bin/viejo.txt").write_text("x")

    def rolled_back(self, helper):
        self.done(helper)
        self.assertEqual(self.started(), ["nuevo", "viejo"])
        self.assertIn("Se volvió a la versión anterior", self.log())
        self.assertEqual((self.app / (PLUGIN + u.MARK)).read_text().strip(), "v1.0.9")
        self.assertEqual((self.app / "mis cosas ñ/nota.txt").read_text(), "mía")
        self.assertFalse(self.anterior.exists() or self.new.exists())
        self.assertIn("La última vez no se pudo", self.ask("look")["notes"])


@unittest.skipUnless(u.WINDOWS and shutil.which("powershell"), "Solo con PowerShell")
class WindowsHelperTests(HelperBase):
    """kicad.exe es una copia de pythonw.exe (sin ventana) que duerme o sale con error."""

    def fake(self, app, name, body):
        base, bin_ = Path(sys.base_prefix), app / "bin"
        bin_.mkdir(parents=True, exist_ok=True)
        shutil.copy(base / "pythonw.exe", bin_ / "kicad.exe")
        for dll in [f"python{sys.version_info[0]}{sys.version_info[1]}.dll", "vcruntime140.dll", "vcruntime140_1.dll"]:
            if (base / dll).exists():
                shutil.copy(base / dll, bin_)
        (bin_ / "kicad._pth").write_text(f"{base / 'Lib'}\n{base / 'DLLs'}\n.\nimport site\n", encoding="utf-8")
        (bin_ / "sitecustomize.py").write_text(
            f"import os, time\nwith open({str(self.trace)!r}, 'a', encoding='utf-8') as f: f.write({name!r} + '\\n')\n"
            + body, encoding="utf-8")

    def quiet(self):
        ask = ("param($a) @(Get-Process kicad -ErrorAction SilentlyContinue | "
               "Where-Object { $_.Path -and $_.Path.StartsWith($a) }).Count")
        script = self.root / "quedan.ps1"
        script.write_text(ask, encoding="utf-8-sig")
        out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                              str(self.root)], capture_output=True, text=True, timeout=30,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        return out.stdout.strip() == "0"

    def release(self, body):
        """Publica una versión nueva con un kicad.exe que se puede ejecutar."""
        self.fake(self.root / "origen", "nuevo", body)
        files = {f"{u.ROOT}/bin/{p.name}": p.read_bytes() for p in (self.root / "origen/bin").iterdir()}
        files.update({f"{u.ROOT}/share/kicad/x.txt": b"", f"{u.ROOT}/{PLUGIN}{u.MARK}": b"v1.0.10\n"})
        self.publish(make_zip(files=files))
        self.prepare()

    def restart(self):
        self.assertEqual(self.ask("restart"), {"state": "restarting", "version": "1.0.10"}, self.log())
        return u._helpers[-1]

    def test_replace_after_closing(self):
        self.fake(self.app, "viejo", "time.sleep(5)\nos._exit(0)\n")
        self.belongings()
        self.release("time.sleep(4)\nos._exit(0)\n")
        self.anterior.mkdir()                       # ajena: se respeta
        (self.anterior / "ajena.txt").write_text("x")
        # Lo que cuesta borrar: rutas largas, solo lectura y un enlace a una carpeta de fuera.
        deep = Path(u._long(self.app / "share" / ("a" * 90) / ("b" * 90) / ("c" * 90)))
        deep.mkdir(parents=True)
        (deep / "hondo.txt").write_text("x")
        (self.app / "herramientas").mkdir(exist_ok=True)        # son del programa, no de la persona
        (self.app / "herramientas" / "vieja.txt").write_text("x")
        os.chmod(deep / "hondo.txt", stat.S_IREAD)
        outside = self.root / "fuera"
        outside.mkdir()
        (outside / "intacto.txt").write_text("x")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.app / "share/enlace"), str(outside)],
                       check=True, capture_output=True)
        kicad = subprocess.Popen([self.app / u.EXE], cwd=self.root)
        helper = self.restart()
        self.assertEqual(self.ask("restart")["state"], "restarting")
        self.assertIs(u._helpers[-1], helper)       # no se lanza otro
        while kicad.poll() is None:
            self.assertFalse((self.new.with_name(self.anterior.name + "-2")).exists())
            self.assertEqual((self.app / (PLUGIN + u.MARK)).read_text().strip(), "v1.0.9")
            time.sleep(0.1)
        self.success(helper)
        self.assertFalse((self.app / "herramientas" / "vieja.txt").exists())
        self.assertTrue((outside / "intacto.txt").exists())
        self.assertEqual([p.name for p in self.anterior.iterdir()], ["ajena.txt"])
        self.assertFalse(self.anterior.with_name(self.anterior.name + "-2").exists())

    def test_rollback(self):
        self.fake(self.app, "viejo", "time.sleep(1)\nos._exit(0)\n")
        self.belongings()
        self.release("os._exit(3)\n")
        self.rolled_back(self.restart())
        self.assertIn("error 3", self.log())

    def test_survives_the_engine(self):
        """El motor que lanza el ayudante termina, como al cerrar KiCad, y el cambio sigue."""
        self.fake(self.app, "viejo", "time.sleep(1)\nos._exit(0)\n")
        self.belongings()
        self.release("time.sleep(4)\nos._exit(0)\n")
        code = ("import sys, json; from pathlib import Path; from kicad_ai import updater as u; "
                "u.BUILD = Path(sys.argv[2]); u.WATCH_S, u.POLL_S = 2, 0.2; "
                "print(json.dumps(u.handle({'action': 'restart', 'settings': sys.argv[1]})))")
        out = subprocess.run([sys.executable, "-c", code, str(self.settings), str(u.BUILD)], capture_output=True,
                             text=True, timeout=40, cwd=Path(u.__file__).parent.parent)
        self.assertEqual(json.loads(out.stdout)["state"], "restarting", out.stderr)
        self.assertTrue(wait_for(lambda: "Anterior borrada" in self.log(), 40), self.log())
        self.assertTrue(wait_for(lambda: not u.Updater(self.settings)._helper_alive()))
        self.success(None)

    def test_gives_up(self):
        self.fake(self.app, "viejo", "time.sleep(6)\nos._exit(0)\n")
        self.release("os._exit(0)\n")
        kicad = subprocess.Popen([self.app / u.EXE], cwd=self.root)
        with patch.object(u, "LIMIT_S", 1):
            helper = self.restart()
        helper.wait(30)
        self.assertIsNone(kicad.poll())
        self.assertIn("no se cambió nada", self.log())
        self.assertEqual(self.ask("look")["state"], "ready")
        kicad.wait(30)

    def test_cancelled_while_waiting(self):
        self.fake(self.app, "viejo", "time.sleep(5)\nos._exit(0)\n")
        self.release("os._exit(0)\n")
        kicad = subprocess.Popen([self.app / u.EXE], cwd=self.root)
        helper = self.restart()
        self.assertEqual(self.ask("cancel")["state"], "new")
        kicad.wait(30)
        self.done(helper)
        self.assertIn("ya no está", self.log())
        self.assertEqual((self.app / (PLUGIN + u.MARK)).read_text().strip(), "v1.0.9")

    def test_policy_blocks_powershell(self):
        self.release("os._exit(0)\n")
        with patch.object(u, "HELPER_PS1", "exit 1"):
            self.assertEqual(self.ask("restart")["state"], "error")
        self.assertEqual(self.ask("look")["state"], "ready")


@unittest.skipUnless(shutil.which("sh") and shutil.which("cygpath" if u.WINDOWS else "sh"), "Solo con sh")
class ShellHelperTests(HelperBase):
    """El .sh, lanzado a mano; en Windows corre con el sh de Git, que también tiene /proc."""

    def fake(self, app, name, body):
        (app / "bin").mkdir(parents=True, exist_ok=True)
        path = app / "bin/kicad"
        path.write_text(f"#!/bin/sh\necho {name} >> \"$TRACE\"\n{body}\n", encoding="utf-8", newline="\n")
        path.chmod(0o755)

    def quiet(self):
        time.sleep(1)
        return True

    def path(self, path):
        if not u.WINDOWS:
            return str(path)
        return subprocess.run(["cygpath", "-u", str(path)], capture_output=True, encoding="utf-8").stdout.strip()

    def launch(self, limit=60):
        self.fake(self.app, "viejo", "sleep 1")
        self.belongings()
        updater = u.Updater(self.settings)
        self.updates.mkdir(exist_ok=True)
        (self.new / PLUGIN / u.MARK).parent.mkdir(parents=True)
        (self.new / PLUGIN / u.MARK).write_text("v1.0.10\n")
        u._write(updater.marker, {"version": "v1.0.10"})
        script = self.updates / "ayudante.sh"
        script.write_bytes(u.HELPER_SH.encode())
        return subprocess.Popen(
            ["sh", self.path(script), self.path(self.app), self.path(self.new), self.path(self.updates), updater.key,
             "v1.0.10", "1", "2", "1", str(limit)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            env={**os.environ, "TRACE": self.path(self.trace)})

    def test_replace_after_closing(self):
        self.fake(self.new, "nuevo", "sleep 4")
        shutil.copy(shutil.which("sleep"), self.app / "bin")
        busy = subprocess.Popen([self.app / "bin/sleep", "4"])
        helper = self.launch()
        while busy.poll() is None:
            self.assertFalse(self.anterior.exists())
            time.sleep(0.1)
        self.success(helper)

    def test_rollback(self):
        self.fake(self.new, "nuevo", "exit 3")
        helper = self.launch()
        self.ask("look")
        self.rolled_back(helper)

    def test_gives_up(self):
        self.fake(self.new, "nuevo", "exit 0")
        shutil.copy(shutil.which("sleep"), self.app / "bin")
        busy = subprocess.Popen([self.app / "bin/sleep", "6"])
        helper = self.launch(limit=1)
        helper.wait(30)
        self.assertIsNone(busy.poll())
        self.assertFalse(self.anterior.exists())
        self.assertEqual(self.started(), [])
        busy.wait(30)

    @unittest.skipIf(u.WINDOWS, "El cerrojo heredado es de Linux")
    def test_restart_from_engine(self):
        self.fake(self.app, "viejo", "sleep 1")
        self.belongings()
        kicad = "#!/bin/sh\necho nuevo >> \"$TRACE\"\nsleep 4\n".encode()
        self.publish(make_zip(files={f"{u.ROOT}/bin/kicad": kicad, f"{u.ROOT}/share/kicad/x.txt": b"",
                                     f"{u.ROOT}/{PLUGIN}{u.MARK}": b"v1.0.10\n"}))
        self.prepare()
        (self.new / "bin/kicad").chmod(0o755)       # el zip de la prueba no lleva permisos
        with patch.dict(os.environ, TRACE=str(self.trace)):
            self.assertEqual(self.ask("restart")["state"], "restarting")
        self.assertTrue(u.Updater(self.settings)._helper_alive())
        self.success(u._helpers[-1])


if __name__ == "__main__":
    unittest.main()
