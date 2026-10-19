"""內文擷取（D22）：把文字檔、PDF、OOXML（docx / xlsx / pptx）的內文轉成純文字。

文字只放在 ExtractResult.text，由 Surveyor 寫入 entry_text，供全文索引 / LLM / embedding 使用，
任何 API / MCP 都不回傳；features 只記格式、字數與是否截斷。只在 target 開啟 content_index 時執行。
舊版 OLE 格式（doc / xls / ppt）不支援。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile

from charset_normalizer import from_bytes
from pypdf import PdfReader

from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.plugins.text import TEXT_EXTS, TEXT_MIMES
from fileatlas.extractors.reader import BoundedReader

MAX_CHARS = 64 * 1024  # 每檔最多保留的字數
TEXT_READ = 256 * 1024  # 文字檔最多讀這麼多來解碼
MAX_PART = 16 * MIB  # OOXML 單一 XML 部件上限（防 zip bomb）

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

# (內容判定的 mime 片段, 副檔名) → OOXML 種類
OOXML_KINDS = {
    "docx": (("wordprocessingml.document", "ms-word.document"), {"docx", "docm"}),
    "xlsx": (("spreadsheetml.sheet", "ms-excel.sheet"), {"xlsx", "xlsm"}),
    "pptx": (("presentationml.presentation", "ms-powerpoint.presentation"), {"pptx", "pptm"}),
}


def _kind(meta: FileMeta) -> str | None:
    mime = meta.mime or ""
    if meta.matches(mime.startswith("text/") or mime in TEXT_MIMES, meta.ext in TEXT_EXTS):
        return "text"
    if meta.matches(mime == "application/pdf", meta.ext == "pdf"):
        return "pdf"
    for kind, (mime_parts, exts) in OOXML_KINDS.items():
        if meta.matches(any(p in mime for p in mime_parts), meta.ext in exts):
            return kind
    return None


def _plain(reader: BoundedReader) -> str | None:
    best = from_bytes(reader.read(TEXT_READ)).best()
    return str(best) if best is not None else None


def _pdf(reader: BoundedReader) -> str | None:
    pdf = PdfReader(reader, strict=False)
    if pdf.is_encrypted:
        try:
            pdf.decrypt("")  # 只處理沒有使用者密碼的加密檔
        except Exception:  # noqa: BLE001
            return None
    parts, total = [], 0
    for page in pdf.pages:
        try:
            t = page.extract_text() or ""
        except Exception:  # noqa: BLE001, S112 — 單頁壞掉不影響其他頁
            continue
        parts.append(t)
        total += len(t)
        if total > MAX_CHARS:
            break
    return "\n".join(parts)


def _paragraphs(root: ET.Element, p_tag: str, t_tag: str) -> list[str]:
    return ["".join(t.text or "" for t in p.iter(t_tag)) for p in root.iter(p_tag)]


def _ooxml(reader: BoundedReader, kind: str) -> str:
    with zipfile.ZipFile(reader) as z:
        def xml(name: str) -> ET.Element | None:
            try:
                info = z.getinfo(name)
            except KeyError:
                return None
            return ET.fromstring(z.read(info)) if info.file_size <= MAX_PART else None

        lines: list[str] = []
        if kind == "docx":
            root = xml("word/document.xml")
            if root is not None:
                lines = _paragraphs(root, f"{W}p", f"{W}t")
        elif kind == "xlsx":  # 只取共用字串（儲存格中的文字），不含數字
            root = xml("xl/sharedStrings.xml")
            if root is not None:
                lines = _paragraphs(root, f"{S}si", f"{S}t")
        else:
            slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                            key=lambda n: int(re.search(r"\d+", n.rsplit("/", 1)[1]).group()))
            for name in slides:
                root = xml(name)
                if root is not None:
                    lines += _paragraphs(root, f"{A}p", f"{A}t")
                if sum(len(x) for x in lines) > MAX_CHARS:
                    break
    return "\n".join(lines)


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


class ContentExtractor:
    name = "content"
    version = 1
    max_read = 64 * MIB
    option = "content_index"  # 只在這個 ExtractOptions 欄位為真時啟用

    def applies(self, meta: FileMeta) -> bool:
        return _kind(meta) is not None

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        kind = _kind(meta)
        if kind == "text":
            raw = _plain(reader)
        elif kind == "pdf":
            raw = _pdf(reader)
        else:
            raw = _ooxml(reader, kind)
        if raw is None:
            return ExtractResult(data={"format": kind, "chars": 0, "truncated": False, "unreadable": True})
        text = _clean(raw)
        truncated = len(text) > MAX_CHARS
        text = text[:MAX_CHARS]
        return ExtractResult(data={"format": kind, "chars": len(text), "truncated": truncated}, text=text or None)
