"""MIME：以 magic bytes 判斷（puremagic，純 Python、三平台一致），判斷不出時才看副檔名。"""

from __future__ import annotations

import mimetypes

import puremagic

from fileatlas.extractors.base import ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader

HEAD = 64 * 1024
# 容器格式或低信心結果：若副檔名能給出更具體的型別，就採用副檔名
GENERIC = {"application/zip", "application/octet-stream", "application/x-ole-storage", "text/plain", ""}
MIN_CONFIDENCE = 0.5
BUILTIN = mimetypes.MimeTypes(filenames=())  # 只含 Python 內建的對照表，不讀登錄檔與 /etc/mime.types


def guess_by_extension(name: str) -> str | None:
    """先查內建對照表，沒有才用系統登記的：系統的值可能被其他軟體改掉（裝了 Excel 的 Windows 把 .csv 登記成 Excel）。"""
    return BUILTIN.guess_type(name, strict=False)[0] or mimetypes.guess_type(name, strict=False)[0]


class MimeExtractor:
    name = "mime"
    version = 2  # 2：副檔名先查內建對照表
    max_read = HEAD

    def applies(self, meta: FileMeta) -> bool:
        return True

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        head = reader.read(HEAD)
        by_ext = guess_by_extension(meta.name)
        magic = None
        if head:
            try:
                hits = puremagic.magic_string(head, filename=meta.name)
            except puremagic.PureError:
                hits = []
            best = next((h for h in hits if h.mime_type), None)
            if best is not None and (best.confidence >= MIN_CONFIDENCE or not by_ext):
                magic = best.mime_type
        if magic and (magic not in GENERIC or not by_ext):
            mime, source = magic, "magic"
        elif by_ext:
            mime, source = by_ext, "extension"
        else:
            mime, source = (magic or "application/octet-stream"), "magic" if magic else "default"
        return ExtractResult(data={"source": source}, fields={"mime": mime})
