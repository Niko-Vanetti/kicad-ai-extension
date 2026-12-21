import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kicad_ai import user_rules


class UserRulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "mis-reglas"
        (root / "references").mkdir(parents=True)
        (root / "SKILL.md").write_text(
            "---\nname: mis-reglas\ndescription: prueba\n---\n# Reglas\n- Sin esquinas a 90°.\n",
            encoding="utf-8")
        (root / "references" / "manual.md").write_text(
            "# Manual\n\n## 1. Pistas\nAncho mínimo 0.2 mm.\n\n"
            "## 2. Protección ESD\nTVS cerca del conector.\n\n"
            "### 2.1 USB\nTVS de baja capacitancia.\n\n## 3. Fabricación\nJLCPCB.\n",
            encoding="utf-8")
        env = mock.patch.dict(os.environ, {"KICAD_AI_RULES": str(root)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("DEFAULT_DIRS", "MANUAL_DIRS"):
            home = mock.patch.object(user_rules, name, [])
            home.start()
            self.addCleanup(home.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_system_rules_without_frontmatter(self):
        text = user_rules.system_rules()
        self.assertIn("Sin esquinas a 90°", text)
        self.assertNotIn("description: prueba", text)
        self.assertIn("rules_section", text)

    def test_section_by_number_includes_subsections(self):
        out = user_rules.read_section("2")
        self.assertIn("TVS cerca del conector", out["text"])
        self.assertIn("baja capacitancia", out["text"])
        self.assertNotIn("JLCPCB", out["text"])
        self.assertEqual(user_rules.read_section("2.1")["section"], "2.1 USB")

    def test_section_by_words(self):
        self.assertIn("Ancho mínimo", user_rules.read_section("pistas")["text"])
        self.assertIn("error", user_rules.read_section("motores"))

    def test_second_manual_only_for_reading(self):
        cad = Path(self.tmp.name) / "cad"
        (cad / "references").mkdir(parents=True)
        (cad / "SKILL.md").write_text("Regla de SOLIDWORKS", encoding="utf-8")
        (cad / "references" / "Manual_CAD.md").write_text("## 1. Tapas\nFaldón de 8 mm.\n",
                                                          encoding="utf-8")
        with mock.patch.object(user_rules, "MANUAL_DIRS", [cad]):
            self.assertNotIn("SOLIDWORKS", user_rules.system_rules())
            self.assertIn("Ancho mínimo", user_rules.read_section("1")["text"])
            self.assertIn("Faldón", user_rules.read_section("1", "cad")["text"])

    def test_no_rules(self):
        with mock.patch.dict(os.environ, {"KICAD_AI_RULES": ""}):
            self.assertEqual(user_rules.system_rules(), "")
            self.assertIn("error", user_rules.read_section("1"))

    def test_tools_registered(self):
        from kicad_ai.tools import build_tools
        specs, execute = build_tools(mock.MagicMock())
        names = {s.name for s in specs}
        self.assertTrue({"rules_list", "rules_section"} <= names)
        self.assertIn("Protección ESD", str(execute("rules_list", {})))


if __name__ == "__main__":
    unittest.main()
