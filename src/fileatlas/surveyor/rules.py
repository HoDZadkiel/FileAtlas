"""include / exclude / 敏感檔規則。

- 路徑一律為相對於 target 根目錄、以 / 分隔的 rel_path
- 不含 / 的樣式比對檔名本身（MATCHBASE），例如 ".env*" 會比對任何層級的 .env.local
- exclude 對檔案與資料夾都有效；被排除的資料夾不會展開
- include 只套用在檔案上（資料夾一律展開，才能找到底下符合的檔案）
- 安全移除目錄（quarantine_dir，預設 .fileatlasdelete）與舊的 .fileatlas-quarantine 永遠排除；builtin_exclude（預設開啟）時另外套用 BUILTIN_EXCLUDE
- 敏感規則一律不分大小寫（SERVER.KEY 與 server.key 是同一種機密）；符合的資料夾，底下的項目也都是敏感
- 大小寫：呼叫端傳入 scan_targets.case_sensitive（含 profile 與實測）；未傳入時依設定或平台推定
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from wcmatch import glob

from fileatlas.config import BUILTIN_EXCLUDE, LEGACY_QUARANTINE_DIRS, QUARANTINE_DIR, TargetConfig


@lru_cache(maxsize=256)
def _compile(patterns: tuple[str, ...], flags: int):  # noqa: ANN202
    """globmatch 每次呼叫都會重新解析所有樣式；掃描時每個項目要比對兩三次，所以先編譯好重複使用。"""
    return glob.compile(patterns, flags=flags)


def any_pattern(patterns: tuple[str, ...], flags: int):  # noqa: ANN202
    """把所有樣式合成一個正規表示式，一次比對完；逐一比對時，檔案很多的資料夾時間大半花在這裡。"""
    return re.compile("|".join(f"(?:{p})" for p in glob.translate(patterns, flags=flags)[0])).match


_compile_names = lru_cache(maxsize=256)(any_pattern)


def positional(pattern: str) -> bool:
    """是否依位置判斷。只看名稱的樣式（包括 **/名稱）不受上層資料夾搬移或改名影響。"""
    return "/" in pattern.removeprefix("**/")


@lru_cache(maxsize=256)
def _split(patterns: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """（只看名稱的樣式, 依位置判斷的樣式）。"""
    by_name = tuple(n for p in patterns if not positional(p) and (n := p.removeprefix("**/")))
    return by_name, tuple(p for p in patterns if positional(p) or p == "**/")


def _match(rel_path: str, patterns: tuple[str, ...], flags: int) -> bool:
    """只看名稱的樣式只比對最後一段：每個樣式都比對完整路徑的話，時間隨路徑長度增加，長路徑會慢上百倍。"""
    by_name, by_position = _split(patterns)
    return bool(by_name) and _compile_names(by_name, flags)(rel_path.rpartition("/")[2]) is not None \
        or bool(by_position) and _compile(by_position, flags).match(rel_path)


@dataclass(frozen=True, slots=True)
class Verdict:
    excluded: bool
    sensitive: bool = False


class Rules:
    def __init__(self, target: TargetConfig, case_sensitive: bool | None = None) -> None:
        flags = glob.GLOBSTAR | glob.DOTGLOB | glob.MATCHBASE | glob.FORCEUNIX
        if not (target.effective_case_sensitive if case_sensitive is None else case_sensitive):
            flags |= glob.IGNORECASE
        self._flags = flags
        self._include = target.include or ["**"]
        self._all_files = "**" in self._include  # 預設值：每個檔案都符合，不用比對
        self._exclude = (list(BUILTIN_EXCLUDE) if target.builtin_exclude else []) + list(target.exclude)
        self._sensitive = tuple(target.sensitive)
        self._sensitive_dirs: dict[str, bool] = {}  # 資料夾本身或任一上層是否敏感；同目錄的項目共用
        self._fold = bool(flags & glob.IGNORECASE)
        dirs = {target.quarantine_dir, QUARANTINE_DIR, *LEGACY_QUARANTINE_DIRS}
        self._quarantine = tuple(d.casefold() for d in dirs) if self._fold else tuple(dirs)
        self.case_sensitive = not self._fold
        self.positional = any(map(positional, (*self._include, *self._exclude, target.quarantine_dir)))
        self._placed_exclude = tuple(filter(positional, self._exclude))
        self._placed_include = any(map(positional, self._include))

    def matches(self, rel_path: str, patterns: list[str]) -> bool:
        """rel_path 是否符合任一樣式（語法與大小寫規則同 include / exclude）。"""
        return _match(rel_path, tuple(patterns), self._flags)

    def is_sensitive(self, rel_path: str) -> bool:
        """rel_path 或它的任一層上層資料夾是否符合敏感規則。"""
        if not self._sensitive:
            return False
        flags = self._flags | glob.IGNORECASE
        parent, pending = rel_path.rpartition("/")[0], []
        while parent and parent not in self._sensitive_dirs:
            pending.append(parent)
            parent = parent.rpartition("/")[0]
        inside = bool(parent) and self._sensitive_dirs[parent]
        if len(self._sensitive_dirs) > 4096:
            self._sensitive_dirs.clear()
        for d in reversed(pending):
            inside = inside or _match(d, self._sensitive, flags)
            self._sensitive_dirs[d] = inside
        return inside or _match(rel_path, self._sensitive, flags)

    def _in_quarantine(self, rel_path: str) -> bool:
        rel = rel_path.casefold() if self._fold else rel_path
        return any(rel == q or rel.startswith(q + "/") for q in self._quarantine)

    def evaluate(self, rel_path: str, kind: str) -> Verdict:
        if self._in_quarantine(rel_path) or self.matches(rel_path, self._exclude):
            return Verdict(excluded=True)
        if kind == "file" and not self._all_files and not self.matches(rel_path, self._include):
            # 沒列入索引的敏感檔仍要認得出來：所在的資料夾不能成為 Plan 的操作對象（D14）
            return Verdict(excluded=True, sensitive=self.is_sensitive(rel_path))
        return Verdict(excluded=False, sensitive=self.is_sensitive(rel_path))

    def hides(self, rel_path: str, kind: str) -> bool:
        """放在 rel_path 會不會被掃描略過。任何一層都不能用隔離區的名稱當資料夾名：之後搬到根目錄就會消失。"""
        name = rel_path.rpartition("/")[2]
        return (kind == "dir" and (name.casefold() if self._fold else name) in self._quarantine) \
            or self._in_quarantine(rel_path) or self.matches(rel_path, self._exclude) \
            or (kind == "file" and not self.matches(rel_path, self._include))

    def hides_place(self, rel_path: str, kind: str) -> bool:
        """同 hides，連上層資料夾一起看：使用者收緊規則後、重新掃描前，被排除的資料夾還在索引中。"""
        parts = rel_path.split("/")
        return any(self.hides("/".join(parts[:i]), "dir") for i in range(1, len(parts))) or self.hides(rel_path, kind)

    def hides_by_position(self, rel_path: str, kind: str) -> bool:
        """同 hides，但不看只比對名稱的排除樣式：已在索引中的項目隨上層資料夾搬移時，那些結果不會改變。"""
        return self._in_quarantine(rel_path) or _match(rel_path, self._placed_exclude, self._flags) \
            or (kind == "file" and self._placed_include and not self.matches(rel_path, self._include))
