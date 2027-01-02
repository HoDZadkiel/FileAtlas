"""計畫確認視窗（D54）：agent 提出需要核准的 Plan 後跳出視窗，由使用者按「同意執行」或「拒絕」。

- 端點只掛在確認視窗自己的本機管理端點（launcher.run_approvals）；設定 App、REST、MCP、`/ui` 都沒有核准功能
- 含永久移除（D42）的 Plan 不能在這裡核准，只能在 CLI 輸入確認字串
- ApprovalPrompter 在 serve 內執行，發現還沒問過的待核准 Plan 就開視窗。使用者直接關掉視窗時 Plan 維持待核准，
  不會一直重跳；下次啟動服務或有新的 Plan 時會再列出，也可以用 CLI 處理。連續好幾次關掉視窗而沒有決定任何 Plan
  時，隔一段時間才會再為新的 Plan 開視窗：agent 不停提出計畫，也不能一直打斷使用者
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Collection
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.app.control import ControlError
from fileatlas.i18n import Message
from fileatlas.platform.service import background_command
from fileatlas.services import freshness, plan_admin
from fileatlas.services.shaping import dt_to_iso, visible
from fileatlas.store.models import Entry, Plan, PlanOp, ScanTarget, utcnow
from fileatlas.store.targets import target_config
from fileatlas.surveyor.lease import worker_running

log = logging.getLogger("fileatlas.approvals")

POLL_SECONDS = 3.0  # 要比視窗更新清單的間隔（2 秒）長，見 ApprovalPrompter.check
DISMISS_FREE = 3  # 連續第幾次沒有決定就關掉視窗開始延後，之後每次加倍
DISMISS_SECONDS, DISMISS_MAX_SECONDS = 60.0, 3600.0


def pending_ids(s: Session) -> list[int]:
    return list(s.scalars(select(Plan.id).where(Plan.status == "pending_approval").order_by(Plan.id)))


def list_pending(s: Session) -> dict:
    rows = s.execute(select(Plan.id, Plan.title, ScanTarget.name).join(ScanTarget)
                     .where(Plan.status == "pending_approval").order_by(Plan.id)).all()
    return {"items": [{"id": i, "title": visible(title, prose=True), "target": name} for i, title, name in rows]}


def _get(s: Session, plan_id: int) -> tuple[Plan, ScanTarget, list[PlanOp]]:
    try:
        return plan_admin.get_plan(s, plan_id)
    except plan_admin.PlanStateError as exc:
        raise ControlError(Message("server.plan_not_found", id=plan_id)) from exc


def _lines(text: str) -> str:
    """保留換行，但連續的空行只留一行：不能用空行把核准畫面的其他內容推走。"""
    lines = "\n".join(visible(line, prose=True) if line.strip() else "" for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", lines).strip()


def plan_detail(s: Session, plan_id: int, skip: Collection[int] = ()) -> dict:
    """以真實路徑顯示（只給這台電腦的使用者看）；核准後也用它查詢執行結果。
    skip：使用者在畫面上取消的步驟（D64）。數量、警告與問題只算還會執行的步驟，畫面不自己推算。"""
    plan, target, ops = _get(s, plan_id)
    entries = {e.id: e for e in s.scalars(select(Entry).join(PlanOp, PlanOp.entry_id == Entry.id)
                                          .where(PlanOp.plan_id == plan_id))}
    pending = plan.status == "pending_approval"
    # 資料夾內不在索引中的檔案會一起移走，但不在 files 的數量內；unindexed_complete=False 表示沒有數完，至少這麼多
    kept, blocked = plan_admin.without(target, ops, skip) if pending else (
        [o for o in ops if o.status != "cancelled"], {})
    locked, whole = plan_admin.locked_steps(s, target, ops) if pending else (set(), False)
    problems = plan_admin.check_preconditions(s, target, kept) if pending else []
    if problem := plan_admin.locked_problem(locked, {*skip, *blocked}):
        problems.insert(0, problem)
    unindexed, complete = plan_admin.unindexed_files(s, target, kept) if pending else (0, True)
    links = plan_admin.link_targets(s, target, ops) if pending else {}
    removal, permanent = plan_admin.removal_summary(s, kept), plan_admin.permanent_summary(s, kept)

    alive = worker_running(s)
    # 清單是掃描當時的檔案：之後新增的不會列在計畫裡，核准前要知道
    index = freshness.view(freshness.assess(s, target.id, target.cron, utcnow(), lambda: alive), False, text=False) \
        if pending else None

    def shown(text: str | None) -> str | None:
        return None if text is None else visible(text)

    def source(o: PlanOp) -> str | None:
        return shown(f"{o.src_rel_path} ⇢ {links[o.seq]}" if o.seq in links else o.src_rel_path)

    def size(o: PlanOp) -> int | None:
        e = entries.get(o.entry_id)
        now = None if e is None else e.subtree_size if e.kind == "dir" else e.size
        return o.expect_size if now is None else now  # 執行後索引已沒有這個檔案

    return {
        "id": plan.id, "title": visible(plan.title, prose=True),
        "rationale": _lines(plan.rationale or "") or None, "status": plan.status, "notes": _lines(plan.notes or "") or None,
        "caller": plan.caller, "created": dt_to_iso(plan.created_at), "target": target.name, "root": target.root_path,
        "removal": {"files": removal.files, "bytes": removal.bytes,
                    "unindexed": unindexed, "unindexed_complete": complete},
        "folder_removal": any(o.op == "remove" and not o.permanent and o.entry_id in entries
                              and entries[o.entry_id].kind == "dir" for o in kept),
        "permanent_files": permanent.files, "permanent": any(o.permanent for o in ops),
        "problems": [visible(p) for p in problems], "whole": whole,  # whole：取消部分步驟也不能核准，只能拒絕
        "service_running": alive, "index": index, "skip": sorted(skip),
        "ops": [{"seq": o.seq, "op": o.op, "source": source(o),
                 "dest": shown(o.dst_rel_path) if o.op != "remove" else None,
                 "size": size(o), "permanent": bool(o.permanent), "replace": o.replace_entry_id is not None,
                 "blocked_by": blocked.get(o.seq),  # 因為這一步被取消，所以也做不了
                 "locked": o.seq in locked,  # 單獨取消會透露真實名稱
                 "status": o.status, "error": o.error and visible(o.error, prose=True)} for o in ops],
    }


def approve(s: Session, plan_id: int, files: int, skip: Collection[int] = ()) -> dict:
    """files：畫面上顯示的移入隔離區檔案數。與現在的數量不同（資料夾內容變了）就不能核准，要重新看過。
    skip：畫面上沒有勾選的步驟（D64）。"""
    _, target, ops = _get(s, plan_id)
    if any(o.permanent for o in ops):
        raise ControlError(Message("server.plan_permanent_cli", command=f"fileatlas plan approve {plan_id}"))
    ops, _ = plan_admin.without(target, ops, skip)
    if plan_admin.removal_summary(s, ops).files != files:
        raise ControlError(Message("server.plan_changed"))
    cfg = target_config(target)
    try:  # 視窗列出數量並由使用者按下按鈕，取代在 CLI 輸入 REMOVE <數量>（D27）
        plan_admin.approve(s, plan_id, plan_admin.required_phrase(s, ops, cfg), cfg, skip)
    except plan_admin.PlanStateError as exc:
        raise ControlError(str(exc)) from exc
    return {"ok": True}


def reject(s: Session, plan_id: int) -> dict:
    plan, _, _ = _get(s, plan_id)
    if plan.status != "pending_approval":  # 已在別處核准：不能從還沒更新的畫面取消
        raise ControlError(Message("server.plan_decided"))
    try:
        plan_admin.reject(s, plan_id)
    except plan_admin.PlanStateError as exc:  # 檢查之後才在別處核准
        raise ControlError(str(exc)) from exc
    return {"ok": True}


class ApprovalPrompter:
    """在 serve 內定期檢查，有還沒問過的待核准 Plan 就開確認視窗（另一個行程，同時只有一個）。"""

    def __init__(self, sf: sessionmaker[Session], config: Path,
                 popen: Callable[..., subprocess.Popen] = subprocess.Popen,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._sf, self._config, self._popen, self._clock = sf, config, popen, clock
        self._child: subprocess.Popen | None = None
        self._asked: set[int] = set()
        self._listed: set[int] = set()  # 上次檢查時視窗開著、已在待核准清單中的 Plan
        self._shown: set[int] = set()  # 開視窗時待核准的 Plan
        self._dismissed = 0  # 連續幾次沒有決定任何 Plan 就關掉視窗
        self._quiet_until = 0.0
        self._stop = threading.Event()

    def is_open(self) -> bool:
        return self._child is not None and self._child.poll() is None

    def check(self) -> None:
        with self._sf() as s:
            pending = set(pending_ids(s))
        if self.is_open():
            # 視窗自己會列出新的 Plan。隔一次檢查才算問過：剛好在關閉視窗時提出的 Plan 才不會漏掉
            self._asked |= self._listed
            self._listed = pending
            return
        if self._child is not None:
            if self._child.returncode:
                log.warning("計畫確認視窗異常結束（代碼 %s）；請改用 fileatlas plan approve 核准", self._child.returncode)
            self._child, self._listed = None, set()
            self._dismissed = self._dismissed + 1 if self._shown <= pending else 0
            if self._dismissed >= DISMISS_FREE:
                self._quiet_until = self._clock() + min(
                    DISMISS_SECONDS * 2 ** min(self._dismissed - DISMISS_FREE, 10), DISMISS_MAX_SECONDS)
        if self._shown - pending:  # 關掉視窗後用 CLI 決定了：恢復立即詢問
            self._dismissed, self._quiet_until = 0, 0.0
        if pending - self._asked and self._clock() >= self._quiet_until:
            self._asked |= pending
            self._shown = pending
            self._open()

    def _open(self) -> None:
        cmd = background_command(self._config, "app", "--approvals")
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        try:
            self._child = self._popen(cmd.argv(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, **flags)
        except OSError as exc:
            log.warning("無法開啟計畫確認視窗：%s；請改用 fileatlas plan approve 核准", exc)

    def start(self) -> None:
        threading.Thread(target=self._loop, name="fileatlas-approvals", daemon=True).start()

    def _loop(self) -> None:
        while not self._stop.wait(POLL_SECONDS):
            try:
                self.check()
            except Exception:  # noqa: BLE001 — 資料庫暫時無法使用：下次再試
                log.exception("檢查待核准的 Plan 失敗")

    def stop(self) -> None:
        """服務結束：視窗一起關閉，核准了也沒有服務可以執行。"""
        self._stop.set()
        if self.is_open():
            self._child.terminate()  # type: ignore[union-attr]
