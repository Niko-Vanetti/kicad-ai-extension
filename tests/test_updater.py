import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kicad_ai import updater as u


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(u.os.environ, KICAD_AI_NO_UPDATES=""))
        self.enterContext(patch.object(u, "BUILD", self.root / "release.txt"))
        self.enterContext(patch.object(u.platform, "machine", return_value="AMD64"))
        self.enterContext(patch.object(u, "ASSETS", {u.sys.platform: "package.zip"}))
        u.BUILD.write_text("v1.0.9")
        (self.root / "kicad.json").write_text('{"system":{"check_for_kicad_updates":true}}')
        self.latest = dict(tag_name="v1.0.10", draft=False, prerelease=False,
                           assets=[dict(name="package.zip", size=3,
                                        digest="sha256:" + hashlib.sha256(b"abc").hexdigest())])
        self.network = self.enterContext(patch.object(u, "fetch", side_effect=self.fetch))

    def fetch(self, url):
        if url.startswith(u.API):
            return io.BytesIO(json.dumps(self.latest).encode())
        self.assertTrue(url.endswith("/" + self.latest["tag_name"] + "/package.zip"))
        return io.BytesIO(b"abc")

    def test_download(self):
        self.assertEqual(u.check(self.root).read_bytes(), b"abc")
        self.network.reset_mock()
        self.assertIsNone(u.check(self.root))
        self.network.assert_not_called()

    def test_disabled(self):
        (self.root / "kicad.json").write_text('{"system":{"check_for_kicad_updates":false}}')
        self.assertIsNone(u.check(self.root))
        self.network.assert_not_called()

    def test_older(self):
        self.latest["tag_name"] = "v1.0.8"
        self.assertIsNone(u.check(self.root))

    def test_same_version(self):
        self.latest["tag_name"] = "v1.0.9"
        self.assertIsNone(u.check(self.root))

    def test_corrupt(self):
        self.latest["assets"][0]["digest"] = "sha256:" + "0"*64
        with self.assertRaises(ValueError):
            u.check(self.root)
        self.assertFalse(list(self.root.rglob("*.part")))
        self.assertFalse(list(self.root.rglob("*.zip")))
