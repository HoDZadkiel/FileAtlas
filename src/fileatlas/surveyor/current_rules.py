"""以目前的 include / exclude / 敏感檔規則過濾查詢結果。

索引與變更歷史是依寫入當時的規則產生的。使用者收緊規則之後，索引要到下一次掃描才會更新（刪除太多等待確認時更久），
變更歷史則會保留到期限為止；這段時間查詢不能再回傳使用者已經收回的內容。

逐筆比對只在需要時做：掃描完整結束時在 scan_targets.config 的 indexed 記下所用的規則（note_scan），與目前的規則相同
就表示索引已經符合。需要比對時，結果留在記憶體，之後只處理新增的部分。
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property

from sqlalchemy import JSON, BigInteger, ColumnElement, bindparam, cast, func, or_, select, true, update
from sqlalchemy.orm import Session
from wcmatch import glob

from fileatlas.store.models import Entry, EntryHistory, ScanRun, ScanTarget
from fileatlas.store.targets import target_config
from fileatlas.surveyor.queue import lock_target
from fileatlas.surveyor.rules import Rules

BATCH = 10_000
MAX_INLINE_IDS = 500  # 更多時改用一個 JSON 參數：SQLite 與 PostgreSQL 都限制一次查詢的參數數量
GONE = ("deleted", "moved", "quarantined")  # 帶有舊位置的紀錄；因排除而刪除的，是以新規則掃描時寫入的


def rules_key(rules: Rules) -> str:
    """規則的指紋：會改變「哪些項目排除、哪些敏感」的設定都要列入。"""
    parts = [rules._include, rules._exclude, rules._sensitive, sorted(rules._quarantine), rules._flags]
    return hashlib.sha1(json.dumps(parts).encode()).hexdigest()


def _any(patterns: list[str], flags: int):  # noqa: ANN202
    pos, _ = glob.translate(patterns, flags=flags)
    return re.compile("|".join(f"(?:{p})" for p in pos)).match


class _Matcher:
    """與 Rules.matches 結果相同，但一次比對所有樣式：逐一比對時，百萬個項目要好幾分鐘。

    不含 / 的樣式只看名稱：純文字的查表，其餘合成一個正規表示式。"""

    def __init__(self, patterns: list[str] | tuple[str, ...], flags: int) -> None:
        names = {p.removeprefix("**/") for p in patterns if "/" not in p.removeprefix("**/")}
        plain = {p for p in names if p.isascii() and "\\" not in p and not glob.is_magic(p, flags=flags)}
        self._fold = bool(flags & glob.IGNORECASE)
        self._plain = {self._key(p) for p in plain}
        base = flags & ~glob.MATCHBASE
        self._name = _any(sorted(names), base) if names else None  # 名稱含非 ASCII 字元時，大小寫規則以它為準
        self._glob = _any(sorted(names - plain), base) if names - plain else None
        # 依位置的樣式：最後一段不符合的先排除，不用比對整個路徑
        self._paths = [(None if "[" in p or p.endswith(("/", "**")) else _any([p.rpartition("/")[2]], base), _any([p], flags))
                       for p in patterns if "/" in p.removeprefix("**/")]

    def _key(self, name: str) -> str:
        return name.lower() if self._fold else name

    def __call__(self, rel: str, name: str) -> bool:
        if name.isascii():
            if self._key(name) in self._plain or self._glob is not None and self._glob(name):
                return True
        elif self._name is not None and self._name(name):
            return True
        return any((last is None or last(name)) and full(rel) for last, full in self._paths)


class PathRules:
    """某個路徑依規則是否排除、是否敏感，含所有上層資料夾（掃描不會展開被排除的資料夾）。"""

    def __init__(self, rules: Rules) -> None:
        self._exclude = _Matcher(rules._exclude, rules._flags)
        self._sensitive = _Matcher(rules._sensitive, rules._flags | glob.IGNORECASE)
        self._include = None if "**" in rules._include else _Matcher(rules._include, rules._flags)
        self._quarantine, self._fold = frozenset(rules._quarantine), rules._fold
        self._dirs: dict[str, tuple[bool, bool]] = {"": (False, False)}

    def check(self, rel: str, kind: str) -> tuple[bool, bool]:
        """(排除, 敏感)。"""
        if not rel:  # 根目錄
            return False, False
        parent, _, name = rel.rpartition("/")
        excluded, sensitive = self._dir(parent)
        return (excluded or self._excluded(rel, name) or (kind == "file" and self._include is not None
                                                          and not self._include(rel, name)),
                sensitive or self._sensitive(rel, name))

    def _excluded(self, rel: str, name: str) -> bool:
        return (rel.casefold() if self._fold else rel) in self._quarantine or self._exclude(rel, name)

    def _dir(self, rel: str) -> tuple[bool, bool]:
        if len(self._dirs) > 100_000:
            self._dirs = {"": (False, False)}
        dirs, pending = self._dirs, []  # 多個執行緒共用：清空時換一個新的，正在用的不受影響
        while rel not in dirs:
            pending.append(rel)
            rel = rel.rpartition("/")[0]
        found = dirs[rel]
        for d in reversed(pending):
            name = d.rpartition("/")[2]
            found = dirs[d] = found[0] or self._excluded(d, name), found[1] or self._sensitive(d, name)
        return found


def note_scan(s: Session, target_id: int, rules: Rules, run_id: int, complete: bool) -> bool:
    """掃描開始與完整結束時呼叫，回傳有沒有改變；呼叫端負責 commit。config 的其他部分由 sync_targets 寫入，
    可能在掃描途中改變：先鎖住這一列再讀，不能用掃描開始時讀到的內容蓋回去。"""
    lock_target(s, target_id)
    config = s.scalar(select(ScanTarget.config).where(ScanTarget.id == target_id))
    key = rules_key(rules)
    if (config.get("indexed") or {}).get("rules") == key or not complete and "indexed" not in config:
        return False
    config = {k: v for k, v in config.items() if k != "indexed"}
    if complete:
        config["indexed"] = {"rules": key, "run": run_id}
    s.execute(update(ScanTarget).where(ScanTarget.id == target_id).values(config=config)
              .execution_options(synchronize_session=False))
    return True


@dataclass(slots=True)
class _State:
    """一個 target 比對過的結果。"""

    key: str
    rules: PathRules
    lock: threading.Lock = field(default_factory=threading.Lock)
    run: tuple | None = None  # 比對索引時最近一次掃描的 (id, 狀態)：改變後要重新比對，SQLite 會重用掃描刪除的 id
    entry_id: int = 0  # 比對到哪一個 entry id
    excluded: set[int] = field(default_factory=set)
    sensitive: set[int] = field(default_factory=set)  # 符合敏感檔規則、索引還沒有標記的
    history_run: tuple | None = None  # 同 run
    since: datetime | None = None  # 比對過這個時間以後的變更歷史
    history_id: int = 0
    history: set[int] = field(default_factory=set)


class CurrentRules:
    """每個 target 比對的結果，同一個行程的查詢共用。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._states: dict[int, _State] = {}

    def view(self, s: Session, t: ScanTarget) -> RulesView:
        rules = Rules(target_config(t), t.case_sensitive)
        key = rules_key(rules)
        with self._lock:
            state = self._states.get(t.id)
            if state is None or state.key != key:
                state = self._states[t.id] = _State(key, PathRules(rules))
        indexed = t.config.get("indexed") or {}
        return RulesView(s, t.id, state, indexed.get("run") if indexed.get("rules") == key else None)


class RulesView:
    """一次呼叫使用的過濾條件；用到時才比對。"""

    def __init__(self, s: Session, target_id: int, state: _State, clean_run: int | None) -> None:
        self._s, self._target_id, self._state = s, target_id, state
        self._clean_run = clean_run  # 從這次掃描起，寫入的內容都符合目前的規則；None＝索引還沒有全部更新

    def _last_run(self) -> tuple | None:
        row = self._s.execute(select(ScanRun.id, ScanRun.status).where(ScanRun.target_id == self._target_id)
                              .order_by(ScanRun.id.desc()).limit(1)).first()
        return tuple(row) if row else None

    @cached_property
    def _entries(self) -> tuple[frozenset[int], frozenset[int]]:
        if self._clean_run is not None:
            return frozenset(), frozenset()
        st = self._state
        with st.lock:
            if st.run != (run := self._last_run()):
                st.run, st.entry_id, st.excluded, st.sensitive = run, 0, set(), set()
            seen = st.entry_id  # 全部比對完才更新：中途出錯時，下次從頭再比對
            for i, rel, kind, flagged in self._s.execute(
                    select(Entry.id, Entry.rel_path, Entry.kind, Entry.is_sensitive)
                    .where(Entry.target_id == self._target_id, Entry.id > st.entry_id, Entry.rel_path != "")
                    .execution_options(yield_per=BATCH)):
                excluded, sensitive = st.rules.check(rel, kind)
                if excluded:
                    st.excluded.add(i)
                if sensitive and not flagged:
                    st.sensitive.add(i)
                seen = max(seen, i)
            st.entry_id = seen
            return frozenset(st.excluded), frozenset(st.sensitive)

    def hides(self, e: Entry) -> bool:
        return e.id in self._entries[0]

    def newly_sensitive(self, e: Entry) -> bool:
        return e.id in self._entries[1]

    def excludes(self, rel: str, kind: str) -> bool:
        return self._state.rules.check(rel, kind)[0]

    def visible(self) -> ColumnElement[bool]:
        """entries 的條件：沒有被目前的規則排除。"""
        return _not_in(self._s, Entry.id, self._entries[0])

    def not_sensitive(self) -> ColumnElement[bool]:
        """entries 的條件：不是剛列為敏感檔的項目（已標記的沒有內容可查）。"""
        return _not_in(self._s, Entry.id, self._entries[1])

    def visible_history(self, since: datetime) -> ColumnElement[bool]:
        """entry_history 的條件：變更後的位置（刪除的看原本的位置）沒有被目前的規則排除。只比對 since 以後的。"""
        h, st = EntryHistory, self._state
        rows = select(h.id, h.kind, func.coalesce(h.new_rel_path, h.old_rel_path)).where(h.target_id == self._target_id)
        if self._clean_run is not None:
            rows = rows.where(or_(h.run_id.is_(None), h.run_id < self._clean_run, h.change_type.in_(GONE)))
        with st.lock:
            if st.history_run != (run := self._last_run()):
                st.history_run, st.since, st.history_id, st.history = run, None, 0, set()
            todo = [rows.where(h.changed_at >= (since if st.since is None else st.since), h.id > st.history_id)]
            if st.since is not None and since < st.since:
                todo.append(rows.where(h.changed_at >= since, h.changed_at < st.since, h.id <= st.history_id))
            seen = st.history_id
            for q in todo:
                for i, kind, rel in self._s.execute(q.execution_options(yield_per=BATCH)):
                    if self.excludes(rel or "", kind):
                        st.history.add(i)
                    seen = max(seen, i)
            st.history_id, st.since = seen, since if st.since is None else min(since, st.since)
            return _not_in(self._s, h.id, frozenset(st.history))


def _not_in(s: Session, col, ids: frozenset[int]) -> ColumnElement[bool]:  # noqa: ANN001
    if not ids:
        return true()
    if len(ids) <= MAX_INLINE_IDS:
        return col.not_in(ids)
    listed = bindparam(None, json.dumps(sorted(ids)))
    if s.get_bind().dialect.name == "postgresql":
        item = func.json_array_elements_text(cast(listed, JSON)).table_valued("value").render_derived()
    else:
        item = func.json_each(listed).table_valued("value")
    return col.not_in(select(cast(item.c.value, BigInteger)))
