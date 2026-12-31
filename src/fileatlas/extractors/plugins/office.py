"""Office：標題、作者、頁數 / 投影片數。

- OOXML（docx / xlsx / pptx）：直接讀 zip 內的 docProps/core.xml 與 app.xml
- 舊格式（doc / xls / ppt）：olefile 讀 SummaryInformation
頁數是 Office 存檔時寫入的值，不一定存在，也不一定準確。
"""

from __future__ import annotations

import array
import zipfile
import xml.etree.ElementTree as ET
from typing import IO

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
MAX_ZIP_DIRECTORY = 4 * MIB  # zip 目錄（每個部件約 100 bytes）；每一筆在記憶體中都比檔案裡大十倍以上
MAX_PROPERTIES = 4 * MIB  # OLE 摘要資訊的資料流（可能含縮圖）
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


def _count(v: object) -> int | None:
    """頁數、投影片數。值由寫檔的人決定，OLE 屬性甚至不一定是數字。"""
    try:
        n = int(v) if isinstance(v, str) else v
    except ValueError:
        return None
    return n if type(n) is int and 0 <= n < 2**31 else None


def open_zip(reader: BoundedReader) -> zipfile.ZipFile:
    """ZipFile 一開啟就會讀完整個目錄，所以只在這段期間降低讀取上限。"""
    limit, reader.limit = reader.limit, min(reader.limit, reader.bytes_read + MAX_ZIP_DIRECTORY)
    try:
        return zipfile.ZipFile(reader)
    finally:
        reader.limit = limit


class NoDoctype:
    """XMLParser 的 target 共用：OOXML 不允許 DTD，而 DTD 的 entity 可以讓幾 KB 的 XML 展開成上百 MB。"""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise ValueError("Office 文件的 XML 不應有 DOCTYPE")


class _Tree(NoDoctype, ET.TreeBuilder):
    pass


def open_part(z: zipfile.ZipFile, name: str) -> IO[bytes] | None:
    """開啟 OOXML 中的一個部件，沒有時回傳 None。檔案自報的大小不可信，呼叫端要邊解壓邊限制。
    bzip2 / LZMA 每次解壓的輸出量無法限制，而 Office 只用不壓縮與 deflate，所以其他方式一律不讀。"""
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        return None
    return z.open(info)


def _read_part(z: zipfile.ZipFile, name: str) -> ET.Element | None:
    """讀取一個小的 XML 部件；沒有這個部件或解壓後超過 MAX_XML 時回傳 None。"""
    f = open_part(z, name)
    if f is None:
        return None
    with f:
        raw = f.read(MAX_XML + 1)
    return ET.fromstring(raw, ET.XMLParser(target=_Tree())) if len(raw) <= MAX_XML else None


def _ooxml(reader: BoundedReader) -> dict:
    with open_zip(reader) as z:
        core = _read_part(z, "docProps/core.xml")
        app = _read_part(z, "docProps/app.xml")
    return {
        "format": "ooxml",
        "title": _text(core, "dc:title"),
        "author": _text(core, "dc:creator"),
        "pages": _count(_text(app, "ep:Pages")),
        "slides": _count(_text(app, "ep:Slides")),
    }


def _decode(v: object, codepage: int | None) -> str | None:
    if v is None:
        return None
    if isinstance(v, bytes):
        try:
            # olefile 把 codepage 當成有號 16 位元整數：65001（UTF-8）會是 -535
            v = v.decode(f"cp{codepage & 0xFFFF}" if codepage else "utf-8")
        except (LookupError, UnicodeDecodeError):
            v = v.decode("latin-1")
    s = str(v).strip("\x00 ").strip()
    return s or None


class _Ole(olefile.OleFileIO):
    """只解析需要的屬性，並換掉 olefile 中處理時間隨檔案宣告的數量平方成長的部分。"""

    WANTED = {1, 2, 4, 7, 14}  # codepage、title、author、num_pages；slides 在另一個資料流，編號是 7

    def getproperties(self, filename, convert_time=False, no_conversion=None):  # noqa: ANN001, ANN201
        self._seen: set[int] = set()
        if self.get_size(filename) > MAX_PROPERTIES:
            raise ValueError("OLE 摘要資訊過大")
        return super().getproperties(filename, convert_time, no_conversion)

    def _parse_property(self, s, offset, property_id, property_type, *args):  # noqa: ANN001, ANN002, ANN202
        # vector 宣告的元素數可達 2**32，而要用的屬性都是單一值；同一個屬性重複出現時不再解析
        if property_id not in self.WANTED or property_id in self._seen or property_type & olefile.olefile.VT_VECTOR:
            return None
        self._seen.add(property_id)
        return super()._parse_property(s, offset, property_id, property_type, *args)

    def loadfat_sect(self, sect):  # noqa: ANN001, ANN201
        # 原本每讀一個 FAT sector 就複製整份 FAT
        end = None
        for end in sect if isinstance(sect, array.array) else self.sect2array(sect):
            if end in (olefile.olefile.ENDOFCHAIN, olefile.olefile.FREESECT):
                break
            self.fat.extend(self.sect2array(self.getsect(end)))
        return end

    def _check_duplicate_stream(self, first_sect, minifat=False) -> None:  # noqa: ANN001
        pass  # 原本逐筆比對所有資料流，結果只記在 parsing_issues，這裡用不到


def _ole(reader: BoundedReader) -> dict:
    with _Ole(reader) as ole:
        m = ole.get_metadata()
    return {
        "format": "ole",
        "title": _decode(m.title, m.codepage),
        "author": _decode(m.author, m.codepage),
        "pages": _count(m.num_pages),
        "slides": _count(m.slides),
    }


class OfficeExtractor:
    name = "office"
    version = 3  # 3：舊格式中 UTF-8 的標題與作者不再是亂碼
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
