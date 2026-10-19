"""Executor：執行已核准的 Plan，並直接更新索引。

每個操作：Validator 以檔案系統實況重新檢查 → 執行 → 立即更新索引並 commit（Journal）。
遇到第一個失敗就停止；已完成的部分保留紀錄，可用 undo 逆序還原。

索引是直接改寫，而不是事後重新掃描：Executor 確切知道每個項目從哪裡到哪裡，
所以搬移沿用原 entry id、整棵子樹改路徑，歷史記為 moved（move_method=executor、plan_id）。
"""

from __future__ import annotations

import os
import stat as st_mod
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.config import QUARANTINE_DIR, Settings
from fileatlas.executor import fsops
from fileatlas.executor.paths import is_within, real_path
from fileatlas.platform.names import split_ext
from fileatlas.services.auth import OP_ORDER
from fileatlas.services.plans import ALLOWED_OPS
from fileatlas.store.models import Entry, EntryHistory, Plan, PlanOp, QuarantineItem, ScanRun, ScanTarget, utcnow
from fileatlas.surveyor.rules import Rules
from fileatlas.surveyor.runner import delete_subtrees, recompute_aggregates
from fileatlas.surveyor.tags import recompute_rule_tags

EXECUTABLE_MODES = {"organize", "full"}


class ExecutorError(Exception):
    """整份 Plan 無法開始執行。"""


class OpFailed(Exception):
    """單一操作驗證或執行失敗。"""


def _parent(rel: str) -> str:
    return rel.rpartition("/")[0]


def _subtree(s: Session, target_id: int, rel: str) -> list[Entry]:
    return list(s.scalars(select(Entry).where(
        Entry.target_id == target_id,
        (Entry.rel_path == rel) | Entry.rel_path.startswith(rel + "/", autoescape=True),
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
        running = s.scalar(select(ScanRun.id).where(ScanRun.target_id == plan.target_id, ScanRun.status == "running"))
        if running is not None:
            raise ExecutorError(f"target 正在掃描（run {running}），請稍後再試")
        other = s.scalar(select(Plan.id).where(Plan.target_id == plan.target_id, Plan.status == "executing"))
        if other is not None:
            raise ExecutorError(f"plan {other} 正在執行")
        # 以條件更新取得鎖：同時有兩個 worker 時只有一個會成功
        res = s.execute(update(Plan).where(Plan.id == plan_id, Plan.status == plan.status).values(status="executing"))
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
            except (ExecutorError, KeyError) as exc:
                plan.status, plan.notes = "failed", f"未執行：{exc}"
                s.commit()
                return plan.status
            done = 0
            for op in ops:
                if op.status != "pending":
                    continue
                try:
                    ctx.apply(op)
                    op.status, op.error = "done", None
                    done += 1
                    s.commit()  # Journal：每完成一步立即寫入，行程中斷也知道做到哪裡
                except (OpFailed, fsops.FsOpError, OSError) as exc:
                    s.rollback()
                    op = s.get(PlanOp, op.id)
                    op.status, op.error = "failed", str(exc)
                    break
            plan = s.get(Plan, plan_id)
            failed = any(o.status == "failed" for o in s.scalars(select(PlanOp).where(PlanOp.plan_id == plan_id)))
            plan.status = "succeeded" if not failed else ("partially_done" if done else "failed")
            plan.executed_at = utcnow()
            recompute_aggregates(s, target.id)
            recompute_rule_tags(s, target.id, ctx.cfg)  # 搬移或改名可能改變依路徑的標籤
            s.commit()
            return plan.status

    def _check_mode(self, ctx: _Context, ops: list[PlanOp]) -> None:
        # 核准後 target 的上限可能被調低：以「提交時的模式」與「目前的 target 上限」較嚴格者為準
        mode = min(ctx.plan.mode_at_submit, ctx.cfg.max_mode, key=OP_ORDER.__getitem__)
        if mode not in EXECUTABLE_MODES:
            raise ExecutorError(f"目前的操作模式為 {mode}，Executor 不能執行（observe 只能匯出腳本）")
        disallowed = {o.op for o in ops} - ALLOWED_OPS[mode]
        if disallowed:
            raise ExecutorError(f"目前的操作模式 {mode} 不允許：{', '.join(sorted(disallowed))}")

    # ---- undo ---------------------------------------------------------

    def undo(self, plan_id: int) -> str:
        """逆序還原已完成的操作。mkdir 建立的資料夾不會被刪除（真正刪除只能透過 quarantine purge）。"""
        from fileatlas.surveyor.runner import ScanRunner

        restored_any = False
        with self._sf() as s:
            plan = self._acquire(s, plan_id, ("succeeded", "partially_done", "failed"))
            target = s.get(ScanTarget, plan.target_id)
            ctx = _Context(s, self._settings, target, plan)
            ops = list(s.scalars(select(PlanOp).where(PlanOp.plan_id == plan.id, PlanOp.status == "done")
                                 .order_by(PlanOp.seq.desc())))
            failed = False
            for op in ops:
                try:
                    if op.op == "mkdir":
                        op.status, op.error = "skipped", "undo 不刪除資料夾；若不需要請自行移除"
                    else:
                        restored_any |= ctx.revert(op)
                        op.status, op.error = "undone", None
                    s.commit()
                except (OpFailed, fsops.FsOpError, OSError) as exc:
                    s.rollback()
                    op = s.get(PlanOp, op.id)
                    op.error = f"undo 失敗：{exc}"
                    failed = True
                    break
            plan = s.get(Plan, plan_id)
            plan.status = "partially_done" if failed else "undone"
            plan.notes = (plan.notes or "") + ("｜undo 中途失敗" if failed else "｜已 undo")
            recompute_aggregates(s, target.id)
            recompute_rule_tags(s, target.id, ctx.cfg)  # 搬移或改名可能改變依路徑的標籤
            s.commit()
            status = plan.status
        if restored_any:
            # 從隔離區還原的項目在移入時已自索引移除，重新掃描一次讓它們回到索引
            ScanRunner(self._sf, self._settings).run(target.name, trigger="executor")
        return status


class _Context:
    """單一 Plan 執行期間的共用狀態與每種操作的實作。"""

    def __init__(self, s: Session, settings: Settings, target: ScanTarget, plan: Plan) -> None:
        self.s, self.target, self.plan = s, target, plan
        self.cfg = settings.target(target.name)
        self.root = target.root_path
        self.rules = Rules(self.cfg)

    def path(self, rel: str) -> str:
        return real_path(self.s, self.target.id, self.root, rel)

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
        if kind == "file" and (st.st_size, st.st_mtime_ns) != (op.expect_size, op.expect_mtime_ns):
            raise OpFailed(f"來源內容已變更（大小或修改時間不同）：{e.rel_path}")
        return e, src

    def _check_dest(self, dst: str, src: str | None = None) -> None:
        same = src is not None and os.path.normcase(src) == os.path.normcase(dst)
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
        self._check_dest(dst, src)
        fsops.move(src, dst)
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

    def _op_remove(self, op: PlanOp) -> None:
        e, src = self._check_source(op)
        q_rel = f"{QUARANTINE_DIR}/{self.plan.id}/{e.rel_path}"
        dst = self.path(q_rel)
        self._check_inside(src)
        self._check_dest(dst)
        fsops.make_parents(dst)
        fsops.move(src, dst)
        size = e.subtree_size if e.kind == "dir" else e.size
        now = utcnow()
        self.s.add(QuarantineItem(
            target_id=self.target.id, plan_id=self.plan.id, plan_op_id=op.id, entry_id=e.id, kind=e.kind,
            original_rel_path=e.rel_path, quarantine_rel_path=q_rel, size=size, removed_at=now,
            expires_at=now + timedelta(days=self.cfg.quarantine_days),
        ))
        delete_subtrees(self.s, self.target.id, None, [e.rel_path], change_type="quarantined", plan_id=self.plan.id)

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
            fsops.move(src, dst)
            self._reindex_move(e, op.src_rel_path, parent, renamed=op.op == "rename")
            self._history(e.id, "moved", e.kind, op.dst_rel_path, op.src_rel_path, size=e.size, hash_=e.hash_xx)
            return False
        if op.op == "remove":
            item = self.s.scalar(select(QuarantineItem).where(QuarantineItem.plan_op_id == op.id))
            restore_item(self, item)
            return True
        raise OpFailed(f"不支援還原 {op.op}")


def restore_item(ctx: _Context, item: QuarantineItem) -> None:
    if item is None or item.restored_at or item.purged_at:
        raise OpFailed("隔離項目已還原或已清除")
    src = ctx.path(item.quarantine_rel_path)
    dst = ctx.path(item.original_rel_path)
    if not os.path.lexists(src):
        raise OpFailed(f"隔離區中找不到：{item.quarantine_rel_path}")
    if ctx._entry(_parent(item.original_rel_path)) is None:
        raise OpFailed(f"原本的上層資料夾已不存在：{_parent(item.original_rel_path) or '/'}")
    ctx._check_inside(dst)
    ctx._check_dest(dst)
    fsops.move(src, dst)
    item.restored_at = utcnow()
