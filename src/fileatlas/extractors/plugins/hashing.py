"""內容 hash：預設 xxh3-128；大檔只取頭 / 中 / 尾三段（標 hash_partial，重複檔判定時信心較低）。

xxh3 速度快，但不是密碼學雜湊：一般檔案不會剛好相同，刻意製作的檔案則可能內容不同而 hash 相同。
需要防範這種情況時，target 開啟 hash_sha256 並比對 SHA-256。
"""

from __future__ import annotations

import hashlib

import xxhash

from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader

CHUNK = 1 * MIB


def content_hash(reader: BoundedReader, size: int, opts: ExtractOptions, partial: bool | None = None,
                 sha256: bool = False, chunk: int | None = None) -> tuple[str, str | None, bool]:
    """回傳 (xxh3-128, sha256 或 None, 是否為部分 hash)。partial 為 None 時依大小與門檻決定；
    chunk 是部分 hash 每段的大小，為 None 時依目前的設定。
    Executor 與 purge 重新驗證時也用這個函式，確保與掃描時的算法一致。"""
    xx = xxhash.xxh3_128()
    if partial if partial is not None else size > opts.partial_hash_threshold:
        # 頭 / 中 / 尾各一段，再混入檔案大小，避免同樣開頭結尾但長度不同的檔案相撞
        n = chunk or opts.partial_hash_chunk
        for offset in (0, max(0, size // 2 - n // 2), max(0, size - n)):
            reader.seek(offset)
            xx.update(reader.read(n))
        xx.update(size.to_bytes(8, "little"))
        return xx.hexdigest(), None, True
    sha = hashlib.sha256() if sha256 else None
    while data := reader.read(CHUNK):
        xx.update(data)
        if sha is not None:
            sha.update(data)
    return xx.hexdigest(), sha.hexdigest() if sha is not None else None, False


class HashExtractor:
    name = "hash"
    version = 1
    max_read = None  # 完整 hash 需要讀完整個檔案

    def applies(self, meta: FileMeta) -> bool:
        return True

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        xx, sha, partial = content_hash(reader, meta.size, opts, sha256=opts.hash_sha256)
        return ExtractResult(
            data={"algo": "xxh3_128", "partial": partial},
            fields={"hash_xx": xx, "hash_sha256": sha, "hash_partial": partial,
                    "hash_chunk": opts.partial_hash_chunk if partial else None},
        )
