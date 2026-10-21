"""有新工作時通知 worker（PostgreSQL 的 LISTEN/NOTIFY）。SQLite 沒有對應機制，worker 只靠輪詢。

送出端：排入掃描、核准 Plan 時呼叫 notify_work()，NOTIFY 隨 commit 送出（rollback 就不會送）。
接收端：worker 的 WorkListener 以獨立連線 LISTEN，收到就立即執行 tick；斷線時自動重連，
期間漏掉的通知由原本的輪詢補上，所以通知只是加速，不影響正確性。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

CHANNEL = "fileatlas_work"
log = logging.getLogger("fileatlas.notify")


def is_postgres(engine: Engine) -> bool:
    return engine.dialect.name == "postgresql"


def notify_work(s: Session) -> None:
    if is_postgres(s.get_bind()):
        s.execute(text(f"NOTIFY {CHANNEL}"))


class WorkListener(threading.Thread):
    def __init__(self, engine: Engine, on_notify: Callable[[], None]) -> None:
        super().__init__(name="fileatlas-listen", daemon=True)
        # 獨立的 psycopg 連線（不佔用連線池）；URL 去掉 SQLAlchemy 的 driver 標記就是 libpq 的連線字串
        self._conninfo = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
        self._on_notify = on_notify
        self._stop = threading.Event()
        self.listening = threading.Event()  # 測試用：LISTEN 已生效

    def run(self) -> None:
        import psycopg

        backoff = 1.0
        while not self._stop.is_set():
            try:
                with psycopg.connect(self._conninfo, autocommit=True) as conn:
                    conn.execute(f"LISTEN {CHANNEL}")
                    self.listening.set()
                    backoff = 1.0
                    while not self._stop.is_set():
                        for _ in conn.notifies(timeout=1.0):
                            self._on_notify()
            except Exception as exc:  # noqa: BLE001 — 斷線等：稍後重連，期間靠輪詢
                self.listening.clear()
                if self._stop.is_set():
                    return
                log.warning("LISTEN 連線中斷，%.0f 秒後重連：%s", backoff, exc)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 60)

    def stop(self) -> None:
        self._stop.set()
