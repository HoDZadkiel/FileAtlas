"""檔名正規化：存放用名稱一律為合法 UTF-8 的 NFC；與原始名稱不同時另存原始位元組。

原始名稱可能含有 surrogate：
- POSIX：無法以檔案系統編碼解碼的位元組，被 os 以 surrogateescape 表示
- Windows：不成對的 UTF-16 surrogate
兩者都以 'utf-8' + 'surrogatepass' 編碼保存，可無損還原成 Python str。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class NormalizedName:
    name: str  # 存放 / 顯示用（NFC、合法 UTF-8）
    raw: bytes | None  # 與 name 不同時才有值
    encoding_ok: bool


def _has_surrogate(s: str) -> bool:
    return any(0xD800 <= ord(c) <= 0xDFFF for c in s)


def storable(text: str, limit: int | None = None) -> str:
    """讓不可信的文字（檔案內容、函式庫的錯誤訊息）能寫入資料庫：落單的 surrogate 兩種資料庫都拒收，
    PostgreSQL 另外拒收 NUL。limit 是保留的字數。"""
    if limit is not None and len(text) > limit:
        text = text[:limit] + "…"
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def normalize_name(original: str) -> NormalizedName:
    if original.isascii():  # 大多數的名稱；以下的檢查都不會改變它
        return NormalizedName(original, None, True)
    encoding_ok = not _has_surrogate(original)
    display = original if encoding_ok else original.encode("utf-8", "backslashreplace").decode("utf-8")
    display = unicodedata.normalize("NFC", display)
    raw = None if display == original else original.encode("utf-8", "surrogatepass")
    return NormalizedName(display, raw, encoding_ok)


def restore_name(name: str, raw: bytes | None) -> str:
    """把存放的名稱還原成可用於 os 呼叫的原始 str。"""
    return name if raw is None else raw.decode("utf-8", "surrogatepass")


def split_ext(name: str) -> str:
    """回傳小寫副檔名（不含點）；以點開頭的隱藏檔且無其他點時視為無副檔名。"""
    stem, dot, ext = name.rpartition(".")
    ext = ext.lower()  # 先轉小寫再量長度：有些字元轉小寫後會變長
    if not dot or not stem or len(ext) > 32:
        return ""
    return ext
