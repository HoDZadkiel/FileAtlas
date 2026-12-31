"""Extractor plugin 介面。

第三方 plugin 以 entry point 群組 "fileatlas.extractors" 註冊一個實作本 Protocol 的物件即可。
規則：
- 只能透過傳入的 BoundedReader 讀檔，不得自行開檔或寫入任何檔案
- extract() 拋出的例外會被記錄成該 extractor 的錯誤，不影響其他 extractor 與整體掃描
- 只有 ENTRY_FIELDS 內的欄位會寫回 entries，其餘一律放 data（存進 features）
- 內文純文字放 text（存進 entry_text，只供索引使用，任何 API / MCP 都不回傳）
- 有 option 屬性的 extractor 只在 ExtractOptions 該欄位為真時啟用（例如 content 需要 content_index）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from fileatlas.config import TargetConfig
from fileatlas.extractors.reader import BoundedReader

MIB = 1024 * 1024

# extractor 可寫回 entries 的欄位白名單
ENTRY_FIELDS = frozenset({"mime", "hash_xx", "hash_sha256", "hash_partial", "hash_chunk"})


@dataclass(frozen=True, slots=True)
class FileMeta:
    rel_path: str
    name: str
    ext: str
    size: int
    mime: str | None = None  # 由前面的 mime extractor 填入
    mime_from_content: bool = False  # mime 是否由 magic bytes 判定（而非副檔名）

    def matches(self, mime_ok: bool, ext_ok: bool) -> bool:
        """以內容為準：mime 由內容判定時只看 mime；判斷不出內容時，mime 或副檔名任一符合即可。"""
        return mime_ok if self.mime_from_content else (mime_ok or ext_ok)


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    hash_sha256: bool = False
    partial_hash_threshold: int = 256 * MIB
    partial_hash_chunk: int = 4 * MIB
    text_snippet: bool = False
    text_snippet_chars: int = 200
    content_index: bool = False

    @classmethod
    def from_target(cls, t: TargetConfig) -> ExtractOptions:
        return cls(
            hash_sha256=t.hash_sha256,
            partial_hash_threshold=t.partial_hash_threshold_mib * MIB,
            partial_hash_chunk=t.partial_hash_chunk_mib * MIB,
            text_snippet=t.text_snippet,
            text_snippet_chars=t.text_snippet_chars,
            content_index=t.content_index,
        )


@dataclass(slots=True)
class ExtractResult:
    data: dict | None = None
    fields: dict = field(default_factory=dict)
    text: str | None = None


@runtime_checkable
class Extractor(Protocol):
    name: str
    version: int
    max_read: int | None  # None = 允許讀完整個檔案（hash 用）

    def applies(self, meta: FileMeta) -> bool: ...

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult: ...
