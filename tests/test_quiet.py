"""Los programas auxiliares no abren ventanas de consola."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CHILD = "import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())"
ENGINE = f"""
import subprocess, sys
from kicad_ai.quiet import no_windows
no_windows(); no_windows()
run = lambda **k: subprocess.run([sys.executable, "-c", {CHILD!r}], capture_output=True, text=True, **k).stdout.strip()
print(run(), run(creationflags=subprocess.CREATE_NEW_PROCESS_GROUP))
"""


class QuietTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "solo Windows abre consolas")
    def test_children_have_no_console_window(self):
        out = subprocess.run([sys.executable, "-c", ENGINE], cwd=ROOT, capture_output=True, text=True,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(out.stdout.split(), ["0", "0"], out.stderr)

    def test_every_engine_entry_asks_for_it(self):
        for name in ("kicad_ai/panel_bridge.py", "main.py"):
            text = (ROOT / name).read_text(encoding="utf-8")
            body = text[text.index("def main"):]
            self.assertRegex(body, re.compile(r"^    no_windows\(\)", re.M), name)


if __name__ == "__main__":
    unittest.main()
