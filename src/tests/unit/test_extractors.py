"""Extractor 與 pipeline：用真實格式的樣本檔驗證。"""

from __future__ import annotations

import io
import mimetypes
import os
import tracemalloc
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image
from puremagic import main as pm
from pypdf import PdfWriter

from fileatlas.extractors.base import ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.pipeline import Job, run_job
from fileatlas.extractors.plugins.content import ContentExtractor
from fileatlas.extractors.plugins.hashing import HashExtractor
from fileatlas.extractors.plugins.mime import guess_by_extension, identify
from fileatlas.extractors.plugins.office import OfficeExtractor
from fileatlas.extractors.plugins.text import TextExtractor
from fileatlas.extractors.reader import BoundedReader, ReadLimitExceeded
from fileatlas.extractors.registry import builtin_extractors, signature
from fileatlas.platform.fs import open_readonly, to_os_path
from fileatlas.platform.names import split_ext
from tests import doc_samples

OPTS = ExtractOptions()


def extract(path: Path, opts: ExtractOptions = OPTS, extractors=None):
    st = path.stat()
    meta = FileMeta(path.name, path.name, split_ext(path.name), st.st_size)
    job = Job(1, to_os_path(str(path)), meta, st.st_mtime_ns)
    res = run_job(job, extractors or builtin_extractors(), opts)
    return res, {f.extractor: f for f in res.features}


# ---- 讀檔管道 -----------------------------------------------------------


def test_reader_stops_extractor_at_limit(tmp_path):
    p = tmp_path / "a.bin"
    p.write_bytes(b"x" * 20)
    with open(p, "rb") as f:
        with pytest.raises(ReadLimitExceeded):
            BoundedReader(f, 20, 10).read()


def test_reader_reaching_limit_exactly_at_eof_is_not_an_error(tmp_path):
    p = tmp_path / "a.bin"
    p.write_bytes(b"x" * 10)
    with open(p, "rb") as f:
        assert BoundedReader(f, 10, 10).read() == b"x" * 10


def test_open_readonly_does_not_block_user_from_renaming(tmp_path):
    # Windows 一般 open() 會讓使用者在掃描期間無法改名 / 刪除檔案
    p = tmp_path / "busy.txt"
    p.write_text("data")
    with open_readonly(to_os_path(str(p))) as f:
        os.rename(p, tmp_path / "renamed.txt")
        assert f.read() == b"data"


# ---- MIME ----------------------------------------------------------------

# 不符合任何 magic 簽章的固定內容。不能用 os.urandom：隨機位元組約 0.5% 會被 puremagic 以低信心
# 判成某種格式（例如開頭是 `{` → application/json），讓「判斷不出內容」的測試偶爾失敗。
UNRECOGNISED = bytes(range(1, 65))


def test_magic_bytes_win_over_misleading_extension(tmp_path):
    p = tmp_path / "photo.dat"
    Image.new("RGB", (2, 2)).save(p, format="PNG")
    res, _ = extract(p)
    assert res.fields["mime"] == "image/png"


def test_unknown_content_falls_back_to_extension_then_octet_stream(tmp_path):
    (tmp_path / "notes.txt").write_text("hello")
    (tmp_path / "blob.zzz").write_bytes(UNRECOGNISED)
    assert extract(tmp_path / "notes.txt")[0].fields["mime"] == "text/plain"
    assert extract(tmp_path / "blob.zzz")[0].fields["mime"] == "application/octet-stream"


def test_csv_is_text_even_when_the_system_registers_it_as_excel(tmp_path, monkeypatch):
    # 裝了 Excel 的 Windows 把 .csv 登記成 application/vnd.ms-excel，mimetypes 會讀進來；
    # 照用的話 CSV 會被當成舊版 Office 檔，擷取失敗，也搜不到 text/ 類型
    mimetypes.init()
    monkeypatch.setitem(mimetypes.types_map, ".csv", "application/vnd.ms-excel")
    p = tmp_path / "費用.csv"
    p.write_text("item,amount\nA,100\n", encoding="utf-8")
    res, feats = extract(p)
    assert res.fields["mime"] == "text/csv"
    assert "office" not in feats and feats["text"].error is None


def test_types_known_only_to_the_system_are_still_used(monkeypatch):
    # 內建對照表沒有的類型（例如 .docx）仍要採用系統登記的值
    mimetypes.init()
    monkeypatch.setitem(mimetypes.types_map, ".fatest", "application/x-fatest")
    assert guess_by_extension("a.fatest") == "application/x-fatest"


def test_content_decides_which_extractors_run(tmp_path):
    # 副檔名與內容不符：依內容選擇 extractor，不會因副檔名而硬開成圖片並記錯誤
    video = tmp_path / "actually_video.jpg"
    video.write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomavc1" + os.urandom(256))
    res, feats = extract(video)
    assert res.fields["mime"] == "video/mp4" and "image" not in feats
    assert all(f.error is None for f in feats.values())

    png = tmp_path / "picture.txt"
    Image.new("RGB", (3, 2)).save(png, format="PNG")
    _, feats = extract(png)
    assert "text" not in feats and (feats["image"].data["width"], feats["image"].data["height"]) == (3, 2)

    fake_pdf = tmp_path / "report.pdf"
    Image.new("RGB", (2, 2)).save(fake_pdf, format="PNG")
    _, feats = extract(fake_pdf)
    assert "pdf" not in feats and feats["image"].error is None


@pytest.mark.parametrize(("name", "data"), [
    ("logo.svg", b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"></svg>'),
    ("photo.heic", b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64),
    ("photo.heif", b"\x00" * 64),  # 內容判斷不出來時，副檔名也不會讓它進 image
])
def test_formats_pillow_cannot_read_skip_image_extractor(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    _, feats = extract(p)
    assert "image" not in feats and all(f.error is None for f in feats.values())


def test_office_detected_by_content_without_extension(tmp_path):
    p = tmp_path / "plan_no_ext"
    _docx(p, "沒有副檔名", "Bob", 2)
    _, feats = extract(p)
    assert feats["office"].error is None and feats["office"].data["title"] == "沒有副檔名"


def test_extension_still_used_when_content_is_unrecognised(tmp_path):
    # 內容判斷不出型別時才退回副檔名：壞掉的 .jpg 仍會嘗試圖片擷取並記錄錯誤
    p = tmp_path / "broken.jpg"
    p.write_bytes(UNRECOGNISED)
    _, feats = extract(p)
    assert feats["image"].error is not None


# ---- hash ----------------------------------------------------------------


def test_same_content_same_hash_regardless_of_name(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"same")
    (tmp_path / "b.bin").write_bytes(b"same")
    assert extract(tmp_path / "a.bin")[0].fields["hash_xx"] == extract(tmp_path / "b.bin")[0].fields["hash_xx"]


def test_partial_hash_only_sees_head_middle_tail(tmp_path):
    # 大檔只 hash 頭 / 中 / 尾：這兩個檔案只在「沒被取樣的區段」不同，partial hash 會相同，
    # 這正是重複檔結果必須標 partial、不能當成確定重複的原因
    opts = ExtractOptions(partial_hash_threshold=1000, partial_hash_chunk=100)
    a = bytearray(b"A" * 3000)
    b = bytearray(a)
    b[200] = ord("Z")  # 落在頭段（0~100）與中段（1450~1550）之間
    (tmp_path / "a.bin").write_bytes(a)
    (tmp_path / "b.bin").write_bytes(b)
    ra, rb = extract(tmp_path / "a.bin", opts)[0], extract(tmp_path / "b.bin", opts)[0]
    assert ra.fields["hash_partial"] is True
    assert ra.fields["hash_xx"] == rb.fields["hash_xx"]
    # 完整 hash 則能分辨
    assert extract(tmp_path / "a.bin")[0].fields["hash_xx"] != extract(tmp_path / "b.bin")[0].fields["hash_xx"]


def test_sha256_only_when_enabled(tmp_path):
    p = tmp_path / "a.bin"
    p.write_bytes(b"abc")
    assert extract(p)[0].fields["hash_sha256"] is None
    sha = extract(p, ExtractOptions(hash_sha256=True))[0].fields["hash_sha256"]
    assert sha == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


# ---- 文字 ---------------------------------------------------------------


def test_text_line_count_and_encoding(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("one\ntwo\nthree\n", encoding="utf-8")
    data = extract(p)[1]["text"].data
    assert data["line_count"] == 3 and data["truncated"] is False
    assert "snippet" not in data  # 摘要預設關閉


def test_big5_text_is_detected(tmp_path):
    p = tmp_path / "舊檔.txt"
    p.write_bytes(("這是一份使用繁體中文撰寫的舊式文件，內容包含會議紀錄與行程安排。\n" * 20).encode("big5"))
    data = extract(p)[1]["text"].data
    assert data["encoding"] in {"big5", "big5hkscs", "cp950"}
    assert data["line_count"] == 20


def test_snippet_when_enabled_is_capped(tmp_path):
    p = tmp_path / "a.md"
    p.write_bytes(("# 標題\n" + "內容" * 500).encode("utf-8"))
    data = extract(p, ExtractOptions(text_snippet=True, text_snippet_chars=10))[1]["text"].data
    assert data["snippet"] == "# 標題\n內容內容內"


def test_huge_text_line_count_is_marked_truncated(tmp_path):
    p = tmp_path / "big.log"
    p.write_bytes(b"line\n" * 100_000)  # 500 KB
    small = TextExtractor()
    small.max_read = 100_000
    data = extract(p, extractors=[small])[1]["text"].data
    assert data["truncated"] is True and data["line_count"] < 100_000


# ---- 圖片 / PDF / Office -------------------------------------------------


def test_image_size_and_exif_datetime(tmp_path):
    p = tmp_path / "IMG_0001.jpg"
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = "2024:05:01 12:34:56"
    Image.new("RGB", (64, 48)).save(p, format="JPEG", exif=exif)
    data = extract(p)[1]["image"].data
    assert (data["width"], data["height"], data["format"]) == (64, 48, "JPEG")
    assert data["exif_datetime"] == "2024-05-01T12:34:56"


def test_pdf_pages_title_author(tmp_path):
    p = tmp_path / "report.pdf"
    w = PdfWriter()
    w.add_blank_page(200, 200)
    w.add_blank_page(200, 200)
    w.add_metadata({"/Title": "季報", "/Author": "王小明"})
    with open(p, "wb") as f:
        w.write(f)
    res, feats = extract(p)
    assert res.fields["mime"] == "application/pdf"
    assert feats["pdf"].data == {"encrypted": False, "pages": 2, "title": "季報", "author": "王小明"}


def _docx(path: Path, title: str, author: str, pages: int) -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
        z.writestr(
            "docProps/core.xml",
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"'
            ' xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{title}</dc:title><dc:creator>{author}</dc:creator></cp:coreProperties>",
        )
        z.writestr(
            "docProps/app.xml",
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
            f"<Pages>{pages}</Pages></Properties>",
        )


def test_docx_title_author_pages(tmp_path):
    p = tmp_path / "plan.docx"
    _docx(p, "專案計畫", "Alice", 7)
    res, feats = extract(p)
    assert res.fields["mime"].endswith("wordprocessingml.document")
    d = feats["office"].data
    assert (d["title"], d["author"], d["pages"]) == ("專案計畫", "Alice", 7)


@pytest.mark.parametrize("name", ["report.doc", "budget.xls", "deck.ppt", "legacy_no_ext"])
def test_legacy_ole_office_title_author_pages(tmp_path, name):
    p = doc_samples.ole_doc(tmp_path / name, "舊版報告", "王小明", 12)  # Big5（cp950）編碼
    res, feats = extract(p)
    assert feats["office"].error is None, feats["office"].error
    d = feats["office"].data
    assert (d["format"], d["title"], d["author"], d["pages"]) == ("ole", "舊版報告", "王小明", 12)
    assert res.fields["hash_xx"]


def test_legacy_ole_with_western_codepage(tmp_path):
    p = doc_samples.ole_doc(tmp_path / "odd.doc", "Report", "Ann", 1, codepage=1252)
    _, feats = extract(p)
    assert (feats["office"].data["title"], feats["office"].data["author"]) == ("Report", "Ann")


def test_corrupt_office_file_records_error_but_keeps_other_features(tmp_path):
    p = tmp_path / "broken.docx"
    p.write_bytes(b"not a zip at all")
    res, feats = extract(p)
    assert feats["office"].error is not None
    assert feats["hash"].error is None and res.fields["hash_xx"]


# ---- pipeline 防護 -------------------------------------------------------


class _Sneaky:
    name, version, max_read = "sneaky", 1, 10

    def applies(self, meta):
        return True

    def extract(self, reader, meta, opts):
        return ExtractResult(data={"ok": True}, fields={"rel_path": "../../etc", "hash_xx": "forged"})


def test_extractor_can_only_write_whitelisted_entry_fields(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("x")
    res, _ = extract(p, extractors=[_Sneaky()])
    assert res.fields == {"hash_xx": "forged"}  # rel_path 被濾掉


class _Toucher:
    name, version, max_read = "toucher", 1, 10

    def __init__(self, path):
        self.path = path

    def applies(self, meta):
        return True

    def extract(self, reader, meta, opts):
        with open(self.path, "ab") as f:  # 模擬讀取期間使用者寫入檔案
            f.write(b"more")
        return ExtractResult()


def test_file_changed_during_extraction_is_flagged_unstable(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("x")
    res, _ = extract(p, extractors=[_Toucher(p)])
    assert res.unstable


def test_missing_file_reports_open_error(tmp_path):
    meta = FileMeta("gone.txt", "gone.txt", "txt", 1)
    res = run_job(Job(1, to_os_path(str(tmp_path / "gone.txt")), meta, 0), builtin_extractors(), OPTS)
    assert res.open_error[0] == "vanished"


def test_signature_changes_with_version_or_options():
    exts = builtin_extractors()
    base = signature(exts, OPTS)
    assert signature(exts, replace(OPTS, text_snippet=True)) != base
    bumped = TextExtractor()
    bumped.version += 1
    assert signature([e if e.name != "text" else bumped for e in exts], OPTS) != base
    assert signature(builtin_extractors(), OPTS) == base


# ---- 內文（content）-------------------------------------------------------

CONTENT = ExtractOptions(content_index=True)


def _content(path: Path):
    res, feats = extract(path, CONTENT)
    return res, feats["content"]


def test_content_extracts_plain_text_in_detected_encoding(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_bytes("第一行  有\t空白\r\n\r\n\r\n第二行：季度營收報告".encode("big5"))
    res, f = _content(p)
    assert res.text == "第一行 有 空白\n\n第二行：季度營收報告"
    assert f.data == {"format": "text", "chars": len(res.text), "truncated": False}


@pytest.mark.parametrize(("maker", "name", "kind"), [
    (lambda p: doc_samples.docx(p, "專案計畫", "預算 Budget"), "a.docx", "docx"),
    (lambda p: doc_samples.xlsx(p, "專案計畫", "預算 Budget"), "a.xlsx", "xlsx"),
    (lambda p: doc_samples.pptx(p, "專案計畫", "預算 Budget"), "a.pptx", "pptx"),
])
def test_content_extracts_ooxml_text(tmp_path, maker, name, kind):
    p = maker(tmp_path / name)
    res, f = _content(p)
    assert res.text == "專案計畫\n預算 Budget" and f.data["format"] == kind


def test_content_orders_slides_numerically(tmp_path):
    p = doc_samples.pptx(tmp_path / "deck.pptx", "one", "two", "three")  # slide1, slide2, slide10
    assert _content(p)[0].text == "one\ntwo\nthree"


def test_content_extracts_pdf_text(tmp_path):
    p = doc_samples.pdf_with_text(tmp_path / "r.pdf", "Quarterly revenue report")
    res, f = _content(p)
    assert "Quarterly revenue report" in res.text and f.data["format"] == "pdf"


def test_content_is_capped_and_marked_truncated(tmp_path):
    p = tmp_path / "big.txt"
    p.write_text("x" * 100_000, encoding="ascii")
    res, f = _content(p)
    assert len(res.text) == 64 * 1024 and f.data["truncated"] is True and f.data["chars"] == 64 * 1024


def test_content_skips_formats_it_cannot_read(tmp_path):
    img = tmp_path / "a.png"
    Image.new("RGB", (2, 2)).save(img)
    _, feats = extract(img, CONTENT)
    assert "content" not in feats
    ole = tmp_path / "old.doc"
    ole.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 600)
    _, feats = extract(ole, CONTENT)
    assert "content" not in feats  # 舊版 OLE 格式不支援


def test_content_extractor_runs_only_when_enabled():
    from fileatlas.extractors.registry import active_extractors

    def names(opts):
        return {e.name for e in active_extractors(builtin_extractors(), opts)}

    assert "content" not in names(OPTS) and "content" in names(CONTENT)


def test_indexed_signature_lookup_gives_the_same_answer_as_puremagic(monkeypatch):
    """類型辨識自己建索引查特徵以加快掃描；升級 puremagic 後規則若改變，這裡要先失敗，不能悄悄認錯類型。"""
    monkeypatch.setenv("PUREMAGIC_DEEPSCAN", "0")
    samples = []
    for row in pm.magic_header_array:
        head = bytes(row.offset) + row.byte_match
        samples.append(head)
        for part in pm.multi_part_dict.get(row.byte_match, ()):
            if part.offset < 0:
                samples.append(head + b"x" * 99 + part.byte_match + bytes(-part.offset - len(part.byte_match)))
            else:
                data = bytearray(max(len(head), part.offset + len(part.byte_match)))
                data[part.offset : part.offset + len(part.byte_match)] = part.byte_match
                data[row.offset : len(head)] = row.byte_match
                samples.append(bytes(data))
    samples += [b"x" * 99 + r.byte_match + bytes(-r.offset - len(r.byte_match)) for r in pm.magic_footer_array]
    for data in samples:
        for name in ("noext", "a.docx", "a.tar.gz"):
            want, got = pm.magic_string(data, name), identify(data, name)
            assert sorted(map(repr, got)) == sorted(map(repr, want)), (name, data[:40])
            assert [h.confidence for h in got] == [h.confidence for h in want]


# ---- 不可信的檔案內容 ------------------------------------------------


@pytest.mark.parametrize("method", [zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
@pytest.mark.parametrize(("extractor", "member"), [(OfficeExtractor(), "docProps/core.xml"),
                                                   (ContentExtractor(), "word/document.xml")])
def test_office_part_that_lies_about_its_size_does_not_exhaust_memory(tmp_path, method, extractor, member):
    """幾十 KB 的檔案可以解出好幾 GB；檔案自報的大小由寫檔的人決定，不能當作上限。"""
    p = doc_samples.zip_bomb(tmp_path / "x.docx", member, 80 * 1024 * 1024, method)
    tracemalloc.start()
    try:
        extract(p, ExtractOptions(content_index=True), [extractor])
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 40 * 1024 * 1024


def test_ole_page_count_of_the_wrong_type_is_ignored(tmp_path):
    p = doc_samples.ole_doc(tmp_path / "x.doc", "title", "author", "not a number", codepage=1252)
    data = extract(p, extractors=[OfficeExtractor()])[0].features[0].data
    assert (data["title"], data["pages"]) == ("title", None)


class _Plugin:
    name, version, max_read = "plugin", 1, None

    def __init__(self, result):
        self.result = result

    def applies(self, meta):
        return True

    def extract(self, reader, meta, opts):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _storable(*values) -> bool:
    return all("\x00" not in v and v.encode("utf-8") is not None for v in values)


def test_plugin_output_is_made_storable(tmp_path):
    """落單的 surrogate 兩種資料庫都拒收，NUL 則是 PostgreSQL 拒收：一個檔案就會讓整次掃描失敗。"""
    p = tmp_path / "x.txt"
    p.write_text("x")
    r = extract(p, extractors=[_Plugin(ExtractResult(
        data={"title": "a\ud800\x00b", "list": ["\udfff"], "ratio": float("nan")}, text="c\ud800\x00d"))])[0]
    assert _storable(r.text, r.features[0].data["title"], r.features[0].data["list"][0])
    assert r.features[0].data["ratio"] is None  # PostgreSQL 的 JSON 不接受 NaN


def test_plugin_data_that_is_not_json_becomes_an_error_of_that_file(tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("x")
    [f] = extract(p, extractors=[_Plugin(ExtractResult(data={"pages": b"\x01"}))])[0].features
    assert f.data is None and "TypeError" in f.error


def test_extractor_error_text_is_cleaned_and_shortened(tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("x")
    [f] = extract(p, extractors=[_Plugin(ValueError("bad \x00\ud800 " + "x" * 100_000))])[0].features
    assert _storable(f.error) and len(f.error) < 3000 and f.error.startswith("ValueError: bad")
