"""回傳大小控制：cursor 分頁、token 預估。"""

from __future__ import annotations

import base64
import json
import re
import unicodedata
from datetime import UTC, datetime, timedelta

from fileatlas.i18n import Message
from fileatlas.services.errors import BadRequest

MAX_LIMIT = 200
# 看不見的字元：Unicode 的 Default_Ignorable（不在 Cf 類別的部分）與空白的點字
_INVISIBLE = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u2800\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8"
                        "\U000e0000-\U000e0fff]")
# 屬於 Cf 但有字形的字元（阿拉伯文等的數字與節號標記）
_VISIBLE_CF = re.compile("[\u0600-\u0605\u06dd\u070f\u0890\u0891\u08e2\U000110bd\U000110cd]")
# 會隨 ZWJ／ZWNJ 改變字形的印度系文字（unicodedata.name 的第一個字）
_CONJUNCT_SCRIPTS = {"DEVANAGARI", "BENGALI", "GURMUKHI", "GUJARATI", "ORIYA", "TELUGU", "KANNADA", "MALAYALAM", "SINHALA"}
# 阿拉伯系文字中會與後一個字母相連的字母：有「字首」字形的那些（中間加 ZWNJ 才看得出差別）
_JOINING = {chr(int(d[1], 16)) for d in (unicodedata.decomposition(chr(c)).split() for c in range(0xFB50, 0xFEFD))
            if len(d) == 2 and d[0] == "<initial>"}
_EMOJI_BASE = re.compile("[\u00a9\u00ae\u203c\u2049\u2122\u2139\u2190-\u21ff\u2300-\u23ff\u24c2\u25a0-\u27bf\u2900-\u297f"
                         "\u2b00-\u2bff\u3030\u303d\u3297\u3299\U0001f000-\U0001faff]")
_ZWJ_FIRST = re.compile("[\u26d3\u26f9\u2764\U0001f300-\U0001faff]")  # emoji 組合（👩‍💻、❤️‍🔥）的前後成員
_ZWJ_NEXT = re.compile("[\u2194\u2195\u2640\u2642\u2695\u2696\u2708\u27a1\u2b1b\u2764\U0001f300-\U0001faff]")
_FLAGS = re.compile("\U0001f3f4(?:%s)\U000e007f" % "|".join(  # 英格蘭、蘇格蘭、威爾斯的旗幟由看不見的標籤字元組成
    "".join(chr(0xE0000 + ord(c)) for c in tag) for tag in ("gbeng", "gbsct", "gbwls")))


def _shapes_text(text: str, i: int) -> bool:
    """text[i] 雖然看不見，但在這個位置會改變前後文字的字形：emoji 的組合、波斯文與印度系文字的正常寫法。"""
    c, prev, after = text[i], text[i - 1 : i], text[i + 1 : i + 2]
    if c == "\ufe0f":
        return bool(_EMOJI_BASE.match(prev)) or (prev != "" and prev in "0123456789#*" and after == "\u20e3")
    if c not in "\u200c\u200d" or not prev or not after:
        return False
    if c == "\u200d" and _ZWJ_NEXT.match(after):
        return bool(_ZWJ_FIRST.match(text[i - 2 : i - 1] if prev == "\ufe0f" else prev))
    if unicodedata.combining(prev) == 9:  # virama：控制前後子音是否合成連字
        script = unicodedata.name(prev).split()[0]
        return script in _CONJUNCT_SCRIPTS and unicodedata.category(after) == "Lo" \
            and unicodedata.name(after, "").startswith(script)
    if c == "\u200c":
        k = i - 1
        while k > 0 and unicodedata.category(text[k]) == "Mn":  # 母音符號不影響字母是否相連
            k -= 1
        return text[k] in _JOINING and unicodedata.bidirectional(after) == "AL" and unicodedata.category(after) == "Lo"
    return False


def hidden_chars(text: str) -> set[int]:
    """text 中不能照原樣顯示的字元的位置：控制字元、改變書寫方向的字元、看不見的字元、
    看起來像一般空格的其他空白，以及無法以 UTF-8 表示的 surrogate。"""
    if text.isascii() and text.isprintable():
        return set()
    flags = {i for m in _FLAGS.finditer(text) for i in range(*m.span())}
    return {
        i for i, c in enumerate(text)
        if (((cat := unicodedata.category(c)) in ("Cc", "Cs", "Zl", "Zp") or (cat == "Cf" and not _VISIBLE_CF.match(c))
             or (cat == "Zs" and c not in " \u3000") or _INVISIBLE.match(c)) and i not in flags and not _shapes_text(text, i))
    }


def visible(text: str) -> str:
    """標題、理由由 agent 填寫，檔名來自磁碟：把控制字元、改變書寫方向與看不見的字元寫成代碼，免得偽造核准畫面，
    或讓兩個不同的名稱看起來一樣。"""
    hidden = hidden_chars(text)
    return "".join(f"<U+{ord(c):04X}>" if i in hidden else c for i, c in enumerate(text)) if hidden else text


def cell_width(text: str) -> int:
    """終端機顯示 text 需要的欄寬；寬度不確定的字元以兩欄計（舊的中文、日文主控台會畫成兩欄）。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WFA" else 1 for c in text)


def wrap_cells(text: str, width: int, first: int | None = None) -> list[str]:
    """依欄寬折行（first：第一行的欄寬），讓呼叫端在每一行前面加上標記。"""
    rows, row, left = [], "", width if first is None else first
    for c in text:
        cells = cell_width(c)
        if cells > left:
            rows.append(row)
            row, left = "", width
        row, left = row + c, left - cells
    return [*rows, row]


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


def clamp_int(value: int) -> int:
    """把呼叫端給的數字限制在資料庫的整數範圍（有號 64 位元）內：拿來比較大小時結果不變，不會讓查詢失敗。"""
    return max(-(2**63), min(value, 2**63 - 1))


def is_db_id(value: int) -> bool:
    """超出資料庫整數範圍的 id 不可能存在；拿去查詢只會出錯。"""
    return 0 <= value < 2**63


def dt_to_ns(dt: datetime) -> int:
    """限制在資料庫放得下的範圍（1677～2262 年）：更遠的日期當成沒有上下限。"""
    return clamp_int(int(dt.timestamp() * 1e9))


def ns_to_dt(ns: int) -> datetime:
    # 不用 fromtimestamp：Windows 上早於 1970 年太多的時間會引發 OSError
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=ns // 1000)


def ns_to_iso(ns: int | None) -> str | None:
    if ns is None:
        return None
    return ns_to_dt(ns).isoformat(timespec="seconds")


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
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    try:
        return dt.astimezone(UTC)
    except OverflowError:  # 西元 1 年或 9999 年的邊緣，換成 UTC 會超出範圍：差幾小時不影響結果
        return dt.replace(tzinfo=UTC)
