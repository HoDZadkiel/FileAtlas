"""API key 發行、驗證，與生效模式計算。

生效模式 = min(key 的操作模式, target 的 max_mode)；顯示 = max(key 的顯示模式, target 的 min_display)。
任何一方較嚴格就以嚴格的為準。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from fileatlas.services.errors import BadRequest, Unauthorized
from fileatlas.store.models import ApiKey, ScanTarget, utcnow

KEY_PREFIX = "fa_"
PREFIX_LEN = 11  # "fa_" + 8 字元，用於查找；不足以推出 key
OP_ORDER = {"observe": 0, "organize": 1, "full": 2}
DISPLAY_ORDER = {"clear": 0, "masked": 1}


def _hash(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class AuthContext:
    key_id: int | None  # 網頁帳號登入時為 None
    caller: str
    interface: str
    allowed_targets: frozenset[str] | None  # None = 全部
    op_mode: str
    display_mode: str
    can_trigger_scan: bool
    web_user_id: int | None = None  # 網頁帳號（M8）登入時才有

    def can_access(self, target_name: str) -> bool:
        return self.allowed_targets is None or target_name in self.allowed_targets


@dataclass(frozen=True, slots=True)
class TargetAccess:
    target_id: int
    name: str
    root_path: str
    op_mode: str
    display_mode: str

    @property
    def masked(self) -> bool:
        return self.display_mode == "masked"


def effective_access(ctx: AuthContext, t: ScanTarget) -> TargetAccess:
    op = min(ctx.op_mode, t.max_mode, key=OP_ORDER.__getitem__)
    display = max(ctx.display_mode, t.min_display, key=DISPLAY_ORDER.__getitem__)
    return TargetAccess(t.id, t.name, t.root_path, op, display)


def create_key(
    s: Session, name: str, targets: list[str] | None, op_mode: str, display_mode: str, can_trigger_scan: bool
) -> tuple[ApiKey, str]:
    """建立 key，回傳 (紀錄, 明文)。明文只在此時出現一次。"""
    if op_mode not in OP_ORDER or display_mode not in DISPLAY_ORDER:
        raise BadRequest(f"模式不正確：{op_mode} / {display_mode}")
    if s.scalar(select(ApiKey.id).where(ApiKey.name == name)) is not None:
        raise BadRequest(f"key 名稱已存在：{name}")
    plaintext = KEY_PREFIX + secrets.token_urlsafe(32)
    row = ApiKey(
        name=name, key_prefix=plaintext[:PREFIX_LEN], key_hash=_hash(plaintext),
        allowed_targets=sorted(targets) if targets else None,
        op_mode=op_mode, display_mode=display_mode, can_trigger_scan=can_trigger_scan,
    )
    s.add(row)
    s.commit()
    return row, plaintext


def revoke_key(s: Session, name: str) -> bool:
    row = s.scalar(select(ApiKey).where(ApiKey.name == name))
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = utcnow()
    s.commit()
    return True


def authenticate(s: Session, plaintext: str | None, interface: str) -> AuthContext:
    if not plaintext or not plaintext.startswith(KEY_PREFIX):
        raise Unauthorized("缺少或格式錯誤的 API key")
    digest = _hash(plaintext)
    for row in s.scalars(select(ApiKey).where(ApiKey.key_prefix == plaintext[:PREFIX_LEN])):
        if hmac.compare_digest(row.key_hash, digest):
            if row.revoked_at is not None:
                raise Unauthorized("API key 已撤銷")
            return AuthContext(
                key_id=row.id, caller=row.name, interface=interface,
                allowed_targets=frozenset(row.allowed_targets) if row.allowed_targets else None,
                op_mode=row.op_mode, display_mode=row.display_mode, can_trigger_scan=row.can_trigger_scan,
            )
    raise Unauthorized("無效的 API key")
