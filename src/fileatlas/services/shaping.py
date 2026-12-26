"""回傳大小控制：cursor 分頁、token 預估。"""

from __future__ import annotations

import base64
import json
import unicodedata
from datetime import UTC, datetime

from fileatlas.i18n import Message
from fileatlas.services.errors import BadRequest

MAX_LIMIT = 200
BIDI = ("LRE", "RLE", "LRO", "RLO", "PDF", "LRI", "RLI", "FSI", "PDI")


def visible(text: str) -> str:
    """標題、理由由 agent 填寫，檔名來自磁碟：把控制字元與改變書寫方向的字元寫成代碼，免得偽造核准畫面。"""
    return "".join(
        f"<U+{ord(c):04X}>" if unicodedata.category(c) in ("Cc", "Zl", "Zp") or unicodedata.bidirectional(c) in BIDI
        else c for c in text)


def encode_cursor(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> dict:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded))
    except (ValueError, RecursionError) as exc:
        raise BadRequest(Message("server.bad_cursor")) from exc
    if not isinstance(data, dict):
        raise BadRequest(Message("server.bad_cursor"))
    return data


def cursor_int(data: dict, key: str, minimum: int = 0) -> int:
    """cursor 中的整數；缺少、型別不對或超出資料庫的整數範圍都是格式錯誤。"""
    value = data.get(key)
    if type(value) is not int or not minimum <= value < 2**63:
        raise BadRequest(Message("server.bad_cursor"))
    return value


def cursor_text(data: dict, key: str) -> str:
    """cursor 中的文字；排除資料庫無法接受的 NUL 與不成對的 surrogate。"""
    value = data.get(key)
    if not isinstance(value, str) or "\0" in value or any("\ud800" <= c <= "\udfff" for c in value):
        raise BadRequest(Message("server.bad_cursor"))
    return value


def clamp_limit(limit: int, default: int = 50) -> int:
    if limit is None:
        return default
    if limit < 1:
        raise BadRequest(Message("server.limit_too_small"))
    return min(limit, MAX_LIMIT)


def estimate_tokens(obj: object) -> int:
    """粗估 token 數：ASCII 約 4 字元 1 token，CJK 等非 ASCII 字元約 1 字元 1 token。"""
    text = json.dumps(obj, ensure_ascii=False, default=str)
    non_ascii = sum(1 for c in text if ord(c) > 127)
    return (len(text) - non_ascii) // 4 + non_ascii + 1


def ns_to_iso(ns: int | None) -> str | None:
    if ns is None:
        return None
    return datetime.fromtimestamp(ns / 1e9, UTC).isoformat(timespec="seconds")


def dt_to_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat(timespec="seconds")


def parse_iso(value: str | None, field: str) -> datetime | None:
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError as exc:
        raise BadRequest(Message("server.not_iso_time", field=field, value=value)) from exc
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(UTC)
