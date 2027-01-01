"""規則標籤（M6a）：依 target 的 tag_rules 重算每個檔案的標籤。

- 只用副檔名 / mime 的規則產生 source=type 的標籤（masked 模式也可回傳，因為副檔名本來就保留）
- 含路徑 glob 的規則產生 source=path 的標籤（masked 模式不回傳，D17）
- 同一條規則內，各欄位之間是「且」、同一欄位的多個值之間是「或」
每次掃描、Executor 執行或 undo、`fileatlas index rebuild` 之後重算，所以規則改變會在下一次掃描生效。
"""

from __future__ import annotations

from collections.abc import Callable
from fnmatch import fnmatchcase

from sqlalchemy import bindparam, delete, insert, select
from sqlalchemy.orm import Session

from fileatlas.config import FileMatch, TargetConfig
from fileatlas.store.models import Entry, EntryTag, ScanTarget
from fileatlas.surveyor.rules import Rules

RULE_SOURCES = ("type", "path")
WRITE_CHUNK = 1000


def match_rule(rule: FileMatch, rules: Rules, rel_path: str, ext: str, mime: str | None) -> bool:
    """檔案是否符合規則（tag_rules、replaceable 共用）。"""
    if rule.ext and ext.lower() not in rule.ext:
        return False
    if rule.mime and not (mime and any(fnmatchcase(mime.lower(), p) for p in rule.mime)):
        return False
    return not rule.glob or rules.matches(rel_path, rule.glob)


def recompute_rule_tags(s: Session, target_id: int, cfg: TargetConfig, rules: Rules | None = None,
                        step: Callable[[], object] | None = None) -> int:
    """依目前的規則重算規則標籤（不動 LLM 標籤），回傳變動筆數。呼叫端負責 commit。
    rules：掃描傳入開始時的規則，掃描途中改了設定也不受影響。step：每寫一段呼叫一次，掃描用它分段 commit。"""
    rules = rules or Rules(cfg, s.get(ScanTarget, target_id).case_sensitive)
    want: set[tuple[int, str, str]] = set()
    if cfg.tag_rules:
        files = s.execute(select(Entry.id, Entry.rel_path, Entry.ext, Entry.mime)
                          .where(Entry.target_id == target_id, Entry.kind == "file"))
        for entry_id, rel_path, ext, mime in files:
            for rule in cfg.tag_rules:
                if match_rule(rule, rules, rel_path, ext or "", mime):
                    want.add((entry_id, rule.tag, rule.source))
    have = {tuple(r) for r in s.execute(
        select(EntryTag.entry_id, EntryTag.tag, EntryTag.source).join(Entry, Entry.id == EntryTag.entry_id)
        .where(Entry.target_id == target_id, EntryTag.source.in_(RULE_SOURCES))
    )}
    stale = [{"e": e, "t": t, "src": src} for e, t, src in have - want]
    tbl = EntryTag.__table__  # 批次寫入走 Core（ORM 不支援 executemany 的 DELETE）
    drop = delete(tbl).where(tbl.c.entry_id == bindparam("e"), tbl.c.tag == bindparam("t"),
                             tbl.c.source == bindparam("src"))
    new = [{"entry_id": e, "tag": t, "source": src} for e, t, src in want - have]
    for stmt, rows in ((drop, stale), (insert(tbl), new)):
        for i in range(0, len(rows), WRITE_CHUNK):
            s.connection().execute(stmt, rows[i : i + WRITE_CHUNK])
            if step is not None:
                step()
    return len(stale) + len(new)
