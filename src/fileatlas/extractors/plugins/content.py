"""內文擷取（D22）：把文字檔、PDF、OOXML（docx / xlsx / pptx）的內文轉成純文字。

文字只放在 ExtractResult.text，由 Surveyor 寫入 entry_text，供全文索引 / LLM / embedding 使用，
任何 API / MCP 都不回傳；features 只記格式、字數與是否截斷。只在 target 開啟 content_index 時執行。
舊版 OLE 格式（doc / xls / ppt）不支援。
"""

from __future__ import annotations

import re
import time

from pypdf.errors import LimitReachedError

from fileatlas.extractors import pdf_process
from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.plugins.office import XmlParser, open_part, open_zip
from fileatlas.extractors.plugins.pdf import PdfTimeout, open_pdf
from fileatlas.extractors.plugins.text import TEXT_EXTS, TEXT_MIMES, detect
from fileatlas.extractors.reader import BoundedReader

MAX_CHARS = 64 * 1024  # 每檔最多保留的字數
TEXT_READ = 256 * 1024  # 文字檔最多讀這麼多來解碼
MAX_PART = 16 * MIB  # OOXML 單一 XML 部件上限（防 zip bomb）
MAX_PARTS = 64 * MIB  # 每檔解壓的 XML 合計上限
MAX_SLIDES = 2000
MAX_PAGES = 5000  # PDF 最多看幾頁；沒有文字的頁也算
MAX_CPU_S = 30  # 每檔的處理時間上限。算 CPU 時間：網路磁碟慢或限速讀取（D35）不算在內
XML_CHUNK = 64 * 1024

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


def _plain(reader: BoundedReader) -> tuple[str | None, bool]:
    best = detect(reader.read(TEXT_READ), TEXT_READ)
    return str(best) if best is not None else None, False


TEXT_OPERATOR = re.compile(rb"T[jJ]|Do|['\"]")  # PDF 頁面內容中會輸出文字（或引用表單）的運算子


def _pdf(reader: BoundedReader, deadline: float) -> tuple[str | None, bool]:
    parts, total, skipped = [], 0, False
    try:
        with open_pdf(reader, deadline) as (pdf, check):
            if pdf.is_encrypted:
                try:
                    pdf.decrypt("")  # 只處理沒有使用者密碼的加密檔
                except Exception:  # noqa: BLE001
                    return None, False
            for i, page in enumerate(pdf.pages):
                if i >= MAX_PAGES or total > MAX_CHARS:
                    return "\n".join(parts), True
                try:
                    check()
                    content = page.get_contents()
                    if content is None or not TEXT_OPERATOR.search(content.get_data()):
                        continue  # 沒有文字的頁（掃描影像、向量圖）不必解析
                    t = page.extract_text(visitor_operand_before=check) or ""
                except (LimitReachedError, MemoryError) as exc:
                    skipped = True  # 內容過大的頁略過，但要標示內文不完整
                    pdf_process.out_of_memory |= isinstance(exc, MemoryError)
                    continue
                except Exception:  # noqa: BLE001, S112 — 單頁壞掉不影響其他頁
                    continue
                parts.append(t)
                total += len(t)
    except PdfTimeout:
        return "\n".join(parts), True
    return "\n".join(parts), skipped


def read_pdf_text(reader: BoundedReader) -> tuple[str | None, bool]:
    raw, truncated = _pdf(reader, time.thread_time() + MAX_CPU_S)
    if raw is None:
        return None, False
    text = _clean(raw)
    return text[:MAX_CHARS], truncated or len(text) > MAX_CHARS


class _Lines:
    """XmlParser 的 target：只收集段落文字，每段一行，不建立整棵樹。巢狀段落（例如文字方塊）的文字只算一次。"""

    def __init__(self, p_tag: str, t_tag: str) -> None:
        self.p_tag, self.t_tag = p_tag, t_tag
        self.pieces: list[str] = []
        self.chars = 0
        self.in_text = False

    def start(self, tag: str) -> None:
        if tag == self.t_tag:
            self.in_text = True
        elif tag == self.p_tag and self.pieces[-1:] != ["\n"]:
            self.pieces.append("\n")

    def end(self, tag: str) -> None:
        if tag == self.t_tag:
            self.in_text = False
        elif tag == self.p_tag and self.pieces[-2:] != ["\n", "\n"]:  # 連續的空段落只留一行空行
            self.pieces.append("\n")

    def data(self, text: str) -> None:
        if self.in_text:
            self.pieces.append(text)
            self.chars += len(text)


def _ooxml(reader: BoundedReader, kind: str, deadline: float) -> tuple[str, bool]:
    with open_zip(reader) as z:
        truncated = False
        if kind == "docx":
            names, lines = ["word/document.xml"], _Lines(f"{W}p", f"{W}t")
        elif kind == "xlsx":  # 只取共用字串（儲存格中的文字），不含數字
            names, lines = ["xl/sharedStrings.xml"], _Lines(f"{S}si", f"{S}t")
        else:
            names = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                           key=lambda n: int(re.search(r"\d+", n.rsplit("/", 1)[1]).group()))
            names, truncated = names[:MAX_SLIDES], len(names) > MAX_SLIDES
            lines = _Lines(f"{A}p", f"{A}t")
        total = 0
        for name in names:
            part = open_part(z, name)
            if part is None:
                continue
            parser, size = XmlParser(lines, (lines.p_tag, lines.t_tag)), 0
            with part:
                while chunk := part.read(XML_CHUNK):
                    parser.feed(chunk)
                    size += len(chunk)
                    if (lines.chars > MAX_CHARS or size > MAX_PART or total + size > MAX_PARTS
                            or time.thread_time() > deadline):
                        return "".join(lines.pieces), True
            parser.close()
            total += size
    return "".join(lines.pieces), truncated


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


class ContentExtractor:
    name = "content"
    version = 3  # 3：超過 256 KiB 的中文、日文文字檔也有內文
    max_read = 64 * MIB
    option = "content_index"  # 只在這個 ExtractOptions 欄位為真時啟用

    def applies(self, meta: FileMeta) -> bool:
        return _kind(meta) is not None

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        kind = _kind(meta)
        deadline = time.thread_time() + MAX_CPU_S
        if kind == "text":
            raw, truncated = _plain(reader)
        elif kind == "pdf":
            raw, truncated = pdf_process.parse("text", reader, read_pdf_text)
        else:
            raw, truncated = _ooxml(reader, kind, deadline)
        if raw is None:
            return ExtractResult(data={"format": kind, "chars": 0, "truncated": False, "unreadable": True})
        text = _clean(raw)
        truncated = truncated or len(text) > MAX_CHARS
        text = text[:MAX_CHARS]
        return ExtractResult(data={"format": kind, "chars": len(text), "truncated": truncated}, text=text or None)
