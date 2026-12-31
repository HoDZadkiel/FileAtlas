"""人工處理 Plan（只由 CLI 與計畫確認視窗（D54）呼叫；任何 API key 都不能核准）。"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from fileatlas.config import TargetConfig
from fileatlas.platform.names import normalize_name
from fileatlas.platform.user import current_user
from fileatlas.services.errors import BadRequest
from fileatlas.store.models import Entry, Plan, PlanOp, ScanTarget, utcnow
from fileatlas.store.notify import notify_work
from fileatlas.store.paths import under
from fileatlas.store.targets import target_config
from fileatlas.store.tree import NameLookup, sensitive_inside, tree_digest, tree_files, tree_matches
from fileatlas.surveyor.rules import Rules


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
            n, size = tree_files(s, e) if e.kind == "dir" else (1, e.size or 0)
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


def unindexed_files(s: Session, target: ScanTarget, ops: list[PlanOp], seconds: float = 0.5) -> tuple[int, bool]:
    """要移除的資料夾在磁碟上有幾個不在索引中的檔案（被排除、太深、讀不到或掃描後才出現）：會跟著資料夾一起移走，
    但不在 removal_summary 的數量內，核准前要讓人知道。回傳（數量, 是否全部數完）；只看名稱，最多花 seconds 秒。
    結果含索引以外的資訊，只能給人看，不能回傳給 API key。"""
    from fileatlas.executor.paths import real_path, walk

    root, deadline = target_config(target).write_root, time.monotonic() + seconds
    found, complete = 0, True

    def unreadable(_exc: OSError) -> None:
        nonlocal complete
        complete = False

    def key(rel: str) -> str:
        return rel if target.case_sensitive else rel.lower()

    for op in ops:
        if op.op != "remove" or op.kind != "dir" or op.status != "pending":
            continue
        e = s.get(Entry, op.entry_id)
        if e is None:
            continue
        indexed = {key(r) for r in s.scalars(select(Entry.rel_path).where(
            Entry.target_id == e.target_id, under(Entry.rel_path, e.rel_path)))}
        top = real_path(s, target.id, root, e.rel_path)
        for dirpath, _, filenames in walk(top, onerror=unreadable):
            if time.monotonic() > deadline:
                return found, False
            base = e.rel_path + dirpath[len(top):].replace(os.sep, "/")
            found += sum(key(normalize_name(f"{base}/{n}").name) not in indexed for n in filenames)
    return found, complete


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


def rule_problem(s: Session, cfg: TargetConfig, rules: Rules, dst: str, kind: str, e: Entry | None = None) -> str | None:
    """新增、搬移或改名後，排除規則的結果是否會改變（e：被搬移的項目）。沒有問題回 None。
    只看索引與規則；磁碟上實際被排除的項目由 Executor 執行前逐一比對。"""
    if rules.hides(dst, kind):
        return "目的地符合排除規則或隔離區的名稱，之後會從索引消失"
    depth = dst.count("/") + 1
    if e is not None and e.kind == "dir" and (cfg.max_depth is not None or rules.positional):
        base = e.rel_path.count("/") + 1
        for rel, k in s.execute(select(Entry.rel_path, Entry.kind).where(
                Entry.target_id == e.target_id, under(Entry.rel_path, e.rel_path))):
            tail = rel.split("/")[base:]
            depth = max(depth, dst.count("/") + 1 + len(tail))
            if rules.positional and rules.hides("/".join([dst, *tail]), k):
                return "資料夾底下有項目會符合排除規則，之後會從索引消失"
        for pattern in cfg.exclude if rules.positional else ():
            # 樣式本身當成範例路徑：指名這個資料夾底下的位置，搬走後就不再符合
            parts = pattern.strip("/").split("/")
            same = "/".join(parts[:base]) == e.rel_path if rules.case_sensitive else (
                "/".join(parts[:base]).lower() == e.rel_path.lower())
            if len(parts) > base and same and rules.hides("/".join(parts), "dir") \
                    and not rules.hides("/".join([dst, *parts[base:]]), "dir"):
                return "排除規則指定了這個資料夾底下的位置，搬移或改名後會失效；請先修改排除規則"
    if cfg.max_depth is not None and depth > cfg.max_depth:
        return f"超過掃描深度上限（max_depth {cfg.max_depth}），之後會從索引消失"
    return None


def check_preconditions(s: Session, target: ScanTarget, ops: list[PlanOp]) -> list[str]:
    """與目前索引比對：來源是否仍在原處、內容未變，目的地是否仍空著。

    masked 的 Plan 提出時不檢查名稱（檢查結果會讓 agent 猜出真名），所以名稱是否合法、有沒有改變、
    同一份 Plan 內有沒有撞名，也在這裡檢查；結果只給人看。"""
    # plans 匯入本模組，不能放在檔案開頭
    from fileatlas.services.plans import deepest, leaks_into_ext, path_too_long, validate_name

    problems = []
    cfg = target_config(target)
    rules, lookup = Rules(cfg, target.case_sensitive), NameLookup(s, target.id, target.case_sensitive)
    masked = bool(ops) and s.get(Plan, ops[0].plan_id).display_at_submit == "masked"
    replaced = {op.replace_entry_id: op.seq for op in ops if op.status == "pending" and op.replace_entry_id}
    claimed: dict[str, int] = {}
    vacated: set[str] = set()  # 前面的操作騰出的名稱，後面可以沿用（與 PlanBuilder.occupied 相同）
    for op in ops:
        if op.status != "pending":
            continue
        e = None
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
            if e.kind == "dir" and not op.expect_hash:
                problems.append(f"#{op.seq} 這份計畫由舊版提出，沒有資料夾內容的紀錄，無法確認是否改變：{op.src_rel_path}")
            elif e.kind == "dir" and not (tree_digest(s, e) == op.expect_hash if op.permanent
                                          else tree_matches(s, e, op.expect_hash)):
                problems.append(f"#{op.seq} 資料夾內容已變更：{op.src_rel_path}")
            if e.id in replaced:
                problems.append(f"#{op.seq} 來源會被 #{replaced[e.id]} 取代：{op.src_rel_path}")
            if path_too_long(cfg, e.rel_path) or op.op == "remove" and path_too_long(cfg, e.rel_path, True) or (
                    op.permanent and e.kind == "dir" and path_too_long(cfg, deepest(s, e))):
                problems.append(f"#{op.seq} 來源的完整路徑超過系統上限：{op.src_rel_path}")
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
                if masked and op.rename_template and e is not None and leaks_into_ext(
                        s, e, op.rename_template, op.dst_rel_path.rpartition("/")[2]):
                    problems.append(f"#{op.seq} 原本名稱的一部分會變成副檔名，讓 AI 看到：{op.dst_rel_path}")
            others = set(lookup.find(op.dst_rel_path)) - {op.entry_id, op.replace_entry_id}
            if others and key not in vacated:
                problems.append(f"#{op.seq} 目的地已存在：{op.dst_rel_path}")
            if found := rule_problem(s, cfg, rules, op.dst_rel_path, op.kind, e):
                problems.append(f"#{op.seq} {found}：{op.dst_rel_path}")
            if path_too_long(cfg, op.dst_rel_path, quarantine=op.replace_entry_id is not None):
                problems.append(f"#{op.seq} 目的地的完整路徑超過系統上限：{op.dst_rel_path}")
            if op.src_rel_path:
                vacated.add(op.src_rel_path if target.case_sensitive else op.src_rel_path.lower())
        if op.replace_entry_id is not None:
            old = s.get(Entry, op.replace_entry_id)
            if old is None or (old.rel_path != op.dst_rel_path if target.case_sensitive
                               else old.rel_path.lower() != op.dst_rel_path.lower()):
                problems.append(f"#{op.seq} 要被取代的檔案已不在：{op.dst_rel_path}")
            elif (old.size, old.mtime_ns) != (op.replace_size, op.replace_mtime_ns) or (
                op.replace_hash and old.hash_xx and old.hash_xx != op.replace_hash
            ):
                problems.append(f"#{op.seq} 要被取代的檔案已變更：{op.dst_rel_path}")
    files = removal_summary(s, ops).files + permanent_summary(s, ops).files
    if files > cfg.max_remove_per_plan:
        problems.append(f"會移除 {files} 個檔案，超過每份計畫的上限 {cfg.max_remove_per_plan}")
    return problems


def _decide(s: Session, plan: Plan, status: str, action: str, **values) -> None:
    """只有狀態仍與檢查時相同才寫入：檢查期間，同一份 Plan 可能已在別處核准、拒絕或開始執行。不 commit。"""
    seen = plan.status
    res = s.execute(update(Plan).where(Plan.id == plan.id, Plan.status == seen)
                    .values(status=status, decided_at=utcnow(), decided_by=current_user(), **values)
                    .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        s.rollback()
        now = s.scalar(select(Plan.status).where(Plan.id == plan.id))
        raise PlanStateError(f"plan {plan.id} 的狀態已變成 {now}，不能{action}")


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
    _decide(s, plan, "approved", "核准")
    notify_work(s)
    s.commit()
    s.refresh(plan)
    return plan


def reject(s: Session, plan_id: int, reason: str | None = None) -> Plan:
    plan, _, _ = get_plan(s, plan_id)
    if plan.status not in ("suggested", "pending_approval", "approved"):
        raise PlanStateError(f"plan {plan_id} 狀態為 {plan.status}，不能拒絕")
    _decide(s, plan, "rejected", "拒絕", **({"notes": reason} if reason else {}))
    s.commit()
    s.refresh(plan)
    return plan
