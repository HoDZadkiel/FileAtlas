"""API key 發行、驗證，與生效權限計算。

權限（D38）拆成「改名」（rename：mkdir、move、rename）與「移除」（remove：none／safe／permanent）兩項，
observe／organize／full 是預設組合。生效權限 = key 與 target 上限逐項取較嚴格者；
顯示 = max(key 的顯示模式, target 的 min_display)。任何一方較嚴格就以嚴格的為準。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from fileatlas.i18n import Message
from fileatlas.perms import PRESETS, REMOVE_ORDER, Perms
from fileatlas.services.errors import BadRequest, Unauthorized
from fileatlas.services.scope import Scope, normalize_scope_path, resolve_paths, stored_scope_path
from fileatlas.store.models import ApiKey, ScanTarget, utcnow
from fileatlas.store.targets import target_config
from fileatlas.surveyor.current_rules import RulesView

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
    perms: Perms
    display_mode: str
    can_trigger_scan: bool
    web_user_id: int | None = None  # 網頁帳號（M8）登入時才有
    scope: dict[str, list[str]] | None = None  # D39 目錄白名單：{target: [相對目錄]}；沒列的 target＝整個

    def can_access(self, target_name: str) -> bool:
        return self.allowed_targets is None or target_name in self.allowed_targets

    @property
    def op_mode(self) -> str:
        return self.perms.label


@dataclass(frozen=True, slots=True)
class TargetAccess:
    target_id: int
    name: str
    root_path: str
    perms: Perms
    display_mode: str
    scope: Scope | None = None  # None＝整個 target
    location: re.Pattern[str] | None = None  # 要對呼叫者隱藏的實際位置（D46）；網頁帳號是使用者本人，不隱藏
    content_index: bool = False
    snippet_chars: int = 0  # 文字檔摘要可以回傳幾個字；0＝沒有開啟。以目前的設定為準，索引裡可能還有先前擷取的
    rules: RulesView | None = None  # 目前的排除與敏感檔規則；由 AtlasService 填入

    @property
    def masked(self) -> bool:
        return self.display_mode == "masked"

    @property
    def text_search(self) -> bool:
        return self.content_index and not self.masked

    @property
    def op_mode(self) -> str:
        return self.perms.label

    def public_text(self, text: str | None) -> str | None:
        """系統錯誤訊息常帶完整路徑：回傳給 agent 前把 target 的實際位置換掉（D46），其餘的絕對路徑也不留。"""
        return _ABSOLUTE.sub("<路徑>", self.location.sub("<資料夾>", text)) if text and self.location else text


# 系統訊息裡的絕對路徑（磁碟代號、UNC、以 / 開頭）。放在引號裡的到對應的結尾引號為止：名稱可以含引號（repr 會改用
# 另一種引號，或寫成 \'），所以後面接著空白或標點的才算結尾。沒有引號的無法判斷到哪裡結束，整行都不留
_START = r"""(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|(?<![^\s'"：:（(])(?:\\\\|/(?![\s/])))"""
_ABSOLUTE = re.compile("|".join(
    rf"""(?<={q}){_START}(?:\\.|[^{q}\\\r\n]|\\|{q}(?![\s,;:)\]}}>，。；：、）」]|$))*+""" for q in "'\"")
    + rf"|{_START}[^\r\n]*+", re.MULTILINE)


def _char_pattern(c: str) -> str:
    """路徑中的一個字元，也比對它在 repr、ascii 或 JSON 中的寫法（例如全形空白寫成 \\u3000）。"""
    if c.isascii() and c.isprintable():
        return r"\\*+" + c if c in "'\"" else re.escape(c)
    escapes = {"".join(r"\\*+" + re.escape(x) for x in form[1:-1].split("\\")[1:])
               for form in (ascii(c), json.dumps(c))}
    return f"(?:{'|'.join([re.escape(c), *sorted(escapes)])})"


@lru_cache(maxsize=256)
def location_pattern(*roots: str) -> re.Pattern[str]:
    """比對錯誤訊息裡的根目錄：分隔符號可能是 / 或 \\、被 repr 成兩個，也可能帶 \\\\?\\ 前綴，大小寫不拘。

    訊息可能含掃描到的檔案裡的文字，比對時間要和長度成正比：連續的分隔符號只從開頭比對一次，不回溯。"""
    sep, alts = r"[\\/]++", set()
    for root in {f for r in roots for f in (r, unicodedata.normalize("NFC", r), unicodedata.normalize("NFD", r))}:
        parts = ["".join(map(_char_pattern, x)) for x in re.split(r"[\\/]+", root) if x]
        lead = (rf"(?:(?<![\\/]){sep}\?{sep})?" if re.match(r"[A-Za-z]:", root)
                else rf"(?<![\\/])(?:{sep}\?{sep}UNC)?{sep}")
        if parts:  # 根目錄是「/」時，路徑本來就等於相對路徑，沒有可隱藏的
            alts.add(lead + sep.join(parts))
    # 較長的先比對；後面接英數字時是另一個名稱（/data 與 /database）
    return re.compile(rf"(?:{'|'.join(sorted(alts, key=len, reverse=True)) or '(?!)'})(?![A-Za-z0-9_])", re.IGNORECASE)


def key_perms(row: ApiKey) -> Perms:
    return Perms(row.can_rename, row.remove_level)


def effective_access(ctx: AuthContext, t: ScanTarget) -> TargetAccess:
    cfg = target_config(t)
    perms = ctx.perms.cap(cfg.max_perms)
    display = max(ctx.display_mode, t.min_display, key=DISPLAY_ORDER.__getitem__)
    paths = (ctx.scope or {}).get(t.name) or []
    if paths and not t.case_sensitive:
        paths = resolve_paths(object_session(t), t.id, paths)
    location = None if ctx.interface == "web" else location_pattern(t.root_path, str(cfg.root), str(cfg.write_root))
    return TargetAccess(t.id, t.name, t.root_path, perms, display, Scope.build(paths), location, cfg.content_index,
                        cfg.text_snippet_chars if cfg.text_snippet else 0)


def parse_scope(entries: list[str], targets: list[str] | None) -> dict[str, list[str]] | None:
    """`target:相對目錄` 的清單 → {target: [目錄]}。key 只能存取一個 target 時可以省略 `target:`。"""
    out: dict[str, list[str]] = {}
    for raw in entries:
        name, sep, path = raw.partition(":")
        if not sep:
            if not targets or len(targets) != 1:
                raise BadRequest(Message("server.scope_needs_target", entry=raw))
            name, path = targets[0], raw
        if targets and name not in targets:
            raise BadRequest(Message("server.scope_target_not_allowed", name=name))
        normal = normalize_scope_path(path)
        # 有反斜線的要查索引才知道是名稱的一部分還是分隔字元：先照原樣留著，存入時決定（stored_scope_path）
        out.setdefault(name, []).append(path if "\\" in path else normal)
    return out or None


def resolve_perms(op_mode: str, rename: bool | None = None, remove: str | None = None) -> Perms:
    """預設組合，再以明確指定的項目覆寫。"""
    if op_mode not in OP_ORDER:
        raise BadRequest(Message("server.op_mode_invalid", mode=op_mode))
    base = PRESETS[op_mode]
    if remove is not None and remove not in REMOVE_ORDER:
        raise BadRequest(Message("server.remove_invalid", value=remove))
    return Perms(base.rename if rename is None else rename, base.remove if remove is None else remove)


def _new_plaintext() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def capped_targets(s: Session, row: ApiKey) -> list[tuple[ScanTarget, Perms, str]]:
    """target 上限比 key 嚴格的地方：(target, 實際權限, 實際顯示模式)。"""
    perms, out = key_perms(row), []
    for t in s.scalars(select(ScanTarget).where(ScanTarget.enabled.is_(True)).order_by(ScanTarget.name)):
        if row.allowed_targets and t.name not in row.allowed_targets:
            continue
        actual = perms.cap(target_config(t).max_perms)
        display = max(row.display_mode, t.min_display, key=DISPLAY_ORDER.__getitem__)
        if (actual, display) != (perms, row.display_mode):
            out.append((t, actual, display))
    return out


def _check_targets(s: Session, targets: list[str] | None,
                   scope: dict[str, list[str]] | None) -> dict[str, list[str]] | None:
    """名稱打錯的白名單不會限制任何東西：建立與修改時就拒絕。停用中的 target 也算存在。回傳要存入的白名單。"""
    known = dict(s.execute(select(ScanTarget.name, ScanTarget.id)).all())
    for name in [*(targets or []), *(scope or {})]:
        if name not in known:
            raise BadRequest(Message("server.target_not_found", name=name))
    return scope and {name: [stored_scope_path(s, known[name], p) for p in paths] for name, paths in scope.items()}


def create_key(
    s: Session, name: str, targets: list[str] | None, op_mode: str, display_mode: str, can_trigger_scan: bool,
    rename: bool | None = None, remove: str | None = None, scope: dict[str, list[str]] | None = None,
) -> tuple[ApiKey, str]:
    """建立 key，回傳 (紀錄, 明文)。明文只在此時出現一次。op_mode 是預設組合，rename／remove 可個別覆寫。"""
    perms = resolve_perms(op_mode, rename, remove)
    if display_mode not in DISPLAY_ORDER:
        raise BadRequest(Message("server.display_invalid", mode=display_mode))
    if s.scalar(select(ApiKey.id).where(ApiKey.name == name)) is not None:
        raise BadRequest(Message("server.key_name_exists", name=name))
    scope = _check_targets(s, targets, scope)
    plaintext = _new_plaintext()
    row = ApiKey(
        name=name, key_prefix=plaintext[:PREFIX_LEN], key_hash=_hash(plaintext),
        allowed_targets=sorted(targets) if targets else None, scope=scope,
        op_mode=perms.label, can_rename=perms.rename, remove_level=perms.remove,
        display_mode=display_mode, can_trigger_scan=can_trigger_scan,
    )
    s.add(row)
    s.commit()
    return row, plaintext


def _usable_key(s: Session, name: str) -> ApiKey:
    """還沒撤銷的 key（停用中的也算：停用期間仍可修改設定）。"""
    row = s.scalar(select(ApiKey).where(ApiKey.name == name))
    if row is None or row.revoked_at is not None:
        raise BadRequest(Message("server.key_not_found", name=name))
    return row


def rotate_key(s: Session, name: str) -> tuple[ApiKey, str]:
    """重新產生明文，舊的立即失效；名稱、權限、白名單、停用狀態與提出過的 Plan 都不變。"""
    row = _usable_key(s, name)
    plaintext = _new_plaintext()
    row.key_prefix, row.key_hash = plaintext[:PREFIX_LEN], _hash(plaintext)
    s.commit()
    return row, plaintext


def set_key_disabled(s: Session, name: str, disabled: bool) -> ApiKey:
    """暫時停用或重新啟用。使用者核准過的 Plan 照常執行（與撤銷相同）：核准的是使用者，不是 key；
    沒有人看過的（自動核准）在執行前退回待核准。"""
    row = _usable_key(s, name)
    row.disabled_at = (row.disabled_at or utcnow()) if disabled else None
    s.commit()
    return row


def edit_key(s: Session, name: str, op_mode: str | None = None, rename: bool | None = None,
             remove: str | None = None, display_mode: str | None = None,
             scope: dict[str, list[str]] | None = None, clear_scope: bool = False) -> ApiKey:
    """修改 key 的權限（明文不變）。op_mode 先套用預設組合，再以 rename／remove 覆寫；
    scope 取代整份白名單，clear_scope 取消白名單。"""
    row = _usable_key(s, name)
    if not clear_scope:
        scope = _check_targets(s, None, scope)
    perms = resolve_perms(op_mode, rename, remove) if op_mode else Perms(
        row.can_rename if rename is None else rename, row.remove_level if remove is None else remove)
    if perms.remove not in REMOVE_ORDER:
        raise BadRequest(Message("server.remove_invalid", value=perms.remove))
    if display_mode is not None:
        if display_mode not in DISPLAY_ORDER:
            raise BadRequest(Message("server.display_invalid", mode=display_mode))
        row.display_mode = display_mode
    row.op_mode, row.can_rename, row.remove_level = perms.label, perms.rename, perms.remove
    if clear_scope:
        row.scope = None
    elif scope is not None:
        row.scope = scope
    s.commit()
    return row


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
            if row.revoked_at is not None or row.disabled_at is not None:
                exc = Unauthorized("API key 已撤銷" if row.revoked_at is not None else "API key 已停用，請使用者在 FileAtlas 重新啟用")
                exc.key_id, exc.caller = row.id, row.name
                raise exc
            allowed = frozenset(row.allowed_targets) if row.allowed_targets else None
            if row.scope and set(row.scope) - set(s.scalars(select(ScanTarget.name))):
                # 白名單指向不存在的 target（舊版沒有檢查名稱）：不知道原本要限制哪一個，沒有列在白名單的一律不給
                allowed = frozenset(row.scope) if allowed is None else allowed & frozenset(row.scope)
            return AuthContext(
                key_id=row.id, caller=row.name, interface=interface,
                allowed_targets=allowed,
                perms=key_perms(row), display_mode=row.display_mode, can_trigger_scan=row.can_trigger_scan,
                scope=row.scope or None,
            )
    raise Unauthorized("無效的 API key")
