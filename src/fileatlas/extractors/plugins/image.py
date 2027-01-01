"""圖片：解析度、格式、EXIF 拍攝時間。只讀檔頭與 EXIF，不解碼像素。"""

from __future__ import annotations

import io
import re
import struct
from datetime import datetime
from typing import IO

from PIL import Image

from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader

IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff", "webp"}
# Pillow 讀不了的圖片格式（SVG 是向量文字檔；HEIC / HEIF 需要額外 plugin）：不送進來，避免每個檔案都記錯誤
UNSUPPORTED_MIMES = {"image/svg+xml", "image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"}
# 只啟用會被判定成圖片的格式；其餘（影片、科學資料、OLE 等）的解析器不必接觸不可信的檔案。TIFF 與 ICO 自行讀檔頭
FORMATS = ("JPEG", "PNG", "GIF", "BMP", "WEBP", "PSD", "JPEG2000", "DIB", "CUR", "ICNS", "DDS", "PCX", "DCX", "PPM",
           "SGI", "SUN", "QOI", "FITS", "WMF", "XBM", "XPM", "EPS", "TGA", "AVIF")
EXIF_IFD = 0x8769
DATETIME_ORIGINAL = 36867
DATETIME = 306
WIDTH, HEIGHT, ORIENTATION = 256, 257, 274
TIFF_PREFIXES = (b"MM\x00\x2a", b"II\x2a\x00", b"MM\x2a\x00", b"II\x00\x2a", b"MM\x00\x2b", b"II\x2b\x00")
ICO_PREFIX = b"\x00\x00\x01\x00"
EXIF_PREFIX = b"Exif\x00\x00"
PNG_PREFIX = b"\x89PNG\r\n\x1a\n"
MAX_PNG_CHUNKS = 100_000
MAX_EXIF = 1 * MIB  # JPEG 的 EXIF 最多 64 KiB；PNG 的區塊長度由檔案宣告
EXIF_DATE = re.compile(rb"(\d{4})[:/-](\d\d)[:/-](\d\d)[ T](\d\d):(\d\d):(\d\d)")  # 沒有時區資訊


def _iso(raw: bytes | None) -> str | None:
    """只接受真正的日期：masked 模式也會回傳這個值，不能讓檔案裡的任意文字混進來。"""
    m = EXIF_DATE.match(raw or b"")
    try:
        return datetime(*map(int, m.groups())).isoformat() if m else None
    except ValueError:  # 例如相機沒設時間的 0000:00:00
        return None


class _Tiff:
    """TIFF（EXIF 也是這個格式）中少數幾個標籤的值。不用 Pillow：它會把所有標籤的內容都讀進記憶體，
    而檔案可以宣告上千萬個值。"""

    def __init__(self, f: IO[bytes]) -> None:
        self.f = f
        f.seek(0)
        head = f.read(16)
        if not head.startswith(TIFF_PREFIXES):
            raise ValueError("不是 TIFF")
        self.order = "<" if head[:2] == b"II" else ">"
        self.big = head[2] == 43  # BigTIFF
        self.main = self._ifd(self._unpack("Q", head[8:16]) if self.big else self._unpack("I", head[4:8]))

    def _unpack(self, fmt: str, raw: bytes) -> int:
        return struct.unpack_from(self.order + fmt, raw)[0]

    def _ifd(self, at: int) -> dict[int, tuple[int, int, bytes]]:
        """{標籤: (型別, 個數, 值或值的位置)}；標籤數最多 65,535。"""
        self.f.seek(at)
        n = min(self._unpack("Q", self.f.read(8)), 0xFFFF) if self.big else self._unpack("H", self.f.read(2))
        row = struct.Struct(self.order + ("HHQ8s" if self.big else "HHL4s"))
        raw = self.f.read(n * row.size)
        out: dict[int, tuple[int, int, bytes]] = {}
        for tag, *rest in row.iter_unpack(raw[: len(raw) // row.size * row.size]):
            out.setdefault(tag, tuple(rest))
        return out

    def number(self, tag: int) -> int | None:
        typ, count, raw = self.main.get(tag, (0, 0, b""))
        fmt = {3: "H", 4: "I", 13: "I", 16: "Q"}.get(typ)
        return self._unpack(fmt, raw) if fmt and count == 1 and struct.calcsize(fmt) <= len(raw) else None

    def _date(self, ifd: dict[int, tuple[int, int, bytes]], tag: int) -> str | None:
        typ, count, raw = ifd.get(tag, (0, 0, b""))
        if typ != 2 or count < 19:
            return None
        self.f.seek(self._unpack("Q" if self.big else "I", raw))
        return _iso(self.f.read(19))

    def taken(self) -> str | None:
        """拍攝時間；沒有時用檔案修改時間的標籤。"""
        at = self.number(EXIF_IFD)
        return (self._date(self._ifd(at), DATETIME_ORIGINAL) if at else None) or self._date(self.main, DATETIME)


def _exif_date(raw: bytes) -> str | None:
    raw, at = raw[:MAX_EXIF], 0
    while raw.startswith(EXIF_PREFIX, at):  # 有些工具會重複寫；最後才切一次，不要每次都複製剩下的內容
        at += len(EXIF_PREFIX)
    try:
        return _Tiff(io.BytesIO(raw[at:])).taken()
    except (ValueError, struct.error, OverflowError):
        return None  # EXIF 壞掉不影響解析度


def _png_exif(reader: BoundedReader) -> bytes:
    """eXIf 可以放在影像資料之後；Pillow 要解碼整張圖才看得到，這裡只跳著讀每個區塊的開頭。"""
    at = len(PNG_PREFIX)
    for _ in range(MAX_PNG_CHUNKS):
        reader.seek(at)
        head = reader.read(8)
        if len(head) < 8:
            break
        size, kind = struct.unpack(">I4s", head)
        if kind == b"eXIf":
            return reader.read(min(size, MAX_EXIF))
        if kind == b"IEND":
            break
        at += size + 12
    return b""


def _legacy_png_exif(profile: str | None) -> bytes:
    """ImageMagick 等工具的舊寫法：前三行是名稱與長度，之後是十六進位。"""
    try:
        return bytes.fromhex("".join((profile or "").split("\n")[3:]))
    except ValueError:
        return b""


def _tiff(reader: BoundedReader) -> dict:
    t = _Tiff(reader)
    width, height = t.number(WIDTH), t.number(HEIGHT)
    if not width or not height:
        raise ValueError("TIFF 沒有有效的寬與高")
    if t.number(ORIENTATION) in (5, 6, 7, 8):
        width, height = height, width
    try:
        taken = t.taken()
    except (ValueError, struct.error, OverflowError):
        taken = None
    return {"width": width, "height": height, "format": "TIFF", "exif_datetime": taken}


def _ico(reader: BoundedReader) -> dict:
    """最大的一張圖示。Pillow 開啟 ICO 時會直接解碼像素，所以自己讀檔頭。"""
    reader.seek(4)
    n = struct.unpack("<H", reader.read(2))[0]
    entries = [(w or 256, h or 256, at) for w, h, at in struct.iter_unpack("<BB10xI", reader.read(n * 16))]
    if not entries:
        raise ValueError("ICO 沒有圖示")
    width, height, at = max(entries, key=lambda e: e[0] * e[1])
    reader.seek(at)
    head = reader.read(24)
    if len(head) < 24:
        raise ValueError("ICO 不完整")
    if head.startswith(PNG_PREFIX):
        width, height = struct.unpack(">II", head[16:24])
    return {"width": width, "height": height, "format": "ICO", "exif_datetime": None}


class ImageExtractor:
    name = "image"
    version = 2  # 2：EXIF 日期必須是真正的日期；TIFF 與 ICO 自行讀檔頭
    max_read = 64 * MIB

    def applies(self, meta: FileMeta) -> bool:
        mime = meta.mime or ""
        return meta.matches(mime.startswith("image/") and mime not in UNSUPPORTED_MIMES, meta.ext in IMAGE_EXTS)

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        head = reader.read(16)
        if head.startswith(TIFF_PREFIXES):
            return ExtractResult(data=_tiff(reader))
        if head.startswith(ICO_PREFIX):
            return ExtractResult(data=_ico(reader))
        with Image.open(reader, formats=FORMATS) as im:
            width, height = im.size
            exif = im.info.get("exif") or b""
            if not exif and im.format == "PNG":
                exif = _legacy_png_exif(im.info.get("Raw profile type exif")) or _png_exif(reader)
            return ExtractResult(
                data={"width": width, "height": height, "format": im.format, "exif_datetime": _exif_date(exif)}
            )
