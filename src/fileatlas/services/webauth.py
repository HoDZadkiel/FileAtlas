"""唯讀網頁介面（M8）的帳密登入與 session（D30）。

- 帳號只能用 CLI `fileatlas user` 建立與管理；網頁上沒有註冊、改權限的功能
- 密碼以 scrypt 雜湊（Python 內建，Windows / Linux 都可用）
- 登入失敗過多先封鎖來源位址（SourceBlocker）；帳號本身要失敗更多次才暫停，免得別人輸錯幾次就讓本人不能登入
- 設定 App 的「開啟網頁」用一次性連結登入 local 帳號（D60），不必輸入密碼；agent 拿不到連結，所以不能藉此繞過 API key
- 登入後發一個隨機 token 放在 HttpOnly cookie；資料庫只存它的 SHA-256。閒置或超過最長時間就失效
- 網頁帳號一律是 observe（唯讀）、不能觸發掃描；能看哪些 target、clear 或 masked 依帳號設定
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from ipaddress import IPv6Address, ip_address, ip_network

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from fileatlas.config import WebConfig
from fileatlas.i18n import Message
from fileatlas.perms import PRESETS
from fileatlas.services.auth import DISPLAY_ORDER, AuthContext
from fileatlas.services.errors import BadRequest, TooManyRequests, Unauthorized
from fileatlas.store.models import WebSession, WebUser, utcnow

log = logging.getLogger(__name__)

MIN_PASSWORD_LEN = 8
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}
TOUCH_EVERY = timedelta(seconds=60)  # last_seen_at 最多每分鐘更新一次，避免每個請求都寫資料庫
LOCAL_USER = "local"  # 從設定 App 開啟網頁時用的帳號（D60）；沒有密碼，不能從登入頁登入
NO_PASSWORD = "!"  # verify_password 一律不符合
TICKET_MAX_AGE = timedelta(seconds=60)
LOGIN_FAILED = Message("server.login_failed")
# scrypt 每次約用 16 MiB 與數十毫秒的 CPU，而登入不需要任何憑證：同時處理的登入超過上限就直接拒絕，
# 其中同時計算的只有 2 個。等待的登入會佔住 REST 與 MCP 共用的執行緒，所以上限不能太大
MAX_PENDING_LOGINS = 8
LOGIN_SLOTS = threading.BoundedSemaphore(MAX_PENDING_LOGINS)
_HASHING = threading.BoundedSemaphore(2)
# 知道來源位址時，帳號累計失敗到「來源上限的幾倍」才暫停：單一來源在這之前就已被封鎖，只有多個來源一起猜才會到
ACCOUNT_FACTOR = 4
MAX_SOURCES = 10_000  # 只記最近的來源，記憶體不會無限增加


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


@contextmanager
def login_slot() -> Iterator[None]:
    """處理一次登入的名額；沒有名額時引發 TooManyRequests。要在讀寫資料庫之前取得。"""
    if not LOGIN_SLOTS.acquire(blocking=False):
        raise TooManyRequests(Message("server.login_busy"))
    try:
        yield
    finally:
        LOGIN_SLOTS.release()


def login_source(host: str | None, forwarded_for: str | None) -> str | None:
    """計算失敗次數用的來源；無法分辨時為 None（改為只看帳號）。

    host 是連線的對方；可信任的反向代理（uvicorn 的 FORWARDED_ALLOW_IPS，預設只有本機）已換成實際來源。帶著
    X-Forwarded-For 卻沒有換掉，表示隔著不受信任的代理：所有人看起來都是同一個位址，封鎖它會擋住所有人。"""
    try:
        ip = ip_address(host or "")
    except ValueError:
        return None
    if forwarded_for and host not in (h.strip() for h in forwarded_for.split(",")):
        return None
    if isinstance(ip, IPv6Address):
        if ip.ipv4_mapped is None:
            return "127.0.0.1" if ip.is_loopback else str(ip_network((ip, 64), strict=False))  # 一個用戶通常有整段 /64
        ip = ip.ipv4_mapped
    return "127.0.0.1" if ip.is_loopback else str(ip)


class SourceBlocker:
    """同一個來源登入失敗過多次就封鎖一段時間，不論它試的是哪些帳號。只記在記憶體，服務重新啟動就清除。
    登入成功不會歸零：否則有帳號的人可以穿插自己的登入，無限次地猜別人的密碼。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: OrderedDict[str, tuple[int, float]] = OrderedDict()  # 來源 → (次數, 最後一次失敗的時間)

    def check(self, cfg: WebConfig, source: str | None) -> None:
        with self._lock:
            n, last = self._failures.get(source or "", (0, 0.0))
        left = last + cfg.lockout_minutes * 60 - time.monotonic()
        if n >= cfg.max_failed_logins and left > 0:
            raise TooManyRequests(Message("server.login_blocked", minutes=math.ceil(left / 60)))

    def failed(self, cfg: WebConfig, source: str | None) -> None:
        if source is None:
            return
        now = time.monotonic()
        with self._lock:
            n, last = self._failures.pop(source, (0, 0.0))
            n = n + 1 if now - last < cfg.lockout_minutes * 60 else 1
            self._failures[source] = (n, now)
            if len(self._failures) > MAX_SOURCES:
                self._failures.popitem(last=False)
        if n == cfg.max_failed_logins:
            log.warning("網頁登入失敗過多，封鎖來源 %s %d 分鐘", source, cfg.lockout_minutes)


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


# 條件只由資料庫判斷：讀進來的帳號可能已經過時，而且 SQLite 讀回來的時間沒有時區，不能在 Python 比較
_IN_DB = {"synchronize_session": False}


def login(s: Session, cfg: WebConfig, name: str, password: str, max_failures: int) -> tuple[str, WebUser]:
    """驗證帳密，成功時回傳 (cookie 用的 token 明文, 帳號)。失敗一律回同一個訊息。

    不論帳號不存在、停用或暫停中，都剛好計算一次雜湊，從回應時間看不出差別。max_failures：帳號累計失敗幾次就暫停。計算期間不佔用資料庫連線，
    所以帳號的狀態可能在這段時間改變：之後的更新都要帶條件，由資料庫判斷。"""
    row = s.scalar(select(WebUser).where(WebUser.name == name)) if name else None
    s.commit()  # 把連線還回去
    stored = row.password_hash if row is not None and row.password_hash != NO_PASSWORD else _DUMMY_HASH
    with _HASHING:
        ok = verify_password(password, stored)
    if row is None or stored is _DUMMY_HASH:
        raise Unauthorized(LOGIN_FAILED)
    now = utcnow()
    active = (WebUser.id == row.id, WebUser.password_hash == stored, WebUser.disabled_at.is_(None),
              or_(WebUser.locked_until.is_(None), WebUser.locked_until <= now))
    if not ok:  # 暫停期間不計次，也不延長暫停
        s.execute(update(WebUser).where(*active).values(failed_logins=WebUser.failed_logins + 1), execution_options=_IN_DB)
        s.execute(update(WebUser).where(WebUser.id == row.id, WebUser.failed_logins >= max_failures)
                  .values(failed_logins=0, locked_until=now + timedelta(minutes=cfg.lockout_minutes)), execution_options=_IN_DB)
        s.commit()
        raise Unauthorized(LOGIN_FAILED)
    # 這次更新鎖住這個帳號直到 commit：改密碼或停用若在之前完成就不符合條件，在之後則會撤銷下面新增的 session
    if s.execute(update(WebUser).where(*active).values(
            failed_logins=0, locked_until=None, last_login_at=now), execution_options=_IN_DB).rowcount != 1:
        s.rollback()
        raise Unauthorized(LOGIN_FAILED)
    # 順手清掉這個帳號已失效的 session
    s.execute(delete(WebSession).where(WebSession.user_id == row.id, or_(
        WebSession.revoked_at.is_not(None),
        WebSession.created_at < now - timedelta(hours=cfg.max_session_hours),
        WebSession.last_seen_at < now - timedelta(minutes=cfg.idle_minutes),
    )))
    return _add_session(s, row, now), row


def _add_session(s: Session, user: WebUser, now: datetime, ticket: bool = False) -> str:
    token = secrets.token_urlsafe(32)
    s.add(WebSession(token_hash=_token_hash(token), user_id=user.id, created_at=now, last_seen_at=now, ticket=ticket))
    s.commit()
    return token


def create_ticket(s: Session) -> str:
    """一次性登入連結用的 token 明文，60 秒內有效。只給設定 App 呼叫。"""
    now = utcnow()
    row = s.scalar(select(WebUser).where(WebUser.name == LOCAL_USER))
    if row is None:
        row = WebUser(name=LOCAL_USER, password_hash=NO_PASSWORD, allowed_targets=None, display_mode="clear")
        s.add(row)
        s.flush()
    if row.disabled_at is not None:
        raise BadRequest(Message("server.web_local_disabled", name=LOCAL_USER))
    s.execute(delete(WebSession).where(WebSession.ticket, WebSession.created_at < now - TICKET_MAX_AGE))
    return _add_session(s, row, now, ticket=True)


def ticket_proof(token_hash: str, nonce: str, port: int) -> str:
    """知道資料庫中這個連結的雜湊才算得出來。包含埠：否則冒充的程式可以把問題轉給另一個埠上真正的服務。"""
    return hmac.new(token_hash.encode(), f"open-web:{port}:{nonce}".encode(), hashlib.sha256).hexdigest()


def ticket_challenge(s: Session, ticket: str, nonce: str, port: int) -> tuple[int, str]:
    """設定 App 開啟連結前，要問服務的連結 id 與正確的答案。"""
    token_hash = _token_hash(ticket)
    return s.scalars(select(WebSession.id).where(WebSession.token_hash == token_hash)).one(), \
        ticket_proof(token_hash, nonce, port)


def prove_ticket(s: Session, ticket_id: int, nonce: str, port: int) -> str | None:
    """服務的回答；沒有這個還沒用過的連結時為 None。答案不能用來登入，也推不出連結。"""
    token_hash = s.scalar(select(WebSession.token_hash).where(WebSession.id == ticket_id, WebSession.ticket))
    return None if token_hash is None else ticket_proof(token_hash, nonce, port)


def redeem_ticket(s: Session, ticket: str) -> tuple[str, WebUser]:
    """用一次性連結登入；用過、過期或帳號已停用時引發 Unauthorized。"""
    now = utcnow()
    row = s.scalar(select(WebSession).where(WebSession.ticket, WebSession.token_hash == _token_hash(ticket)))
    if row is None:
        raise Unauthorized(Message("server.web_link.once"))
    created, user_id = _aware(row.created_at), row.user_id
    # 以刪除的筆數判斷有沒有搶到：同一個連結同時開兩次，只有一次成功
    if s.execute(delete(WebSession).where(WebSession.id == row.id)).rowcount != 1:
        raise Unauthorized(Message("server.web_link.once"))
    if created < now - TICKET_MAX_AGE or s.execute(update(WebUser).where(
            WebUser.id == user_id, WebUser.disabled_at.is_(None)).values(last_login_at=now)).rowcount != 1:
        s.commit()
        raise Unauthorized(Message("server.web_link.once"))
    user = s.get(WebUser, user_id)
    return _add_session(s, user, now), user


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
    if (sess is None or sess.ticket or sess.revoked_at is not None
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
