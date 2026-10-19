"""圖片：解析度、格式、EXIF 拍攝時間。只讀檔頭與 EXIF，不解碼像素。"""

from __future__ import annotations

from PIL import Image

from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader

IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff", "webp"}
# Pillow 讀不了的圖片格式（SVG 是向量文字檔；HEIC / HEIF 需要額外 plugin）：不送進來，避免每個檔案都記錯誤
UNSUPPORTED_MIMES = {"image/svg+xml", "image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"}
EXIF_IFD = 0x8769
DATETIME_ORIGINAL = 36867
DATETIME = 306


def _iso(exif_dt: object) -> str | None:
    # EXIF 格式為 "YYYY:MM:DD HH:MM:SS"，沒有時區資訊
    if not isinstance(exif_dt, str) or len(exif_dt) < 19:
        return None
    d, t = exif_dt[:10], exif_dt[11:19]
    return f"{d.replace(':', '-')}T{t}"


class ImageExtractor:
    name = "image"
    version = 1
    max_read = 64 * MIB

    def applies(self, meta: FileMeta) -> bool:
        mime = meta.mime or ""
        return meta.matches(mime.startswith("image/") and mime not in UNSUPPORTED_MIMES, meta.ext in IMAGE_EXTS)

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        with Image.open(reader) as im:
            width, height = im.size
            exif = im.getexif()
            taken = exif.get_ifd(EXIF_IFD).get(DATETIME_ORIGINAL) or exif.get(DATETIME)
            return ExtractResult(
                data={"width": width, "height": height, "format": im.format, "exif_datetime": _iso(taken)}
            )
