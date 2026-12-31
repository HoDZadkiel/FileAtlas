"""索引新不新（D62）：查詢結果是什麼時候的資料、有沒有錯過預定的更新。

只讀資料庫，不碰檔案系統，也不會觸發掃描。基準是這個 target 最近一次走完的掃描；過期與否看該 target 自己的 cron，
不另設時數：每週掃描的資料夾放三天不算過期，每小時掃描的放三小時就算。
沒有警告只表示「掃描照預定進行」，掃描之後才改的檔案仍然看不到，所以文字不能寫「索引是最新的」。

警告只含時間、代碼與固定文字：不放備註、錯誤訊息、路徑或數量，masked 與 clear 的內容完全相同（D46）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import lru_cache

from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from fileatlas.services.shaping import dt_to_iso
from fileatlas.store.models import CONTENT_PENDING, Entry, ScanError, ScanRun
from fileatlas.surveyor.lease import scan_interrupted

GRACE = timedelta(hours=1)  # 掃描本身要時間，剛到排程時間不算過期
COMPLETED = ("succeeded", "suspicious")  # 走完整棵樹的掃描；suspicious 只是刪除還沒套用
# 資料夾讀不到、底下沒有更新的錯誤種類。extractor、content_changed 是檔案內容的問題，清單仍是新的
UNREAD = ("permission", "io", "network", "too_long", "encoding")


@dataclass(frozen=True, slots=True)
class IndexState:
    as_of: datetime | None  # 基準掃描開始的時間：開始之後的變更可能沒看到
    codes: tuple[str, ...] = ()

    def plus(self, code: str) -> IndexState:
        return replace(self, codes=(*self.codes, code))


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


@lru_cache(maxsize=256)
def _trigger(cron: str) -> CronTrigger:
    # 和 worker 的排程用同一個套件：APScheduler 的數字星期 0 是星期一，換別的套件會差一天
    return CronTrigger.from_crontab(cron)


def next_due(cron: str, after: datetime) -> datetime | None:
    """after 之後的下一次排程；cron 無效時回傳 None。"""
    try:
        return _trigger(cron).get_next_fire_time(None, after)
    except ValueError:
        return None


def is_overdue(cron: str, finished: datetime, now: datetime, grace: timedelta = GRACE) -> bool:
    """從掃描結束的時間起算：02:50 開始、03:20 結束的掃描，會讓 03:00 的排程併入這一次。"""
    due = next_due(cron, finished)
    return due is not None and now > due + grace


def baseline(s: Session, target_id: int) -> ScanRun | None:
    """最近一次走完的掃描。依開始時間排序：延後執行的全量掃描 id 較小，實際上卻比較晚跑。"""
    return s.scalar(select(ScanRun).where(
        ScanRun.target_id == target_id, ScanRun.scope.is_(None), ScanRun.status.in_(COMPLETED),
        ScanRun.started_at.is_not(None)).order_by(ScanRun.started_at.desc(), ScanRun.id.desc()).limit(1))


def assess(s: Session, target_id: int, cron: str, now: datetime, worker_alive: Callable[[], bool],
           path: str | None = None) -> IndexState:
    """path：查詢的資料夾（索引中的路徑）。給了就另外看它或它的上層在基準掃描中有沒有讀到。
    worker_alive 只在需要時呼叫：服務沒有執行時，排隊中的掃描不會有人處理。"""
    base = baseline(s, target_id)
    since = _aware(base.started_at) if base else None
    running = failed = False
    for r in s.execute(select(ScanRun.holder, ScanRun.heartbeat_at, ScanRun.started_at, ScanRun.status).where(
            ScanRun.target_id == target_id, ScanRun.scope.is_(None), ScanRun.status.in_(("running", "failed")),
            *([ScanRun.started_at > base.started_at] if base else []))):
        if r.status == "running" and not scan_interrupted(r.holder, r.heartbeat_at, r.started_at, now):
            running = True
        else:
            failed = True
    codes: list[str] = []
    if base is None:
        codes += ["scan_failed"] if failed and not running else []
        codes.append("first_scan_running" if running else "never_scanned")
        return IndexState(None, tuple(codes))
    if failed:
        codes.append("scan_failed")
    elif not running and is_overdue(cron, _aware(base.finished_at) or since, now):
        queued = s.scalar(select(ScanRun.id).where(
            ScanRun.target_id == target_id, ScanRun.status == "queued").limit(1))
        if queued is None or not worker_alive():
            codes.append("overdue")
    if base.status == "suspicious":
        codes.append("deletions_pending")
    if running:
        codes.append("scan_running")
    if path is not None and _unread(s, base.id, path):
        codes.append("path_unread")
    return IndexState(since, tuple(codes))


def _unread(s: Session, run_id: int, path: str) -> bool:
    """只看這個資料夾與它的每一層上層。看整個 target 的話，一個長期沒有權限的子資料夾會讓每次查詢都有警告。"""
    parts = path.split("/") if path else []
    chain = ["", *("/".join(parts[:i]) for i in range(1, len(parts) + 1))]
    return s.scalar(select(ScanError.id).where(
        ScanError.run_id == run_id, ScanError.error_type.in_(UNREAD), ScanError.rel_path.in_(chain)).limit(1)) is not None


def pending_content(target_id: int, *conds: ColumnElement[bool]) -> ColumnElement[bool]:
    """還沒讀內容的檔案：只列清單的掃描看到新增或變更，留到之後才讀（D63）。"""
    cond = (Entry.target_id == target_id) & (Entry.extract_sig == CONTENT_PENDING)
    for c in conds:
        cond = cond & c
    return cond


def count_pending(s: Session, target_id: int, *conds: ColumnElement[bool]) -> int:
    return s.scalar(select(func.count()).select_from(Entry).where(pending_content(target_id, *conds))) or 0


# ---- 給 agent 的文字 --------------------------------------------------------

_TEXT = {
    "never_scanned": "這個資料夾還沒有掃描過，查不到不代表沒有檔案。",
    "first_scan_running": "這個資料夾正在第一次掃描，結果還不完整，查不到不代表沒有檔案。",
    "scan_failed": "最近一次掃描失敗，結果是 {as_of} 的資料；之後新增、修改或刪除的檔案不在結果裡。",
    "overdue": "索引是 {as_of} 的資料，已錯過預定的更新；之後新增、修改或刪除的檔案不在結果裡。",
    "deletions_pending": "上次掃描發現大量檔案不見，等使用者確認；結果可能包含已經刪除的檔案。",
    "scan_running": "正在掃描，結果可能同時有新舊資料。",
    "path_unread": "上次掃描讀不到這個位置，這裡的資料沒有更新。",
    "content_pending": "有檔案還沒讀內容，重複檔、內文搜尋與 hash 的結果可能不完整。",
}
_FAILED_FIRST = "這個資料夾的掃描失敗，還沒有完整的資料，查不到不代表沒有檔案。"
_RESCAN = ("never_scanned", "scan_failed", "overdue")


def warning(state: IndexState, can_trigger_scan: bool) -> str | None:
    if not state.codes:
        return None
    as_of = dt_to_iso(state.as_of)
    parts = []
    for code in state.codes:
        if code == "scan_failed" and as_of is None:
            parts.append(_FAILED_FIRST)
        elif not (code == "never_scanned" and "scan_failed" in state.codes):
            parts.append(_TEXT[code].format(as_of=as_of))
    parts.append("回答時請先說明這件事" + ("與資料時間。" if as_of else "。"))
    if any(c in _RESCAN for c in state.codes):
        parts.append('可以先用 trigger_scan（mode="list"，只列清單）更新後再查。' if can_trigger_scan
                     else "要更新的話，請使用者在 FileAtlas 設定按「立即掃描」。")
    if "content_pending" in state.codes:
        parts.append('現在就需要的話，用 trigger_scan（mode="incremental"）讀取內容後再查。' if can_trigger_scan
                     else "之後會自動讀取。")
    return "".join(parts)


def view(state: IndexState, can_trigger_scan: bool, text: bool = True) -> dict:
    """放進查詢結果的 index。text=False 給網頁：網頁依 codes 以使用者的語言顯示。"""
    out: dict = {"as_of": dt_to_iso(state.as_of)}
    if state.codes:
        out["codes"] = list(state.codes)
        if text:
            out["warning"] = warning(state, can_trigger_scan)
    return out
