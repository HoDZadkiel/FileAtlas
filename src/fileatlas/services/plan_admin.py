"""人工處理 Plan（只由 CLI 與計畫確認視窗（D54）呼叫；任何 API key 都不能核准）。"""

from __future__ import annotations

import getpass
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fileatlas.config import TargetConfig
from fileatlas.services.errors import BadRequest
from fileatlas.store.models import Entry, Plan, PlanOp, ScanTarget, utcnow
from fileatlas.store.notify import notify_work
from fileatlas.store.paths import under
from fileatlas.store.targets import target_config
from fileatlas.store.tree import sensitive_inside, tree_digest


class PlanStateError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class RemovalSummary:
    """這份 Plan 會移入隔離區的東西（移除 + 取代）。資料夾以底下的檔案數與總大小計。"""

    files: int
    bytes: int
    largest: list[tuple[str, int]]


def removal_summary(s: Session, ops: list[PlanOp], permanent: bool = False) -> RemovalSummary:
    """permanent=False：移入隔離區的部分；True：真正刪除的部分（D42）。"""
    files, total, items = 0, 0, []
    for op in ops:
        if op.status not in ("pending", "running") or op.permanent != permanent:
            continue
        ids = ([op.entry_id] if op.op == "remove" else []) + ([op.replace_entry_id] if op.replace_entry_id else [])
        for e in filter(None, (s.get(Entry, i) for i in ids)):
            n, size = (e.subtree_files or 0, e.subtree_size or 0) if e.kind == "dir" else (1, e.size or 0)
            files, total = files + n, total + size
            items.append((e.rel_path, size))
    return RemovalSummary(files, total, sorted(items, key=lambda x: -x[1])[:5])


def removal_files(s: Session, ops: list[PlanOp], permanent: bool = False, limit: int = 10) -> list[tuple[str, int]]:
    """removal_summary 計入的檔案（資料夾展開成底下的檔案），由大到小，最多 limit 個：核准前要看得到是哪些檔案。"""
    out: list[tuple[str, int]] = []
    for op in ops:
        if op.status not in ("pending", "running") or op.permanent != permanent:
            continue
        ids = ([op.entry_id] if op.op == "remove" else []) + ([op.replace_entry_id] if op.replace_entry_id else [])
        for e in filter(None, (s.get(Entry, i) for i in ids)):
            if e.kind != "dir":
                out.append((e.rel_path, e.size or 0))
                continue
            q = select(Entry.rel_path, Entry.size).where(
                Entry.target_id == e.target_id, Entry.kind == "file", under(Entry.rel_path, e.rel_path))
            out += [(p, n or 0) for p, n in s.execute(q.order_by(Entry.size.desc(), Entry.rel_path).limit(limit))]
    return sorted(out, key=lambda x: (-x[1], x[0]))[:limit]


def permanent_summary(s: Session, ops: list[PlanOp]) -> RemovalSummary:
    """這份 Plan 會真正刪除（D42）的東西。"""
    return removal_summary(s, ops, permanent=True)


def permanent_phrase(summary: RemovalSummary) -> str:
    return f"DELETE {summary.files}"


def needs_typed_confirmation(summary: RemovalSummary, cfg: TargetConfig) -> bool:
    return summary.files > cfg.remove_confirm_files or summary.bytes > cfg.remove_confirm_bytes


def required_phrase(s: Session, ops: list[PlanOp], cfg: TargetConfig) -> str | None:
    """核准前使用者必須輸入的確認字串；None＝不需要。含永久移除（D42）一律要，移入隔離區則超過門檻才要（D27）；
    兩者都有時要一起輸入（例如 DELETE 1 REMOVE 25），免得只確認了刪除而漏看大量移除。"""
    parts = [permanent_phrase(permanent_summary(s, ops))] if any(o.permanent for o in ops) else []
    summary = removal_summary(s, ops)
    if needs_typed_confirmation(summary, cfg):
        parts.append(f"REMOVE {summary.files}")
    return " ".join(parts) or None


def get_plan(s: Session, plan_id: int) -> tuple[Plan, ScanTarget, list[PlanOp]]:
    plan = s.get(Plan, plan_id)
    if plan is None:
        raise PlanStateError(f"找不到 plan {plan_id}")
    ops = list(s.scalars(select(PlanOp).where(PlanOp.plan_id == plan_id).order_by(PlanOp.seq)))
    return plan, s.get(ScanTarget, plan.target_id), ops


def check_preconditions(s: Session, target: ScanTarget, ops: list[PlanOp]) -> list[str]:
    """與目前索引比對：來源是否仍在原處、內容未變，目的地是否仍空著。

    masked 的 Plan 提出時不檢查名稱（檢查結果會讓 agent 猜出真名），所以名稱是否合法、有沒有改變、
    同一份 Plan 內有沒有撞名，也在這裡檢查；結果只給人看。"""
    from fileatlas.services.plans import validate_name  # plans 匯入本模組，不能放在檔案開頭

    problems = []
    claimed: dict[str, int] = {}
    vacated: set[str] = set()  # 前面的操作騰出的名稱，後面可以沿用（與 PlanBuilder.occupied 相同）
    col = Entry.rel_path if target.case_sensitive else func.lower(Entry.rel_path)
    for op in ops:
        if op.status != "pending":
            continue
        if op.entry_id is not None:
            e = s.get(Entry, op.entry_id)
            if e is None:
                problems.append(f"#{op.seq} 來源已不在索引中：{op.src_rel_path}")
                continue
            if e.rel_path != op.src_rel_path:
                problems.append(f"#{op.seq} 來源已被移動：{op.src_rel_path} → {e.rel_path}")
                continue
            if e.kind == "file" and (
                (e.size, e.mtime_ns) != (op.expect_size, op.expect_mtime_ns)
                or (op.expect_hash and e.hash_xx and e.hash_xx != op.expect_hash)
            ):
                problems.append(f"#{op.seq} 來源內容已變更：{op.src_rel_path}")
            if e.kind == "dir" and (found := sensitive_inside(s, e)):
                problems.append(f"#{op.seq} 資料夾內有敏感檔，不能操作：{found}")
            if op.permanent and e.kind == "dir" and tree_digest(s, e) != op.expect_hash:
                problems.append(f"#{op.seq} 資料夾內容已變更：{op.src_rel_path}")
        if op.op != "remove" and op.dst_rel_path:
            key = op.dst_rel_path if target.case_sensitive else op.dst_rel_path.lower()
            if key in claimed:
                problems.append(f"#{op.seq} 目的地與 #{claimed[key]} 相同：{op.dst_rel_path}")
            claimed.setdefault(key, op.seq)
            if op.op == "rename":
                try:
                    validate_name(op.dst_rel_path.rpartition("/")[2])
                except BadRequest as exc:
                    problems.append(f"#{op.seq} {exc}")
                if op.dst_rel_path == op.src_rel_path:
                    problems.append(f"#{op.seq} 名稱沒有改變：{op.src_rel_path}")
            other = s.scalar(select(Entry.id).where(Entry.target_id == target.id, col == key).limit(1))
            if other is not None and other not in (op.entry_id, op.replace_entry_id) and key not in vacated:
                problems.append(f"#{op.seq} 目的地已存在：{op.dst_rel_path}")
            if op.src_rel_path:
                vacated.add(op.src_rel_path if target.case_sensitive else op.src_rel_path.lower())
        if op.replace_entry_id is not None:
            old = s.get(Entry, op.replace_entry_id)
            if old is None or old.rel_path != op.dst_rel_path:
                problems.append(f"#{op.seq} 要被取代的檔案已不在：{op.dst_rel_path}")
            elif (old.size, old.mtime_ns) != (op.replace_size, op.replace_mtime_ns) or (
                op.replace_hash and old.hash_xx and old.hash_xx != op.replace_hash
            ):
                problems.append(f"#{op.seq} 要被取代的檔案已變更：{op.dst_rel_path}")
    return problems


def approve(s: Session, plan_id: int, typed: str | None = None, cfg: TargetConfig | None = None) -> Plan:
    """typed：使用者輸入的確認字串，需要時必須與 required_phrase 相同。
    cfg：判斷移除門檻用的設定（CLI 傳入 YAML 的內容）；省略時用 DB 中的副本。"""
    plan, target, ops = get_plan(s, plan_id)
    if plan.status != "pending_approval":
        raise PlanStateError(f"plan {plan_id} 狀態為 {plan.status}，不能核准")
    phrase = required_phrase(s, ops, cfg or target_config(target))
    if phrase and (typed or "").strip() != phrase:
        why = "含永久移除" if any(o.permanent for o in ops) else "的移除量超過門檻"
        raise PlanStateError(f"這份 Plan {why}，必須輸入「{phrase}」才能核准")
    problems = check_preconditions(s, target, ops)
    if problems:
        raise PlanStateError("索引與 Plan 不符，不能核准（請拒絕後讓 agent 重新提出）：\n" + "\n".join(problems))
    plan.status, plan.decided_at, plan.decided_by = "approved", utcnow(), getpass.getuser()
    notify_work(s)
    s.commit()
    return plan


def reject(s: Session, plan_id: int, reason: str | None = None) -> Plan:
    plan, _, _ = get_plan(s, plan_id)
    if plan.status not in ("suggested", "pending_approval", "approved"):
        raise PlanStateError(f"plan {plan_id} 狀態為 {plan.status}，不能拒絕")
    plan.status, plan.decided_at, plan.decided_by = "rejected", utcnow(), getpass.getuser()
    if reason:
        plan.notes = reason
    s.commit()
    return plan
