"""masked 顯示模式：檔名 / 資料夾名換成穩定假名，並過濾可能洩漏內容的特徵。

假名 = d_ / f_ + base32(HMAC-SHA256(mask_secret, "target_id:entry_id")) 前 8 碼 + 原副檔名。
原副檔名只有像副檔名時才保留（visible_ext）。
同一個檔案每次都是同一個假名，搬移後也不變（entry id 不變）；假名不存進資料庫。
"""

from __future__ import annotations

import base64
import hmac
import os
import re
import secrets
from datetime import datetime

from fileatlas.config import data_dir

# masked 模式下允許回傳的特徵欄位（白名單；未列出的 extractor 整個不回傳）
FEATURE_WHITELIST: dict[str, set[str]] = {
    "mime": {"source"},
    "hash": {"algo", "partial"},
    "text": {"encoding", "line_count", "truncated", "binary"},
    "image": {"width", "height", "format", "exif_datetime"},
    "pdf": {"encrypted", "pages"},
    "office": {"format", "pages", "slides"},
}


_EXT = re.compile(r"[a-z0-9]{1,8}")


def visible_ext(ext: str) -> str:
    """masked 可以顯示的副檔名；不像副檔名時回空字串。索引把最後一個點之後的文字都當成副檔名，
    「2026.05 王小明 薪資」這類檔名的後半段會因此露出來。"""
    return ext if _EXT.fullmatch(ext) else ""


class Masker:
    def __init__(self, secret: bytes) -> None:
        if len(secret) < 16:
            raise ValueError("mask secret 至少需要 16 bytes")
        self._secret = secret

    def token(self, target_id: int, entry_id: int) -> str:
        mac = hmac.digest(self._secret, f"{target_id}:{entry_id}".encode(), "sha256")  # 比 hmac.new 快很多
        return base64.b32encode(mac).decode()[:8]

    def content_hash(self, value: str) -> str:
        """代替內容 hash 的值：仍可比較兩個檔案的內容是否相同，但不能由它反推或猜測內容，也不能與已知檔案比對。"""
        return "hmac:" + hmac.digest(self._secret, f"hash:{value}".encode(), "sha256").hex()[:32]

    def name(self, target_id: int, entry_id: int, kind: str, ext: str) -> str:
        prefix = "d_" if kind == "dir" else "f_"
        ext = visible_ext(ext) if kind == "file" else ""
        suffix = f".{ext}" if ext else ""
        return f"{prefix}{self.token(target_id, entry_id)}{suffix}"


def _is_date(value: object) -> bool:
    """EXIF 日期由檔案決定，可以是任意文字；不是日期就不回傳。"""
    try:
        datetime.fromisoformat(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return True


def filter_features(features: dict[str, dict | None]) -> dict[str, dict]:
    out = {}
    for extractor, data in features.items():
        allowed = FEATURE_WHITELIST.get(extractor)
        if allowed is None or data is None:
            continue
        out[extractor] = {k: v for k, v in data.items() if k in allowed and (k != "exif_datetime" or _is_date(v))}
    return out


def load_mask_secret(explicit: str | None) -> bytes:
    """FILEATLAS_MASK_SECRET 優先；否則讀使用者資料目錄下的檔案，不存在就產生一組並保存。

    secret 一旦變更，所有假名都會改變；請一併備份。
    """
    if explicit:
        return explicit.encode()
    path = data_dir() / "mask_secret"
    if path.exists():
        return bytes.fromhex(path.read_text().strip())
    path.parent.mkdir(parents=True, exist_ok=True)
    secret = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secret.hex())
    return secret
