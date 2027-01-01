"""Executor：執行已核准的 Plan，並直接更新索引。

每個操作：標為 running 並 commit → Validator 以檔案系統實況重新檢查（含 hash）→ 執行 →
立即更新索引並標為 done（Journal）。遇到第一個失敗就停止；已完成的部分保留紀錄，可用 undo 逆序還原。
行程在 running 期間中斷時，recover() 依檔案系統判斷那一步是否完成（D26）。

索引是直接改寫，而不是事後重新掃描：Executor 確切知道每個項目從哪裡到哪裡，
所以搬移沿用原 entry id、整棵子樹改路徑，歷史記為 moved（move_method=executor、plan_id）。
"""

from __future__ import annotations

import logging
import os
import stat as st_mod
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import LEGACY_QUARANTINE_DIRS, QUARANTINE_DIR, Settings
from fileatlas.executor import fsops
from fileatlas.executor.paths import (
    FolderItem,
    folder_items,
    is_within,
    item_mismatch,
    items_digest,
    mount_mismatch,
    own_path_conflict,
    own_paths,
    real_path,
    same_content,
    sensitive_on_disk,
    walk,
)
from fileatlas.executor.seal import (
    affordable,
    compare_folder,
    file_seal,
    folder_seal,
    is_placeholder,
    link_seal,
    same_inode,
)
from fileatlas.extractors.base import ExtractOptions
from fileatlas.extractors.plugins.hashing import content_hash
from fileatlas.extractors.reader import BoundedReader, ReadLimitExceeded
from fileatlas.perms import Perms
from fileatlas.platform.fs import (
    clamp_ns,
    classify_os_error,
    disk_total_bytes,
    is_network_path,
    open_readonly,
)
from fileatlas.platform.names import normalize_name, restore_name, split_ext, storable
from fileatlas.services.auth import key_perms
from fileatlas.services.plan_admin import replace_allowed
from fileatlas.services.scope import Scope, resolve_paths
from fileatlas.services.shaping import visible
from fileatlas.store.audit import record_blocked, record_op
from fileatlas.store.models import (
    ApiKey,
    Entry,
    EntryHistory,
    Plan,
    PlanOp,
    QuarantineItem,
    ScanRun,
    ScanTarget,
    utcnow,
)
from fileatlas.surveyor.lease import RENEW_SECONDS, new_holder_id, release_interrupted_scans
from fileatlas.surveyor.queue import lock_target
from fileatlas.surveyor.rules import Rules
from fileatlas.store.paths import under
from fileatlas.store.targets import ROOT_MOVED, asks_before_run, root_moved, target_config
from fileatlas.store.tree import sensitive_inside, tree_digest, tree_matches
from fileatlas.surveyor.runner import DEFAULT_MAX_DEPTH, MAX_PATH_BYTES, delete_subtrees, recompute_aggregates
from fileatlas.surveyor.tags import recompute_rule_tags

log = logging.getLogger(__name__)

# 執行中的 Plan 超過這段時間沒有心跳，才視為行程已中斷。心跳由背景執行緒更新（_Hold），一步做多久都不會過期
STALE_EXECUTION = timedelta(minutes=10)
HEARTBEAT_SECONDS = RENEW_SECONDS


class ExecutorError(Exception):
    """整份 Plan 無法開始執行。"""


class OpFailed(Exception):
    """單一操作驗證或執行失敗。訊息會回傳給提出 Plan 的 agent，只能提到 Plan 指名的項目；
    資料夾底下是哪一個項目有問題（可能被排除或還不在索引中）寫在 detail，只給使用者看。"""

    def __init__(self, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail


class Unverified(OpFailed):
    """無法確認要還原的項目仍是當初的那一個，或內容後來有改變：由使用者在 CLI 確認後才還原。"""

    def __init__(self, message: str, detail: str | None = None) -> None:
        super().__init__(f"{message}。請先自行檢查內容，確認沒有問題後，再加上 --accept-unverified 還原", detail)


class DeleteFailed(OpFailed):
    """永久移除已移入隔離區但刪不掉：這一步算失敗，但隔離紀錄與索引的變更要保留（檔案已不在原位）。"""


class _HoldLost(Exception):
    """這份 Plan 已被別的行程判定中斷並接手：不能再動檔案，也不能改寫它的紀錄。"""


class _Hold:
    """這個行程對一份 executing Plan 的持有權（plans.holder）。期間由背景執行緒更新心跳：一步可能要比對很大的檔案，
    只在步驟之間更新會被誤判為中斷。電腦睡眠等原因仍可能讓心跳過期而被接手，所以動檔案與寫入結果之前都要確認。"""

    def __init__(self, sf: sessionmaker[Session], plan_id: int, holder: str) -> None:
        self._sf, self._plan_id, self._holder = sf, plan_id, holder
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="fileatlas-plan-beat", daemon=True)

    def beat(self, s: Session) -> None:
        """在 s 的交易內確認仍持有並更新心跳（不 commit）：和同一個交易的其他寫入一起生效。"""
        res = s.execute(update(Plan).where(Plan.id == self._plan_id, Plan.status == "executing", Plan.holder == self._holder)
                        .values(heartbeat_at=utcnow()).execution_options(synchronize_session=False))
        if res.rowcount != 1:
            raise _HoldLost

    def check(self) -> None:
        """動檔案之前確認仍持有；成功後的 STALE_EXECUTION 內不會被接手。"""
        with self._sf() as s:
            self.beat(s)
            s.commit()

    def _loop(self) -> None:
        while not self._stop.wait(HEARTBEAT_SECONDS):
            try:
                self.check()
            except _HoldLost:
                return
            except Exception:  # noqa: BLE001 — 資料庫暫時忙碌：下次再試
                log.debug("plan %s 的心跳更新失敗", self._plan_id, exc_info=True)

    def __enter__(self) -> _Hold:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join()


def _is_network(exc: Exception) -> bool:
    return isinstance(exc, OSError) and classify_os_error(exc) == "network"


_OS_REASONS = {"network": "網路中斷或逾時", "permission": "沒有權限，或檔案正在使用中", "vanished": "項目已不存在",
               "too_long": "路徑超過系統上限", "io": "讀寫錯誤"}


def _os_reason(exc: Exception) -> str:
    """系統錯誤的訊息含路徑，可能是被排除的項目：agent 看得到的地方只寫原因。"""
    return _OS_REASONS[classify_os_error(exc)] if isinstance(exc, OSError) else str(exc)


def _error_text(exc: Exception) -> str:
    """寫進 Plan 的錯誤說明，agent 看得到。非預期的例外（例如資料庫錯誤）訊息可能很長、含 SQL 與參數，
    只寫類型，詳情在紀錄檔。"""
    if isinstance(exc, OSError):
        return f"檔案系統錯誤：{_os_reason(exc)}"
    if isinstance(exc, (ExecutorError, OpFailed, fsops.FsOpError, KeyError)):
        return storable(str(exc))
    log.error("Plan 執行時發生非預期的錯誤", exc_info=exc)
    return f"非預期的錯誤（{type(exc).__name__}），詳見 FileAtlas 的紀錄檔"


def _tell_user(plan: Plan, exc: Exception, op: PlanOp | None = None) -> None:
    """不能寫進 op.error 的細節：記在紀錄檔與 plan.notes（只有 CLI 與計畫確認視窗會顯示）。"""
    detail = str(exc) if isinstance(exc, OSError) else getattr(exc, "detail", None)
    if detail:
        detail = storable(f"#{op.seq} {detail}" if op is not None else detail)
        log.warning("plan %s：%r", plan.id, detail, extra={"plan_id": plan.id})
        plan.notes = (plan.notes or "") + f"｜{detail}"


def _parent(rel: str) -> str:
    return rel.rpartition("/")[0]


def _aware(dt):  # noqa: ANN001, ANN202 — SQLite 讀回的時間沒有時區
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def _subtree(s: Session, target_id: int, rel: str) -> list[Entry]:
    return list(s.scalars(select(Entry).where(
        Entry.target_id == target_id,
        (Entry.rel_path == rel) | under(Entry.rel_path, rel),
    )))


class Executor:
    def __init__(self, sf: sessionmaker[Session], settings: Settings) -> None:
        self._sf = sf
        self._settings = settings

    # ---- 鎖 -----------------------------------------------------------

    def _acquire(self, s: Session, plan_id: int, from_statuses: tuple[str, ...]) -> Plan:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise ExecutorError(f"找不到 plan {plan_id}")
        release_interrupted_scans(s, plan.target_id)
        lock_target(s, plan.target_id)  # 到 commit 之前，同一個 target 不能有別的 Plan 或掃描也通過下面的檢查
        s.refresh(plan)
        if plan.status not in from_statuses:
            raise ExecutorError(f"plan {plan_id} 狀態為 {plan.status}，不能執行此動作")
        running = s.scalar(select(ScanRun.id).where(ScanRun.target_id == plan.target_id, ScanRun.status == "running"))
        if running is not None:
            raise ExecutorError(f"target 正在掃描（run {running}），請稍後再試")
        other = s.scalar(select(Plan.id).where(Plan.target_id == plan.target_id, Plan.status == "executing"))
        if other is not None:
            raise ExecutorError(f"plan {other} 正在執行")
        # 以條件更新取得鎖：同時有兩個 worker 時只有一個會成功
        # 心跳一併寫入：recover() 只處理心跳過期的 executing（execute 與 undo 都適用）
        res = s.execute(update(Plan).where(Plan.id == plan_id, Plan.status == plan.status)
                        .values(status="executing", heartbeat_at=utcnow(), holder=new_holder_id()))
        if res.rowcount != 1:
            raise ExecutorError(f"plan {plan_id} 已被其他 worker 取走")
        s.commit()
        s.refresh(plan)
        return plan

    # ---- 執行 ---------------------------------------------------------

    def execute(self, plan_id: int) -> str:
        """執行已核准的 Plan，回傳最終狀態。任何錯誤都只影響這份 Plan：標為失敗並釋放 target，不留在 executing。"""
        with self._sf() as s:
            plan = self._acquire(s, plan_id, ("approved",))
            with _Hold(self._sf, plan_id, plan.holder) as hold:
                try:
                    return self._guarded(s, plan_id, hold, lambda: self._execute(s, plan, hold))
                except _HoldLost as exc:
                    raise self._taken_over(s, plan_id) from exc

    def _guarded[T](self, s: Session, plan_id: int, hold: _Hold, work: Callable[[], T]) -> T | str:
        """執行 work；失敗時釋放這份 Plan，不讓它留在 executing、佔住 target。已被接手時引發 _HoldLost。"""
        try:
            return work()
        except (_HoldLost, ExecutorError):
            raise
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            hold.check()
            return self._abandon(s, plan_id, exc)

    @staticmethod
    def _taken_over(s: Session, plan_id: int) -> ExecutorError:
        s.rollback()
        log.error("plan %s 已被判定中斷並由其他行程接手，停止處理", plan_id, extra={"plan_id": plan_id})
        return ExecutorError(f"plan {plan_id} 太久沒有回應，已由其他行程判定為中斷並接手，這裡已停止處理；"
                             f"結果請看 fileatlas plan show {plan_id}")

    def _execute(self, s: Session, plan: Plan, hold: _Hold) -> str:
        plan_id = plan.id
        target = s.get(ScanTarget, plan.target_id)
        ops = list(s.scalars(select(PlanOp).where(PlanOp.plan_id == plan.id, PlanOp.status != "cancelled")
                             .order_by(PlanOp.seq)))
        try:
            ctx = _Context(s, self._settings, target, plan, hold)
            self._check_mode(ctx, ops)
            ctx.check_mounts()
            ctx.check_items(ops)
            ask = self._needs_approval(ctx, ops)
        except Exception as exc:  # noqa: BLE001 — 還沒動任何檔案，整份 Plan 以 failed 結束
            s.rollback()
            error = _error_text(exc)
            hold.beat(s)
            plan.status, plan.notes = "failed", f"未執行：{error}"
            _tell_user(plan, exc)
            record_blocked(s, plan, error)
            s.commit()
            return plan.status
        if ask is not None:
            hold.beat(s)
            plan.status, plan.holder, plan.heartbeat_at = "pending_approval", None, None
            plan.notes = f"這份計畫提出時不需要核准，現在需要：{ask}"
            record_blocked(s, plan, "需要使用者核准，尚未執行")
            s.commit()
            return plan.status
        ctx.limit_links()
        done = 0
        for op in ops:
            if op.status != "pending":
                continue
            op_id = op.id
            hold.beat(s)
            op.status = "running"
            s.commit()  # 先記下「正在做這一步」，中斷後 recover() 才知道要檢查哪一步
            try:
                ctx.apply(op)
                hold.beat(s)
                op.status, op.error, op.executed_at = "done", None, utcnow()
                record_op(s, plan, op, "execute", "ok", None)
                s.commit()  # Journal：每完成一步立即寫入，行程中斷也知道做到哪裡
                done += 1
            except _HoldLost:
                raise  # 接手的行程已依檔案系統判斷過這一步，不能再放回原位
            except Exception as exc:  # noqa: BLE001 — 含索引更新失敗：檔案要放回原位，不能只有一邊改了
                if not isinstance(exc, DeleteFailed):
                    s.rollback()
                if _is_network(exc):
                    return self._suspend(s, plan_id, s.get(PlanOp, op_id), exc, "執行", hold)
                error = _error_text(exc) + ("" if isinstance(exc, DeleteFailed) else ctx.put_back())
                hold.beat(s)
                op, plan = s.get(PlanOp, op_id), s.get(Plan, plan_id)
                op.status, op.error = "failed", error
                _tell_user(plan, exc, op)
                record_op(s, plan, op, "execute", "error", error)
                s.commit()
                break
        self._refresh_index(s, plan_id, ctx)
        plan = s.get(Plan, plan_id)
        failed = any(o.status == "failed" for o in s.scalars(select(PlanOp).where(PlanOp.plan_id == plan_id)))
        hold.beat(s)
        plan.status = "succeeded" if not failed else ("partially_done" if done else "failed")
        plan.executed_at = utcnow()
        s.commit()
        return plan.status

    @staticmethod
    def _refresh_index(s: Session, plan_id: int, ctx: _Context) -> None:
        """重算資料夾統計與依路徑的標籤（搬移或改名可能改變）。各步驟已經寫入；這裡失敗不影響執行結果。"""
        try:
            recompute_aggregates(s, ctx.target.id)
            recompute_rule_tags(s, ctx.target.id, ctx.cfg)
            s.commit()
        except Exception:  # noqa: BLE001
            s.rollback()
            log.exception("plan %s：更新資料夾統計失敗", plan_id, extra={"plan_id": plan_id})
            plan = s.get(Plan, plan_id)
            plan.notes = (plan.notes or "") + "｜資料夾統計更新失敗，下次掃描時會更新"
            s.commit()

    def _abandon(self, s: Session, plan_id: int, exc: Exception) -> str:
        """無法繼續處理的 Plan：正在做的那一步標為需要人工確認，依已完成的步驟決定狀態並釋放 target。"""
        s.rollback()
        note = f"需要人工確認：{_error_text(exc)}"
        for op in s.scalars(select(PlanOp).where(PlanOp.plan_id == plan_id, PlanOp.status == "running")):
            # executed_at 已有值表示正在還原（D26）：仍視為執行後的狀態
            op.status, op.error = "failed" if op.executed_at is None else "done", note
        plan = s.get(Plan, plan_id)
        s.flush()
        self._settle(s, plan)
        plan.notes = (plan.notes or "") + f"｜{note}"
        _tell_user(plan, exc)
        s.commit()
        return plan.status

    @staticmethod
    def _suspend(s: Session, plan_id: int, op: PlanOp, exc: OSError, action: str, hold: _Hold) -> str:
        """執行或 undo 中共享斷線（M12）：不把這一步當一般失敗、也不繼續下一步。這一步維持 running、Plan 維持
        executing，心跳清空讓下一次 recover() 立即處理；recover 會先確認掛載已恢復，再依 D26 以實況判斷。"""
        hold.beat(s)
        op.error = f"共享斷線，已停止{action}，待掛載恢復後復原"
        plan = s.get(Plan, plan_id)
        plan.heartbeat_at = plan.holder = None  # 沒有持有者：背景執行緒不會再把心跳寫回來
        plan.notes = (plan.notes or "") + f"｜{action}中斷線，待復原"
        _tell_user(plan, exc, op)
        s.commit()
        return plan.status

    def _check_mode(self, ctx: _Context, ops: list[PlanOp]) -> None:
        # 核准後 target 的上限可能被調低：以「提交時的權限」與「目前的 target 上限」逐項取較嚴格者
        if not ctx.cfg.enabled:
            raise ExecutorError("target 已停用")
        perms = Perms(ctx.plan.rename_at_submit, ctx.plan.remove_at_submit).cap(ctx.cfg.max_perms)
        if perms.suggest_only:
            raise ExecutorError(f"目前的權限為 {perms.describe()}，Executor 不能執行（只能匯出腳本）")
        disallowed = {o.op for o in ops if not perms.allows(o.op)}
        if any(o.replace_entry_id for o in ops) and not perms.allows("remove"):
            disallowed.add("replace")
        if any(o.permanent for o in ops) and perms.remove != "permanent":
            disallowed.add("permanent remove")  # 核准後 target 關掉永久移除（D42）
        if disallowed:
            raise ExecutorError(f"目前的權限（{perms.describe()}）不允許：{', '.join(sorted(disallowed))}")

    @staticmethod
    def _needs_approval(ctx: _Context, ops: list[PlanOp]) -> str | None:
        """提出時設定為不詢問、所以沒有人看過的 Plan：執行前以現在的設定與 key 的狀態重新確認，
        不再符合時回傳原因，退回待核准。使用者核准過的 Plan 不受影響（核准的是使用者，不是 key）。"""
        s, plan, target = ctx.s, ctx.plan, ctx.target
        if plan.decided_at is not None:
            return None
        removes = any(o.op == "remove" or o.replace_entry_id is not None for o in ops)
        if asks_before_run(target) and (removes or not ctx.cfg.auto_approve_organize):
            return "執行前先詢問的設定已開啟"
        key = s.get(ApiKey, plan.api_key_id) if plan.api_key_id is not None else None
        if key is None or key.revoked_at is not None or key.disabled_at is not None:
            return "提出計畫的 API key 已停用或撤銷"
        if key.allowed_targets and target.name not in key.allowed_targets:
            return "提出計畫的 API key 已不能存取這個資料夾"
        perms, scope = key_perms(key), ctx.key_scope()
        if perms.suggest_only or not all(perms.allows(o.op) for o in ops) or removes and not perms.allows("remove"):
            return "提出計畫的 API key 已沒有這些操作的權限"
        if scope is not None and not all(scope.contains(rel) for o in ops for rel in (o.src_rel_path, o.dst_rel_path) if rel):
            return "計畫的範圍已超出 API key 的目錄白名單"
        # 移除上限在提出時只計算索引中的檔案，核准畫面會另外告訴使用者還有多少不在索引中；沒有人看過時就要先問
        for o in ops:
            if o.op == "remove" and o.kind == "dir" and o.status == "pending" and ctx.has_unindexed(o):
                return "要移除的資料夾裡有不在索引中的檔案，或有讀不到的部分"
        return None

    # ---- undo ---------------------------------------------------------

    def undo(self, plan_id: int, op_seq: int | None = None, accept_unverified: bool = False) -> str:
        """逆序還原已完成的操作；指定 op_seq 時只還原那一步（D29）。
        mkdir 建立的資料夾不會被刪除（undo 不刪除任何東西）。
        accept_unverified：使用者已自行確認，無法比對或執行後改過的項目也還原（在隔離區被改過的仍然拒絕）。"""
        from fileatlas.surveyor.runner import ScanRunner

        with self._sf() as s:
            self._precheck_mounts(s, plan_id)
            plan = self._acquire(s, plan_id, ("succeeded", "partially_done", "failed"))
            target = s.get(ScanTarget, plan.target_id)
            with _Hold(self._sf, plan_id, plan.holder) as hold:
                try:  # ExecutorError：沒有可還原的操作，狀態已經重算
                    result = self._guarded(s, plan_id, hold, lambda: self._undo(s, plan, op_seq, hold, accept_unverified))
                except _HoldLost as exc:
                    raise self._taken_over(s, plan_id) from exc
            if isinstance(result, str):  # _abandon
                return result
            status, restored_any = result
            # 從隔離區還原的項目在移入時已自索引移除，重新掃描一次讓它們回到索引
            rescan = restored_any and s.scalar(select(ScanTarget.enabled).where(ScanTarget.id == target.id))
            if restored_any and not rescan:  # 停用的 target 不能掃描；檔案已經還原，不算失敗
                plan = s.get(Plan, plan_id)
                plan.notes = (plan.notes or "") + "｜target 已停用，還原的項目在重新啟用並掃描後才會回到索引"
                s.commit()
        if rescan:
            ScanRunner(self._sf, self._settings).run(target.name, trigger="executor")
        return status

    def _undo(self, s: Session, plan: Plan, op_seq: int | None, hold: _Hold,
              accept_unverified: bool) -> tuple[str, bool]:
        restored_any, plan_id = False, plan.id
        target = s.get(ScanTarget, plan.target_id)
        ctx = _Context(s, self._settings, target, plan, hold)
        ctx.accept_unverified = accept_unverified
        q = select(PlanOp).where(PlanOp.plan_id == plan.id, PlanOp.status == "done")
        if op_seq is not None:
            q = q.where(PlanOp.seq == op_seq)
        ops = list(s.scalars(q.order_by(PlanOp.seq.desc())))
        # 檔案已經不存在的步驟：永久移除（D42），或隔離項目已清除
        gone = {o.id for o in ops if o.permanent or o.op == "remove" and ctx.purged(o)}
        if op_seq is not None and (not ops or ops[0].op == "mkdir" or ops[0].id in gone):
            hold.beat(s)  # 確認仍持有，和下面重算的狀態一次寫入：分兩次寫，會蓋掉中間取得這份 Plan 的行程
            self._settle(s, plan)
            raise ExecutorError(f"plan {plan_id} 沒有已完成、可還原的第 {op_seq} 步")
        if not ops:
            hold.beat(s)  # 同上；什麼都沒執行過，不標成 undone
            self._settle(s, plan)
            raise ExecutorError(f"plan {plan_id} 沒有已完成的操作，不需要還原")
        if gone and all(o.id in gone or o.op == "mkdir" for o in ops):
            hold.beat(s)  # 同上；不標成 undone，免得以為檔案回來了（D42）
            self._settle(s, plan)
            raise ExecutorError(f"plan {plan_id} 的檔案已永久刪除，沒有可還原的操作")
        failed = False
        for op in ops:
            hold.beat(s)
            if op.op == "mkdir":
                op.status, op.error = "skipped", "undo 不刪除資料夾；若不需要請自行移除"
                s.commit()
                continue
            if op.id in gone:
                op.status, op.error = "skipped", ("永久移除無法還原（D42）" if op.permanent
                                                  else "隔離項目已清除（quarantine purge），無法還原")
                s.commit()
                continue
            if at := ctx.restored_at(op):  # 使用者已用 quarantine restore 個別還原：這一步等於已經還原
                op.status, op.error, op.undone_at = "undone", None, at
                s.commit()
                continue
            if ctx.purged(op):  # 被取代的舊檔已清除：搬回新檔會讓目的地變空，維持原狀，但不擋住更早的步驟
                error = "被取代的舊檔已從隔離區清除（quarantine purge），無法還原；這一步維持執行後的狀態"
                op.error = f"undo 失敗：{error}"
                record_op(s, plan, op, "undo", "error", error)
                s.commit()
                failed = True
                continue
            # 先記下「正在還原這一步」：running 且 executed_at 已有值，recover() 依此判斷是還原中斷（D26）
            op_id = op.id
            op.status = "running"
            s.commit()
            try:
                restored = ctx.revert(op)
                hold.beat(s)
                op.status, op.error, op.undone_at = "undone", None, utcnow()
                record_op(s, plan, op, "undo", "ok", None)
                s.commit()
                restored_any |= restored
            except _HoldLost:
                raise
            except Exception as exc:  # noqa: BLE001 — 同 execute：索引更新失敗時檔案要回到執行後的位置
                s.rollback()
                if _is_network(exc):
                    return self._suspend(s, plan_id, s.get(PlanOp, op_id), exc, "還原", hold), restored_any
                error = _error_text(exc) + ctx.put_back()
                hold.beat(s)
                op, plan = s.get(PlanOp, op_id), s.get(Plan, plan_id)
                op.status, op.error = "done", f"undo 失敗：{error}"
                _tell_user(plan, exc, op)
                record_op(s, plan, op, "undo", "error", error)
                s.commit()
                failed = True
                break
        self._refresh_index(s, plan_id, ctx)
        plan = s.get(Plan, plan_id)
        hold.beat(s)
        if op_seq is not None:
            self._settle(s, plan)
            plan.notes = (plan.notes or "") + (f"｜第 {op_seq} 步 undo 失敗" if failed else f"｜已 undo 第 {op_seq} 步")
        else:
            plan.status = "partially_done" if failed else "undone"
            plan.notes = (plan.notes or "") + (
                "｜undo 中途失敗" if failed else
                "｜已 undo，但永久刪除的部分無法還原" if gone else "｜已 undo")
        s.commit()
        return plan.status, restored_any

    def _precheck_mounts(self, s: Session, plan_id: int) -> None:
        """取得鎖之前確認掛載一致，失敗時 Plan 維持原狀態。"""
        plan = s.get(Plan, plan_id)
        if plan is not None:
            _Context(s, self._settings, s.get(ScanTarget, plan.target_id), plan).check_mounts()

    @staticmethod
    def _settle(s: Session, plan: Plan) -> None:
        """依各操作的狀態重算 Plan 狀態（單步 undo 與中斷復原之後）。"""
        statuses = {o.status for o in s.scalars(select(PlanOp).where(PlanOp.plan_id == plan.id))} - {"cancelled"}
        if "done" in statuses:
            plan.status = "partially_done" if statuses - {"done"} else "succeeded"
        elif "undone" in statuses:
            plan.status = "undone"
        else:
            plan.status = "failed"
        s.commit()

    # ---- 中斷復原（D26）-----------------------------------------------

    def recover(self, plan_id: int | None = None, force: bool = False) -> list[tuple[str, str | None]]:
        """處理卡在 executing 的 Plan。只處理心跳已過期的（force=True 時不論）。
        回傳 (說明, 已處理的 target 名稱或 None)；呼叫端應重新掃描已處理的 target，讓索引與檔案系統一致。"""
        reports: list[tuple[str, str | None]] = []
        with self._sf() as s:
            q = select(Plan.id).where(Plan.status == "executing").order_by(Plan.id)
            if plan_id is not None:
                q = q.where(Plan.id == plan_id)
            for pid in list(s.scalars(q)):
                claim = new_holder_id()
                try:
                    reports.append(self._recover(s, pid, force, claim))
                except _HoldLost:
                    s.rollback()
                    reports.append((f"plan {pid}：未處理，仍在執行中或已由其他行程接手", None))
                except Exception as exc:  # noqa: BLE001 — 一份 Plan 復原不了，不能讓其他 Plan 與掃描停擺
                    s.rollback()
                    if _is_network(exc):
                        # 放棄持有並清空心跳，掛載恢復後的下一次就能再試
                        s.execute(update(Plan).where(Plan.id == pid, Plan.status == "executing", Plan.holder == claim)
                                  .values(holder=None, heartbeat_at=None).execution_options(synchronize_session=False))
                        s.commit()
                        reports.append((f"plan {pid}：未處理，{visible(storable(str(exc)), prose=True)}", None))
                        continue
                    try:
                        # 接手之前就失敗的也要先取得持有權：同一時間可能已有別的行程在處理
                        q = update(Plan).where(Plan.id == pid, Plan.status == "executing")
                        if not force:
                            q = q.where(or_(Plan.holder == claim, Plan.heartbeat_at.is_(None),
                                            Plan.heartbeat_at < utcnow() - STALE_EXECUTION))
                        if s.execute(q.values(holder=claim).execution_options(synchronize_session=False)).rowcount != 1:
                            s.rollback()
                            reports.append((f"plan {pid}：未處理，仍在執行中或已由其他行程接手", None))
                            continue
                        s.commit()
                        status = self._abandon(s, pid, exc)
                        name = s.scalar(select(ScanTarget.name).join(Plan, Plan.target_id == ScanTarget.id)
                                        .where(Plan.id == pid))
                        reports.append((f"plan {pid}（{name}）→ {status}：無法復原，需要人工確認", name))
                    except Exception as again:  # noqa: BLE001 — 多半是資料庫無法使用；維持 executing，下次再試
                        s.rollback()
                        reports.append((f"plan {pid}：未處理，{visible(_error_text(again), prose=True)}", None))
        return reports

    def _recover(self, s: Session, plan_id: int, force: bool, claim: str) -> tuple[str, str | None]:
        plan = s.get(Plan, plan_id, populate_existing=True)
        if plan.status != "executing":  # 列出之後才結束的
            raise _HoldLost
        holder, seen = plan.holder, plan.heartbeat_at
        beat = _aware(plan.heartbeat_at)
        if not force and beat is not None and utcnow() - beat < STALE_EXECUTION:
            return f"plan {plan.id}：仍在執行中（最後心跳 {beat:%H:%M:%S}），未處理", None
        target = s.get(ScanTarget, plan.target_id)
        try:
            ctx = _Context(s, self._settings, target, plan)
        except KeyError:  # 沒有設定就不知道根目錄與規則；不能讓 worker 因此停擺，等設定加回來再復原
            return f"plan {plan.id}：未處理，設定檔中沒有 target「{target.name}」", None
        try:
            ctx.check_mounts()
        except ExecutorError as exc:
            return f"plan {plan.id}：未處理，{visible(str(exc), prose=True)}", None
        # 條件更新：判斷之後心跳又動了代表還活著；兩個行程同時復原時只有一個能接手，原本的行程也不能再動檔案
        q = update(Plan).where(Plan.id == plan_id, Plan.status == "executing",
                               Plan.holder.is_(None) if holder is None else Plan.holder == holder)
        if not force:
            q = q.where(Plan.heartbeat_at.is_(None) if seen is None else Plan.heartbeat_at == seen)
        res = s.execute(q.values(holder=claim, heartbeat_at=utcnow()).execution_options(synchronize_session=False))
        if res.rowcount != 1:
            raise _HoldLost
        s.commit()
        s.refresh(plan)
        with _Hold(self._sf, plan_id, claim) as hold:
            ctx.hold = hold
            return self._recover_ops(s, plan, target, ctx, hold)

    def _recover_ops(self, s: Session, plan: Plan, target: ScanTarget, ctx: _Context, hold: _Hold) -> tuple[str, str]:
        plan_id, lines = plan.id, []
        for op in list(s.scalars(select(PlanOp).where(PlanOp.plan_id == plan.id).order_by(PlanOp.seq))):
            if op.status == "running":
                op_id, undoing = op.id, op.executed_at is not None  # 已有值：undo 中斷
                try:
                    ctx.moves.clear()
                    outcome, note = ctx.recover_undo(op) if undoing else ctx.recover_op(op)
                    s.flush()
                except _HoldLost:
                    raise
                except Exception as exc:  # noqa: BLE001 — 索引補不上或路徑有問題：如實記下，由重新掃描讓索引跟上
                    s.rollback()
                    if _is_network(exc):
                        raise
                    outcome = "done" if undoing else "failed"
                    note = f"需要人工確認：{_error_text(exc)}{ctx.put_back()}"
                    op = s.get(PlanOp, op_id)
                    _tell_user(s.get(Plan, plan_id), exc, op)
                hold.beat(s)
                if undoing:
                    op.status, op.error = outcome, None if outcome == "undone" else note
                    if outcome == "undone":
                        op.undone_at = utcnow()
                    lines.append(f"#{op.seq} 還原 {op.op}：{note}")
                else:
                    if outcome == "done":
                        op.status, op.error, op.executed_at = "done", None, utcnow()
                    else:
                        op.status, op.error = "failed", note
                    lines.append(f"#{op.seq} {op.op}：{note}")
                s.commit()
            elif op.status == "pending":
                op.status, op.error = "skipped", "執行中斷，未執行"
        s.commit()
        self._refresh_index(s, plan_id, ctx)
        plan = s.get(Plan, plan_id)
        hold.beat(s)
        self._settle(s, plan)
        plan.notes = (plan.notes or "") + "｜執行中斷後已復原"
        s.commit()
        steps = "".join(f"\n  {visible(x, prose=True)}" for x in lines)  # 一步一行：檔名裡的換行不能冒充另一步
        return f"plan {plan.id}（{target.name}）→ {plan.status}{steps}", target.name


@dataclass(frozen=True, slots=True)
class _Move:
    """這一步已完成的一次搬移。st 與 same：放回之前確認仍是搬過去的那一個（same 在 inode 不可靠時才用得到）。"""

    src: str
    dst: str
    st: os.stat_result
    same: Callable[[str], bool] | None


class _Context:
    """單一 Plan 執行期間的共用狀態與每種操作的實作。"""

    def __init__(self, s: Session, settings: Settings, target: ScanTarget, plan: Plan, hold: _Hold | None = None) -> None:
        self.s, self.target, self.plan = s, target, plan
        self.hold = hold  # None：不是在執行 Plan（隔離區的還原與清除、執行前的檢查）
        self.cfg = settings.target(target.name)
        self.root = self.cfg.write_root  # D33：Executor 只用 exec_root（未設定時等於 root）
        self.rules = Rules(self.cfg, target.case_sensitive)
        self.opts = ExtractOptions.from_target(self.cfg)
        self._own = own_paths(settings)
        self.moves: list[_Move] = []  # 目前這一步已完成的搬移，後面失敗時依此放回（put_back）
        self._note = ""  # 目前這一步已做、但放不回去的事
        self.accept_unverified = False  # 使用者已確認（undo、quarantine restore 的 --accept-unverified）
        self.items: list[FolderItem] | None = None  # 目前這一步檢查過的資料夾內容；不是資料夾時為 None
        self._limited, self._scope = False, None  # 見 limit_links

    def path(self, rel: str) -> str:
        return real_path(self.s, self.target.id, self.root, rel)

    def check_mounts(self) -> None:
        """動任何檔案之前：確認掛載還在（M12）；有設定 exec_root 時再確認它與 root 指向同一份資料（D33）。"""
        self._check_available()
        if root_moved(self.target):
            raise ExecutorError(ROOT_MOVED)
        if self._split():
            reason = mount_mismatch(str(self.cfg.root), self.root)
            if reason:
                raise ExecutorError(reason)

    def _check_available(self) -> None:
        """Executor 的根目錄可存取、容量不為 0，且不是「上次掃描是網路檔案系統、現在卻是本機」
        （共享沒掛上，看到的是底下的空資料夾；這時做中斷復原會把所有項目誤判為不一致）。"""
        try:
            total = disk_total_bytes(self.root)
        except OSError as exc:
            raise ExecutorError(f"根目錄無法存取，疑似掛載消失：{exc}") from exc
        if total <= 0:
            raise ExecutorError("根目錄所在磁碟容量為 0，疑似掛載消失")
        prev = self.s.scalar(select(ScanRun.fs_network).where(
            ScanRun.target_id == self.target.id, ScanRun.fs_network.is_not(None)).order_by(ScanRun.id.desc()).limit(1))
        if prev and is_network_path(self.root) is False:
            raise ExecutorError("上次掃描時是網路檔案系統，現在是本機，疑似共享沒有掛上")

    def _split(self) -> bool:
        return self.cfg.exec_root is not None and os.path.normcase(self.root) != os.path.normcase(str(self.cfg.root))

    def check_items(self, ops: list[PlanOp]) -> None:
        """有設定 exec_root 時，逐項比對 Plan 涉及的來源與被取代的檔案在兩個掛載中的狀態（D33、M12）。"""
        if not self._split():
            return
        compare_inode = self.cfg.inode_stable
        for op in ops:
            for rel in (op.src_rel_path, op.dst_rel_path if op.replace_entry_id else None):
                if not rel:
                    continue
                try:
                    reason = item_mismatch(real_path(self.s, self.target.id, str(self.cfg.root), rel),
                                           self.path(rel), compare_inode)
                except OSError as exc:  # 例如路徑超過上限：還沒動任何檔案，整份 Plan 以 failed 結束，不留在 executing
                    raise ExecutorError(f"無法比對 root 與 exec_root 中的 {rel}（{classify_os_error(exc)}）") from exc
                if reason:
                    raise ExecutorError(f"root 與 exec_root 中的 {rel} {reason}，請確認兩個掛載指向同一個共享資料夾")

    def _entry(self, rel: str) -> Entry | None:
        return self.s.scalar(select(Entry).where(Entry.target_id == self.target.id, Entry.rel_path == rel))

    def _entry_of(self, entry_id: int | None) -> Entry | None:
        """Plan 記下的項目。項目移除後，SQLite 會把 id 給別的項目用，可能在別的 target：那不是原本的項目。"""
        e = self.s.get(Entry, entry_id) if entry_id is not None else None
        return e if e is not None and e.target_id == self.target.id else None

    def key_scope(self) -> Scope | None:
        """提出 Plan 的 key 在這個 target 的目錄白名單（D39）；None＝沒有限制。"""
        key = self.s.get(ApiKey, self.plan.api_key_id) if self.plan.api_key_id is not None else None
        raw = (key.scope or {}).get(self.target.name) if key is not None else None
        if raw is None:
            return None
        return Scope.build(raw if self.target.case_sensitive else resolve_paths(self.s, self.target.id, raw))

    def limit_links(self) -> None:
        """執行 Plan 時：經由掃描過的連結（follow_symlinks）到達的真正位置，也要在 key 的白名單內、不是被排除的。
        提出與核准時看到的只有連結的路徑。undo 是使用者自己還原，不受限制。"""
        self._limited, self._scope = True, self.key_scope()

    # ---- Validator ----------------------------------------------------

    def _check_inside(self, *paths: str) -> None:
        for p in paths:
            self._safe_path(p)

    def _safe_path(self, path: str) -> str:
        """確認 path 的上層資料夾沒有經過不該有的連結，回傳可以交給 fsops 的路徑。連結指向 target 內也要擋：
        那是核准的人沒看過的另一個資料夾。掃描會跟隨連結的 target（follow_symlinks），索引中的資料夾可以是
        連結，但必須仍指向掃描時的那個資料夾；這時回傳解析後的路徑，之後 fsops 一樣不必跟隨任何連結。"""
        parent, name = os.path.split(path)
        root = self.path("")
        cur, rel, linked = root, "", False
        for part in fsops.parts_below(path, root)[:-1]:
            cur = os.path.join(cur, part)
            rel = f"{rel}/{normalize_name(part).name}" if rel else normalize_name(part).name
            if fsops.is_link(cur):
                if not self._is_scanned_link(rel, cur):
                    raise OpFailed(f"路徑中有連結，或連結指向的資料夾已改變，拒絕執行：{path}")
                linked = True
        if not is_within(self.root, parent):
            raise OpFailed(f"路徑經由連結指向被管理目錄以外，拒絕執行：{path}")
        if linked and self._limited:
            self._check_real_parent(os.path.realpath(parent), path)
        return os.path.join(os.path.realpath(parent), name) if self.cfg.follow_symlinks else path

    def _check_real_parent(self, real: str, path: str) -> None:
        rel = normalize_name(real[len(os.path.realpath(self.path(""))):].strip(os.sep).replace(os.sep, "/")).name
        if self._scope is not None and not self._scope.contains(rel) or rel and self._hidden(rel, "dir"):
            raise OpFailed(f"路徑經由連結指向這把 key 看不到的資料夾，拒絕執行：{path}")

    def _hidden(self, rel: str, kind: str) -> bool:
        """rel 或它的任何一層上層資料夾是否符合目前的排除規則，或是敏感的位置。"""
        parts = rel.split("/")
        if any(self.rules.evaluate("/".join(parts[:i]), "dir").excluded for i in range(1, len(parts))):
            return True
        v = self.rules.evaluate(rel, kind)
        return v.excluded or v.sensitive

    def _is_scanned_link(self, rel: str, path: str) -> bool:
        e = self._entry(rel) if self.cfg.follow_symlinks else None
        if e is None or e.kind != "dir":
            return False
        st = os.stat(path)
        # 取不到穩定 inode 的檔案系統無法比對，只剩下「仍在 target 內」的檢查
        return not (self.cfg.inode_stable and e.inode and st.st_ino) or e.inode == str(st.st_ino)

    def move(self, src: str, dst: str, expect: os.stat_result, items: list[FolderItem] | None = None,
             same: Callable[[str], bool] | None = None) -> None:
        """這一步的所有搬移都經過這裡：操作前再確認一次路徑，並記下來以便失敗時放回。expect：檢查時的狀態。
        items：檢查過的資料夾內容，搬完再比對一次。same：不是資料夾時，確認內容相同的方法（見 _Move）。"""
        src, dst = self._safe_path(src), self._safe_path(dst)
        self._still_held()
        fsops.move(src, dst, self._fs_root(), expect, self.cfg.inode_stable, self._quarantine_root())
        if items is not None:
            def same(path: str) -> bool:
                return self._rows(folder_items(path)) == self._rows(items)
        self.moves.append(_Move(src, dst, expect, same))
        if items is not None and not same(dst):
            raise OpFailed("資料夾的內容在比對之後又有變動，拒絕執行")

    def _rows(self, items: list[FolderItem]) -> list[list]:
        # 資料夾不比 inode：有些檔案系統（mergerfs）依路徑產生，搬移後底下每一個都會變
        return sorted([*i.row(), i.st.st_ino if self.cfg.inode_stable and not st_mod.S_ISDIR(i.st.st_mode) else 0]
                      for i in items)

    def _still_moved(self, m: _Move) -> os.stat_result:
        """確認 m.dst 仍是搬過去的那一個，回傳接下來的操作要用的 expect。inode 相同就是；有些檔案系統
        （FAT、mergerfs 的資料夾）改名後 inode 會變，所以不同時改為比對內容。"""
        now = os.lstat(m.dst)
        comparable = self.cfg.inode_stable and m.st.st_ino and now.st_ino
        if comparable and now.st_ino == m.st.st_ino:
            return m.st
        if m.same is None and comparable or st_mod.S_IFMT(now.st_mode) != st_mod.S_IFMT(m.st.st_mode) \
                or st_mod.S_ISREG(now.st_mode) and (now.st_size, now.st_mtime_ns) != (m.st.st_size, m.st.st_mtime_ns) \
                or m.same is not None and not m.same(m.dst):
            raise fsops.FsOpError("內容已經不同")
        return now

    def _save_seals(self) -> None:
        """參考值要在動檔案之前寫入：搬到一半中斷時，復原才有可信的內容可以比對。"""
        if self.hold is not None:
            self.hold.beat(self.s)
        self.s.commit()

    def _still_held(self) -> None:
        """動檔案的前一刻確認這份 Plan 沒有被別的行程接手（_Hold）。"""
        if self.hold is not None:
            self.hold.check()

    def _fs_root(self) -> str:
        return os.path.realpath(self.path("")) if self.cfg.follow_symlinks else self.path("")

    def _quarantine_root(self) -> str:
        q = self.path(self.cfg.quarantine_dir)
        return os.path.realpath(q) if self.cfg.follow_symlinks else q

    def put_back(self) -> str:
        """這一步失敗後，把已搬動的檔案逆序放回原位；回傳要附在錯誤後面的說明（都放回時為空字串）。"""
        note, self._note = self._note, ""
        if self.moves:
            try:
                self._still_held()
            except _HoldLost:
                raise
            except Exception:  # noqa: BLE001 — 資料庫無法使用時仍要放回：索引沒有改，檔案就要在原位
                log.warning("放回檔案前無法確認 plan %s 的狀態", self.plan.id, exc_info=True)
        while self.moves:
            m = self.moves.pop()
            try:
                # 能寫入目的地的人可能已經把它換掉：不是搬過去的那一個，就不能放進原位
                fsops.move(m.dst, m.src, self._fs_root(), self._still_moved(m), self.cfg.inode_stable, self._quarantine_root())
            except Exception as exc:  # noqa: BLE001 — 放不回去就如實說明檔案在哪裡
                note += f"；檔案已在 {m.dst}，無法放回原位（{_os_reason(exc)}），需要人工確認"
        return storable(note)

    def _check_index_free(self, rel: str, *allowed: int | None) -> None:
        """目的地在索引中也要是空的。磁碟上可以同時有寫法不同（NFC／NFD）的同一個名稱，索引只能有一筆，
        等搬完才發現就來不及了。"""
        e = self._entry(rel)
        if e is not None and e.id not in allowed:
            raise OpFailed(f"目的地在索引中已有項目：{rel}（名稱的 Unicode 寫法可能不同；若已不存在請重新掃描）")

    def _check_not_own(self, rel: str, path: str) -> None:
        if own_path_conflict(path, self._own):
            raise OpFailed(f"這是 FileAtlas 自己的檔案，或是包含、存放它們的資料夾，不能操作：{rel}")

    def _check_not_quarantine(self, rel: str) -> None:
        """不能搬動隔離目錄或它的上層：隔離項目會全部找不到，並重新進入索引。"""

        def fold(x: str) -> str:
            return x if self.target.case_sensitive else x.casefold()

        quarantined = self.s.scalars(select(QuarantineItem.quarantine_rel_path).where(
            QuarantineItem.target_id == self.target.id, under(QuarantineItem.quarantine_rel_path, rel),
            QuarantineItem.restored_at.is_(None), QuarantineItem.purged_at.is_(None)).limit(1)).first()
        dirs = (self.cfg.quarantine_dir, QUARANTINE_DIR, *LEGACY_QUARANTINE_DIRS)
        if quarantined or any(f"{fold(d)}/".startswith(f"{fold(rel)}/") or f"{fold(rel)}/".startswith(f"{fold(d)}/")
                              for d in dirs):
            raise OpFailed(f"這是安全移除目錄或它的上層資料夾，不能操作：{rel}")

    def _check_source(self, op: PlanOp) -> tuple[Entry, str, os.stat_result]:
        e = self._entry_of(op.entry_id)
        if e is None or e.rel_path != op.src_rel_path:
            raise OpFailed(f"索引中的來源已不在 {op.src_rel_path}（請重新掃描並重新提出 Plan）")
        if e.is_sensitive or self.rules.evaluate(e.rel_path, e.kind).sensitive:
            raise OpFailed("敏感檔不能被操作")
        if self._hidden(e.rel_path, e.kind):  # 使用者剛改了規則、還沒重新掃描
            raise OpFailed(f"來源符合目前的排除規則，不能操作：{e.rel_path}")
        src = self.path(e.rel_path)
        self._check_inside(src)  # 先確認，才不會去讀連結另一端的檔案
        self._check_not_own(e.rel_path, src)
        self._check_not_quarantine(e.rel_path)
        try:
            st = os.stat(src, follow_symlinks=False)
        except FileNotFoundError as exc:
            raise OpFailed(f"來源不存在：{e.rel_path}") from exc
        kind, linked = self._kind(src, st)
        if kind != op.kind:
            raise OpFailed(f"來源類型已改變：{e.rel_path}")
        self.items = None
        if kind == "dir":
            try:
                found = sensitive_inside(self.s, e) or sensitive_on_disk(self.rules, e.rel_path, src)
            except OSError as exc:
                if classify_os_error(exc) == "network":
                    raise
                raise OpFailed(f"資料夾底下有讀不到的項目，無法確認是否有敏感檔，不能操作：{e.rel_path}", str(exc)) from exc
            if found:
                raise OpFailed(f"資料夾內有敏感檔，不能操作：{e.rel_path}", f"資料夾內的敏感檔：{found}")
            # 沒有紀錄（舊版提出）時同樣拒絕；永久移除另有更嚴格的比對（_op_delete）
            if not op.permanent and not tree_matches(self.s, e, op.expect_hash):
                raise OpFailed(f"資料夾的內容與提出 Plan 時不同，或沒有紀錄（請重新提出 Plan）：{e.rel_path}")
        self._check_idle(st, e.rel_path)
        if kind == "file" and (st.st_size, clamp_ns(st.st_mtime_ns)) != (op.expect_size, op.expect_mtime_ns):
            raise OpFailed(f"來源內容已變更（大小或修改時間不同）：{e.rel_path}")
        if kind == "symlink":
            self._check_link(op, src, st)
        if linked:
            op.seal = link_seal(src, st)
        elif kind == "dir":
            self.items = self._list(src, e.rel_path)
            hashes = None
            if not op.permanent:  # 永久移除由 _check_tree 逐一比對
                hashes = self._check_contents(e, self.items, read_all=self._seal_contents(
                    op, [i.st.st_size for i in self.items if st_mod.S_ISREG(i.st.st_mode)]))
            op.seal = folder_seal(st, self.items, hashes)
        elif kind == "file":
            sha = self._check_hash(src, st, op.expect_hash, e, e.rel_path,
                                   read_all=self._seal_contents(op, [st.st_size]))
            op.seal = file_seal(st, sha)
        return e, src, st

    def _seal_contents(self, op: PlanOp, sizes: list[int]) -> bool:
        """要不要記下完整內容的 SHA-256。移入隔離區一定要；搬移與改名只在沒有大檔時（見 seal.py）。"""
        return op.op == "remove" or all(n <= self.opts.partial_hash_threshold for n in sizes)

    def _kind(self, path: str, st: os.stat_result) -> tuple[str, bool]:
        """（類型, 是不是連結）。跟隨連結的 target 把 junction 當成資料夾（與掃描相同）；其他連結是 symlink。"""
        linked = fsops.is_link(path)
        kind = "dir" if st_mod.S_ISDIR(st.st_mode) else "file" if st_mod.S_ISREG(st.st_mode) else "symlink"
        return "symlink" if linked and not self.cfg.follow_symlinks else kind, linked

    def _check_link(self, op: PlanOp, path: str, st: os.stat_result) -> None:
        """連結仍是提出 Plan 時索引中的那一個，並且指向核准時的位置（自動核准的沒有這項紀錄）。"""
        seal = op.seal or {}
        if clamp_ns(st.st_mtime_ns) != op.expect_mtime_ns or same_inode(seal, st, self.cfg.inode_stable) is False \
                or "to" in seal and fsops.is_link(path) and os.readlink(path) != seal["to"]:
            raise OpFailed(f"連結與提出或核准 Plan 時不同，或沒有紀錄（請重新提出 Plan）：{op.src_rel_path}")

    def _list(self, path: str, rel: str) -> list[FolderItem]:
        try:
            return folder_items(path)
        except OSError as exc:
            if classify_os_error(exc) == "network":
                raise
            raise OpFailed(f"資料夾底下有讀不到的項目，無法確認內容，不能操作：{rel}", str(exc)) from exc

    def _match_index(self, e: Entry, items: list[FolderItem]) -> tuple[list[tuple[FolderItem, Entry | None]], bool]:
        """磁碟上資料夾的內容（items）要和索引中 e 底下的相同：路徑、類型，檔案與連結再加大小、修改時間。
        掃描會略過的項目（被排除、太深、名稱重複）本來就不在索引中，不算不同。
        回傳（一般檔案與它的索引項目, 有沒有不在索引中的檔案）；系統自動產生的檔案不算在後者。"""

        def differs(rel: str, why: str) -> OpFailed:
            return OpFailed(f"資料夾的內容與索引不同（請重新掃描並重新提出 Plan）：{e.rel_path}", f"{why}：{rel}")

        def key(rel: str) -> str:
            return rel if self.target.case_sensitive else rel.lower()

        indexed = {key(x.rel_path): x for x in _subtree(self.s, self.target.id, e.rel_path) if x.id != e.id}
        max_depth = DEFAULT_MAX_DEPTH if self.cfg.max_depth is None else self.cfg.max_depth
        seen, skipped, linked, files, unindexed = set(), set(), [], [], False
        for i in items:  # 上層在前
            rel = f"{e.rel_path}/{normalize_name(i.rel).name}"
            is_link = fsops.is_link(i.full)
            kind = ("dir" if st_mod.S_ISDIR(i.st.st_mode) else "file" if st_mod.S_ISREG(i.st.st_mode)
                    else "symlink" if st_mod.S_ISLNK(i.st.st_mode) else "other")
            x, st = indexed.get(key(rel)), i.st
            if is_link:
                kind = "symlink"
                if self.cfg.follow_symlinks and x is not None:  # 索引記的是連結指向的項目
                    linked.append(key(rel) + "/")
                    try:
                        st = os.stat(i.full)
                    except OSError as exc:
                        raise differs(rel, f"連結已失效（{_os_reason(exc)}）") from exc
                    kind = "dir" if st_mod.S_ISDIR(st.st_mode) else "file" if st_mod.S_ISREG(st.st_mode) else "other"
            is_file = st_mod.S_ISREG(i.st.st_mode)
            inside_skipped = _parent(i.rel) in skipped
            same = x is not None and not inside_skipped and kind == x.kind and (
                kind == "dir" or clamp_ns(st.st_mtime_ns) == x.mtime_ns and (kind != "file" or st.st_size == x.size))
            if same:
                seen.add(key(rel))
            elif inside_skipped:
                skipped.add(i.rel)
            elif x is not None and i.full.rpartition(os.sep)[2] != restore_name(x.name, x.name_raw):
                skipped.add(i.rel)  # 正規化後與索引中的項目同名的另一個項目，掃描不會列入
            elif x is None and (i.junk or is_link and self.cfg.follow_symlinks
                                or rel.count("/") + 1 > max_depth or len(rel.encode()) > MAX_PATH_BYTES
                                or self.rules.evaluate(rel, kind).excluded):
                skipped.add(i.rel)
            else:
                raise differs(rel, "掃描後新增的項目" if x is None else "掃描後改變的項目")
            if is_file:
                files.append((i, x if same else None))
                unindexed |= not same and not i.junk
        for k in indexed.keys() - seen:
            if not any(k.startswith(p) for p in linked):
                raise differs(indexed[k].rel_path, "掃描後移走或刪除的項目")
        return files, unindexed

    def has_unindexed(self, op: PlanOp) -> bool:
        """要移除的資料夾裡有沒有不在索引中的檔案；無法確認時視為有。其他問題由執行時的檢查回報。"""
        e = self._entry_of(op.entry_id)
        if e is None or e.rel_path != op.src_rel_path:
            return False
        path = self.path(e.rel_path)
        try:
            self._check_inside(path)
            if fsops.is_link(path):
                return False
            items = folder_items(path)
        except OpFailed:
            return False
        except OSError:
            return True
        try:
            return self._match_index(e, items)[1]
        except OpFailed:
            return False

    def _check_contents(self, e: Entry, items: list[FolderItem], read_all: bool) -> dict[str, str] | None:
        """資料夾的內容和索引相同，索引有 hash 的檔案也重算比對（D28）。讀取量超過上限（seal.HASH_BYTES）時
        不讀內容，改為確認 inode 沒有換過。read_all：一併計算每個檔案的 SHA-256（記進 seal），
        沒有全部讀過時回傳 None。"""
        files, _ = self._match_index(e, items)
        hashed = [(i, x) for i, x in files if x is not None and x.hash_xx]
        check = affordable([min(i.st.st_size, 3 * (x.hash_chunk or self.opts.partial_hash_chunk)) if x.hash_partial
                            else i.st.st_size for i, x in hashed])
        if not check:
            log.info("資料夾的內容超過讀取上限，不比對 hash", extra={"target": self.target.name})
        read_all = read_all and affordable([i.st.st_size for i, _ in files]) and not any(
            is_placeholder(i.st) or self.rules.is_sensitive(f"{e.rel_path}/{normalize_name(i.rel).name}") for i, _ in files)
        hashes: dict[str, str] = {}
        for i, x in files:
            by = x if x is not None and x.hash_xx and check and not is_placeholder(i.st) else None
            if by is None and x is not None and self.cfg.inode_stable and x.inode and i.st.st_ino \
                    and x.inode != str(i.st.st_ino):
                raise OpFailed(f"資料夾的內容與索引不同（請重新掃描並重新提出 Plan）：{e.rel_path}", f"已換成另一個檔案：{i.rel}")
            if by is None and not read_all:
                continue
            try:
                xx, sha = self._hashes(i.full, i.st.st_size, by, read_all)
            except OSError as exc:
                if classify_os_error(exc) == "network":
                    raise
                if by is not None:
                    raise OpFailed(f"資料夾底下有讀不到的檔案，無法比對內容，不能操作：{e.rel_path}", str(exc)) from exc
                read_all = False  # 索引中也沒有 hash 的檔案：沒有可以比對的內容，還原時由使用者確認
                continue
            if by is not None and xx != by.hash_xx:
                raise OpFailed(f"資料夾內有檔案的內容與索引不同（hash 不符，請重新掃描並重新提出 Plan）：{e.rel_path}",
                               f"內容與索引不同：{i.rel}")
            if sha is not None:
                hashes[i.rel] = sha
        return hashes if read_all else None

    def _check_rules(self, dst_rel: str, kind: str, src_rel: str | None = None, src: str | None = None) -> None:
        """目的地不能是掃描會略過的位置；資料夾底下的項目在搬移後，是否被排除也不能改變（逐一看磁碟上的名稱）。"""
        if self.rules.hides_place(dst_rel, kind):
            raise OpFailed(f"目的地符合排除規則或隔離區的名稱，拒絕執行：{dst_rel}")
        if src is None or kind != "dir" or not self.rules.positional:
            return
        # 掃描會跟著連結走下去，排除規則比對的是經過連結的路徑；下面的走訪不進入連結，看不出搬移後會不會改變
        through_link = OpFailed(f"資料夾是連結或底下有連結，而排除規則指定了位置，無法確認搬移後仍然有效，拒絕執行：{src_rel}")
        if self.cfg.follow_symlinks and fsops.is_link(src):
            raise through_link

        def fail(exc: OSError) -> None:
            raise exc  # 讀不到就無法確認，不能略過

        for dirpath, dirnames, filenames in walk(src, onerror=fail):
            base = dirpath[len(src):].replace(os.sep, "/")
            hidden = set()
            for name, k in [(n, "dir") for n in dirnames] + [(n, "file") for n in filenames]:
                child = normalize_name(f"{base}/{name}").name
                before = self.rules.hides(src_rel + child, k)
                if before != self.rules.hides(dst_rel + child, k):
                    # 不寫出是哪一個：錯誤訊息 agent 看得到，被排除的名稱不能告訴它
                    raise OpFailed(f"資料夾底下有項目{'原本被排除，之後會變成可見' if before else '之後會被排除'}，"
                                   f"拒絕執行：{src_rel}")
                if before:
                    hidden.add(name)
                elif self.cfg.follow_symlinks and k == "dir" and fsops.is_link(os.path.join(dirpath, name)):
                    raise through_link
            dirnames[:] = [n for n in dirnames if n not in hidden]

    def _check_idle(self, st: os.stat_result, rel: str) -> None:
        """min_idle_minutes：以實際的 mtime 再確認一次（資料夾只看本身，不逐檔遞迴）。"""
        cutoff = self.cfg.idle_cutoff_ns()
        if cutoff is not None and st.st_mtime_ns > cutoff:
            raise OpFailed(f"最近 {self.cfg.min_idle_minutes} 分鐘內有修改，可能有人正在使用：{rel}")

    def _hashes(self, path: str, size: int, by: Entry | QuarantineItem | None, sha256: bool) -> tuple[str | None, str | None]:
        """（以記下 by 的 hash 時的算法重算的 hash, 整個檔案的 SHA-256）；沒有要求的為 None。可以的話只讀一次。"""
        xx = sha = None
        with open_readonly(path, self.path(""), self.cfg.follow_symlinks) as f:
            try:
                if sha256 or by is not None and not by.hash_partial:
                    xx, sha, _ = content_hash(BoundedReader(f, size, size), size, self.opts, partial=False, sha256=sha256)
                if by is not None and by.hash_partial:
                    xx = content_hash(BoundedReader(f, size, size), size, self.opts, partial=True, chunk=by.hash_chunk)[0]
            except ReadLimitExceeded as exc:
                raise OpFailed("檔案在比對內容時仍有人寫入，請稍後重新提出 Plan") from exc
        return xx if by is not None else None, sha

    def file_hash(self, path: str, size: int, by: Entry | QuarantineItem) -> str:
        """以記下 by 的 hash 時的算法（完整或部分、每段大小）重算 path 的 hash。"""
        return self._hashes(path, size, by, False)[0]

    def file_sha256(self, path: str, size: int) -> str:
        return self._hashes(path, size, None, True)[1]

    def _check_hash(self, path: str, st: os.stat_result, expect: str | None, by: Entry, rel: str,
                    read_all: bool = False) -> str | None:
        """大小與修改時間相同、但內容被保留 mtime 的工具改寫時，只有 hash 看得出來（D28）。
        read_all：一併回傳 SHA-256（記進 seal）；檔案太大、是雲端佔位檔或讀不到時為 None。"""
        read_all = read_all and affordable([st.st_size]) and not is_placeholder(st)
        if not expect and not read_all:
            return None
        try:
            xx, sha = self._hashes(path, st.st_size, by if expect else None, read_all)
        except OSError as exc:
            if expect or classify_os_error(exc) == "network":
                raise
            return None  # 索引中也沒有 hash：本來就沒有內容可以比對，還原時由使用者確認
        if expect and xx != expect:
            raise OpFailed(f"內容與提出 Plan 時不同（hash 不符）：{rel}")
        return sha

    def _same_path(self, a: str, b: str) -> bool:
        """依 target 是否區分大小寫，a 與 b 是不是同一個位置。"""
        return a == b or not self.target.case_sensitive and a.lower() == b.lower()

    def _check_replaced(self, op: PlanOp) -> tuple[Entry, str, os.stat_result]:
        """被取代的既有檔案：仍在目的地、未被改動。"""
        old = self._entry_of(op.replace_entry_id)
        if old is None or not self._same_path(old.rel_path, op.dst_rel_path) or old.kind != "file":
            raise OpFailed(f"要被取代的檔案已不在 {op.dst_rel_path}")
        if old.is_sensitive or self.rules.evaluate(old.rel_path, "file").sensitive:
            raise OpFailed("敏感檔不能被取代")
        if self._hidden(old.rel_path, "file"):
            raise OpFailed(f"要被取代的檔案符合目前的排除規則，不能操作：{old.rel_path}")
        path = self.path(old.rel_path)
        try:
            st = os.stat(path, follow_symlinks=False)
        except FileNotFoundError as exc:
            raise OpFailed(f"要被取代的檔案不存在：{old.rel_path}") from exc
        if not st_mod.S_ISREG(st.st_mode) or (st.st_size, clamp_ns(st.st_mtime_ns)) != (op.replace_size, op.replace_mtime_ns):
            raise OpFailed(f"要被取代的檔案已變更：{old.rel_path}")
        self._check_idle(st, old.rel_path)
        op.replace_seal = file_seal(st, self._check_hash(path, st, op.replace_hash, old, old.rel_path, read_all=True))
        return old, path, st

    def _same_source(self, op: PlanOp, e: Entry, st: os.stat_result) -> Callable[[str], bool] | None:
        """確認 path 是這一步搬走的檔案；不是檔案時為 None。"""
        if e.kind != "file":
            return None
        return self._same_file(st, op.seal) or (
            lambda path: self._same_content(path, op.expect_size, op.expect_hash, e))

    def _same_file(self, st: os.stat_result, seal: dict | None) -> Callable[[str], bool] | None:
        """確認 path 是 seal 記下的那個檔案；沒有記下內容時為 None。"""
        sha = (seal or {}).get("sha256")
        return (lambda path: self.file_sha256(path, st.st_size) == sha) if sha else None

    def _check_dest(self, dst: str, src: str | None = None) -> None:
        same = src is not None and fsops.is_case_variant(src, dst)
        if not same and os.path.lexists(dst):
            raise OpFailed(f"目的地已存在：{dst}")

    # ---- 操作 ---------------------------------------------------------

    def apply(self, op: PlanOp) -> None:
        self.moves, self._note = [], ""
        getattr(self, f"_op_{op.op}")(op)

    def _op_mkdir(self, op: PlanOp) -> None:
        parent_rel = _parent(op.dst_rel_path)
        parent = self._entry(parent_rel)
        if parent is None or parent.kind != "dir":
            raise OpFailed(f"上層資料夾不在索引中：{parent_rel or '/'}")
        self._check_rules(op.dst_rel_path, "dir")
        dst = self.path(op.dst_rel_path)
        self._check_inside(dst)
        self._check_dest(dst)
        self._check_not_own(op.dst_rel_path, dst)
        self._check_index_free(op.dst_rel_path)
        self._still_held()
        fsops.make_dir(self._safe_path(dst), self._fs_root())
        self._note = f"；資料夾 {op.dst_rel_path} 已建立，但索引沒有更新，重新掃描後會出現"
        self._add_dir_entry(op, parent, dst)

    def _add_dir_entry(self, op: PlanOp, parent: Entry, dst: str) -> None:
        st = os.stat(dst)
        name = op.dst_rel_path.rpartition("/")[2]
        e = Entry(
            target_id=self.target.id, parent_id=parent.id, kind="dir", rel_path=op.dst_rel_path, name=name,
            depth=parent.depth + 1, size=0, mtime_ns=st.st_mtime_ns, inode=str(st.st_ino) if st.st_ino else None,
            device=str(st.st_dev) if st.st_dev else None, mode=st.st_mode,
        )
        self.s.add(e)
        self.s.flush()
        op.entry_id = e.id
        self._history(e.id, "added", "dir", None, op.dst_rel_path)

    def _op_move(self, op: PlanOp) -> None:
        self._move(op)

    def _op_rename(self, op: PlanOp) -> None:
        self._move(op)

    def _move(self, op: PlanOp) -> None:
        e, src, st = self._check_source(op)
        self._check_rules(op.dst_rel_path, e.kind, e.rel_path, src)
        parent_rel = _parent(op.dst_rel_path)
        parent = self._entry(parent_rel)
        if parent is None or parent.kind != "dir":
            raise OpFailed(f"目的資料夾不在索引中：{parent_rel or '/'}")
        new_name = op.dst_rel_path.rpartition("/")[2]
        # move 保留原始名稱（可能是 NFD 等形式）；rename 使用新名稱
        if op.op == "move":
            dst = os.path.join(self.path(parent_rel), os.path.basename(src))
        else:
            dst = os.path.join(self.path(parent_rel), new_name)
        self._check_inside(src, dst)
        self._check_not_own(op.dst_rel_path, dst)
        self._check_index_free(op.dst_rel_path, e.id, op.replace_entry_id)
        if op.replace_entry_id is None:
            self._check_dest(dst, src)
            self._save_seals()
            self.move(src, dst, st, self.items, self._same_source(op, e, st))
        else:
            old, old_path, old_st = self._check_replaced(op)
            # 可取代規則與提出時一樣看 DB 中的設定：這個行程的設定可能是修改之前載入的
            if not replace_allowed(target_config(self.target), self.rules, old) and not same_content(
                    src, old_path, self.path(""), self.cfg.follow_symlinks):
                raise OpFailed(f"要被取代的檔案不在可取代規則內，內容也不相同：{old.rel_path}")
            q_path = self.path(self.quarantine_rel(old.rel_path))
            self._check_inside(q_path)
            self._check_dest(q_path)
            self._quarantine_parents(q_path)
            self._save_seals()
            self.move(old_path, q_path, old_st, same=self._same_file(old_st, op.replace_seal))  # 先把舊檔移入隔離區；搬入失敗時由 put_back 放回
            self.move(src, dst, st, same=self._same_source(op, e, st))
            self._record_quarantine(op, old, "replace")
        self._reindex_done(op, e, parent)

    def _reindex_done(self, op: PlanOp, e: Entry, parent: Entry) -> None:
        """move／rename 完成後改寫索引；rename 先記下原始名稱，undo 才能改回來。"""
        if op.op == "rename":
            op.src_name_raw = e.name_raw
        self._reindex_move(e, op.dst_rel_path, parent, renamed=op.op == "rename")
        self._history(e.id, "moved", e.kind, op.src_rel_path, op.dst_rel_path, size=e.size, hash_=e.hash_xx)

    def _reindex_undone(self, op: PlanOp, e: Entry, parent: Entry) -> None:
        """move／rename 還原後改寫索引。"""
        self._reindex_move(e, op.src_rel_path, parent, renamed=op.op == "rename", raw=op.src_name_raw)
        self._history(e.id, "moved", e.kind, op.dst_rel_path, op.src_rel_path, size=e.size, hash_=e.hash_xx)

    def _reindex_move(self, e: Entry, new_rel: str, parent: Entry, renamed: bool, raw: bytes | None = None) -> None:
        old_rel = e.rel_path
        delta = parent.depth + 1 - e.depth
        for r in _subtree(self.s, self.target.id, old_rel):
            r.rel_path = new_rel + r.rel_path[len(old_rel):]
            r.depth += delta
        e.parent_id = parent.id
        if renamed:
            e.name = new_rel.rpartition("/")[2]
            e.name_raw, e.name_encoding_ok = raw, normalize_name(restore_name(e.name, raw)).encoding_ok
            e.ext = split_ext(e.name) if e.kind == "file" else ""
        e.last_changed_run_id = None
        self.s.flush()

    def quarantine_rel(self, rel: str) -> str:
        return f"{self.cfg.quarantine_dir}/{self.plan.id}/{rel}"

    def _quarantine_parents(self, path: str) -> None:
        fsops.make_quarantine_root(self.path(self.cfg.quarantine_dir), self.path(""))
        fsops.make_parents(path, self.path(""), self.path(self.cfg.quarantine_dir))

    def _op_remove(self, op: PlanOp) -> None:
        if op.permanent:
            return self._op_delete(op)
        e, src, st = self._check_source(op)
        dst = self.path(self.quarantine_rel(e.rel_path))
        self._check_inside(src, dst)
        self._check_dest(dst)
        self._quarantine_parents(dst)
        self._save_seals()
        self.move(src, dst, st, self.items, self._same_file(st, op.seal))
        self._record_quarantine(op, e, "remove")

    def _op_delete(self, op: PlanOp) -> None:
        """永久移除（D42）：先確認磁碟上的內容與索引完全相同（檔案逐一比對 hash，資料夾底下不能有索引以外的
        東西），且與提出 Plan 時相同，再移入 .fileatlasdelete 並立即刪除。移入與刪除之間中斷時，項目留在
        .fileatlasdelete（等同安全移除），recover() 會說明；刪不掉時同樣留在那裡並建立隔離紀錄。"""
        e, src, st = self._check_source(op)
        if e.kind == "file" and not op.expect_hash:
            raise OpFailed(f"索引中沒有內容 hash，無法在刪除前比對，拒絕永久刪除：{e.rel_path}")
        if e.kind == "dir":
            op.seal = folder_seal(st, self.items, self._check_tree(e, src))
            # 只比對索引不夠：提出或核准之後的變動可能已被掃描進索引
            if tree_digest(self.s, e) != op.expect_hash:
                raise OpFailed(f"資料夾的內容與提出 Plan 時不同，拒絕永久刪除（請重新提出 Plan）：{e.rel_path}")
        dst = self.path(self.quarantine_rel(e.rel_path))
        self._check_inside(dst)
        self._check_dest(dst)
        self._quarantine_parents(dst)
        self._save_seals()
        # 逐檔比對可能花很久：move 會在刪除前確認移進來的就是比對過的內容，不同就放回原位
        self.move(src, dst, st, self.items, self._same_source(op, e, st))
        self._purge_now(op, e)

    def _purge_now(self, op: PlanOp, e: Entry) -> None:
        q_root = self.path(f"{self.cfg.quarantine_dir}/{self.plan.id}")
        q_rel = self.quarantine_rel(e.rel_path)
        self._still_held()
        moved = self.moves.pop()  # 開始刪除之後就不能再放回原位
        self._note = f"；檔案已移入 {q_rel}，可能已刪除，但索引與隔離紀錄沒有更新"
        try:
            fsops.purge_path(self.path(q_rel), q_root, self.path(""), self._still_moved(moved), self.cfg.inode_stable)
        except (fsops.FsOpError, OSError) as exc:
            if isinstance(exc, OSError) and classify_os_error(exc) == "network":
                raise  # 斷線：維持 running，由 recover() 依實況補記
            self._record_quarantine(op, e, "delete")
            if self.items is not None:
                keep_rest(self._quarantined(op, "delete"), self.path(q_rel), self.items)
            raise DeleteFailed(f"已移入 {q_rel}，但無法永久刪除：{_os_reason(exc)}。排除原因後請用 fileatlas quarantine purge "
                               "刪除，或用 quarantine restore 還原（資料夾可能已刪除一部分）", str(exc)) from exc
        self._record_quarantine(op, e, "delete", change_type="deleted")
        item = self._quarantined(op, "delete")
        item.purged_at = utcnow()

    def _check_tree(self, e: Entry, src: str) -> dict[str, str] | None:
        """資料夾底下每個檔案都要在索引中、內容未變；有索引以外的檔案（Plan 提出後才出現）、連結或敏感檔就停止。
        回傳每個檔案的 SHA-256；有檔案只比對部分內容（不為了這個多讀一次大檔）時為 None。"""

        def refuse(why: str, rel: str) -> OpFailed:
            return OpFailed(f"{why}，拒絕永久刪除：{e.rel_path}", f"{why}：{rel}")

        def fail(exc: OSError) -> None:
            raise exc  # 讀不到的資料夾不能略過

        hashes: dict[str, str] = {}
        complete = True
        if fsops.is_link(src):
            raise OpFailed(f"來源是連結，拒絕永久刪除：{e.rel_path}")
        def key(rel: str) -> str:
            rel = unicodedata.normalize("NFC", rel)
            return rel if self.target.case_sensitive else rel.lower()

        indexed = {key(x.rel_path): x for x in _subtree(self.s, self.target.id, e.rel_path) if x.id != e.id}
        seen: set[str] = set()
        for dirpath, dirnames, filenames in walk(src, onerror=fail):
            for name in dirnames + filenames:
                full = os.path.join(dirpath, name)
                rel = e.rel_path + full[len(src):].replace(os.sep, "/")
                x = indexed.get(key(rel))
                if x is None:
                    raise refuse("資料夾內有不在 Plan 中的項目", rel)
                if x.is_sensitive or self.rules.evaluate(rel, x.kind).sensitive:
                    raise refuse("資料夾內有敏感檔", rel)
                st = os.stat(full, follow_symlinks=False)
                kind = "dir" if st_mod.S_ISDIR(st.st_mode) else "file" if st_mod.S_ISREG(st.st_mode) else "symlink"
                if kind == "dir" and os.path.isjunction(full):
                    kind = "symlink"
                if kind != x.kind or kind == "symlink":
                    raise refuse("資料夾內的項目類型已改變或是連結", rel)
                if kind == "file":
                    if (st.st_size, clamp_ns(st.st_mtime_ns)) != (x.size, x.mtime_ns):
                        raise refuse("資料夾內的檔案已變更", rel)
                    if not x.hash_xx:
                        raise refuse("資料夾內的檔案在索引中沒有內容 hash", rel)
                    if sha := self._check_hash(full, st, x.hash_xx, x, e.rel_path, read_all=not x.hash_partial):
                        hashes[full[len(src):].strip(os.sep).replace(os.sep, "/")] = sha
                    else:
                        complete = False
                seen.add(key(rel))
        missing = set(indexed) - seen
        if missing:
            raise refuse("資料夾內的項目已與索引不同", indexed[min(missing)].rel_path)
        return hashes if complete else None

    def _record_quarantine(self, op: PlanOp, e: Entry, reason: str, change_type: str = "quarantined") -> None:
        """記錄已移入隔離區的項目（含搬動前的參考值，purge 與還原前比對），並自索引移除。
        永久移除也留一筆（purged_at 有值）。"""
        now = utcnow()
        seal = op.replace_seal if reason == "replace" else op.seal
        kind = seal["kind"] if seal else e.kind  # 跟隨連結的 target 把 junction 記成資料夾；移入的是連結本身
        digest = e.hash_xx if kind == "file" else None
        if kind == "dir":  # 沒有參考值：升級前就中斷的步驟，無從確認內容，purge 與還原的畫面會說明
            digest = seal.get("meta") if seal else None
        self.s.add(QuarantineItem(
            target_id=self.target.id, plan_id=self.plan.id, plan_op_id=op.id, entry_id=e.id, kind=kind,
            original_rel_path=e.rel_path, name_raw=e.name_raw, quarantine_rel_path=self.quarantine_rel(e.rel_path),
            size=e.subtree_size if e.kind == "dir" else e.size, removed_at=now,
            expires_at=now + timedelta(days=self.cfg.quarantine_days),
            hash=digest, hash_partial=bool(e.hash_partial), hash_chunk=e.hash_chunk, reason=reason,
            seal=seal,
        ))
        delete_subtrees(self.s, self.target.id, None, [e.rel_path], change_type=change_type, plan_id=self.plan.id)

    def _history(self, entry_id: int, change: str, kind: str, old: str | None, new: str | None,
                 size: int | None = None, hash_: str | None = None) -> None:
        self.s.add(EntryHistory(
            entry_id=entry_id, target_id=self.target.id, plan_id=self.plan.id, change_type=change, kind=kind,
            old_rel_path=old, new_rel_path=new, old_size=size, new_size=size, old_hash=hash_, new_hash=hash_,
            move_method="executor" if change == "moved" else None,
        ))

    # ---- undo ---------------------------------------------------------

    def revert(self, op: PlanOp) -> bool:
        """還原單一已完成的操作；回傳是否有從隔離區還原（需要重新掃描）。"""
        self.moves, self._note = [], ""
        if op.op in ("move", "rename"):
            e = self._entry_of(op.entry_id)
            if e is None or e.rel_path != op.dst_rel_path:
                raise OpFailed(f"項目已不在 {op.dst_rel_path}，無法還原")
            src = self.path(e.rel_path)
            orig_parent_rel = _parent(op.src_rel_path)
            parent = self._entry(orig_parent_rel)
            if parent is None:
                raise OpFailed(f"原本的上層資料夾已不存在：{orig_parent_rel or '/'}")
            dst = self._undo_path(op, src)
            self._check_inside(src, dst)
            self._check_dest(dst, src)
            self._check_index_free(op.src_rel_path, e.id)
            replaced = self._quarantined(op, "replace") if op.replace_entry_id is not None else None
            if op.replace_entry_id is not None:
                check_restorable(self, replaced)  # 先確認舊檔放得回來，再動檔案
            st = self._check_moved(op, src)
            self.move(src, dst, st, self.items)
            if op.replace_entry_id is not None:
                restore_item(self, replaced)  # 被取代的舊檔放回原位；失敗時由 put_back 回到執行後的狀態
            self._reindex_undone(op, e, parent)
            return op.replace_entry_id is not None
        if op.op == "remove":
            restore_item(self, self._quarantined(op, "remove"))
            return True
        raise OpFailed(f"不支援還原 {op.op}")

    def _check_moved(self, op: PlanOp, path: str) -> os.stat_result:
        """還原 move／rename 之前，確認那裡仍是當初搬過去的項目：能寫入目的地的人不一定能寫入原位置。
        使用者自己後來也可能改過內容，所以內容不同時由使用者確認；換成另一種類型一律拒絕。
        只和執行前記下的 SHA-256 比對：xxh3 可以刻意做出相同的，大小、修改時間與 inode 在原地改寫後也能和原本一樣。"""
        try:
            st = os.lstat(path)
        except FileNotFoundError as exc:
            raise OpFailed(f"項目已不在 {op.dst_rel_path}，無法還原") from exc
        kind, linked = self._kind(path, st)
        if kind != op.kind or linked != (op.kind == "symlink" or (op.seal or {}).get("kind") == "symlink"):
            raise OpFailed(f"{op.dst_rel_path} 的類型已改變，拒絕還原")
        self.items = None
        if self.accept_unverified:
            return st
        seal, detail = op.seal or {}, None
        unread = Unverified(f"沒有 {op.dst_rel_path} 搬動前的完整內容紀錄，無法確認有沒有被換過")
        if linked:
            if "to" not in seal:
                raise Unverified(f"沒有 {op.dst_rel_path} 原本指向哪裡的紀錄")
            same = os.readlink(path) == seal["to"]
        elif kind == "dir":
            if not seal.get("hashed"):
                raise unread
            try:
                self.items = self._list(path, op.dst_rel_path)
                found = compare_folder(seal, self.items, lambda i: self.file_sha256(i.full, i.st.st_size))
            except (OpFailed, OSError) as exc:
                if isinstance(exc, OSError) and classify_os_error(exc) == "network":
                    raise
                raise Unverified(f"{op.dst_rel_path} 的內容與執行時不同，或有讀不到的部分",
                                 exc.detail if isinstance(exc, OpFailed) else str(exc)) from exc
            same = found is None
            if found == "extra":
                detail = "只有系統自動產生的項目（例如 desktop.ini）和執行時不同"
        else:
            if not seal.get("sha256"):
                raise unread
            same = st.st_size == op.expect_size and self.file_sha256(path, st.st_size) == seal["sha256"]
        if not same:
            raise Unverified(f"{op.dst_rel_path} 的內容在執行後改變了，或已換成另一個項目", detail)
        return st

    def _quarantined(self, op: PlanOp, reason: str) -> QuarantineItem | None:
        return self.s.scalar(select(QuarantineItem).where(QuarantineItem.plan_op_id == op.id,
                                                          QuarantineItem.reason == reason))

    def _undo_path(self, op: PlanOp, cur: str) -> str:
        """還原 move／rename 時的原位置，最後一段是磁碟上的原始名稱（可能是 NFD 或不是 UTF-8）。cur：現在的位置。"""
        name = os.path.basename(cur) if op.op == "move" else restore_name(op.src_rel_path.rpartition("/")[2], op.src_name_raw)
        return os.path.join(self.path(_parent(op.src_rel_path)), name)

    def original_path(self, item: QuarantineItem) -> str:
        """隔離項目的原位置，最後一段是磁碟上的原始名稱。"""
        parent, _, name = item.original_rel_path.rpartition("/")
        return os.path.join(self.path(parent), restore_name(name, item.name_raw))

    def purged(self, op: PlanOp) -> bool:
        """這一步移入隔離區的檔案已經清除（quarantine purge），不能還原。"""
        item = self._quarantined(op, "replace" if op.replace_entry_id is not None else "remove")
        return item is not None and item.purged_at is not None

    def restored_at(self, op: PlanOp) -> datetime | None:
        """remove 的項目已經用 quarantine restore 個別還原的時間。"""
        item = self._quarantined(op, "remove") if op.op == "remove" else None
        return item.restored_at if item is not None else None

    def recover_undo(self, op: PlanOp) -> tuple[str, str]:
        """判斷 undo 中斷時正在還原的那一步：("undone", 說明) 表示已還原並補記索引；("done", 說明) 表示仍是
        執行後的狀態（可再 undo）。索引尚未改寫，仍指向執行後的位置；隔離項目也還沒標記為已還原。"""
        exists = os.path.lexists
        if op.op == "remove":
            item = self._quarantined(op, "remove")
            if item is None:
                return "done", "需要人工確認：找不到隔離紀錄"
            q, orig = self.path(item.quarantine_rel_path), self.original_path(item)
            self._check_inside(q, orig)
            if exists(orig) and not exists(q):
                item.restored_at = utcnow()  # 下一次掃描會讓它回到索引
                return "undone", "已還原（中斷前已從隔離區放回）"
            if exists(q) and not exists(orig):
                return "done", "中斷時尚未還原"
            return "done", f"需要人工確認：原位置與隔離區（{item.quarantine_rel_path}）的狀態不一致"
        e = self._entry_of(op.entry_id)
        parent = self._entry(_parent(op.src_rel_path))
        if e is None or e.rel_path != op.dst_rel_path or parent is None:
            return "done", "需要人工確認：索引中的項目或原本的上層資料夾已改變"
        cur = self.path(op.dst_rel_path)
        orig = self._undo_path(op, cur)
        item = self._quarantined(op, "replace") if op.replace_entry_id is not None else None
        q = self.path(item.quarantine_rel_path) if item else None
        self._check_inside(cur, orig, *([q] if q else []))
        if self._put_back_tmp(orig, cur, e, e.size, e.hash_xx):
            return "done", "中斷在改名途中，已改回還原前的名稱"
        exists = _exists_exactly if _case_variants(cur, orig) else os.path.lexists
        if exists(cur) and not exists(orig) and (q is None or exists(q)):
            return "done", "中斷時尚未還原"
        if q is None:
            if not (exists(orig) and not exists(cur)):
                return "done", f"需要人工確認：{op.src_rel_path} 與 {op.dst_rel_path} 同時存在或同時不存在"
            note = "已還原（中斷前已搬回，已補記索引）"
        elif exists(orig) and not exists(cur) and exists(q):
            restore_item(self, item)  # 已搬回、被取代的舊檔還在隔離區：補做剩下的一半
            note = "已還原（中斷時只完成一半，已把被取代的舊檔放回原位）"
        elif exists(orig) and exists(cur) and not exists(q):
            item.restored_at = utcnow()
            note = "已還原（中斷前已完成，已補記索引）"
        else:
            return "done", f"需要人工確認：還原 {op.dst_rel_path} 時中斷，檔案狀態不一致"
        self._reindex_undone(op, e, parent)
        return "undone", note

    # ---- 中斷復原（D26）-----------------------------------------------

    def recover_op(self, op: PlanOp) -> tuple[str, str]:
        """判斷中斷時正在做的那一步：("done", 說明) 表示已完成並補記索引；("failed", 說明) 表示未完成。
        判斷依據是索引（尚未改寫，仍是執行前的位置）與檔案系統的實況。"""
        exists = os.path.lexists
        if op.op == "mkdir":
            dst = self.path(op.dst_rel_path)
            self._check_inside(dst)
            if not os.path.isdir(dst) or fsops.is_link(dst):
                return "failed", "中斷時尚未執行"
            parent = self._entry(_parent(op.dst_rel_path))
            if self._entry(op.dst_rel_path) is None and parent is not None:
                self._add_dir_entry(op, parent, dst)
            return "done", "已完成（中斷前已建立資料夾，已補記索引）"
        e = self._entry_of(op.entry_id)
        if e is None or e.rel_path != op.src_rel_path:
            return "failed", "索引中的來源已改變，需要人工確認"
        src = self.path(e.rel_path)
        self._check_inside(src, self.path(self.quarantine_rel(e.rel_path if op.op == "remove" else op.dst_rel_path)))
        if op.op == "remove" and op.permanent:
            q = self.path(self.quarantine_rel(e.rel_path))
            if exists(src) and not exists(q):
                return "failed", "中斷時尚未執行"
            if not exists(src) and exists(q):
                # 已移入、還沒刪除：不自動刪除，留在 .fileatlasdelete 等同安全移除，由人決定是否 purge
                left = self._left_of(op, e, q)
                self._record_quarantine(op, e, "delete")
                if left is not None:
                    item = self._quarantined(op, "delete")
                    item.hash, item.seal = left, None
                return "done", (f"中斷時已移入 {self.quarantine_rel(e.rel_path)}、尚未永久刪除；"
                                "確認後請用 fileatlas quarantine purge 刪除")
            if not exists(src) and not exists(q):
                self._record_quarantine(op, e, "delete", change_type="deleted")
                self._quarantined(op, "delete").purged_at = utcnow()
                return "done", "已完成（中斷前已永久刪除，已補記索引）"
            return "failed", f"需要人工確認：來源與 {self.quarantine_rel(e.rel_path)} 同時存在"
        if op.op == "remove":
            q = self.path(self.quarantine_rel(e.rel_path))
            if not exists(src) and exists(q):
                self._record_quarantine(op, e, "remove")
                return "done", "已完成（中斷前已移入隔離區，已補記索引）"
            if exists(src) and not exists(q):
                return "failed", "中斷時尚未執行"
            return "failed", f"需要人工確認：來源與隔離區（{self.quarantine_rel(e.rel_path)}）的狀態不一致"
        parent_rel = _parent(op.dst_rel_path)
        parent = self._entry(parent_rel)
        dst = os.path.join(self.path(parent_rel), os.path.basename(src) if op.op == "move"
                           else op.dst_rel_path.rpartition("/")[2])
        self._check_inside(dst)
        if self._put_back_tmp(dst, src, e, op.expect_size, op.expect_hash):
            return "failed", "中斷在改名途中，已改回原名"
        if _case_variants(src, dst):  # 不分大小寫的磁碟上，兩個名稱都「存在」：要看實際的名稱是哪一個
            exists = _exists_exactly
        moved = not exists(src) and exists(dst)
        if moved and e.kind == "file" and not self._same_content(dst, op.expect_size, op.expect_hash, e):
            return "failed", f"需要人工確認：目的地的檔案大小或內容與預期不同（{op.dst_rel_path}）"
        if moved and e.kind != "file" and not self._arrived(op, e, dst):
            return "failed", f"需要人工確認：目的地的項目與預期不同（{op.dst_rel_path}）"
        if op.replace_entry_id is None:
            if moved and parent is not None:
                self._reindex_done(op, e, parent)
                return "done", "已完成（中斷前已搬移，已補記索引）"
            if exists(src) and not exists(dst):
                return "failed", "中斷時尚未執行"
            return "failed", f"需要人工確認：來源與目的地同時存在或同時不存在（{op.src_rel_path} → {op.dst_rel_path}）"
        old = self._entry_of(op.replace_entry_id)
        old_rel = old.rel_path if old is not None else op.dst_rel_path  # 不分大小寫的 target 上，大小寫可能不同
        old_path = self.path(old_rel)
        q = self.path(self.quarantine_rel(old_rel))
        if exists(src) and not exists(q):
            return "failed", "中斷時尚未執行"
        if exists(src) and exists(q) and not exists(old_path):
            q_st = os.lstat(q)
            same = self._same_file(q_st, op.replace_seal)
            if not self._same_content(q, op.replace_size, op.replace_hash, old) or same is not None and not same(q):
                return "failed", (f"需要人工確認：{self.quarantine_rel(old_rel)} 的內容與被取代的舊檔不同，"
                                  "沒有放回原位")
            self.move(q, old_path, q_st)  # 舊檔已移入隔離區、新檔還沒搬入：放回原位，回到執行前的狀態
            return "failed", "中斷時只完成一半，已把被取代的舊檔放回原位"
        if moved and exists(q) and old is not None and parent is not None:
            self._record_quarantine(op, old, "replace")
            self._reindex_done(op, e, parent)
            return "done", "已完成（中斷前已取代，已補記索引）"
        return "failed", f"需要人工確認：取代 {op.dst_rel_path} 時中斷，檔案狀態不一致"

    def _arrived(self, op: PlanOp, e: Entry, path: str) -> bool:
        """中斷後，目的地的資料夾或連結是不是搬過去的那一個。沒有紀錄（升級前中斷的）時無從比對。"""
        if not op.seal:
            return True
        st = os.lstat(path)
        if fsops.is_link(path) != (op.seal["kind"] == "symlink"):
            return False
        if op.seal["kind"] == "symlink":
            return os.readlink(path) == op.seal.get("to")
        if same_inode(op.seal, st, self.cfg.inode_stable):
            return True
        try:  # 沒有 inode 可以比，或搬移後會變（見 _still_moved）
            self._check_contents(e, self._list(path, e.rel_path), read_all=False)
        except OpFailed:
            return False
        return True

    def _left_of(self, op: PlanOp, e: Entry, path: str) -> str | None:
        """永久移除刪到一半中斷時，剩下的項目的指紋；沒有刪過（和搬動前相同），或有索引以外、改過的項目時為 None
        （沿用搬動前的參考值，之後的 purge 與還原會拒絕）。"""
        if e.kind != "dir" or not op.seal or "meta" not in op.seal or fsops.is_link(path):
            return None
        items = folder_items(path)
        if items_digest(items) == op.seal["meta"]:
            return None
        known = {unicodedata.normalize("NFC", x.rel_path): x for x in _subtree(self.s, self.target.id, e.rel_path)}
        for i in items:
            x = known.get(f"{e.rel_path}/{normalize_name(i.rel).name}")
            if x is None or st_mod.S_ISDIR(i.st.st_mode) != (x.kind == "dir") or x.kind != "dir" and (
                    i.st.st_size, clamp_ns(i.st.st_mtime_ns)) != (x.size, x.mtime_ns):
                return None
        return items_digest(items)

    def _same_content(self, path: str, size: int | None, digest: str | None, by: Entry | None) -> bool:
        """中斷後要確認是不是同一個檔案（D26）：大小相同；有 hash 時 hash 也要相同。by：hash 的算法。"""
        st = os.stat(path, follow_symlinks=False)
        if not st_mod.S_ISREG(st.st_mode) or st.st_size != size:
            return False
        return not digest or by is None or self.file_hash(path, st.st_size, by) == digest

    def _put_back_tmp(self, dst: str, src: str, e: Entry, size: int | None, digest: str | None) -> bool:
        """只改大小寫的改名分兩段（fsops.move）：中斷在中間時檔案停在暫存名稱，把它改回 src。"""
        tmp = dst + fsops.TMP_SUFFIX
        if not _case_variants(src, dst) or os.path.lexists(src) or os.path.lexists(dst) or not os.path.lexists(tmp):
            return False
        st = os.lstat(tmp)
        same = self._same_content(tmp, size, digest, e) if e.kind == "file" else (
            st_mod.S_ISDIR(st.st_mode) == (e.kind == "dir"))
        if not same:
            raise OpFailed(f"改名途中的暫存檔 {os.path.basename(tmp)} 的內容與預期不同，沒有改回原名")
        self.move(tmp, src, st)
        return True


def _case_variants(a: str, b: str) -> bool:
    return a != b and a.casefold() == b.casefold()


def _exists_exactly(path: str) -> bool:
    """path 是否存在，而且磁碟上的名稱（含大小寫）就是這一個；Unicode 的寫法由檔案系統決定，不比較。"""
    parent, name = os.path.split(path)
    return os.path.lexists(path) and normalize_name(name).name in (normalize_name(n).name for n in os.listdir(parent))


def keep_rest(item: QuarantineItem, path: str, before: list[FolderItem]) -> None:
    """刪除中途失敗的資料夾：以剩下的項目為準，才能重試。before：開始刪除時確認過的內容；
    剩下的必須都在其中，否則保留原本的紀錄，之後的比對會拒絕（有人放進或改了東西）。"""
    try:
        if fsops.is_link(path):
            return
        rest = folder_items(path)
    except OSError:
        return  # 已經不存在，或有讀不到的項目：不知道剩下什麼，保留原本的紀錄
    known = {tuple(i.row()) for i in before}
    if len(rest) < len(before) and all(i.junk or tuple(i.row()) in known for i in rest):
        item.hash, item.seal = items_digest(rest), None


def check_quarantined(ctx: _Context, item: QuarantineItem, action: str) -> os.stat_result:
    """確認隔離區中的項目仍是當初移入的那一個：存在、類型相同；檔案的大小與 hash 也相同，
    資料夾底下的項目（路徑、類型、大小、修改時間）也相同（D28）。清除與還原之前都要確認：
    能寫入隔離區的人不一定能寫入原位置，還原不能變成把別的內容送進去的途徑。
    還原時再和移入前的參考值比對（_check_sealed）。比對過的資料夾內容留在 ctx.items。"""
    ctx.items = None
    path = ctx.path(item.quarantine_rel_path)
    fsops.refuse_links(os.path.dirname(path), ctx.path(""))
    try:
        st = os.lstat(path)
    except FileNotFoundError as exc:
        raise OpFailed(f"隔離區中找不到 #{item.id}：{item.quarantine_rel_path}") from exc
    if item.kind == "dir":
        if not st_mod.S_ISDIR(st.st_mode) or fsops.is_link(path):
            raise OpFailed(f"#{item.id} 已不是資料夾，拒絕{action}")
        ctx.items = folder_items(path)
        if item.hash and items_digest(ctx.items) != item.hash:  # NULL：舊版移入的，沒有紀錄可以比對
            raise OpFailed(f"#{item.id} 的內容與移入時不同（有檔案被新增、修改或刪除），拒絕{action}："
                           f"{item.quarantine_rel_path}。請先把要保留的檔案移走，再手動刪除這個資料夾")
        return st
    if item.kind != "file":  # 連結：還原與刪除的都是連結本身
        if not fsops.is_link(path):
            raise OpFailed(f"#{item.id} 的類型與移入時不同，拒絕{action}：{item.quarantine_rel_path}")
        return st
    if not st_mod.S_ISREG(st.st_mode) or (item.size is not None and st.st_size != item.size):
        raise OpFailed(f"#{item.id} 的大小與移入時不同，拒絕{action}：{item.quarantine_rel_path}")
    if item.hash and ctx.file_hash(path, st.st_size, item) != item.hash:
        hint = ("。這個項目由舊版移入，沒有記下部分 hash 的取樣大小；若改過 partial_hash_chunk_mib，請先改回原本的值再試"
                if item.hash_partial and item.hash_chunk is None else "")
        raise OpFailed(f"#{item.id} 的內容與移入時不同（hash 不符），拒絕{action}：{item.quarantine_rel_path}{hint}")
    return st


def check_restorable(ctx: _Context, item: QuarantineItem | None) -> os.stat_result:
    """可以還原時回傳項目目前的狀態。"""
    if item is None or item.restored_at or item.purged_at:
        raise OpFailed("隔離項目已還原或已清除")
    if ctx._entry(_parent(item.original_rel_path)) is None:
        raise OpFailed(f"原本的上層資料夾已不存在：{_parent(item.original_rel_path) or '/'}")
    st = check_quarantined(ctx, item, "還原")
    _check_sealed(ctx, item, st)
    return st


def _check_sealed(ctx: _Context, item: QuarantineItem, st: os.stat_result) -> None:
    """還原前和移入隔離區之前記下的參考值比對。內容不同一律拒絕；沒有完整紀錄（舊版移入、檔案太大等）時無法確認，
    由使用者檢查後以 accept_unverified 還原。"""
    path, seal = ctx.path(item.quarantine_rel_path), item.seal or {}
    changed = OpFailed(f"#{item.id} 的內容與移入時不同，拒絕還原：{item.quarantine_rel_path}")
    detail = None
    if item.kind == "dir":
        if "meta" in seal:
            found = compare_folder(seal, ctx.items, lambda i: ctx.file_sha256(i.full, i.st.st_size))
            if found == "changed":
                raise changed
            if found is None:
                return
            if found == "extra":
                detail = "系統自動產生的項目（例如 desktop.ini）和移入時不同：" + "、".join(
                    [i.rel for i in ctx.items if i.junk][:10])
    elif item.kind == "file":
        if seal.get("sha256"):
            if ctx.file_sha256(path, st.st_size) != seal["sha256"]:
                raise changed
            return
    elif "to" in seal:
        if os.readlink(path) != seal["to"]:
            raise OpFailed(f"#{item.id} 指向的位置與移入時不同，拒絕還原：{item.quarantine_rel_path}")
        return
    if not ctx.accept_unverified:
        why = "多了或改變了系統自動產生的項目" if detail else "沒有移入時的完整內容紀錄，無法確認有沒有被換過"
        raise Unverified(f"#{item.id} {why}：{item.quarantine_rel_path}", detail)


def restore_item(ctx: _Context, item: QuarantineItem | None) -> None:
    st = check_restorable(ctx, item)
    src = ctx.path(item.quarantine_rel_path)
    dst = ctx.original_path(item)
    ctx._check_inside(dst)
    ctx._check_dest(dst)
    ctx.move(src, dst, st, ctx.items)
    item.restored_at = utcnow()
