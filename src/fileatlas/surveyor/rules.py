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

from dataclasses import dataclass
from functools import lru_cache

from wcmatch import glob

from fileatlas.config import BUILTIN_EXCLUDE, LEGACY_QUARANTINE_DIRS, QUARANTINE_DIR, TargetConfig


@lru_cache(maxsize=256)
def _compile(patterns: tuple[str, ...], flags: int):  # noqa: ANN202
    """globmatch 每次呼叫都會重新解析所有樣式；掃描時每個項目要比對兩三次，所以先編譯好重複使用。"""
    return glob.compile(patterns, flags=flags)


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
        self._exclude = (list(BUILTIN_EXCLUDE) if target.builtin_exclude else []) + list(target.exclude)
        self._sensitive = tuple(target.sensitive)
        self._sensitive_dirs: dict[str, bool] = {}  # 資料夾本身或任一上層是否敏感；同目錄的項目共用
        self._fold = bool(flags & glob.IGNORECASE)
        dirs = {target.quarantine_dir, QUARANTINE_DIR, *LEGACY_QUARANTINE_DIRS}
        self._quarantine = tuple(d.casefold() for d in dirs) if self._fold else tuple(dirs)
        self.case_sensitive = not self._fold
        # 有沒有依位置判斷的樣式：只看名稱的樣式（包括 **/名稱）不受上層資料夾搬移或改名影響
        self.positional = any("/" in p.removeprefix("**/")
                              for p in (*self._include, *self._exclude, target.quarantine_dir))

    def matches(self, rel_path: str, patterns: list[str]) -> bool:
        """rel_path 是否符合任一樣式（語法與大小寫規則同 include / exclude）。"""
        return bool(patterns) and _compile(tuple(patterns), self._flags).match(rel_path)

    def _is_sensitive(self, rel_path: str) -> bool:
        """rel_path 或它的任一層上層資料夾是否符合敏感規則。"""
        if not self._sensitive:
            return False
        match = _compile(self._sensitive, self._flags | glob.IGNORECASE).match
        parent, pending = rel_path.rpartition("/")[0], []
        while parent and parent not in self._sensitive_dirs:
            pending.append(parent)
            parent = parent.rpartition("/")[0]
        inside = bool(parent) and self._sensitive_dirs[parent]
        if len(self._sensitive_dirs) > 4096:
            self._sensitive_dirs.clear()
        for d in reversed(pending):
            inside = inside or match(d)
            self._sensitive_dirs[d] = inside
        return inside or match(rel_path)

    def evaluate(self, rel_path: str, kind: str) -> Verdict:
        rel = rel_path.casefold() if self._fold else rel_path
        if any(rel == q or rel.startswith(q + "/") for q in self._quarantine):
            return Verdict(excluded=True)
        if self.matches(rel_path, self._exclude):
            return Verdict(excluded=True)
        if kind == "file" and not self.matches(rel_path, self._include):
            # 沒列入索引的敏感檔仍要認得出來：所在的資料夾不能成為 Plan 的操作對象（D14）
            return Verdict(excluded=True, sensitive=self._is_sensitive(rel_path))
        return Verdict(excluded=False, sensitive=self._is_sensitive(rel_path))

    def hides(self, rel_path: str, kind: str) -> bool:
        """放在 rel_path 會不會被掃描略過。任何一層都不能用隔離區的名稱當資料夾名：之後搬到根目錄就會消失。"""
        name = rel_path.rpartition("/")[2]
        return (kind == "dir" and (name.casefold() if self._fold else name) in self._quarantine) \
            or self.evaluate(rel_path, kind).excluded
