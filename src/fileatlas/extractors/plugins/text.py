"""文字檔：編碼、行數，以及（選用）前 N 字元摘要。"""

from __future__ import annotations

import codecs

from charset_normalizer import CharsetMatch, from_bytes

from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader, ReadLimitExceeded

HEAD = 64 * 1024
TEXT_MIMES = {
    "application/json", "application/xml", "application/javascript", "application/x-yaml",
    "application/x-sh", "application/sql", "application/toml",
}
TEXT_EXTS = {
    "txt", "md", "csv", "tsv", "log", "json", "xml", "yaml", "yml", "toml", "ini", "cfg", "conf",
    "py", "js", "ts", "java", "c", "h", "cpp", "cs", "go", "rs", "rb", "php", "sh", "ps1", "bat",
    "sql", "html", "htm", "css", "srt", "ass", "tex", "rst",
}


def detect(data: bytes, limit: int) -> CharsetMatch | None:
    """判斷編碼；不是文字時回傳 None。data 讀滿 limit 時結尾可能切在一個字的中間，要先去掉，
    否則超過 limit 的中文、日文檔案會判斷不出來。"""
    if len(data) < limit:
        return from_bytes(data).best()
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        decoder.decode(data)
    except UnicodeDecodeError:  # 其他編碼（Big5、Shift_JIS 等）一個字最多 4 bytes
        return next((m for cut in range(4) if (m := from_bytes(data[: len(data) - cut]).best())), None)
    return from_bytes(data[: len(data) - len(decoder.getstate()[0])]).best()


class TextExtractor:
    name = "text"
    version = 2  # 2：超過 64 KiB 的中文、日文檔案也判斷得出編碼
    max_read = 16 * MIB  # 行數最多數到這裡，超過標 truncated

    def applies(self, meta: FileMeta) -> bool:
        mime = meta.mime or ""
        return meta.matches(mime.startswith("text/") or mime in TEXT_MIMES, meta.ext in TEXT_EXTS)

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        head = reader.read(HEAD)
        if not head:
            return ExtractResult(data={"encoding": None, "line_count": 0, "truncated": False})
        best = detect(head, HEAD)
        if best is None:
            return ExtractResult(data={"encoding": None, "binary": True})
        encoding = best.encoding
        wide = encoding.replace("-", "_").startswith(("utf_16", "utf_32"))
        newline = "\n".encode(encoding) if wide else b"\n"

        lines = head.count(newline)
        truncated = False
        try:
            while chunk := reader.read(MIB):
                lines += chunk.count(newline)
        except ReadLimitExceeded:
            truncated = True
        data = {"encoding": encoding, "line_count": lines, "truncated": truncated}
        if opts.text_snippet:
            data["snippet"] = head.decode(encoding, errors="replace")[: opts.text_snippet_chars]
        return ExtractResult(data=data)
