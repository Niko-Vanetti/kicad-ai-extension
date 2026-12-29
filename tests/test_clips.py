# KiCad AI - asistente de diseño electrónico para KiCad
# Copyright (C) 2026 Niko Vanetti y colaboradores
# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kicad_ai import clips


class Text:
    def __init__(self, rows):
        self.rows = rows

    def count_rects(self):
        return len(self.rows)

    def get_rect(self, i):
        return self.rows[i][0]

    def get_text_bounded(self, *box):
        return next(words for b, words in self.rows if b == box)

    def close(self):
        pass


class Item:
    def __init__(self, *box):
        self.box = box

    def get_bounds(self):
        return self.box


class Sheet:
    """Una página de 100 × 100 con la y hacia arriba, como la da PDFium."""

    def __init__(self, rows, items=()):
        self.rows, self.items = rows, items

    def get_textpage(self):
        return Text(self.rows)

    def get_objects(self, filter=None, max_depth=1):
        return self.items


class ClipTests(unittest.TestCase):
    ROWS = [((10, 80, 60, 82), "Drain-Source Voltage 30 V maximum"), ((10, 70, 60, 72), "This is only prose without any figure"),
            ((10, 60, 30, 62), "Gate threshold"), ((32, 60, 60, 62), "1.45 V")]

    def test_a_line_with_figures_is_cut_and_prose_is_not(self):
        boxes = [b for b, _ in clips._choose(Sheet(self.ROWS), 100, 100, [])]
        self.assertEqual([round(b[1], 2) for b in boxes], [0.18, 0.38])

    def test_a_quote_is_cut_where_it_is(self):
        self.assertEqual([tuple(round(v, 2) for v in b) for b, _ in clips._choose(Sheet(self.ROWS), 100, 100, [("Gate threshold 1.45 V", "")])],
                         [(0.1, 0.38, 0.6, 0.4)])
        self.assertEqual(clips._choose(Sheet(self.ROWS), 100, 100, [("esto no lo dice", "")]), [])

    def test_the_strokes_of_a_figure_are_one_clip(self):
        lines = [Item(20, y, 60, y) for y in range(30, 50, 1)] + [Item(0, 0, 100, 100)]
        self.assertEqual(len(clips._choose(Sheet([], lines), 100, 100, [])), 1)

    def test_a_table_that_fills_the_page_comes_in_two(self):
        lines = [Item(20, y, 60, y) for y in range(20, 80, 1)]
        self.assertEqual(len(clips._choose(Sheet([], lines), 100, 100, [])), 2)

    def test_the_quotes_of_an_order_go_by_page(self):
        order = {"limits": [{"max": 30, "source": {"page": 2, "quote": "30 V"}}, {"source": {"page": "2", "quote": "5.7 A"}}],
                 "note": {"quote": "sin página"}}
        self.assertEqual(clips.quotes_in(order), {2: [("30 V", ""), ("5.7 A", "")]})

    def test_what_each_quote_backs_is_said(self):
        order = {"rails": [{"pins": ["VDD"], "max_v": 3.6, "max_source": {"page": 4, "quote": "VDD 3.6 V"}}],
                 "notes": [{"page": 4, "quote": "RDS(ON) 26 mΩ", "says": "Casi no calienta"}],
                 "rows": [{"symbol": "ID", "value": 5.7, "unit": "A", "page": 1, "quote": "5.7 A"}]}
        self.assertEqual(clips.quotes_in(order), {
            4: [("VDD 3.6 V", "VDD: máximo absoluto 3.6 V"), ("RDS(ON) 26 mΩ", "Casi no calienta")], 1: [("5.7 A", "ID = 5.7 A")]})


if __name__ == "__main__":
    unittest.main()
