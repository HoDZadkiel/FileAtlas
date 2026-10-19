"""Extractor 註冊表：內建 plugin + entry point 群組 "fileatlas.extractors"。

順序有意義：mime 必須最先（後面的 applies() 依賴 mime），hash 其次。
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict
from importlib.metadata import entry_points

from fileatlas.extractors.base import ExtractOptions, Extractor
from fileatlas.extractors.plugins import (
    content,
    hashing,
    image,
    mime,
    office,
    pdf,
    text,
)

ENTRY_POINT_GROUP = "fileatlas.extractors"
log = logging.getLogger(__name__)


def builtin_extractors() -> list[Extractor]:
    return [mime.MimeExtractor(), hashing.HashExtractor(), text.TextExtractor(),
            image.ImageExtractor(), pdf.PdfExtractor(), office.OfficeExtractor(), content.ContentExtractor()]


def load_extractors() -> list[Extractor]:
    exts = builtin_extractors()
    names = {e.name for e in exts}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            obj = ep.load()
            obj = obj() if isinstance(obj, type) else obj
        except Exception:  # noqa: BLE001
            log.exception("載入 extractor plugin %s 失敗，略過", ep.name)
            continue
        if not isinstance(obj, Extractor) or obj.name in names:
            log.warning("extractor plugin %s 不符合介面或名稱重複，略過", ep.name)
            continue
        exts.append(obj)
        names.add(obj.name)
    return exts


def active_extractors(extractors: list[Extractor], opts: ExtractOptions) -> list[Extractor]:
    """去掉需要某個選項、但該選項未開啟的 extractor（例如 content 需要 content_index）。"""
    return [e for e in extractors if not getattr(e, "option", None) or getattr(opts, e.option, False)]


def signature(extractors: list[Extractor], opts: ExtractOptions) -> str:
    """extractor 名稱與版本 + 選項的簽章；任何一項改變都會讓既有檔案重新擷取。"""
    payload = json.dumps(
        {"x": sorted(f"{e.name}:{e.version}" for e in extractors), "o": asdict(opts)}, sort_keys=True
    )
    return hashlib.sha1(payload.encode()).hexdigest()[:32]
