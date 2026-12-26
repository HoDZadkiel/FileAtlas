"""臨時模式（D37）：一段時間沒有通過驗證的 REST／MCP 呼叫就結束服務。

有工作在進行或等著處理（排隊中／執行中的掃描、已核准或執行中的 Plan）時不算閒置，
等它們處理完才重新計時。agent 自己啟動的 stdio MCP 是另一個行程，它的呼叫從 audit_log 得知，同樣算活動（D52）。
只開 api／mcp 的行程沒有 worker，只看呼叫（watch_work=False）。
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.store.models import AuditLog, Plan, ScanRun, utcnow

log = logging.getLogger("fileatlas.idle")

BUSY_SCANS = ("queued", "running")
BUSY_PLANS = ("approved", "executing")


def has_work(s: Session) -> bool:
    scans = s.scalar(select(func.count()).select_from(ScanRun).where(ScanRun.status.in_(BUSY_SCANS)))
    plans = s.scalar(select(func.count()).select_from(Plan).where(Plan.status.in_(BUSY_PLANS)))
    return bool(scans or plans)


def stdio_idle_seconds(s: Session, within: float) -> float | None:
    """距離最近一次通過驗證的 stdio MCP 呼叫幾秒；within 秒內沒有就回傳 None。"""
    now = utcnow()
    ts = s.scalar(select(func.max(AuditLog.ts)).where(
        AuditLog.ts >= now - timedelta(seconds=within), AuditLog.interface == "mcp-stdio",
        AuditLog.api_key_id.is_not(None), AuditLog.status != "unauthorized"))
    if ts is None:
        return None
    return max((now - (ts if ts.tzinfo else ts.replace(tzinfo=UTC))).total_seconds(), 0.0)


class IdleWatcher:
    def __init__(self, sf: sessionmaker[Session], idle_minutes: float, on_idle: Callable[[], None],
                 watch_work: bool = True, check_seconds: float | None = None,
                 waiting: Callable[[], bool] = lambda: False,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._sf = sf
        self._limit = idle_minutes * 60
        self._on_idle = on_idle
        self._watch_work = watch_work
        self._waiting = waiting  # 正在等使用者回答（計畫確認視窗開著，D54）
        self._check = check_seconds or min(15.0, max(self._limit / 4, 0.5))
        self._clock = clock
        self._last = clock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def touch(self) -> None:
        """有一次通過驗證的呼叫。"""
        self._last = self._clock()

    def check(self) -> bool:
        """到了閒置時限就呼叫 on_idle 並回傳 True。"""
        if self._waiting():
            self.touch()
            return False
        if self._watch_work:
            try:
                with self._sf() as s:
                    busy = has_work(s)
                    stdio = stdio_idle_seconds(s, self._limit)
                if stdio is not None:
                    self._last = max(self._last, self._clock() - stdio)
            except Exception:  # noqa: BLE001 — 資料庫暫時連不上時不要結束，下次再看
                log.exception("檢查是否有工作進行中失敗")
                busy = True
            if busy:
                self.touch()
                return False
        if self._clock() - self._last < self._limit:
            return False
        log.info("臨時模式：%s 分鐘沒有 agent 呼叫，結束服務", f"{self._limit / 60:g}")
        self._on_idle()
        return True

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="fileatlas-idle", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self._check):
            if self.check():
                return
