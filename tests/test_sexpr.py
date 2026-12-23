"""Lector de expresiones S (kicad_ai/sim/schematic.py): el mismo árbol que el lector anterior."""

from __future__ import annotations

import os
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_ai.sim.schematic import parse_sexpr  # noqa: E402


def reference(text: str):
    """El lector anterior, carácter a carácter, tal como estaba."""
    tokens: list = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "()":
            tokens.append(ch)
            i += 1
        elif ch.isspace():
            i += 1
        elif ch == '"':
            j, buf = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    j += 1
                buf.append(text[j])
                j += 1
            tokens.append(("str", "".join(buf)))
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in '()"':
                j += 1
            tokens.append(("sym", text[i:j]))
            i = j
    stack: list[list] = [[]]
    for tok in tokens:
        if tok == "(":
            stack.append([])
        elif tok == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(tok[1])
    return stack[0][0] if stack[0] else []


# Placas de ejemplo de KiCad 10.0.9 (carpeta demos del código de KiCad), si están a mano.
DEMOS = [Path(os.environ.get("KICAD_DEMOS", "/nonexistent")) / p for p in (
    "video/video.kicad_pcb", "openair-max/One-Air-Max.kicad_pcb",
    "cm5_minima/CM5_MINIMA_3.kicad_pcb", "pic_programmer/pic_programmer.kicad_pcb",
    "stickhub/StickHub.kicad_pcb")]


class SexprTests(unittest.TestCase):
    def same(self, text):
        self.assertEqual(parse_sexpr(text), reference(text), text[:200])

    def test_edge_cases(self):
        for text in ['(a "b c" (d) e)', '(a "")', '(a "con \\"comillas\\" y \\\\")',
                     '(a "\\n es n")', '(a "sin cerrar', '(a "barra al final\\', '(a b',
                     '', '   ', '(a)(b)', '(x\t"y"\n( z ))', '(a "é ñ 中")', '(a b"c")',
                     '(a "x\\', '(net 5 "/X")']:
            self.same(text)

    def test_random_texts(self):
        rng = random.Random(10)
        alphabet = ['(', ')', '"', '\\', ' ', '\n', '\t', 'a', 'b', '1', '.', '-', 'é', '_']
        for _ in range(3000):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
            try:
                expected = reference(text)
            except IndexError:
                with self.assertRaises(IndexError):
                    parse_sexpr(text)
                continue
            self.assertEqual(parse_sexpr(text), expected, repr(text))

    def test_fixture_boards(self):
        files = sorted(p for p in (ROOT / "tests" / "fixtures").rglob("*.kicad_*") if p.is_file())
        self.assertTrue(files)
        for path in files:
            self.same(path.read_text(encoding="utf-8", errors="replace"))

    @unittest.skipUnless(DEMOS[0].is_file(), "sin las placas de ejemplo de KiCad (KICAD_DEMOS)")
    def test_kicad_demo_boards(self):
        for path in DEMOS:
            self.same(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
