"""操作權限（D38）：API key 與 target 上限共用的權限模型。不依賴其他模組，config 與 services 都能匯入。"""

from __future__ import annotations

from dataclasses import dataclass

REMOVE_ORDER = {"none": 0, "safe": 1, "permanent": 2}
RENAME_OPS = frozenset({"mkdir", "move", "rename"})


@dataclass(frozen=True, slots=True)
class Perms:
    """可執行的操作（D38）。rename 與 remove 都沒有時只能提出建議（observe：Plan 由使用者自行執行）。"""

    rename: bool
    remove: str  # none / safe / permanent

    @classmethod
    def preset(cls, mode: str) -> Perms:
        return PRESETS[mode]

    @property
    def label(self) -> str:
        """預設組合的名稱；不是任何預設組合時為 custom。"""
        return next((name for name, p in PRESETS.items() if p == self), "custom")

    @property
    def suggest_only(self) -> bool:
        return not self.rename and self.remove == "none"

    def allows(self, op: str) -> bool:
        if self.suggest_only:
            return True  # 建議可以包含任何操作，由使用者自行判斷
        return self.rename if op in RENAME_OPS else self.remove != "none"

    def cap(self, limit: Perms) -> Perms:
        """逐項取較嚴格者。"""
        return Perms(self.rename and limit.rename, min(self.remove, limit.remove, key=REMOVE_ORDER.__getitem__))

    def describe(self) -> str:
        return f"rename={'yes' if self.rename else 'no'} remove={self.remove}"


PRESETS = {
    "observe": Perms(False, "none"),
    "organize": Perms(True, "none"),
    "full": Perms(True, "safe"),
}
