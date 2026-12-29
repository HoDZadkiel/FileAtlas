"""PDF：頁數、標題、作者。"""

from __future__ import annotations

from pypdf import PdfReader

from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader


def _clean(v: object) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


class PdfExtractor:
    name = "pdf"
    version = 2  # 2：過長的標題與作者截短
    max_read = 64 * MIB

    def applies(self, meta: FileMeta) -> bool:
        return meta.matches(meta.mime == "application/pdf", meta.ext == "pdf")

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        pdf = PdfReader(reader, strict=False)
        encrypted = pdf.is_encrypted
        if encrypted:
            try:
                pdf.decrypt("")  # 只開放沒有使用者密碼的加密檔；不嘗試破解
            except Exception:  # noqa: BLE001
                return ExtractResult(data={"encrypted": True, "pages": None, "title": None, "author": None})
        info = pdf.metadata or {}
        return ExtractResult(
            data={
                "encrypted": encrypted,
                "pages": len(pdf.pages),
                "title": _clean(info.get("/Title")),
                "author": _clean(info.get("/Author")),
            }
        )
