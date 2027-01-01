"""BoundedReader：交給 extractor 的唯一讀檔管道，限制單一 extractor 可讀取的總位元組數。

extractor 不得自行開檔；檔案由 pipeline 以唯讀方式開啟後包成本類別傳入。
"""

from __future__ import annotations

import io
import threading
import time
from collections.abc import Callable
from typing import BinaryIO


CHECK_READ = 1024 * 1024  # 一次要讀這麼多以上，才核對檔案剩下多少
CHECK_EVERY = 1024  # 每讀這麼多 bytes 呼叫一次 check；有些函式庫一次只讀一個 byte，不能每次都呼叫


class ReadLimitExceeded(Exception):
    """extractor 讀取量超過上限。"""


class Throttle:
    """多個擷取執行緒共用的讀取速度上限（D35）。每讀 n bytes 就把下一次可讀的時間往後排 n/rate 秒，
    呼叫端睡到輪到自己為止；鎖只保護排程，睡眠在鎖外。"""

    def __init__(self, bytes_per_s: float) -> None:
        self._rate = bytes_per_s
        self._lock = threading.Lock()
        self._next = time.monotonic()

    def consume(self, n: int) -> None:
        if n <= 0:
            return
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + n / self._rate
        if start > now:
            time.sleep(start - now)


BUSY_BYTES_PER_S = 5 * 1024 * 1024  # 有人在用電腦（或無法判斷）時的讀取速度


class BackgroundThrottle(Throttle):
    """有人在用（或無法判斷）時限速，閒置時用 idle_rate（None = 不限）。讀到一半有人回來也會跟著降速。"""

    def __init__(self, idle: Callable[[], bool | None], idle_rate: float | None, busy_rate: float = BUSY_BYTES_PER_S) -> None:
        super().__init__(busy_rate)
        self._idle, self._idle_rate = idle, idle_rate
        self._busy_rate = min(busy_rate, idle_rate) if idle_rate else busy_rate

    def consume(self, n: int) -> None:
        rate = self._idle_rate if self._idle() is True else self._busy_rate
        if rate is None:
            return
        self._rate = rate
        super().consume(n)


class BoundedReader(io.RawIOBase):
    def __init__(self, f: BinaryIO, size: int, limit: int, throttle: Throttle | None = None) -> None:
        super().__init__()
        self._f = f
        self.size = size
        self.limit = limit
        self._throttle = throttle
        self.bytes_read = 0
        self.check: Callable[[], None] | None = None  # extractor 可設定：讀取期間定期呼叫，拋出例外即停止
        self._next_check = 0
        f.seek(0)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        return self._f.seek(offset, whence)

    def tell(self) -> int:
        return self._f.tell()

    def read(self, n: int | None = -1) -> bytes:
        # RawIOBase.read(n) 會先配置 n bytes；n 常是檔案內容宣告的長度，不能大於檔案剩下的部分
        if n is not None and n > CHECK_READ:
            n = max(1, min(n, self.size - self.tell()))
        return super().read(n)

    def readinto(self, b) -> int:  # noqa: ANN001
        if self.check is not None and self.bytes_read >= self._next_check:
            self._next_check = self.bytes_read + CHECK_EVERY
            self.check()
        want = len(b)
        allowed = self.limit - self.bytes_read
        if want and allowed <= 0:
            # 剛好讀到上限時，若已到檔尾就正常回傳 EOF，不算超過
            if not self._f.read(1):
                return 0
            self._f.seek(-1, io.SEEK_CUR)
            raise ReadLimitExceeded(f"讀取量超過上限 {self.limit} bytes")
        n = self._f.readinto(memoryview(b)[: min(want, allowed)])
        self.bytes_read += n or 0
        if self._throttle is not None:
            self._throttle.consume(n or 0)
        return n or 0

    def close(self) -> None:
        # 底層檔案由 pipeline 管理，這裡不關閉
        pass
