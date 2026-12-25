"""La hoja de datos se encuentra y se baja sola: nunca se le pide a la persona."""
import json
import os
import time
from io import BytesIO

import pytest

from kicad_ai.fichas import FichaError, hojas


def pdf(text: str) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    writer = PdfWriter()
    page = writer.add_blank_page(300, 300)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    body = DecodedStreamObject()
    body.set_data(f"BT /F1 12 Tf 20 200 Td ({text}) Tj ET".encode())
    page[NameObject("/Contents")] = writer._add_object(body)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_HOME", str(tmp_path))


def web(pages: dict):
    def get(url):
        for start, data in pages.items():
            if url.startswith(start):
                return url, data
        raise OSError("403")
    return get


def find(pages, library=(), **kw):
    return hojas.obtain(get=web(pages), library=lambda part: library, **kw)


def test_the_maker_comes_first():
    got = find({"https://www.ti.com/lit/gpn/drv8873": pdf("DRV8873 H-Bridge")}, part="DRV8873")
    assert got["url"].startswith("https://www.ti.com") and got["path"].is_file() and not got["note"]


def test_the_pdf_inside_a_page():
    page = b'<a href="/files/otro.pdf">x</a><a href="/files/XB12_datasheet.pdf">Datasheet</a>'
    got = find({"https://www.st.com/xb12.html": page, "https://www.st.com/files/XB12_data": pdf("XB1234 sensor")},
               library=["https://www.st.com/xb12.html"], part="XB1234")
    assert got["url"] == "https://www.st.com/files/XB12_datasheet.pdf"


def shop(*hits):
    pages = {"https://jlcsearch": json.dumps({"components": [{"lcsc": n, "mfr": m} for n, m, _, _ in hits]}).encode()}
    for n, _, brand, text in hits:
        link = f"https://datasheet.lcsc.com/{n}.pdf"
        pages[f"{hojas.DETAIL}{n}"] = json.dumps({"result": {"pdfUrl": link, "brandNameEn": brand}}).encode()
        pages[link] = pdf(text)
    return pages


def test_the_shop_prefers_the_known_maker():
    got = find(shop((1, "PRTR5V0U2X", "GOODWORK", "PRTR5V0U2X clon"), (2, "PRTR5V0U2X,215", "Nexperia", "PRTR5V0U2X")), part="PRTR5V0U2X")
    assert got["url"].endswith("/2.pdf") and "Nexperia" in got["note"]


def test_the_plus_of_nordic_is_a_p():
    got = find(shop((1, "NRF24L01-REEL7", "NORDIC", "nRF24L01"), (2, "NRF24L01P-R", "NORDIC", "nRF24L01+")), part="nRF24L01+")
    assert got["url"].endswith("/2.pdf")


def test_the_archived_copy_is_the_last_resort():
    rows = json.dumps([["k", "t", "o"], ["k", "2020", "https://www.st.com/a.pdf"]]).encode()
    got = find({hojas.CDX: rows, "https://web.archive.org/web/2020id_/": pdf("XB1234")}, url="https://www.st.com/a.pdf")
    assert got["url"] == "https://www.st.com/a.pdf" and "archivada" in got["note"]


def test_another_part_is_not_accepted():
    with pytest.raises(FichaError, match="No le pidas a la persona"):
        find({"https://www.ti.com/": pdf("LM358 op amp")}, part="DRV8873")


def test_an_unknown_site_is_not_visited():
    with pytest.raises(FichaError, match="part"):
        find({"https://malo.example": pdf("x")}, url="https://malo.example/a.pdf")


def test_a_slow_site_does_not_hold_the_rest():
    def get(url):
        if "ti.com" in url:
            return url, pdf("DRV8873")
        time.sleep(2)
        raise OSError("sin respuesta")
    start = time.monotonic()
    hojas.obtain("DRV8873", get=get, library=lambda part: ())
    assert time.monotonic() - start < 1.5


def test_yesterdays_files_go_away():
    folder = hojas.folder()
    folder.mkdir(parents=True)
    old, new, own = folder / ("a" * 20 + ".pdf"), folder / ("b" * 20 + ".pdf"), folder / "mia.pdf"
    for path in (old, new, own):
        path.write_bytes(b"%PDF")
    for path in (old, own):
        os.utime(path, (1, 1))
    assert hojas.prune() == 1 and new.is_file() and own.is_file() and not old.exists()
