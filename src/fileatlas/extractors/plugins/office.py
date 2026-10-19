"""Office：標題、作者、頁數 / 投影片數。

- OOXML（docx / xlsx / pptx）：直接讀 zip 內的 docProps/core.xml 與 app.xml
- 舊格式（doc / xls / ppt）：olefile 讀 SummaryInformation
頁數是 Office 存檔時寫入的值，不一定存在，也不一定準確。
"""

from __future__ import annotations

import zipfile
import xml.etree.ElementTree as ET

import olefile

from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader

OOXML_EXTS = {"docx", "docm", "xlsx", "xlsm", "pptx", "pptm"}
OLE_EXTS = {"doc", "xls", "ppt"}
# 內容判定為 Office 的 mime（puremagic 對 OLE 舊格式會回傳 application/excel 等非標準名稱）
OOXML_MIME_PREFIXES = (
    "application/vnd.openxmlformats-officedocument.",
    "application/vnd.ms-word.", "application/vnd.ms-excel.", "application/vnd.ms-powerpoint.",  # 含巨集的 OOXML
)
OLE_MIMES = {
    "application/msword", "application/excel", "application/mspowerpoint",
    "application/vnd.ms-excel", "application/vnd.ms-powerpoint", "application/x-ole-storage",
}
MAX_XML = 1 * MIB  # 防 zip bomb：docProps 超過這個大小就不讀
NS = {
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "ep": "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
}


def _text(root: ET.Element | None, path: str) -> str | None:
    if root is None:
        return None
    el = root.find(path, NS)
    return el.text.strip() if el is not None and el.text and el.text.strip() else None


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None


def _read_xml(z: zipfile.ZipFile, name: str) -> ET.Element | None:
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_XML:
        return None
    return ET.fromstring(z.read(info))


def _ooxml(reader: BoundedReader) -> dict:
    with zipfile.ZipFile(reader) as z:
        core = _read_xml(z, "docProps/core.xml")
        app = _read_xml(z, "docProps/app.xml")
    return {
        "format": "ooxml",
        "title": _text(core, "dc:title"),
        "author": _text(core, "dc:creator"),
        "pages": _int(_text(app, "ep:Pages")),
        "slides": _int(_text(app, "ep:Slides")),
    }


def _decode(v: object, codepage: int | None) -> str | None:
    if v is None:
        return None
    if isinstance(v, bytes):
        try:
            v = v.decode(f"cp{codepage}" if codepage else "utf-8")
        except (LookupError, UnicodeDecodeError):
            v = v.decode("latin-1")
    s = str(v).strip("\x00 ").strip()
    return s or None


def _ole(reader: BoundedReader) -> dict:
    with olefile.OleFileIO(reader) as ole:
        m = ole.get_metadata()
    return {
        "format": "ole",
        "title": _decode(m.title, m.codepage),
        "author": _decode(m.author, m.codepage),
        "pages": m.num_pages,
        "slides": m.slides,
    }


class OfficeExtractor:
    name = "office"
    version = 1
    max_read = 32 * MIB

    def applies(self, meta: FileMeta) -> bool:
        mime = meta.mime or ""
        office_mime = mime in OLE_MIMES or mime.startswith(OOXML_MIME_PREFIXES)
        return meta.matches(office_mime, meta.ext in OOXML_EXTS or meta.ext in OLE_EXTS)

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        if meta.mime_from_content:
            ooxml = (meta.mime or "").startswith(OOXML_MIME_PREFIXES)
        else:
            ooxml = meta.ext in OOXML_EXTS
        return ExtractResult(data=_ooxml(reader) if ooxml else _ole(reader))
