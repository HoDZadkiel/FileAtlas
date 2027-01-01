"""擷取的時間與記憶體：用量由檔案的實際大小與固定上限決定，不由檔案宣告的數量或解壓後的大小決定。

單一檔案超過上限時只記成該檔的錯誤或截斷，其他檔案與執行緒照常。樣本都縮小到幾秒內能跑完。
"""

from __future__ import annotations

import contextlib
import io
import struct
import time
import zlib
from pathlib import Path

import pytest

from fileatlas.extractors import pdf_process
from fileatlas.extractors.plugins import content, office, pdf
from fileatlas.extractors.plugins.content import ContentExtractor
from fileatlas.extractors.plugins.image import ImageExtractor
from fileatlas.extractors.plugins.office import OfficeExtractor
from fileatlas.extractors.plugins.pdf import PdfExtractor
from fileatlas.extractors.reader import BoundedReader
from tests import doc_samples
from tests.unit.test_security_extract import MIB, A, W, _exif_bytes, _png, docx, ooxml, peak, run
from tests.unit.test_security_extract import pdf as plain_pdf

CORE = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
DC = "http://purl.org/dc/elements/1.1/"


@pytest.fixture(autouse=True)
def parse_here(monkeypatch):
    """這裡要量時間與記憶體、並縮小上限，所以不經過 PDF 子程序（由 test_pdf_process.py 測試）。"""
    monkeypatch.setattr(pdf_process, "parse", lambda op, reader, here: here(reader))


def timed(fn):
    start = time.thread_time()
    return fn(), time.thread_time() - start


# ---- 圖片 ------------------------------------------------------------------


def test_repeated_exif_prefix_is_skipped_in_linear_time(tmp_path):
    """有些工具會重複寫前綴；每去掉一個就複製剩下的內容，時間會隨長度平方成長。"""
    p = _png(tmp_path / "a.png", exif_last=False)
    data = b"Exif\x00\x00" * 170_000 + _exif_bytes()[6:]
    chunk = struct.pack(">I", len(data)) + b"eXIf" + data + struct.pack(">I", zlib.crc32(b"eXIf" + data))
    raw = p.read_bytes()
    p.write_bytes(raw[:-12] + chunk + raw[-12:])
    (_, f), used = timed(lambda: run(p, ImageExtractor()))
    assert f.data["exif_datetime"] == "2024-05-01T12:34:56"
    assert used < 1


# ---- Office ----------------------------------------------------------------


@pytest.mark.parametrize("extractor", [ContentExtractor, OfficeExtractor])
def test_long_namespace_is_not_copied_for_every_element_name(tmp_path, extractor):
    """命名空間的長度與名稱的數量都由檔案決定；兩者相乘的用量不能發生。"""
    tags = "".join(f"<n:b{i}/>" for i in range(5000))
    uri = f'xmlns:n="urn:{"a" * 20_000}"'
    p = ooxml(tmp_path / "a.docx", {
        "word/document.xml": f'<w:document xmlns:w="{W}" {uri}>{tags}<w:p><w:t>body</w:t></w:p></w:document>',
        "docProps/core.xml": f'<cp:coreProperties xmlns:cp="{CORE}" xmlns:dc="{DC}" {uri}>{tags}'
                             "<dc:title>title</dc:title></cp:coreProperties>",
    })
    (res, f), used = peak(lambda: run(p, extractor()))
    assert f.error is None
    assert res.text == "body" if extractor is ContentExtractor else f.data["title"] == "title"
    assert used < 10 * MIB


def test_elements_are_matched_by_namespace_not_by_prefix(tmp_path):
    """前綴可以任意取，也可以在內層重新宣告；同名但屬於其他命名空間的元素不是內文。"""
    p = ooxml(tmp_path / "a.docx", {
        "word/document.xml": f'<document xmlns="{W}"><p><t>one</t></p><x:p xmlns:x="{W}"><x:t>two</x:t></x:p>'
                             '<p><t xmlns="urn:other">no</t><t>three</t></p></document>',
        "docProps/core.xml": f'<c:coreProperties xmlns:c="{CORE}"><title xmlns="urn:other">no</title><c:x>'
                             f'<title xmlns="{DC}">nested</title></c:x><title xmlns="{DC}"> yes </title>'
                             f'<title xmlns="{DC}">second</title></c:coreProperties>'})
    assert run(p, ContentExtractor())[0].text == "one\ntwo\nthree"
    assert run(p, OfficeExtractor())[1].data["title"] == "yes"


@pytest.mark.parametrize(("limit", "body", "message"), [
    ("MAX_XML_NAMES", "".join(f"<b{i}/>" for i in range(200)), "名稱"),
    ("MAX_XML_NAMESPACES", "<b " + " ".join(f'xmlns:n{i}="u"' for i in range(200)) + "/>", "命名空間"),
    ("MAX_XML_TAG", f'<b a="{"x" * 200_000}"/>', "標籤"),
], ids=["names", "namespaces", "tag"])
def test_xml_that_would_pile_up_in_the_parser_is_an_error_of_that_file(tmp_path, monkeypatch, limit, body, message):
    monkeypatch.setattr(office, limit, 100)
    assert message in run(docx(tmp_path / "a.docx", body), ContentExtractor())[1].error


def test_absurd_nesting_in_document_properties_is_an_error_of_that_file(tmp_path):
    # 每一層都要保留當時有效的命名空間
    p = ooxml(tmp_path / "a.docx", {"docProps/core.xml": '<a xmlns:b="u">' * 5000 + "</a>" * 5000})
    assert "巢狀" in run(p, OfficeExtractor())[1].error


def _ole(path: Path, *, mini_fat_sectors: int = 1, sector_shift: int = 9) -> Path:
    """最後一個 sector 只有 2 bytes，而且 FAT 中指向自己。"""
    none, end = 0xFFFFFFFF, 0xFFFFFFFE
    head = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(16) + struct.pack("<5H", 0x3E, 3, 0xFFFE, sector_shift, 6)
    head += bytes(6) + struct.pack("<9I", 0, 1, 1, 0, 4096, 2, mini_fat_sectors, end, 0)
    head += struct.pack("<109I", 0, *[none] * 108)

    def entry(name: str, kind: int, child: int, start: int, size: int) -> bytes:
        raw = name.encode("utf-16-le")
        return (raw.ljust(64, b"\0") + struct.pack("<HBBIII", len(raw) + 2, kind, 1, none, none, child) + bytes(36)
                + struct.pack("<IQ", start, size))

    fat = struct.pack("<128I", 0xFFFFFFFD, end, 2, *[none] * 125)
    directory = entry("Root Entry", 5, 1, 2, 2) + entry("\x05SummaryInformation", 2, none, 0, 100)
    path.write_bytes(head + fat + directory.ljust(512, b"\0") + b"xx")
    return path


def test_ole_streams_are_not_longer_than_the_file(tmp_path):
    """資料流的長度由檔案宣告；照著讀的話，1.5 KB 的檔案可以要求讀幾十億次。"""
    p = _ole(tmp_path / "a.doc", mini_fat_sectors=100_000)
    size = p.stat().st_size
    with open(p, "rb") as f:
        reader = BoundedReader(f, size, 32 * MIB)
        with contextlib.suppress(ValueError):  # 能不能讀出其他資訊不重要
            office._ole(reader)
    assert reader.bytes_read < 3 * size


def test_ole_with_an_unknown_sector_size_is_refused(tmp_path):
    assert "sector" in run(_ole(tmp_path / "a.doc", sector_shift=2), OfficeExtractor())[1].error


# ---- PDF -------------------------------------------------------------------


def _stream(entries: bytes, data: bytes, filters: int = 1) -> bytes:
    for _ in range(filters):
        data = zlib.compress(data, 9)
    return b"<<%s/Filter[%s]/Length %d>>stream\n%s\nendstream" % (entries, b"/FlateDecode" * filters, len(data), data)


def _pdf(path: Path, objects: dict[int, bytes], members: dict[int, tuple[int, int]] | None = None,
         info: bytes = b"") -> Path:
    """用交叉參照串流的 PDF。members：{物件編號: (所在的物件串流, 第幾個)}。根目錄固定是 1 號。"""
    rows = {0: (0, 0, 0)} | {i: (2, *m) for i, m in (members or {}).items()}
    out = b"%PDF-1.5\n"
    for i, body in objects.items():
        rows[i] = (1, len(out), 0)
        out += b"%d 0 obj%s endobj\n" % (i, body)
    n = max(rows) + 1
    table = b"".join(struct.pack(">BIH", *rows.get(i, (0, 0, 0))) for i in range(n))
    xref = _stream(b"/Type/XRef/Size %d/W[1 4 2]/Root 1 0 R%s" % (n, info), table)
    path.write_bytes(out + b"%d 0 obj%s endobj\nstartxref\n%d\n%%%%EOF" % (n, xref, len(out)))
    return path


def _object_stream(members: dict[int, bytes]) -> bytes:
    head, body = b"", b""
    for i, data in members.items():
        head += b"%d %d " % (i, len(body))
        body += data + b" "
    return _stream(b"/Type/ObjStm/N %d/First %d" % (len(members), len(head)), head + body)


@pytest.fixture
def short_limit(monkeypatch):
    monkeypatch.setattr(pdf, "MAX_CPU_S", 0.5, raising=False)
    monkeypatch.setattr(content, "MAX_CPU_S", 0.5)


def _long_xref_chain(path: Path) -> Path:
    table = _stream(b"/Type/XRef/Size 3/Index[0 0]/W[1 2 1]/Root 1 0 R%s", bytes(15 * MIB), 2)
    out, prev = b"%PDF-1.5\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n", b""
    for i in range(150):
        at = len(out)
        out += b"%d 0 obj%s endobj\n" % (10 + i, table.replace(b"%s", prev))
        prev = b"/Prev %d" % at
    path.write_bytes(out + b"startxref\n%d\n%%%%EOF" % at)
    return path


def _shared_fonts(path: Path) -> Path:
    cmap = (b"begincmap 1 begincodespacerange <0000><FFFF> endcodespacerange 1 beginbfrange "
            b"<0000> <FFFF> <0000> endbfrange endcmap")
    return _pdf(path, {
        1: b"<</Type/Catalog/Pages 2 0 R>>", 2: b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
        3: b"<</Type/Page/MediaBox[0 0 9 9]/Contents 4 0 R/Resources<</Font<<%s>>>>>>"
           % b"".join(b"/F%d 5 0 R" % i for i in range(20)),
        4: _stream(b"", b"BT /F0 9 Tf (hi) Tj ET"),
        5: b"<</Type/Font/Subtype/Type0/BaseFont/A/Encoding/Identity-H/ToUnicode 6 0 R/DescendantFonts[7 0 R]>>",
        6: _stream(b"", cmap), 7: b"<</Type/Font/Subtype/CIDFontType2/BaseFont/A>>"})


def test_opening_a_pdf_counts_towards_the_time_limit(tmp_path, short_limit):
    """交叉參照表可以一個接一個，每個只佔幾百 bytes；讀第一頁之前就要能停下來。"""
    p = _long_xref_chain(tmp_path / "a.pdf")
    (_, f), used = timed(lambda: run(p, PdfExtractor()))
    assert "時間" in f.error and used < 1.5  # 記成錯誤，下次掃描不會再讀同一個檔案
    (res, f), used = timed(lambda: run(p, ContentExtractor()))
    assert f.error is None and f.data["truncated"] is True and res.text is None and used < 1.5


def test_preparing_fonts_counts_towards_the_time_limit(tmp_path, short_limit):
    """字型在執行第一個頁面運算子之前就全部解析，而且可以共用同一份對照表。"""
    p = _shared_fonts(tmp_path / "a.pdf")
    (_, f), used = timed(lambda: run(p, ContentExtractor()))
    assert f.error is None and f.data["truncated"] is True and used < 1.5


@pytest.mark.parametrize("extractor", [PdfExtractor, ContentExtractor])
def test_page_tree_that_repeats_nodes_is_an_error_of_that_file(tmp_path, extractor):
    kids = b" ".join([b"%d 0 R"] * 1000)
    p = _pdf(tmp_path / "a.pdf", {
        1: b"<</Type/Catalog/Pages 2 0 R>>",
        **{i: b"<</Type/Pages/Count 1/Kids[%s]>>" % kids.replace(b"%d", b"%d" % (i + 1)) for i in (2, 3, 4)},
        5: b"<</Type/Page/MediaBox[0 0 9 9]>>"})
    (_, f), used = timed(lambda: run(p, extractor()))
    assert "page tree" in f.error and used < 10


def test_oversized_object_stream_is_not_parsed(tmp_path, monkeypatch):
    """物件串流中每兩個 bytes 就可以是一個 Python 物件。"""
    monkeypatch.setattr(pdf, "MAX_OBJECT_STREAM", 100_000, raising=False)
    members = {2: b"<</Type/Pages/Count 0/Kids[]>>", 4: b"[" + (b"[" + b"[]" * 50_000 + b"]") * 2 + b"]"}
    p = _pdf(tmp_path / "a.pdf", {1: b"<</Type/Catalog/Pages 2 0 R>>", 3: _object_stream(members)},
             {2: (3, 0), 4: (3, 1)})
    (_, f), used = peak(lambda: run(p, PdfExtractor()))
    assert "物件串流" in f.error and used < 5 * MIB


def test_oversized_page_is_skipped_and_marked(tmp_path, monkeypatch):
    # 其他頁照常；少了內容要標示出來
    monkeypatch.setattr(pdf, "MAX_STREAM", 100_000, raising=False)
    text = b"BT /F1 9 Tf (%s) Tj ET"
    font = b"/Resources<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>"
    p = _pdf(tmp_path / "a.pdf", {
        1: b"<</Type/Catalog/Pages 2 0 R>>", 2: b"<</Type/Pages/Count 3/Kids[3 0 R 4 0 R 5 0 R]>>",
        **{3 + i: b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 9 9]/Contents %d 0 R%s>>" % (6 + i, font) for i in range(3)},
        6: _stream(b"", text % b"first"), 7: _stream(b"", b"q Q " * 50_000 + text % b"big"),
        8: _stream(b"", text % b"last")})
    res, f = run(p, ContentExtractor())
    assert res.text == "first\nlast" and f.data["truncated"] is True


def test_large_ordinary_pdf_is_read_completely(tmp_path):
    """上限是給異常的檔案用的：幾千頁、物件放在物件串流中的 PDF 仍要有頁數、標題與內文。"""
    pages, per = 3000, 100
    ids = list(range(10, 10 + pages))
    members, objects, where = {}, {}, {}
    for i in ids:
        members[i] = (b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 5 0 R/Resources<</Font<</F1 4 0 R>>>>"
                      b"/Annots[<</Type/Annot/Subtype/Link/Rect[0 0 100 100]/Border[0 0 0]>>]>>")
    for n in range(pages // per):
        part = ids[n * per:(n + 1) * per]
        objects[5000 + n] = _object_stream({i: members[i] for i in part})
        where |= {i: (5000 + n, k) for k, i in enumerate(part)}
    objects |= {1: b"<</Type/Catalog/Pages 2 0 R>>", 3: b"<</Title(Manual)/Author(Someone)>>",
                2: b"<</Type/Pages/Count %d/Kids[%s]>>" % (pages, b" ".join(b"%d 0 R" % i for i in ids)),
                4: b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
                5: _stream(b"", b"BT /F1 9 Tf (page text) Tj ET")}
    p = _pdf(tmp_path / "a.pdf", objects, where, b"/Info 3 0 R")
    assert run(p, PdfExtractor())[1].data == {
        "encrypted": False, "pages": pages, "title": "Manual", "author": "Someone"}
    res, f = run(p, ContentExtractor())
    assert f.data["truncated"] is False and res.text.count("page text") == pages


def test_slow_pdfs_are_handled_one_at_a_time(tmp_path, monkeypatch, short_limit):
    """記憶體用量隨處理時間增加；多個擷取執行緒不能同時各累積一份。結束後（含逾時）要讓下一個檔案繼續。"""
    monkeypatch.setattr(pdf, "SHARED_CPU_S", 0)
    normal, slow = plain_pdf(tmp_path / "n.pdf", [b"q Q"]), _long_xref_chain(tmp_path / "s.pdf")
    raw = normal.read_bytes()
    reader = BoundedReader(io.BytesIO(raw), len(raw), MIB)
    with pdf.open_pdf(reader, time.thread_time() + 30) as (_, check):
        end = time.thread_time() + 0.1
        while time.thread_time() < end:
            check()
        assert pdf._heavy.locked()
    assert not pdf._heavy.locked() and reader.check is None
    assert "時間" in run(slow, PdfExtractor())[1].error
    assert not pdf._heavy.locked()


def test_samples_of_ordinary_documents_are_unchanged(tmp_path):
    p = doc_samples.pptx(tmp_path / "a.pptx", "one", "two")
    assert run(p, ContentExtractor())[0].text == "one\ntwo"
    p = ooxml(tmp_path / "b.pptx", {"ppt/slides/slide1.xml":
              f'<p:sld xmlns:p="urn:p" xmlns:a="{A}"><a:p><a:t>一 &amp; 二</a:t></a:p></p:sld>'.encode("utf-16")})
    assert run(p, ContentExtractor())[0].text == "一 & 二"
