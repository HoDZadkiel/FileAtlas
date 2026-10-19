"""內容 hash：預設 xxh3-128；大檔只取頭 / 中 / 尾三段（標 hash_partial，重複檔判定時信心較低）。"""

from __future__ import annotations

import hashlib

import xxhash

from fileatlas.extractors.base import MIB, ExtractOptions, ExtractResult, FileMeta
from fileatlas.extractors.reader import BoundedReader

CHUNK = 1 * MIB


class HashExtractor:
    name = "hash"
    version = 1
    max_read = None  # 完整 hash 需要讀完整個檔案

    def applies(self, meta: FileMeta) -> bool:
        return True

    def extract(self, reader: BoundedReader, meta: FileMeta, opts: ExtractOptions) -> ExtractResult:
        xx = xxhash.xxh3_128()
        if meta.size > opts.partial_hash_threshold:
            # 頭 / 中 / 尾各一段，再混入檔案大小，避免同樣開頭結尾但長度不同的檔案相撞
            n = opts.partial_hash_chunk
            for offset in (0, max(0, meta.size // 2 - n // 2), max(0, meta.size - n)):
                reader.seek(offset)
                xx.update(reader.read(n))
            xx.update(meta.size.to_bytes(8, "little"))
            return ExtractResult(
                data={"algo": "xxh3_128", "partial": True},
                fields={"hash_xx": xx.hexdigest(), "hash_sha256": None, "hash_partial": True},
            )
        sha = hashlib.sha256() if opts.hash_sha256 else None
        while chunk := reader.read(CHUNK):
            xx.update(chunk)
            if sha is not None:
                sha.update(chunk)
        return ExtractResult(
            data={"algo": "xxh3_128", "partial": False},
            fields={
                "hash_xx": xx.hexdigest(),
                "hash_sha256": sha.hexdigest() if sha is not None else None,
                "hash_partial": False,
            },
        )
