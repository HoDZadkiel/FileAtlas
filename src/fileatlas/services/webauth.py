"""唯讀網頁介面（M8）的帳密登入與 session（D30）。

- 帳號只能用 CLI `fileatlas user` 建立與管理；網頁上沒有註冊、改權限的功能
- 密碼以 scrypt 雜湊（Python 內建，Windows / Linux 都可用）
- 登入失敗過多先限制來源位址（LoginLimiter）；帳號本身要失敗更多次才暫停。登入過的瀏覽器另外計算（remember_browser），
  免得別人一直輸錯就讓本人不能登入
- 設定 App 的「開啟網頁」用一次性連結登入 local 帳號（D60），不必輸入密碼；agent 拿不到連結，所以不能藉此繞過 API key
- 登入後發一個隨機 token，分成兩半：前半放在 HttpOnly cookie，後半（key）交給頁面，之後每個要求都要兩個。cookie 不分埠，
  瀏覽器也會送給 127.0.0.1 其他埠上的程式，所以只有 cookie 不夠。資料庫只存整個 token 的 SHA-256。
  閒置、超過最長時間或服務重新啟動就失效
- 網頁帳號一律是 observe（唯讀）、不能觸發掃描；能看哪些 target、clear 或 masked 依帳號設定
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import math
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from ipaddress import IPv6Address, ip_address, ip_network

from sqlalchemy import and_, case, delete, func, literal, not_, or_, select, true, update
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement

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
# 同一段時間內，帳號失敗到「來源上限的幾倍」才暫停：單一來源在這之前就已受限制，只有多個來源一起猜才會到
ACCOUNT_FACTOR = 4
FORWARDED_FACTOR = 2  # 見 login_limits；要比 ACCOUNT_FACTOR 小，本機的程式才不能靠換來源讓帳號暫停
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
    # failed_logins 大於 0 時，locked_until 是這段計次時間的結束，不是暫停（見 login）
    return not user.failed_logins and user.locked_until is not None and _aware(user.locked_until) > (now or utcnow())


@contextmanager
def login_slot() -> Iterator[None]:
    """處理一次登入的名額；沒有名額時引發 TooManyRequests。要在讀寫資料庫之前取得。"""
    if not LOGIN_SLOTS.acquire(blocking=False):
        raise TooManyRequests(Message("server.login_busy"))
    try:
        yield
    finally:
        LOGIN_SLOTS.release()


def login_source(host: str | None) -> str | None:
    """計算登入次數用的來源；不是 IP 位址時為 None（全部算同一個來源）。

    host 是連線的對方；可信任的反向代理（uvicorn 的 FORWARDED_ALLOW_IPS，預設只有本機）已換成實際來源。"""
    try:
        ip = ip_address(host or "")
    except ValueError:
        return None
    if isinstance(ip, IPv6Address):
        if ip.ipv4_mapped is None:
            return "127.0.0.1" if ip.is_loopback else str(ip_network((ip, 64), strict=False))  # 一個用戶通常有整段 /64
        ip = ip.ipv4_mapped
    return "127.0.0.1" if ip.is_loopback else str(ip)


def login_limits(cfg: WebConfig, source: str | None, forwarded: bool) -> dict[str, int]:
    """一次登入要符合哪些次數限制：名稱 → 可以失敗幾次。

    forwarded：請求帶著 X-Forwarded-For。這個標頭誰都能加，所以帶著它只會多一項限制，不會少：沒有指定可信任的代理時，
    uvicorn 相信本機送來的標頭，本機的程式可以每次換一個來源，因此另外限制合計的次數。"""
    limits = {source or "": cfg.max_failed_logins}
    if forwarded and os.environ.get("FORWARDED_ALLOW_IPS", "*").strip() == "*":
        limits["X-Forwarded-For"] = cfg.max_failed_logins * FORWARDED_FACTOR
    return limits


class LoginLimiter:
    """同一個來源可以連續失敗 max_failed_logins 次，之後每隔 lockout_minutes / max_failed_logins 分鐘才能再試一次，
    不論它試的是哪些帳號。只記在記憶體，服務重新啟動就清除。

    不完全封鎖：本機、反向代理或 Docker 後面的人都是同一個來源，封鎖它等於任何人都能讓所有人不能登入。
    登入成功只退回自己這一次：否則有帳號的人可以穿插自己的登入，無限次地猜別人的密碼。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._used: OrderedDict[str, float] = OrderedDict()  # 名稱 → 用掉的次數全部恢復的時間

    @contextmanager
    def attempt(self, cfg: WebConfig, limits: dict[str, int]) -> Iterator[None]:
        """先扣掉一次才檢查密碼，同時送出的登入才不會超過次數；沒有失敗（或沒有處理）就退回。"""
        window = cfg.lockout_minutes * 60
        now = time.monotonic()
        with self._lock:
            after = {k: max(self._used.get(k, 0.0), now) + window / n for k, n in limits.items()}
            wait = max(after.values()) - now - window
            if wait > 0.001:  # 浮點數的誤差
                raise TooManyRequests(Message("server.login_blocked", minutes=math.ceil(wait / 60)))
            for k, until in after.items():
                self._used[k] = until
                self._used.move_to_end(k)
            while len(self._used) > MAX_SOURCES:
                self._used.popitem(last=False)
        failed = False
        try:
            yield
        except Unauthorized:
            failed = True
            for k, n in limits.items():
                if after[k] - now + window / n > window + 0.001:
                    log.warning("網頁登入失敗過多，限制來源 %s：約 %d 分鐘後才能再試一次",
                                k or "（位址不明）", math.ceil((after[k] - now + window / n - window) / 60))
            raise
        finally:
            if not failed:
                with self._lock:
                    for k, n in limits.items():
                        if k in self._used:
                            self._used[k] -= window / n


_KNOWN_BROWSER = re.compile(r"[A-Za-z0-9_-]{22}\.[0-9a-f]{64}")


def _known_browser(password_hash: str, nonce: str) -> str:
    return f"{nonce}.{hmac.new(password_hash.encode(), f'known-browser:{nonce}'.encode(), hashlib.sha256).hexdigest()}"


def is_known_browser(s: Session, name: str, value: str) -> bool:
    """這個瀏覽器曾以這個帳號登入過嗎？以密碼雜湊計算，改密碼後就失效。

    這項檢查在次數限制之前，可以一直重試，所以不論帳號是否存在，都做同樣的查詢與計算；長度由對方決定的話，
    計算時間的差別可以放大，因此格式不對的先拒絕。"""
    if not _KNOWN_BROWSER.fullmatch(value):
        return False
    found = select(WebUser.password_hash).where(WebUser.name == name).scalar_subquery()
    stored = s.scalar(select(func.coalesce(func.nullif(found, NO_PASSWORD), _DUMMY_HASH)))
    same = hmac.compare_digest(_known_browser(stored, value.partition(".")[0]), value)
    return same and stored != _DUMMY_HASH


def remember_browser(s: Session, name: str, value: str | None) -> str:
    """登入成功後記在瀏覽器的值：之後別人在同一個來源或對同一個帳號一直猜密碼，這個瀏覽器仍可登入。
    不能代替密碼；已經有的沿用，次數才不會重新計算。"""
    if value and is_known_browser(s, name, value):
        return value
    return _known_browser(_user(s, name).password_hash, secrets.token_urlsafe(16))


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


def login(s: Session, cfg: WebConfig, name: str, password: str, max_failures: int, known: bool = False) -> tuple[str, WebUser]:
    """驗證帳密，成功時回傳 (cookie 用的 token 明文, 帳號)。失敗一律回同一個訊息。

    不論帳號不存在、停用或暫停中，都剛好計算一次雜湊、寫一次資料庫，從回應時間看不出差別。max_failures：帳號在 lockout_minutes 內
    失敗幾次就暫停。known：這個瀏覽器登入過（is_known_browser），不受帳號暫停影響，失敗也不算在帳號上。
    計算期間不佔用資料庫連線，所以帳號的狀態可能在這段時間改變：之後的更新都要帶條件，由資料庫判斷。"""
    row = s.scalar(select(WebUser).where(WebUser.name == name)) if name else None
    s.commit()  # 把連線還回去
    stored = row.password_hash if row is not None and row.password_hash != NO_PASSWORD else _DUMMY_HASH
    with _HASHING:
        ok = verify_password(password, stored)
    now = utcnow()
    unlocked = or_(WebUser.locked_until.is_(None), WebUser.locked_until <= now, WebUser.failed_logins > 0)
    active = [WebUser.password_hash == stored, WebUser.disabled_at.is_(None)] + ([] if known else [unlocked])
    if row is None or stored is _DUMMY_HASH or not ok:
        _count_failure(s, cfg, None if row is None or known else row.id, and_(*active), now, max_failures)
        raise Unauthorized(LOGIN_FAILED)
    # 這次更新鎖住這個帳號直到 commit：改密碼或停用若在之前完成就不符合條件，在之後則會撤銷下面新增的 session
    if s.execute(update(WebUser).where(WebUser.id == row.id, *active).values(
            last_login_at=now, **({} if known else {"failed_logins": 0, "locked_until": None})),
            execution_options=_IN_DB).rowcount != 1:
        s.rollback()
        raise Unauthorized(LOGIN_FAILED)
    # 順手清掉這個帳號已失效的 session
    s.execute(delete(WebSession).where(WebSession.user_id == row.id, or_(
        WebSession.revoked_at.is_not(None),
        WebSession.created_at < now - timedelta(hours=cfg.max_session_hours),
        WebSession.last_seen_at < now - timedelta(minutes=cfg.idle_minutes),
    )))
    return _add_session(s, row, now), row


def _count_failure(s: Session, cfg: WebConfig, user_id: int | None, active: ColumnElement[bool], now: datetime,
                   max_failures: int) -> None:
    """帳號的失敗次數加一，到上限就暫停。從第一次失敗起算 lockout_minutes 為一段（結束時間記在 locked_until），
    下一段重新計次；暫停時 failed_logins 為 0、locked_until 是暫停到什麼時候。暫停期間不計次，也不延長暫停。

    不必計次時（沒有這個帳號、停用、暫停中）也把某一列照原值寫回去：少寫一次比較快，看得出帳號是否存在。"""
    any_user = aliased(WebUser)
    target = select(func.min(any_user.id)).scalar_subquery() if user_id is None else user_id
    skip = not_(active) if user_id is not None else true()
    counting = and_(WebUser.failed_logins > 0, WebUser.locked_until > now)
    failures = case((counting, WebUser.failed_logins + 1), else_=1)
    until = literal(now + timedelta(minutes=cfg.lockout_minutes), WebUser.locked_until.type)
    s.execute(update(WebUser).where(WebUser.id == target).values(
        failed_logins=case((skip, WebUser.failed_logins), (failures >= max_failures, 0), else_=failures),
        locked_until=case((or_(skip, and_(counting, failures < max_failures)), WebUser.locked_until), else_=until),
    ), execution_options=_IN_DB)
    s.commit()


def _add_session(s: Session, user: WebUser, now: datetime, ticket: bool = False) -> str:
    token = secrets.token_urlsafe(32)
    if not ticket:  # cookie 與頁面的 key 各一半（見檔案開頭）
        token += "." + secrets.token_urlsafe(32)
    s.add(WebSession(token_hash=_token_hash(token), user_id=user.id, created_at=now, last_seen_at=now, ticket=ticket))
    s.commit()
    return token


def create_ticket(s: Session, check: bool = False) -> str:
    """一次性登入連結用的 token 明文，60 秒內有效。只給設定 App 呼叫。
    check：只用來確認埠上的服務（ticket_challenge），不會開啟，所以帳號停用時也可以建立。"""
    now = utcnow()
    row = s.scalar(select(WebUser).where(WebUser.name == LOCAL_USER))
    if row is None:
        row = WebUser(name=LOCAL_USER, password_hash=NO_PASSWORD, allowed_targets=None, display_mode="clear")
        s.add(row)
        s.flush()
    if row.disabled_at is not None and not check:
        raise BadRequest(Message("server.web_local_disabled", name=LOCAL_USER))
    s.execute(delete(WebSession).where(WebSession.ticket, WebSession.created_at < now - TICKET_MAX_AGE))
    return _add_session(s, row, now, ticket=True)


def ticket_proof(token_hash: str, nonce: str, port: int, host: str = "127.0.0.1") -> str:
    """知道資料庫中這個連結的雜湊才算得出來。包含位址與埠：否則冒充的程式可以把問題轉給真正的服務所在的另一個埠，
    或同一個埠的另一個位址（例如 127.0.0.2、區域網路的位址）。"""
    host = host.removeprefix("::ffff:")  # 以 --host :: 執行時，IPv4 連線的位址
    return hmac.new(token_hash.encode(), f"open-web:{host}:{port}:{nonce}".encode(), hashlib.sha256).hexdigest()


def ticket_challenge(s: Session, ticket: str, nonce: str, port: int) -> tuple[int, str]:
    """設定 App 開啟連結前，要問服務的連結 id 與正確的答案。"""
    token_hash = _token_hash(ticket)
    return s.scalars(select(WebSession.id).where(WebSession.token_hash == token_hash)).one(), \
        ticket_proof(token_hash, nonce, port)


def prove_ticket(s: Session, ticket_id: int, nonce: str, port: int, host: str = "127.0.0.1") -> str | None:
    """服務的回答；沒有這個還沒用過的連結時為 None。答案不能用來登入，也推不出連結。"""
    token_hash = s.scalar(select(WebSession.token_hash).where(WebSession.id == ticket_id, WebSession.ticket))
    return None if token_hash is None else ticket_proof(token_hash, nonce, port, host)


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


def revoke_all_sessions(s: Session) -> None:
    """讓所有登入失效（不包括還沒用的一次性連結）。"""
    s.execute(update(WebSession).where(WebSession.revoked_at.is_(None), not_(WebSession.ticket)).values(revoked_at=utcnow()))
    s.commit()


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
