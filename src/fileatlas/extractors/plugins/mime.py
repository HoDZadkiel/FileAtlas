"""MIME：以 magic bytes 判斷（puremagic，純 Python、三平台一致），判斷不出時才看副檔名。"""

from __future__ import annotations

import mimetypes
from collections import defaultdict

from puremagic import main as pm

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


def _index() -> list[tuple[int, int, dict[bytes, list[tuple[int, pm.PureMagic]]]]]:
    """(位置, 長度) -> {特徵: [(原本的順序, 特徵列)]}：約 1,500 筆特徵只有兩百多種位置與長度的組合。"""
    groups: dict[tuple[int, int], dict] = defaultdict(lambda: defaultdict(list))
    for i, row in enumerate(pm.magic_header_array):
        groups[row.offset, len(row.byte_match)][row.byte_match].append((i, row))
    return [(offset, offset + n, dict(rows)) for (offset, n), rows in groups.items()]


_HEADERS = _index()
_EXTS = {row.extension for row in (*pm.magic_header_array, *pm.magic_footer_array)}


def _ext(name: str) -> str:
    """同 puremagic.ext_from_filename（它每次都重建整份副檔名清單）。"""
    base, dot, ext = name.lower().rpartition(".")
    if not dot:
        return ""
    double = f"{base[-4:]}.{ext}"  # 例如 .tar.gz
    return double if base[-4:].startswith(".") and double in _EXTS else f".{ext}"


def identify(data: bytes, name: str) -> list[pm.PureMagicWithConfidence]:
    """結果與 puremagic.magic_string 相同，但用索引查特徵，不逐筆比對；也不會因為工作目錄剛好有同名檔案就去開它。"""
    head, foot = pm.string_details(data)

    def found(row: pm.PureMagic) -> bool:
        start, end = row.offset, row.offset + len(row.byte_match)
        if start < 0:
            return (foot[start:end] if end else foot[start:]) == row.byte_match
        return head[start:end] == row.byte_match

    hits = [hit for start, end, rows in _HEADERS for hit in rows.get(head[start:end], ())]
    matches = [row for _, row in sorted(hits, key=lambda h: h[0])]
    matches += [row for row in pm.magic_footer_array if found(row)]
    parts = {
        row._replace(byte_match=m.byte_match + row.byte_match if row.offset < 0
                     else head[m.offset : row.offset + len(row.byte_match)])
        for m in matches for row in pm.multi_part_dict.get(m.byte_match, ()) if found(row)
    }
    return pm.determine_confidence(matches + list(parts), _ext(name))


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
            best = next((h for h in identify(head, meta.name) if h.mime_type), None)
            if best is not None and (best.confidence >= MIN_CONFIDENCE or not by_ext):
                magic = best.mime_type
        if magic and (magic not in GENERIC or not by_ext):
            mime, source = magic, "magic"
        elif by_ext:
            mime, source = by_ext, "extension"
        else:
            mime, source = (magic or "application/octet-stream"), "magic" if magic else "default"
        return ExtractResult(data={"source": source}, fields={"mime": mime})
