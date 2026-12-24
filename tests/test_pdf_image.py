"""Páginas de datasheet como imagen, y cómo llega la imagen a cada proveedor."""

from __future__ import annotations

import io
import json
import os
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_ai.components import pdf_image as P  # noqa: E402
from kicad_ai.downloads import ensure_zip  # noqa: E402
from providers.anthropic_api import AnthropicSession  # noqa: E402
from providers.base import HttpError, ToolSpec, run_tool  # noqa: E402
from providers.openai_compat import OpenAICompatSession  # noqa: E402

SPEC = ToolSpec("ver", "mira")
IMG = {"media_type": "image/png", "data": "QUJD"}


def executor(name, args):
    return {"page": 3, "_images": [IMG]}


class FakePage:
    def get_size(self):
        return 600.0, 800.0

    def render(self, scale, crop, **_):
        self.asked = scale, crop
        # 2×2 con dos bytes de relleno por fila
        return NS(n_channels=3, width=2, height=2, stride=8,
                  buffer=b"abcdef\0\0ghijkl\0\0")


class FakeDoc(list):
    def close(self):
        pass


class Pagina(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pdf = Path(tmp.name) / "hoja.pdf"
        self.pdf.write_bytes(b"%PDF")
        self.page = FakePage()
        fake = NS(PdfDocument=lambda path: FakeDoc([self.page]))
        patch = mock.patch.object(P, "_pdfium", lambda: fake)
        patch.start()
        self.addCleanup(patch.stop)

    def test_png_valido_sin_el_relleno_de_las_filas(self):
        import base64
        got = P.page_image(self.pdf, 1)
        png = base64.b64decode(got["_images"][0]["data"])
        self.assertEqual(struct.unpack(">II", png[16:24]), (2, 2))
        size = struct.unpack(">I", png[33:37])[0]
        self.assertEqual(zlib.decompress(png[41:41 + size]), b"\0abcdef\0ghijkl")

    def test_ampliar_recorta_desde_arriba(self):
        P.page_image(self.pdf, 1, [0, 0, 1, 0.5])
        scale, crop = self.page.asked
        self.assertEqual(crop, (0, 400.0, 0, 0))     # izquierda, abajo, derecha, arriba
        self.assertEqual(scale, P.LONG_SIDE_PX / 600)

    def test_pagina_o_region_imposible(self):
        for args in ((2,), (0,), (1, [0.5, 0, 0.5, 1]), (1, [0, 0, 2, 1])):
            with self.subTest(args), self.assertRaises(ValueError):
                P.page_image(self.pdf, *args)

    def test_no_instala_una_descarga_distinta(self):
        with tempfile.TemporaryDirectory() as tmp, \
                self.assertRaisesRegex(RuntimeError, "huella"):
            ensure_zip("x", Path(tmp) / "v1", "a.py", "u", "00",
                       lambda url, timeout: io.BytesIO(b"otra cosa"))


@unittest.skipUnless(os.environ.get("KICAD_AI_TEST_NET"), "necesita internet")
class PaginaReal(unittest.TestCase):
    def test_visor_real(self):
        from pypdf import PdfWriter
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.pdf"
            w = PdfWriter()
            w.add_blank_page(300, 600)
            w.write(path)
            self.assertTrue(P.page_image(path, 1)["_images"][0]["data"])


class Proveedores(unittest.TestCase):
    def test_la_imagen_no_va_en_el_texto(self):
        ok, text, images = run_tool(SPEC, {}, executor)
        self.assertEqual((ok, json.loads(text), images), (True, {"page": 3}, [IMG]))

    def test_claude_la_recibe_en_el_resultado(self):
        s = AnthropicSession("sys", [SPEC], executor, client=object())
        answers = iter([NS(stop_reason="tool_use", content=[NS(type="tool_use", name="ver",
                                                               id="t1", input={})]),
                        NS(stop_reason="end_turn", content=[])])

        def once():
            return next(answers)
            yield
        s._stream_once = once
        list(s.send("mira"))
        content = s._messages[2]["content"][0]["content"]
        self.assertEqual([c["type"] for c in content], ["text", "image"])
        self.assertEqual(content[1]["source"], {"type": "base64", **IMG})

    def chat(self, reject):
        self.sent = []

        def transport(url, key, payload):
            self.sent.append(json.loads(json.dumps(payload["messages"])))
            if reject and "image_url" in json.dumps(payload["messages"]):
                raise HttpError(400, "", "El proveedor respondió 400: no image input")
            if len(self.sent) == 1:
                call = {"id": "c1", "function": {"name": "ver", "arguments": "{}"}}
                return {"choices": [{"message": {"role": "assistant", "tool_calls": [call]}}]}
            return {"choices": [{"message": {"role": "assistant", "content": "listo"}}]}
        s = OpenAICompatSession("sys", [SPEC], executor, base_url="u", model="m",
                                transport=transport)
        return list(s.send("mira"))

    def test_api_compatible_la_recibe_en_un_mensaje_aparte(self):
        self.chat(reject=False)
        self.assertEqual([m["role"] for m in self.sent[1]][-2:], ["tool", "user"])
        self.assertEqual(self.sent[1][-1]["content"][1]["image_url"]["url"],
                         "data:image/png;base64,QUJD")

    def test_modelo_sin_vision_sigue_y_se_avisa(self):
        events = self.chat(reject=True)
        self.assertIn("notice", [e["type"] for e in events])
        self.assertIn({"type": "text", "text": "listo"}, events)
        self.assertNotIn("image_url", json.dumps(self.sent[-1]))
        self.assertIn("No describas la figura", self.sent[-1][-1]["content"])


if __name__ == "__main__":
    unittest.main()
