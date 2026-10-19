"""include / exclude / 敏感檔規則。

- 路徑一律為相對於 target 根目錄、以 / 分隔的 rel_path
- 不含 / 的樣式比對檔名本身（MATCHBASE），例如 ".env*" 會比對任何層級的 .env.local
- exclude 對檔案與資料夾都有效；被排除的資料夾不會展開
- include 只套用在檔案上（資料夾一律展開，才能找到底下符合的檔案）
- 隔離區 .fileatlas-quarantine 永遠排除
"""

from __future__ import annotations

from dataclasses import dataclass

from wcmatch import glob

from fileatlas.config import QUARANTINE_DIR, TargetConfig


@dataclass(frozen=True, slots=True)
class Verdict:
    excluded: bool
    sensitive: bool = False


class Rules:
    def __init__(self, target: TargetConfig) -> None:
        flags = glob.GLOBSTAR | glob.DOTGLOB | glob.MATCHBASE | glob.FORCEUNIX
        if not target.effective_case_sensitive:
            flags |= glob.IGNORECASE
        self._flags = flags
        self._include = target.include or ["**"]
        self._exclude = list(target.exclude)
        self._sensitive = list(target.sensitive)

    def matches(self, rel_path: str, patterns: list[str]) -> bool:
        """rel_path 是否符合任一樣式（語法與大小寫規則同 include / exclude）。"""
        return bool(patterns) and glob.globmatch(rel_path, patterns, flags=self._flags)

    def evaluate(self, rel_path: str, kind: str) -> Verdict:
        top = rel_path.split("/", 1)[0]
        if top == QUARANTINE_DIR:
            return Verdict(excluded=True)
        if self.matches(rel_path, self._exclude):
            return Verdict(excluded=True)
        if kind == "file" and not self.matches(rel_path, self._include):
            return Verdict(excluded=True)
        return Verdict(excluded=False, sensitive=self.matches(rel_path, self._sensitive))
