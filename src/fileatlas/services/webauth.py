"""唯讀網頁介面（M8）的帳密登入與 session（D30）。

- 帳號只能用 CLI `fileatlas user` 建立與管理；網頁上沒有註冊、改權限的功能
- 密碼以 scrypt 雜湊（Python 內建，Windows / Linux 都可用）；連續失敗達上限就暫停登入一段時間
- 登入後發一個隨機 token 放在 HttpOnly cookie；資料庫只存它的 SHA-256。閒置或超過最長時間就失效
- 網頁帳號一律是 observe（唯讀）、不能觸發掃描；能看哪些 target、clear 或 masked 依帳號設定
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from fileatlas.config import WebConfig
from fileatlas.i18n import Message
from fileatlas.perms import PRESETS
from fileatlas.services.auth import DISPLAY_ORDER, AuthContext
from fileatlas.services.errors import BadRequest, Unauthorized
from fileatlas.store.models import WebSession, WebUser, utcnow

MIN_PASSWORD_LEN = 8
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}
TOUCH_EVERY = timedelta(seconds=60)  # last_seen_at 最多每分鐘更新一次，避免每個請求都寫資料庫
LOGIN_FAILED = Message("server.login_failed")


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${_b64(salt)}${_b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        want = base64.b64decode(dk)
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(want))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, want)


_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))  # 帳號不存在時也算一次 scrypt，讓回應時間一致


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite 讀回來沒有時區


def is_locked(user: WebUser, now: datetime | None = None) -> bool:
    return user.locked_until is not None and _aware(user.locked_until) > (now or utcnow())


def _check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LEN:
        raise BadRequest(f"密碼至少 {MIN_PASSWORD_LEN} 個字元")


def _user(s: Session, name: str) -> WebUser:
    row = s.scalar(select(WebUser).where(WebUser.name == name))
    if row is None:
        raise BadRequest(f"找不到帳號：{name}")
    return row


def _revoke_sessions(s: Session, user_id: int) -> None:
    s.execute(update(WebSession).where(WebSession.user_id == user_id, WebSession.revoked_at.is_(None))
              .values(revoked_at=utcnow()))


# ---- 帳號管理（只給 CLI 呼叫）-------------------------------------------------


def create_user(s: Session, name: str, password: str, targets: list[str] | None, display_mode: str) -> WebUser:
    if display_mode not in DISPLAY_ORDER:
        raise BadRequest(f"顯示模式不正確：{display_mode}")
    if not name or len(name) > 100:
        raise BadRequest("帳號名稱長度需為 1～100")
    if s.scalar(select(WebUser.id).where(WebUser.name == name)) is not None:
        raise BadRequest(f"帳號已存在：{name}")
    _check_password(password)
    row = WebUser(name=name, password_hash=hash_password(password),
                  allowed_targets=sorted(targets) if targets else None, display_mode=display_mode)
    s.add(row)
    s.commit()
    return row


def set_password(s: Session, name: str, password: str) -> None:
    """改密碼並登出這個帳號所有的 session、解除暫停。"""
    _check_password(password)
    row = _user(s, name)
    row.password_hash = hash_password(password)
    row.failed_logins, row.locked_until = 0, None
    _revoke_sessions(s, row.id)
    s.commit()


def set_disabled(s: Session, name: str, disabled: bool) -> None:
    row = _user(s, name)
    row.disabled_at = utcnow() if disabled else None
    if disabled:
        _revoke_sessions(s, row.id)
    s.commit()


def unlock(s: Session, name: str) -> None:
    row = _user(s, name)
    row.failed_logins, row.locked_until = 0, None
    s.commit()


# ---- 登入與 session ------------------------------------------------------------


def login(s: Session, cfg: WebConfig, name: str, password: str) -> tuple[str, WebUser]:
    """驗證帳密，成功時回傳 (cookie 用的 token 明文, 帳號)。失敗一律回同一個訊息。"""
    now = utcnow()
    row = s.scalar(select(WebUser).where(WebUser.name == name)) if name else None
    if row is None or row.disabled_at is not None:
        verify_password(password, _DUMMY_HASH)
        raise Unauthorized(LOGIN_FAILED)
    if is_locked(row, now):
        raise Unauthorized(LOGIN_FAILED)  # 暫停期間不驗證密碼，也不延長暫停
    if not verify_password(password, row.password_hash):
        row.failed_logins += 1
        if row.failed_logins >= cfg.max_failed_logins:
            row.failed_logins, row.locked_until = 0, now + timedelta(minutes=cfg.lockout_minutes)
        s.commit()
        raise Unauthorized(LOGIN_FAILED)
    row.failed_logins, row.locked_until, row.last_login_at = 0, None, now
    # 順手清掉這個帳號已失效的 session
    s.execute(delete(WebSession).where(WebSession.user_id == row.id, or_(
        WebSession.revoked_at.is_not(None),
        WebSession.created_at < now - timedelta(hours=cfg.max_session_hours),
        WebSession.last_seen_at < now - timedelta(minutes=cfg.idle_minutes),
    )))
    token = secrets.token_urlsafe(32)
    s.add(WebSession(token_hash=_token_hash(token), user_id=row.id, created_at=now, last_seen_at=now))
    s.commit()
    return token, row


def logout(s: Session, token: str | None) -> bool:
    if not token:
        return False
    sess = s.scalar(select(WebSession).where(WebSession.token_hash == _token_hash(token)))
    if sess is None or sess.revoked_at is not None:
        return False
    sess.revoked_at = utcnow()
    s.commit()
    return True


def authenticate_session(s: Session, cfg: WebConfig, token: str | None) -> AuthContext:
    if not token:
        raise Unauthorized(Message("server.not_logged_in"))
    sess = s.scalar(select(WebSession).where(WebSession.token_hash == _token_hash(token)))
    now = utcnow()
    if (sess is None or sess.revoked_at is not None
            or _aware(sess.created_at) < now - timedelta(hours=cfg.max_session_hours)
            or _aware(sess.last_seen_at) < now - timedelta(minutes=cfg.idle_minutes)):
        raise Unauthorized(Message("server.session_expired"))
    user = s.get(WebUser, sess.user_id)
    if user is None or user.disabled_at is not None:
        raise Unauthorized(Message("server.session_expired"))
    if now - _aware(sess.last_seen_at) >= TOUCH_EVERY:
        sess.last_seen_at = now
        s.commit()
    return AuthContext(
        key_id=None, caller=user.name, interface="web",
        allowed_targets=frozenset(user.allowed_targets) if user.allowed_targets else None,
        perms=PRESETS["observe"], display_mode=user.display_mode, can_trigger_scan=False, web_user_id=user.id,
    )
