"""人工處理 Plan（只由 CLI 與計畫確認視窗（D54）呼叫；任何 API key 都不能核准）。"""

from __future__ import annotations

import os
import time
from collections.abc import Collection, Iterator
from dataclasses import dataclass

from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from fileatlas.config import TargetConfig
from fileatlas.platform.names import normalize_name
from fileatlas.platform.user import current_user
from fileatlas.store.models import Entry, Plan, PlanOp, ScanTarget, utcnow
from fileatlas.store.notify import notify_work
from fileatlas.store.paths import under
from fileatlas.store.targets import target_config
from fileatlas.store.tree import NameLookup, sensitive_inside, tree_digest, tree_files, tree_matches
from fileatlas.surveyor.rules import Rules, positional
from fileatlas.surveyor.runner import DEFAULT_MAX_DEPTH
from fileatlas.surveyor.tags import match_rule


class PlanStateError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class RemovalSummary:
    """這份 Plan 會移入隔離區的東西（移除 + 取代）。資料夾以底下的檔案數與總大小計。"""

    files: int
    bytes: int
    largest: list[tuple[str, int]]


def _removed(s: Session, ops: list[PlanOp]) -> Iterator[Entry]:
    """ops 要移除與取代的項目。提出之後被搬走，或 id 已給了別的項目（SQLite 會重複使用）的不算：
    那已經不是這份 Plan 的操作對象，數量也不能讓 API key 看到（可能在白名單外）。"""
    target = s.get(ScanTarget, s.get(Plan, ops[0].plan_id).target_id) if ops else None
    for op in ops:
        for i, rel in ((op.entry_id if op.op == "remove" else None, op.src_rel_path),
                       (op.replace_entry_id, op.dst_rel_path)):
            e = s.get(Entry, i) if i is not None else None
            if e is not None and e.target_id == target.id and rel is not None and (
                    e.rel_path == rel or not target.case_sensitive and e.rel_path.lower() == rel.lower()):
                yield e


def removal_summary(s: Session, ops: list[PlanOp], permanent: bool = False) -> RemovalSummary:
    """permanent=False：移入隔離區的部分；True：真正刪除的部分（D42）。"""
    files, total, items = 0, 0, []
    for e in _removed(s, [op for op in ops if op.status in ("pending", "running") and op.permanent == permanent]):
        n, size = tree_files(s, e) if e.kind == "dir" else (1, e.size or 0)
        files, total = files + n, total + size
        items.append((e.rel_path, size))
    return RemovalSummary(files, total, sorted(items, key=lambda x: -x[1])[:5])


def removal_files(s: Session, ops: list[PlanOp], permanent: bool = False, limit: int = 10) -> list[tuple[str, int]]:
    """removal_summary 計入的檔案（資料夾展開成底下的檔案），由大到小，最多 limit 個：核准前要看得到是哪些檔案。"""
    out: list[tuple[str, int]] = []
    for e in _removed(s, [op for op in ops if op.status in ("pending", "running") and op.permanent == permanent]):
        if e.kind != "dir":
            out.append((e.rel_path, e.size or 0))
            continue
        q = select(Entry.rel_path, Entry.size).where(
            Entry.target_id == e.target_id, Entry.kind == "file", under(Entry.rel_path, e.rel_path))
        out += [(p, n or 0) for p, n in s.execute(q.order_by(Entry.size.desc(), Entry.rel_path).limit(limit))]
    return sorted(out, key=lambda x: (-x[1], x[0]))[:limit]


def unindexed_files(s: Session, target: ScanTarget, ops: list[PlanOp], seconds: float = 0.5,
                    os_junk: bool = True) -> tuple[int, bool]:
    """要移除的資料夾在磁碟上有幾個不在索引中的檔案（被排除、太深、讀不到或掃描後才出現）：會跟著資料夾一起移走，
    但不在 removal_summary 的數量內，核准前要讓人知道。回傳（數量, 是否全部數完）；只看名稱，最多花 seconds 秒。
    os_junk=False：不算 Thumbs.db 之類系統自動產生的項目。
    結果含索引以外的資訊，只能給人看，不能回傳給 API key。"""
    from fileatlas.executor.paths import is_os_junk, real_path, walk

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
        if e is None or (e.target_id, e.rel_path) != (target.id, op.src_rel_path):
            continue
        indexed = {key(r) for r in s.scalars(select(Entry.rel_path).where(
            Entry.target_id == e.target_id, under(Entry.rel_path, e.rel_path)))}
        top = real_path(s, target.id, root, e.rel_path)
        for dirpath, _, filenames in walk(top, onerror=unreadable):
            if time.monotonic() > deadline:
                return found, False
            below = dirpath[len(top):].replace(os.sep, "/")
            if not os_junk:
                if any(map(is_os_junk, below.split("/"))):
                    continue
                filenames = [n for n in filenames if not is_os_junk(n)]
            base = e.rel_path + below
            found += sum(key(normalize_name(f"{base}/{n}").name) not in indexed for n in filenames)
    return found, complete


def link_targets(s: Session, target: ScanTarget, ops: list[PlanOp]) -> dict[int, str]:
    """Plan 要操作的連結現在指向哪裡：{seq: 指向的位置}；讀不到的略過。索引沒有這項資訊，核准前要讓人知道。
    結果含索引以外的資訊，只能給人看，不能回傳給 API key。"""
    from fileatlas.executor.paths import real_path

    root, out = target_config(target).write_root, {}
    for op in ops:
        if op.kind == "symlink" and op.status == "pending" and op.src_rel_path:
            try:
                out[op.seq] = os.readlink(real_path(s, target.id, root, op.src_rel_path))
            except OSError:
                continue
    return out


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


def _rest_below(rules: Rules, pattern: str, folder: str) -> set[str]:
    """依位置判斷的樣式，在走進 folder 之後還剩下哪些部分要比對：hr/private 走進 hr 之後剩 private；
    ** 可以代表任意幾層，所以可能不只一種。"""
    parts = [p for p in pattern.split("/") if p]
    at = {0}
    for name in [*folder.split("/"), None]:
        for i in sorted(at):  # ** 也可以代表零層
            while i < len(parts) and parts[i] == "**":
                i += 1
                at.add(i)
        if name is not None:
            at = {i if parts[i] == "**" else i + 1 for i in at
                  if i < len(parts) and (parts[i] == "**" or rules.matches(name, [parts[i]]))}
    return {"/".join(parts[i:]) for i in at if i < len(parts)}


def _lost_rule(cfg: TargetConfig, rules: Rules, src: str, dst: str) -> str | None:
    """資料夾從 src 搬到 dst 後，會有哪一種依位置判斷的樣式管不到底下的項目。磁碟上不一定已有符合的項目，
    之後才放進去的也要受到保護，所以比對樣式本身。"""
    def lost(patterns: list[str], by: Rules, covered) -> bool:  # noqa: ANN001
        for p in patterns:
            if not positional(p) or p.startswith("/") or p.endswith("/"):  # 開頭或結尾是 / 的樣式本來就不符合任何項目
                continue
            # 剩下的樣式本身當成範例路徑：搬走後仍由別的樣式涵蓋就沒有問題
            if any(not covered(f"{dst}/{rest}") for rest in _rest_below(by, p, src) - _rest_below(by, p, dst)):
                return True
        return False

    if lost(cfg.exclude, rules, lambda rel: rules.hides(rel, "dir")):
        return "排除規則"
    if any(map(positional, cfg.sensitive)) and lost(cfg.sensitive, Rules(cfg, False), rules.is_sensitive):
        return "敏感檔規則"  # 敏感規則一律不分大小寫
    return None


def replace_allowed(cfg: TargetConfig, rules: Rules, old: Entry) -> bool:
    """既有檔案是否符合可取代規則（D25）。不符合時只能由內容完全相同的檔案取代（replace_identical）。"""
    return any(match_rule(r, rules, old.rel_path, old.ext or "", old.mime) for r in cfg.replaceable)


def rule_problem(s: Session, cfg: TargetConfig, rules: Rules, dst: str, kind: str, e: Entry | None = None) -> str | None:
    """新增、搬移或改名後，排除規則的結果是否會改變（e：被搬移的項目）。沒有問題回 None。
    只看索引與規則；磁碟上實際被排除的項目由 Executor 執行前逐一比對。"""
    if rules.hides_place(dst, kind):
        return "目的地符合排除規則或隔離區的名稱，之後會從索引消失"
    limit = DEFAULT_MAX_DEPTH if cfg.max_depth is None else cfg.max_depth
    depth = dst.count("/") + 1
    if e is not None and e.kind == "dir":
        if rule := _lost_rule(cfg, rules, e.rel_path, dst):
            return f"{rule}指定了這個資料夾底下的位置，搬移或改名後會失效；請先修改{rule}"
        below = (Entry.target_id == e.target_id, under(Entry.rel_path, e.rel_path))
        lowest, lowest_dir = s.execute(select(
            func.max(Entry.depth), func.max(case((Entry.kind == "dir", Entry.depth)))).where(*below)).one()
        if depth < e.depth and max(e.depth, lowest_dir or 0) >= limit:
            return (f"資料夾或它底下的資料夾在掃描深度上限（max_depth {limit}），裡面的內容沒有掃描；"
                    "搬到較淺的位置後會進入索引")
        depth += max(0, (lowest or 0) - e.depth)
        if rules.positional:
            for rel, k in s.execute(select(Entry.rel_path, Entry.kind).where(*below).execution_options(yield_per=1000)):
                if rules.hides_by_position(dst + rel[len(e.rel_path):], k):
                    return "資料夾底下有項目會符合排除規則，之後會從索引消失"
    if depth > limit:
        return f"超過掃描深度上限（max_depth {limit}），之後會從索引消失"
    return None


def check_preconditions(s: Session, target: ScanTarget, ops: list[PlanOp], named: set[int] | None = None) -> list[str]:
    """與目前索引比對：來源是否仍在原處、內容未變，目的地是否仍空著。

    masked 的 Plan 提出時不檢查名稱（檢查結果會讓 agent 猜出真名），所以名稱是否合法、有沒有改變、
    同一份 Plan 內有沒有撞名，也在這裡檢查；結果只給人看。
    named：放入問題和目的地名稱有關的步驟（locked_steps）。"""
    # plans 匯入本模組，不能放在檔案開頭
    from fileatlas.services.plans import deepest, path_too_long, rename_problems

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
            if e is None or e.target_id != target.id:  # 項目移除後，SQLite 會把 id 給別的項目用（可能在別的 target）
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
                if named is not None:
                    named.add(op.seq)
            if path_too_long(cfg, e.rel_path) or op.op == "remove" and path_too_long(cfg, e.rel_path, True) or (
                    op.permanent and e.kind == "dir" and path_too_long(cfg, deepest(s, e))):
                problems.append(f"#{op.seq} 來源的完整路徑超過系統上限：{op.src_rel_path}")
        found_before = len(problems)
        if op.op != "remove" and op.dst_rel_path:
            key = op.dst_rel_path if target.case_sensitive else op.dst_rel_path.lower()
            if key in claimed:
                problems.append(f"#{op.seq} 目的地與 #{claimed[key]} 相同：{op.dst_rel_path}")
            claimed.setdefault(key, op.seq)
            if op.op == "rename":
                problems += [f"#{op.seq} {p}" for p in rename_problems(s, op, e, masked)]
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
            if old is None or old.target_id != target.id or (old.rel_path != op.dst_rel_path if target.case_sensitive
                               else old.rel_path.lower() != op.dst_rel_path.lower()):
                problems.append(f"#{op.seq} 要被取代的檔案已不在：{op.dst_rel_path}")
            elif (old.size, old.mtime_ns) != (op.replace_size, op.replace_mtime_ns) or (
                op.replace_hash and old.hash_xx and old.hash_xx != op.replace_hash
            ):
                problems.append(f"#{op.seq} 要被取代的檔案已變更：{op.dst_rel_path}")
        if named is not None and len(problems) > found_before:
            named.add(op.seq)
    files = removal_summary(s, ops).files + permanent_summary(s, ops).files
    if files > cfg.max_remove_per_plan:
        problems.append(f"會移除 {files} 個檔案，超過每份計畫的上限 {cfg.max_remove_per_plan}")
    return problems


def without(target: ScanTarget, ops: list[PlanOp], skip: Collection[int]) -> tuple[list[PlanOp], dict[int, int]]:
    """核准時取消 skip 這幾步（D64）後，還會執行的步驟，以及因此也做不了的步驟 {seq: 它需要的那一步}：
    目的地在沒有建立的資料夾底下，或要用的名稱沒有騰出來。需要的那一步一定在前面（PlanBuilder），依序看一次就夠。"""
    def key(rel: str) -> str:
        return rel if target.case_sensitive else rel.lower()

    kept: list[PlanOp] = []
    gone: list[tuple[int, str]] = []  # (seq, 不會建立的資料夾，或不會騰出來的名稱)
    blocked: dict[int, int] = {}
    for op in ops:
        dst = key(op.dst_rel_path) if op.op != "remove" and op.dst_rel_path else None
        if op.seq not in skip:
            need = next((seq for seq, rel in gone if dst is not None and (dst == rel or dst.startswith(rel + "/"))), None)
            if need is None:
                kept.append(op)
                continue
            blocked[op.seq] = need
        left = dst if op.op == "mkdir" else key(op.src_rel_path)
        gone.append((op.seq, left))
    return kept, blocked


def locked_steps(s: Session, target: ScanTarget, ops: list[PlanOp]) -> tuple[set[int], bool]:
    """(不能單獨取消的步驟, 整份是否只能拒絕)。masked 的 agent 看得到哪幾步被取消（D64）：名稱有問題或會取代檔案的
    步驟被單獨取消，等於告訴它那個名稱真的存在，所以這幾步有問題時只能整份拒絕。"""
    if not ops or s.get(Plan, ops[0].plan_id).display_at_submit != "masked":
        return set(), False
    named: set[int] = set()
    check_preconditions(s, target, ops, named)
    return named | {op.seq for op in ops if op.replace_entry_id is not None}, bool(named)


def locked_problem(locked: set[int], skip: Collection[int]) -> str | None:
    if not (both := sorted(locked & set(skip))):
        return None
    return ("提出這份計畫的 AI 看不到真實名稱，不能單獨取消 " + "、".join(f"#{n}" for n in both)
            + "，否則它會知道這些真實名稱存在；請保留，或拒絕整份計畫")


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


def approve(s: Session, plan_id: int, typed: str | None = None, cfg: TargetConfig | None = None,
            skip: Collection[int] = ()) -> Plan:
    """typed：使用者輸入的確認字串，需要時必須與 required_phrase 相同。
    cfg：判斷移除門檻用的設定（CLI 傳入 YAML 的內容）；省略時用 DB 中的副本。
    skip：使用者取消的步驟（D64），必須包含因此做不了的步驟：呼叫端要先把它們顯示給使用者看。"""
    plan, target, ops = get_plan(s, plan_id)
    if plan.status != "pending_approval":
        raise PlanStateError(f"plan {plan_id} 狀態為 {plan.status}，不能核准")
    every = ops
    if unknown := set(skip) - {op.seq for op in every}:
        raise PlanStateError(f"plan {plan_id} 沒有第 {min(unknown)} 步，不能核准")
    ops, blocked = without(target, every, skip)
    if blocked:
        raise PlanStateError("有步驟需要已取消的步驟，要一起取消：" + "、".join(f"#{a} 需要 #{b}" for a, b in blocked.items()))
    if not ops:
        raise PlanStateError("所有步驟都取消了，請改用拒絕")
    if skip and (problem := locked_problem(locked_steps(s, target, every)[0], skip)):
        raise PlanStateError(problem)
    phrase = required_phrase(s, ops, cfg or target_config(target))
    if phrase and (typed or "").strip() != phrase:
        why = "含永久移除" if any(o.permanent for o in ops) else "的移除量超過門檻"
        raise PlanStateError(f"這份 Plan {why}，必須輸入「{phrase}」才能核准")
    problems = check_preconditions(s, target, ops)
    if problems:
        raise PlanStateError("索引與 Plan 不符，不能核准（請拒絕後讓 agent 重新提出）：\n" + "\n".join(problems))
    links = link_targets(s, target, ops)
    _decide(s, plan, "approved", "核准")
    for op in ops:
        if op.seq in links:  # 核准的是指向這裡的連結；執行前改指向別處就不算數
            op.seal = {**(op.seal or {}), "kind": "symlink", "to": links[op.seq]}
    for op in every:
        if op.seq in skip:
            op.status = "cancelled"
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
