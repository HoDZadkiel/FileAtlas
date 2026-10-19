"""BoundedReader：交給 extractor 的唯一讀檔管道，限制單一 extractor 可讀取的總位元組數。

extractor 不得自行開檔；檔案由 pipeline 以唯讀方式開啟後包成本類別傳入。
"""

from __future__ import annotations

import io
from typing import BinaryIO


class ReadLimitExceeded(Exception):
    """extractor 讀取量超過上限。"""


class BoundedReader(io.RawIOBase):
    def __init__(self, f: BinaryIO, size: int, limit: int) -> None:
        super().__init__()
        self._f = f
        self.size = size
        self._limit = limit
        self.bytes_read = 0
        f.seek(0)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        return self._f.seek(offset, whence)

    def tell(self) -> int:
        return self._f.tell()

    def readinto(self, b) -> int:  # noqa: ANN001
        want = len(b)
        allowed = self._limit - self.bytes_read
        if want and allowed <= 0:
            # 剛好讀到上限時，若已到檔尾就正常回傳 EOF，不算超過
            if not self._f.read(1):
                return 0
            self._f.seek(-1, io.SEEK_CUR)
            raise ReadLimitExceeded(f"讀取量超過上限 {self._limit} bytes")
        n = self._f.readinto(memoryview(b)[: min(want, allowed)])
        self.bytes_read += n or 0
        return n or 0

    def close(self) -> None:
        # 底層檔案由 pipeline 管理，這裡不關閉
        pass
