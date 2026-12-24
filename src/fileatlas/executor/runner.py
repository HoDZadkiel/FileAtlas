"""Executor：執行已核准的 Plan，並直接更新索引。

每個操作：標為 running 並 commit → Validator 以檔案系統實況重新檢查（含 hash）→ 執行 →
立即更新索引並標為 done（Journal）。遇到第一個失敗就停止；已完成的部分保留紀錄，可用 undo 逆序還原。
行程在 running 期間中斷時，recover() 依檔案系統判斷那一步是否完成（D26）。

索引是直接改寫，而不是事後重新掃描：Executor 確切知道每個項目從哪裡到哪裡，
所以搬移沿用原 entry id、整棵子樹改路徑，歷史記為 moved（move_method=executor、plan_id）。
"""

from __future__ import annotations

import os
import stat as st_mod
import unicodedata
from datetime import UTC, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import Settings
from fileatlas.executor import fsops
from fileatlas.executor.paths import folder_digest, is_within, item_mismatch, mount_mismatch, real_path
from fileatlas.extractors.base import ExtractOptions
from fileatlas.extractors.plugins.hashing import content_hash
from fileatlas.extractors.reader import BoundedReader
from fileatlas.perms import Perms
from fileatlas.platform.fs import (
    classify_os_error,
    disk_total_bytes,
    is_network_path,
    open_readonly,
)
from fileatlas.platform.names import split_ext
from fileatlas.store.audit import record_blocked, record_op
from fileatlas.store.models import (
    Entry,
    EntryHistory,
    Plan,
    PlanOp,
    QuarantineItem,
    ScanRun,
    ScanTarget,
    utcnow,
)
from fileatlas.surveyor.lease import release_interrupted_scans
from fileatlas.surveyor.rules import Rules
from fileatlas.store.paths import under
from fileatlas.store.tree import sensitive_inside, tree_digest
from fileatlas.surveyor.runner import delete_subtrees, recompute_aggregates
from fileatlas.surveyor.tags import recompute_rule_tags

# 執行中的 Plan 超過這段時間沒有心跳，才視為行程已中斷（每一步只是同磁碟 rename 加上 hash 驗證）
STALE_EXECUTION = timedelta(minutes=10)


class ExecutorError(Exception):
    """整份 Plan 無法開始執行。"""


class OpFailed(Exception):
    """單一操作驗證或執行失敗。"""


class DeleteFailed(OpFailed):
    """永久移除已移入隔離區但刪不掉：這一步算失敗，但隔離紀錄與索引的變更要保留（檔案已不在原位）。"""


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
        if plan.status not in from_statuses:
            raise ExecutorError(f"plan {plan_id} 狀態為 {plan.status}，不能執行此動作")
        release_interrupted_scans(s, plan.target_id)
        running = s.scalar(select(ScanRun.id).where(ScanRun.target_id == plan.target_id, ScanRun.status == "running"))
        if running is not None:
            raise ExecutorError(f"target 正在掃描（run {running}），請稍後再試")
        other = s.scalar(select(Plan.id).where(Plan.target_id == plan.target_id, Plan.status == "executing"))
        if other is not None:
            raise ExecutorError(f"plan {other} 正在執行")
        # 以條件更新取得鎖：同時有兩個 worker 時只有一個會成功
        # 心跳一併寫入：recover() 只處理心跳過期的 executing（execute 與 undo 都適用）
        res = s.execute(update(Plan).where(Plan.id == plan_id, Plan.status == plan.status)
                        .values(status="executing", heartbeat_at=utcnow()))
        if res.rowcount != 1:
            raise ExecutorError(f"plan {plan_id} 已被其他 worker 取走")
        s.commit()
        s.refresh(plan)
        return plan

    # ---- 執行 ---------------------------------------------------------

    def execute(self, plan_id: int) -> str:
        """執行已核准的 Plan，回傳最終狀態。"""
        with self._sf() as s:
            plan = self._acquire(s, plan_id, ("approved",))
            target = s.get(ScanTarget, plan.target_id)
            ops = list(s.scalars(select(PlanOp).where(PlanOp.plan_id == plan.id).order_by(PlanOp.seq)))
            try:
                ctx = _Context(s, self._settings, target, plan)
                self._check_mode(ctx, ops)
                ctx.check_mounts()
                ctx.check_items(ops)
            except (ExecutorError, KeyError) as exc:
                plan.status, plan.notes = "failed", f"未執行：{exc}"
                record_blocked(s, plan, str(exc))
                s.commit()
                return plan.status
            done = 0
            for op in ops:
                if op.status != "pending":
                    continue
                op.status, plan.heartbeat_at = "running", utcnow()
                s.commit()  # 先記下「正在做這一步」，中斷後 recover() 才知道要檢查哪一步
                try:
                    ctx.apply(op)
                    op.status, op.error, op.executed_at = "done", None, utcnow()
                    done += 1
                    record_op(s, plan, op, "execute", "ok", None)
                    s.commit()  # Journal：每完成一步立即寫入，行程中斷也知道做到哪裡
                except (OpFailed, fsops.FsOpError, OSError) as exc:
                    if not isinstance(exc, DeleteFailed):
                        s.rollback()
                    op = s.get(PlanOp, op.id)
                    if isinstance(exc, OSError) and classify_os_error(exc) == "network":
                        return self._suspend(s, plan_id, op, exc, "執行")
                    op.status, op.error = "failed", str(exc)
                    record_op(s, s.get(Plan, plan_id), op, "execute", "error", str(exc))
                    break
            plan = s.get(Plan, plan_id)
            failed = any(o.status == "failed" for o in s.scalars(select(PlanOp).where(PlanOp.plan_id == plan_id)))
            plan.status = "succeeded" if not failed else ("partially_done" if done else "failed")
            plan.executed_at = utcnow()
            recompute_aggregates(s, target.id)
            recompute_rule_tags(s, target.id, ctx.cfg)  # 搬移或改名可能改變依路徑的標籤
            s.commit()
            return plan.status

    @staticmethod
    def _suspend(s: Session, plan_id: int, op: PlanOp, exc: OSError, action: str) -> str:
        """執行或 undo 中共享斷線（M12）：不把這一步當一般失敗、也不繼續下一步。這一步維持 running、Plan 維持
        executing，心跳清空讓下一次 recover() 立即處理；recover 會先確認掛載已恢復，再依 D26 以實況判斷。"""
        op.error = f"共享斷線，已停止{action}，待掛載恢復後復原：{exc}"
        plan = s.get(Plan, plan_id)
        plan.heartbeat_at = None
        plan.notes = (plan.notes or "") + f"｜{action}中斷線，待復原"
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

    # ---- undo ---------------------------------------------------------

    def undo(self, plan_id: int, op_seq: int | None = None) -> str:
        """逆序還原已完成的操作；指定 op_seq 時只還原那一步（D29）。
        mkdir 建立的資料夾不會被刪除（undo 不刪除任何東西）。"""
        from fileatlas.surveyor.runner import ScanRunner

        restored_any = False
        with self._sf() as s:
            self._precheck_mounts(s, plan_id)
            plan = self._acquire(s, plan_id, ("succeeded", "partially_done", "failed"))
            target = s.get(ScanTarget, plan.target_id)
            ctx = _Context(s, self._settings, target, plan)
            q = select(PlanOp).where(PlanOp.plan_id == plan.id, PlanOp.status == "done")
            if op_seq is not None:
                q = q.where(PlanOp.seq == op_seq)
            ops = list(s.scalars(q.order_by(PlanOp.seq.desc())))
            if op_seq is not None and (not ops or ops[0].op == "mkdir" or ops[0].permanent):
                plan.status = "partially_done"  # 釋放鎖；狀態下面依實際剩下的操作重算
                s.commit()
                self._settle(s, plan)
                raise ExecutorError(f"plan {plan_id} 沒有已完成、可還原的第 {op_seq} 步")
            if not ops:
                plan.status = "partially_done"  # 同上；什麼都沒執行過，不標成 undone
                s.commit()
                self._settle(s, plan)
                raise ExecutorError(f"plan {plan_id} 沒有已完成的操作，不需要還原")
            if any(o.permanent for o in ops) and all(o.permanent or o.op == "mkdir" for o in ops):
                plan.status = "partially_done"  # 同上；不標成 undone，免得以為檔案回來了（D42）
                s.commit()
                self._settle(s, plan)
                raise ExecutorError(f"plan {plan_id} 的檔案已永久刪除，沒有可還原的操作")
            failed = False
            for op in ops:
                plan.heartbeat_at = utcnow()
                if op.op == "mkdir":
                    op.status, op.error = "skipped", "undo 不刪除資料夾；若不需要請自行移除"
                    s.commit()
                    continue
                if op.permanent:
                    op.status, op.error = "skipped", "永久移除無法還原（D42）"
                    s.commit()
                    continue
                # 先記下「正在還原這一步」：running 且 executed_at 已有值，recover() 依此判斷是還原中斷（D26）
                op.status = "running"
                s.commit()
                try:
                    restored_any |= ctx.revert(op)
                    op.status, op.error, op.undone_at = "undone", None, utcnow()
                    record_op(s, plan, op, "undo", "ok", None)
                    s.commit()
                except (OpFailed, fsops.FsOpError, OSError) as exc:
                    s.rollback()
                    op = s.get(PlanOp, op.id)
                    if isinstance(exc, OSError) and classify_os_error(exc) == "network":
                        return self._suspend(s, plan_id, op, exc, "還原")
                    op.status, op.error = "done", f"undo 失敗：{exc}"
                    record_op(s, s.get(Plan, plan_id), op, "undo", "error", str(exc))
                    failed = True
                    break
            plan = s.get(Plan, plan_id)
            if op_seq is not None:
                self._settle(s, plan)
                plan.notes = (plan.notes or "") + (f"｜第 {op_seq} 步 undo 失敗" if failed else f"｜已 undo 第 {op_seq} 步")
            else:
                plan.status = "partially_done" if failed else "undone"
                plan.notes = (plan.notes or "") + (
                    "｜undo 中途失敗" if failed else
                    "｜已 undo，但永久刪除的部分無法還原" if any(o.permanent for o in ops) else "｜已 undo")
            recompute_aggregates(s, target.id)
            recompute_rule_tags(s, target.id, ctx.cfg)  # 搬移或改名可能改變依路徑的標籤
            s.commit()
            status = plan.status
        if restored_any:
            # 從隔離區還原的項目在移入時已自索引移除，重新掃描一次讓它們回到索引
            ScanRunner(self._sf, self._settings).run(target.name, trigger="executor")
        return status


    def _precheck_mounts(self, s: Session, plan_id: int) -> None:
        """取得鎖之前確認掛載一致，失敗時 Plan 維持原狀態。"""
        plan = s.get(Plan, plan_id)
        if plan is not None:
            _Context(s, self._settings, s.get(ScanTarget, plan.target_id), plan).check_mounts()

    @staticmethod
    def _settle(s: Session, plan: Plan) -> None:
        """依各操作的狀態重算 Plan 狀態（單步 undo 與中斷復原之後）。"""
        statuses = {o.status for o in s.scalars(select(PlanOp).where(PlanOp.plan_id == plan.id))}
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
            q = select(Plan).where(Plan.status == "executing")
            if plan_id is not None:
                q = q.where(Plan.id == plan_id)
            for plan in list(s.scalars(q)):
                beat = _aware(plan.heartbeat_at)
                if not force and beat is not None and utcnow() - beat < STALE_EXECUTION:
                    reports.append((f"plan {plan.id}：仍在執行中（最後心跳 {beat:%H:%M:%S}），未處理", None))
                    continue
                target = s.get(ScanTarget, plan.target_id)
                try:
                    ctx = _Context(s, self._settings, target, plan)
                except KeyError:  # 沒有設定就不知道根目錄與規則；不能讓 worker 因此停擺，等設定加回來再復原
                    reports.append((f"plan {plan.id}：未處理，設定檔中沒有 target「{target.name}」", None))
                    continue
                try:
                    ctx.check_mounts()
                except ExecutorError as exc:
                    reports.append((f"plan {plan.id}：未處理，{exc}", None))
                    continue
                lines = []
                for op in s.scalars(select(PlanOp).where(PlanOp.plan_id == plan.id).order_by(PlanOp.seq)):
                    if op.status == "running" and op.executed_at is not None:  # undo 中斷
                        outcome, note = ctx.recover_undo(op)
                        op.status, op.error = outcome, None if outcome == "undone" else note
                        if outcome == "undone":
                            op.undone_at = utcnow()
                        lines.append(f"#{op.seq} 還原 {op.op}：{note}")
                    elif op.status == "running":
                        outcome, note = ctx.recover_op(op)
                        if outcome == "done":
                            op.status, op.error, op.executed_at = "done", None, utcnow()
                        else:
                            op.status, op.error = "failed", note
                        lines.append(f"#{op.seq} {op.op}：{note}")
                    elif op.status == "pending":
                        op.status, op.error = "skipped", "執行中斷，未執行"
                s.flush()
                self._settle(s, plan)
                plan.notes = (plan.notes or "") + "｜執行中斷後已復原"
                recompute_aggregates(s, target.id)
                recompute_rule_tags(s, target.id, ctx.cfg)
                s.commit()
                reports.append((f"plan {plan.id}（{target.name}）→ {plan.status}" + "".join(f"\n  {x}" for x in lines),
                                target.name))
        return reports


class _Context:
    """單一 Plan 執行期間的共用狀態與每種操作的實作。"""

    def __init__(self, s: Session, settings: Settings, target: ScanTarget, plan: Plan) -> None:
        self.s, self.target, self.plan = s, target, plan
        self.cfg = settings.target(target.name)
        self.root = self.cfg.write_root  # D33：Executor 只用 exec_root（未設定時等於 root）
        self.rules = Rules(self.cfg, target.case_sensitive)
        self.opts = ExtractOptions.from_target(self.cfg)

    def path(self, rel: str) -> str:
        return real_path(self.s, self.target.id, self.root, rel)

    def check_mounts(self) -> None:
        """動任何檔案之前：確認掛載還在（M12）；有設定 exec_root 時再確認它與 root 指向同一份資料（D33）。"""
        self._check_available()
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

    # ---- Validator ----------------------------------------------------

    def _check_inside(self, *paths: str) -> None:
        for p in paths:
            if not is_within(self.root, os.path.dirname(p)):
                raise OpFailed(f"路徑經由連結指向被管理目錄以外，拒絕執行：{p}")

    def _check_source(self, op: PlanOp) -> tuple[Entry, str]:
        e = self.s.get(Entry, op.entry_id)
        if e is None or e.rel_path != op.src_rel_path:
            raise OpFailed(f"索引中的來源已不在 {op.src_rel_path}（請重新掃描並重新提出 Plan）")
        if e.is_sensitive or self.rules.evaluate(e.rel_path, e.kind).sensitive:
            raise OpFailed("敏感檔不能被操作")
        src = self.path(e.rel_path)
        try:
            st = os.stat(src, follow_symlinks=False)
        except FileNotFoundError as exc:
            raise OpFailed(f"來源不存在：{e.rel_path}") from exc
        kind = "dir" if st_mod.S_ISDIR(st.st_mode) else "file" if st_mod.S_ISREG(st.st_mode) else "symlink"
        if kind != op.kind:
            raise OpFailed(f"來源類型已改變：{e.rel_path}")
        if kind == "dir":
            found = sensitive_inside(self.s, e) or self._sensitive_on_disk(e.rel_path, src)
            if found:
                raise OpFailed(f"資料夾內有敏感檔，不能操作：{found}")
        self._check_idle(st, e.rel_path)
        if kind == "file" and (st.st_size, st.st_mtime_ns) != (op.expect_size, op.expect_mtime_ns):
            raise OpFailed(f"來源內容已變更（大小或修改時間不同）：{e.rel_path}")
        if kind == "file" and op.expect_hash:
            self._check_hash(src, st.st_size, op.expect_hash, e.hash_partial, e.rel_path)
        return e, src

    def _sensitive_on_disk(self, rel: str, path: str) -> str | None:
        """資料夾底下第一個敏感檔（只看名稱）：上次掃描之後才出現的也要擋下。排除規則內的項目與掃描時一樣略過。"""
        for dirpath, dirnames, filenames in os.walk(path):
            sub = os.path.relpath(dirpath, path).replace(os.sep, "/")
            base = rel if sub == "." else f"{rel}/{sub}"
            for name in filenames:
                child = unicodedata.normalize("NFC", f"{base}/{name}")
                if self.rules.evaluate(child, "file").sensitive:
                    return child
            dirnames[:] = [n for n in dirnames
                           if not self.rules.evaluate(unicodedata.normalize("NFC", f"{base}/{n}"), "dir").excluded]
        return None

    def _check_idle(self, st: os.stat_result, rel: str) -> None:
        """min_idle_minutes：以實際的 mtime 再確認一次（資料夾只看本身，不逐檔遞迴）。"""
        cutoff = self.cfg.idle_cutoff_ns()
        if cutoff is not None and st.st_mtime_ns > cutoff:
            raise OpFailed(f"最近 {self.cfg.min_idle_minutes} 分鐘內有修改，可能有人正在使用：{rel}")

    def file_hash(self, path: str, size: int, partial: bool | None) -> str:
        with open_readonly(path) as f:
            return content_hash(BoundedReader(f, size, size), size, self.opts, partial=partial)[0]

    def _check_hash(self, path: str, size: int, expect: str, partial: bool, rel: str) -> None:
        # 大小與修改時間相同、但內容被保留 mtime 的工具改寫時，只有 hash 看得出來（D28）
        if self.file_hash(path, size, partial) != expect:
            raise OpFailed(f"內容與提出 Plan 時不同（hash 不符）：{rel}")

    def _check_replaced(self, op: PlanOp) -> tuple[Entry, str]:
        """被取代的既有檔案：仍在目的地、未被改動。"""
        old = self.s.get(Entry, op.replace_entry_id)
        if old is None or old.rel_path != op.dst_rel_path or old.kind != "file":
            raise OpFailed(f"要被取代的檔案已不在 {op.dst_rel_path}")
        if old.is_sensitive or self.rules.evaluate(old.rel_path, "file").sensitive:
            raise OpFailed("敏感檔不能被取代")
        path = self.path(old.rel_path)
        try:
            st = os.stat(path, follow_symlinks=False)
        except FileNotFoundError as exc:
            raise OpFailed(f"要被取代的檔案不存在：{old.rel_path}") from exc
        if not st_mod.S_ISREG(st.st_mode) or (st.st_size, st.st_mtime_ns) != (op.replace_size, op.replace_mtime_ns):
            raise OpFailed(f"要被取代的檔案已變更：{old.rel_path}")
        self._check_idle(st, old.rel_path)
        if op.replace_hash:
            self._check_hash(path, st.st_size, op.replace_hash, old.hash_partial, old.rel_path)
        return old, path

    def _check_dest(self, dst: str, src: str | None = None) -> None:
        same = src is not None and fsops.is_case_variant(src, dst)
        if not same and os.path.lexists(dst):
            raise OpFailed(f"目的地已存在：{dst}")

    # ---- 操作 ---------------------------------------------------------

    def apply(self, op: PlanOp) -> None:
        getattr(self, f"_op_{op.op}")(op)

    def _op_mkdir(self, op: PlanOp) -> None:
        parent_rel = _parent(op.dst_rel_path)
        parent = self._entry(parent_rel)
        if parent is None or parent.kind != "dir":
            raise OpFailed(f"上層資料夾不在索引中：{parent_rel or '/'}")
        dst = self.path(op.dst_rel_path)
        self._check_inside(dst)
        self._check_dest(dst)
        fsops.make_dir(dst)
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
        e, src = self._check_source(op)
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
        if op.replace_entry_id is None:
            self._check_dest(dst, src)
            fsops.move(src, dst)
        else:
            old, old_path = self._check_replaced(op)
            q_path = self.path(self.quarantine_rel(old.rel_path))
            self._check_inside(q_path)
            self._check_dest(q_path)
            self._quarantine_parents(q_path)
            fsops.move(old_path, q_path)  # 先把舊檔移入隔離區
            try:
                fsops.move(src, dst)
            except Exception:
                fsops.move(q_path, old_path)  # 搬入失敗：舊檔放回原位，回到執行前的狀態
                raise
            self._record_quarantine(op, old, "replace")
        self._reindex_move(e, op.dst_rel_path, parent, renamed=op.op == "rename")
        self._history(e.id, "moved", e.kind, op.src_rel_path, op.dst_rel_path, size=e.size, hash_=e.hash_xx)

    def _reindex_move(self, e: Entry, new_rel: str, parent: Entry, renamed: bool) -> None:
        old_rel = e.rel_path
        delta = parent.depth + 1 - e.depth
        for r in _subtree(self.s, self.target.id, old_rel):
            r.rel_path = new_rel + r.rel_path[len(old_rel):]
            r.depth += delta
        e.parent_id = parent.id
        if renamed:
            e.name = new_rel.rpartition("/")[2]
            e.name_raw, e.name_encoding_ok = None, True
            e.ext = split_ext(e.name) if e.kind == "file" else ""
        e.last_changed_run_id = None
        self.s.flush()

    def quarantine_rel(self, rel: str) -> str:
        return f"{self.cfg.quarantine_dir}/{self.plan.id}/{rel}"

    def _quarantine_parents(self, path: str) -> None:
        fsops.make_quarantine_root(self.path(self.cfg.quarantine_dir))
        fsops.make_parents(path)

    def _op_remove(self, op: PlanOp) -> None:
        if op.permanent:
            return self._op_delete(op)
        e, src = self._check_source(op)
        dst = self.path(self.quarantine_rel(e.rel_path))
        self._check_inside(src, dst)
        self._check_dest(dst)
        self._quarantine_parents(dst)
        fsops.move(src, dst)
        self._record_quarantine(op, e, "remove")

    def _op_delete(self, op: PlanOp) -> None:
        """永久移除（D42）：先確認磁碟上的內容與索引完全相同（檔案逐一比對 hash，資料夾底下不能有索引以外的
        東西），且與提出 Plan 時相同，再移入 .fileatlasdelete 並立即刪除。移入與刪除之間中斷時，項目留在
        .fileatlasdelete（等同安全移除），recover() 會說明；刪不掉時同樣留在那裡並建立隔離紀錄。"""
        e, src = self._check_source(op)
        self._check_inside(src)
        if e.kind == "file" and not op.expect_hash:
            raise OpFailed(f"索引中沒有內容 hash，無法在刪除前比對，拒絕永久刪除：{e.rel_path}")
        if e.kind == "dir":
            self._check_tree(e, src)
            # 只比對索引不夠：提出或核准之後的變動可能已被掃描進索引
            if tree_digest(self.s, e) != op.expect_hash:
                raise OpFailed(f"資料夾的內容與提出 Plan 時不同，拒絕永久刪除（請重新提出 Plan）：{e.rel_path}")
        dst = self.path(self.quarantine_rel(e.rel_path))
        self._check_inside(dst)
        self._check_dest(dst)
        self._quarantine_parents(dst)
        fsops.move(src, dst)
        self._purge_now(op, e)

    def _purge_now(self, op: PlanOp, e: Entry) -> None:
        q_root = self.path(f"{self.cfg.quarantine_dir}/{self.plan.id}")
        q_rel = self.quarantine_rel(e.rel_path)
        try:
            fsops.purge_path(self.path(q_rel), q_root)
        except (fsops.FsOpError, OSError) as exc:
            if isinstance(exc, OSError) and classify_os_error(exc) == "network":
                raise  # 斷線：維持 running，由 recover() 依實況補記
            self._record_quarantine(op, e, "delete")
            raise DeleteFailed(f"已移入 {q_rel}，但無法永久刪除：{exc}。排除原因後請用 fileatlas quarantine purge "
                               "刪除，或用 quarantine restore 還原（資料夾可能已刪除一部分）") from exc
        self._record_quarantine(op, e, "delete", change_type="deleted")
        item = self._quarantined(op, "delete")
        item.purged_at = utcnow()

    def _check_tree(self, e: Entry, src: str) -> None:
        """資料夾底下每個檔案都要在索引中、內容未變；有索引以外的檔案（Plan 提出後才出現）、連結或敏感檔就停止。"""
        def key(rel: str) -> str:
            rel = unicodedata.normalize("NFC", rel)
            return rel if self.target.case_sensitive else rel.lower()

        indexed = {key(x.rel_path): x for x in _subtree(self.s, self.target.id, e.rel_path) if x.id != e.id}
        seen: set[str] = set()
        for dirpath, dirnames, filenames in os.walk(src):
            for name in dirnames + filenames:
                full = os.path.join(dirpath, name)
                rel = e.rel_path + "/" + os.path.relpath(full, src).replace(os.sep, "/")
                x = indexed.get(key(rel))
                if x is None:
                    raise OpFailed(f"資料夾內有不在 Plan 中的項目，拒絕永久刪除：{rel}")
                if x.is_sensitive or self.rules.evaluate(rel, x.kind).sensitive:
                    raise OpFailed(f"資料夾內有敏感檔，拒絕永久刪除：{rel}")
                st = os.stat(full, follow_symlinks=False)
                kind = "dir" if st_mod.S_ISDIR(st.st_mode) else "file" if st_mod.S_ISREG(st.st_mode) else "symlink"
                if kind != x.kind or kind == "symlink":
                    raise OpFailed(f"資料夾內的項目類型已改變或是連結，拒絕永久刪除：{rel}")
                if kind == "file":
                    if (st.st_size, st.st_mtime_ns) != (x.size, x.mtime_ns):
                        raise OpFailed(f"資料夾內的檔案已變更，拒絕永久刪除：{rel}")
                    if not x.hash_xx:
                        raise OpFailed(f"資料夾內的檔案在索引中沒有內容 hash，拒絕永久刪除：{rel}")
                    self._check_hash(full, st.st_size, x.hash_xx, x.hash_partial, rel)
                seen.add(key(rel))
        missing = set(indexed) - seen
        if missing:
            raise OpFailed(f"資料夾內的項目已與索引不同，拒絕永久刪除：{indexed[min(missing)].rel_path}")

    def _record_quarantine(self, op: PlanOp, e: Entry, reason: str, change_type: str = "quarantined") -> None:
        """記錄已移入隔離區的項目（含 hash，purge 前比對），並自索引移除。永久移除也留一筆（purged_at 有值）。"""
        now = utcnow()
        digest = e.hash_xx if e.kind == "file" else None
        if e.kind == "dir":
            try:
                digest = folder_digest(self.path(self.quarantine_rel(e.rel_path)))
            except FileNotFoundError:
                pass  # 永久移除已經刪掉了
            except OSError as exc:
                if classify_os_error(exc) == "network":
                    raise
                # 有讀不到的項目：檔案已經搬了，紀錄不能不留；purge 的畫面會說明這一項無法比對
        self.s.add(QuarantineItem(
            target_id=self.target.id, plan_id=self.plan.id, plan_op_id=op.id, entry_id=e.id, kind=e.kind,
            original_rel_path=e.rel_path, quarantine_rel_path=self.quarantine_rel(e.rel_path),
            size=e.subtree_size if e.kind == "dir" else e.size, removed_at=now,
            expires_at=now + timedelta(days=self.cfg.quarantine_days),
            hash=digest, hash_partial=bool(e.hash_partial), reason=reason,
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
        if op.op in ("move", "rename"):
            e = self.s.get(Entry, op.entry_id)
            if e is None or e.rel_path != op.dst_rel_path:
                raise OpFailed(f"項目已不在 {op.dst_rel_path}，無法還原")
            src = self.path(e.rel_path)
            orig_parent_rel = _parent(op.src_rel_path)
            parent = self._entry(orig_parent_rel)
            if parent is None:
                raise OpFailed(f"原本的上層資料夾已不存在：{orig_parent_rel or '/'}")
            dst = os.path.join(self.path(orig_parent_rel), op.src_rel_path.rpartition("/")[2] if op.op == "rename"
                               else os.path.basename(src))
            self._check_inside(src, dst)
            self._check_dest(dst, src)
            replaced = self._quarantined(op, "replace") if op.replace_entry_id is not None else None
            if op.replace_entry_id is not None:
                check_restorable(self, replaced)  # 先確認舊檔放得回來，再動檔案
            fsops.move(src, dst)
            if op.replace_entry_id is not None:
                try:
                    restore_item(self, replaced)  # 被取代的舊檔放回原位
                except Exception:
                    fsops.move(dst, src)  # 放不回來：回到執行後的狀態，與索引一致，之後才能再還原
                    raise
            self._reindex_move(e, op.src_rel_path, parent, renamed=op.op == "rename")
            self._history(e.id, "moved", e.kind, op.dst_rel_path, op.src_rel_path, size=e.size, hash_=e.hash_xx)
            return op.replace_entry_id is not None
        if op.op == "remove":
            restore_item(self, self._quarantined(op, "remove"))
            return True
        raise OpFailed(f"不支援還原 {op.op}")

    def _quarantined(self, op: PlanOp, reason: str) -> QuarantineItem | None:
        return self.s.scalar(select(QuarantineItem).where(QuarantineItem.plan_op_id == op.id,
                                                          QuarantineItem.reason == reason))

    def recover_undo(self, op: PlanOp) -> tuple[str, str]:
        """判斷 undo 中斷時正在還原的那一步：("undone", 說明) 表示已還原並補記索引；("done", 說明) 表示仍是
        執行後的狀態（可再 undo）。索引尚未改寫，仍指向執行後的位置；隔離項目也還沒標記為已還原。"""
        exists = os.path.lexists
        if op.op == "remove":
            item = self._quarantined(op, "remove")
            if item is None:
                return "done", "需要人工確認：找不到隔離紀錄"
            q, orig = self.path(item.quarantine_rel_path), self.path(item.original_rel_path)
            if exists(orig) and not exists(q):
                item.restored_at = utcnow()  # 下一次掃描會讓它回到索引
                return "undone", "已還原（中斷前已從隔離區放回）"
            if exists(q) and not exists(orig):
                return "done", "中斷時尚未還原"
            return "done", f"需要人工確認：原位置與隔離區（{item.quarantine_rel_path}）的狀態不一致"
        e = self.s.get(Entry, op.entry_id)
        parent = self._entry(_parent(op.src_rel_path))
        if e is None or e.rel_path != op.dst_rel_path or parent is None:
            return "done", "需要人工確認：索引中的項目或原本的上層資料夾已改變"
        cur, orig = self.path(op.dst_rel_path), self.path(op.src_rel_path)
        item = self._quarantined(op, "replace") if op.replace_entry_id is not None else None
        q = self.path(item.quarantine_rel_path) if item else None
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
        self._reindex_move(e, op.src_rel_path, parent, renamed=op.op == "rename")
        self._history(e.id, "moved", e.kind, op.dst_rel_path, op.src_rel_path, size=e.size, hash_=e.hash_xx)
        return "undone", note

    # ---- 中斷復原（D26）-----------------------------------------------

    def recover_op(self, op: PlanOp) -> tuple[str, str]:
        """判斷中斷時正在做的那一步：("done", 說明) 表示已完成並補記索引；("failed", 說明) 表示未完成。
        判斷依據是索引（尚未改寫，仍是執行前的位置）與檔案系統的實況。"""
        exists = os.path.lexists
        if op.op == "mkdir":
            dst = self.path(op.dst_rel_path)
            if not os.path.isdir(dst):
                return "failed", "中斷時尚未執行"
            parent = self._entry(_parent(op.dst_rel_path))
            if self._entry(op.dst_rel_path) is None and parent is not None:
                self._add_dir_entry(op, parent, dst)
            return "done", "已完成（中斷前已建立資料夾，已補記索引）"
        e = self.s.get(Entry, op.entry_id)
        if e is None or e.rel_path != op.src_rel_path:
            return "failed", "索引中的來源已改變，需要人工確認"
        src = self.path(e.rel_path)
        if op.op == "remove" and op.permanent:
            q = self.path(self.quarantine_rel(e.rel_path))
            if exists(src) and not exists(q):
                return "failed", "中斷時尚未執行"
            if not exists(src) and exists(q):
                # 已移入、還沒刪除：不自動刪除，留在 .fileatlasdelete 等同安全移除，由人決定是否 purge
                self._record_quarantine(op, e, "delete")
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
        moved = not exists(src) and exists(dst)
        if moved and e.kind == "file" and os.stat(dst).st_size != op.expect_size:
            return "failed", f"需要人工確認：目的地的檔案大小與預期不同（{op.dst_rel_path}）"
        if op.replace_entry_id is None:
            if moved and parent is not None:
                self._reindex_move(e, op.dst_rel_path, parent, renamed=op.op == "rename")
                self._history(e.id, "moved", e.kind, op.src_rel_path, op.dst_rel_path, size=e.size, hash_=e.hash_xx)
                return "done", "已完成（中斷前已搬移，已補記索引）"
            if exists(src) and not exists(dst):
                return "failed", "中斷時尚未執行"
            return "failed", f"需要人工確認：來源與目的地同時存在或同時不存在（{op.src_rel_path} → {op.dst_rel_path}）"
        old = self.s.get(Entry, op.replace_entry_id)
        old_path = self.path(op.dst_rel_path)
        q = self.path(self.quarantine_rel(op.dst_rel_path))
        if exists(src) and not exists(q):
            return "failed", "中斷時尚未執行"
        if exists(src) and exists(q) and not exists(old_path):
            fsops.move(q, old_path)  # 舊檔已移入隔離區、新檔還沒搬入：放回原位，回到執行前的狀態
            return "failed", "中斷時只完成一半，已把被取代的舊檔放回原位"
        if moved and exists(q) and old is not None and parent is not None:
            self._record_quarantine(op, old, "replace")
            self._reindex_move(e, op.dst_rel_path, parent, renamed=op.op == "rename")
            self._history(e.id, "moved", e.kind, op.src_rel_path, op.dst_rel_path, size=e.size, hash_=e.hash_xx)
            return "done", "已完成（中斷前已取代，已補記索引）"
        return "failed", f"需要人工確認：取代 {op.dst_rel_path} 時中斷，檔案狀態不一致"


def check_restorable(ctx: _Context, item: QuarantineItem | None) -> None:
    if item is None or item.restored_at or item.purged_at:
        raise OpFailed("隔離項目已還原或已清除")
    if not os.path.lexists(ctx.path(item.quarantine_rel_path)):
        raise OpFailed(f"隔離區中找不到：{item.quarantine_rel_path}")
    if ctx._entry(_parent(item.original_rel_path)) is None:
        raise OpFailed(f"原本的上層資料夾已不存在：{_parent(item.original_rel_path) or '/'}")


def restore_item(ctx: _Context, item: QuarantineItem | None) -> None:
    check_restorable(ctx, item)
    src = ctx.path(item.quarantine_rel_path)
    dst = ctx.path(item.original_rel_path)
    ctx._check_inside(dst)
    ctx._check_dest(dst)
    fsops.move(src, dst)
    item.restored_at = utcnow()
