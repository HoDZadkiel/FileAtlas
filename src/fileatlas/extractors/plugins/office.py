"""Office：標題、作者、頁數 / 投影片數。

- OOXML（docx / xlsx / pptx）：直接讀 zip 內的 docProps/core.xml 與 app.xml
- 舊格式（doc / xls / ppt）：olefile 讀 SummaryInformation
頁數是 Office 存檔時寫入的值，不一定存在，也不一定準確。
"""

from __future__ import annotations

import array
import zipfile
from collections.abc import Iterable
from typing import IO, Protocol
from xml.parsers import expat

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
MAX_XML_DEPTH = 1000  # XML 巢狀層數；正常文件不到一百層
MAX_XML_NAMES = 20_000  # 一個部件中不同的元素與屬性名稱數；Office 的格式全部加起來約幾千個
MAX_XML_NAMESPACES = 1000  # 同時有效的命名空間數
MAX_XML_TAG = 4 * MIB  # 單一標籤（含屬性）的長度；VML 圖形會把資料放在屬性裡
MAX_PROPERTIES = 4 * MIB  # OLE 摘要資訊的資料流（可能含縮圖）
DC = "{http://purl.org/dc/elements/1.1/}"
EP = "{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}"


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


class XmlTarget(Protocol):
    def start(self, tag: str) -> None: ...

    def end(self, tag: str) -> None: ...

    def data(self, text: str) -> None: ...


class XmlParser:
    """把 OOXML 的元素與文字交給 target。tag 只有列在 tags 中的才有值，其他元素是空字串。

    不用 ElementTree：它會替每個名稱保留展開後的「{命名空間}名稱」，而命名空間的長度由檔案決定，
    幾 KB 的檔案就能用掉幾十 GB。這裡讓 expat 保留原本的前綴，只替要用的元素查命名空間。"""

    def __init__(self, target: XmlTarget, tags: Iterable[str]) -> None:
        self._target = target
        self._tags = {tuple(t[1:].split("}")): t for t in tags}  # {(命名空間, 名稱): tag}
        self._locals = {local for _, local in self._tags}
        self._scopes: list[dict[str, str]] = [{}]  # 每一層元素的 {前綴: 命名空間}
        self._names: dict[str, str] = {}
        self._fed = 0
        self._expat = p = expat.ParserCreate(intern=self._names)
        p.buffer_text = True
        p.StartDoctypeDeclHandler = self._doctype
        p.StartElementHandler = self._start
        p.EndElementHandler = self._end
        p.CharacterDataHandler = target.data

    def feed(self, data: bytes) -> None:
        self._expat.Parse(data, False)
        self._fed += len(data)
        if len(self._names) > MAX_XML_NAMES:
            raise ValueError("XML 的名稱過多")
        if self._fed - self._expat.CurrentByteIndex > MAX_XML_TAG:  # 還沒結束的標籤會一直留在記憶體
            raise ValueError("XML 的標籤過長")

    def close(self) -> None:
        self._expat.Parse(b"", True)

    def _doctype(self, *_: object) -> None:
        # OOXML 不允許 DTD，而 DTD 的 entity 可以讓幾 KB 的 XML 展開成上百 MB
        raise ValueError("Office 文件的 XML 不應有 DOCTYPE")

    def _tag(self, name: str, scope: dict[str, str]) -> str:
        prefix, _, local = name.rpartition(":")
        return self._tags.get((scope.get(prefix, ""), local), "") if local in self._locals else ""

    def _start(self, name: str, attrs: dict[str, str]) -> None:
        scope = self._scopes[-1]
        declared = {k[6:]: v for k, v in attrs.items() if k == "xmlns" or k.startswith("xmlns:")}
        if declared:
            scope = scope | declared
            if len(scope) > MAX_XML_NAMESPACES:
                raise ValueError("XML 的命名空間過多")
        self._scopes.append(scope)
        if len(self._scopes) > MAX_XML_DEPTH:
            raise ValueError("XML 巢狀層數過多")
        self._target.start(self._tag(name, scope))

    def _end(self, name: str) -> None:
        self._target.end(self._tag(name, self._scopes.pop()))


class _Fields:
    """XmlParser 的 target：根元素底下第一層的文字，同名的只取第一個。"""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.depth = 0
        self.tag = ""

    def start(self, tag: str) -> None:
        self.depth += 1
        self.tag = tag if self.depth == 2 and tag not in self.values else ""
        if self.tag:
            self.values[tag] = ""

    def end(self, tag: str) -> None:
        self.depth -= 1
        self.tag = ""

    def data(self, text: str) -> None:
        if self.tag:
            self.values[self.tag] += text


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


def _read_part(z: zipfile.ZipFile, name: str, *tags: str) -> list[str | None]:
    """讀取一個小的 XML 部件中的幾個欄位；沒有這個部件或解壓後超過 MAX_XML 時都是 None。"""
    f = open_part(z, name)
    if f is None:
        return [None] * len(tags)
    with f:
        raw = f.read(MAX_XML + 1)
    if len(raw) > MAX_XML:
        return [None] * len(tags)
    fields = _Fields()
    parser = XmlParser(fields, tags)
    parser.feed(raw)
    parser.close()
    return [fields.values.get(t, "").strip() or None for t in tags]


def _ooxml(reader: BoundedReader) -> dict:
    with open_zip(reader) as z:
        title, author = _read_part(z, "docProps/core.xml", f"{DC}title", f"{DC}creator")
        pages, slides = _read_part(z, "docProps/app.xml", f"{EP}Pages", f"{EP}Slides")
    return {
        "format": "ooxml",
        "title": title,
        "author": author,
        "pages": _count(pages),
        "slides": _count(slides),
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

    def loadfat(self, header):  # noqa: ANN001, ANN201
        # olefile 接受標頭宣告的任何大小；sector 只有幾 bytes 時，同一個檔案要走訪的次數會多上百倍
        if self.sector_size not in (512, 4096) or self.mini_sector_size != 64:
            raise ValueError("OLE 的 sector 大小不正確")
        super().loadfat(header)

    def _open(self, start, size=olefile.olefile.UNKNOWN_SIZE, force_FAT=False):  # noqa: ANN001, ANN201, N803
        # 資料流的長度由檔案宣告，olefile 會照著一個一個 sector 讀；檔案沒有的 sector 不必走訪（FAT 已依檔案大小截短）
        if (force_FAT or size >= self.minisectorcutoff) and size != olefile.olefile.UNKNOWN_SIZE:
            size = min(size, len(self.fat) * self.sector_size)
            force_FAT = True
        return super()._open(start, size, force_FAT)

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
