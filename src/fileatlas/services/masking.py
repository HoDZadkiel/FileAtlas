"""masked 顯示模式：檔名 / 資料夾名換成穩定假名，並過濾可能洩漏內容的特徵。

假名 = d_ / f_ + base32(HMAC-SHA256(mask_secret, "target_id:entry_id")) 前 8 碼 + 原副檔名。
同一個檔案每次都是同一個假名，搬移後也不變（entry id 不變）；假名不存進資料庫。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

from platformdirs import user_data_dir

from fileatlas.config import APP_NAME

# masked 模式下允許回傳的特徵欄位（白名單；未列出的 extractor 整個不回傳）
FEATURE_WHITELIST: dict[str, set[str]] = {
    "mime": {"source"},
    "hash": {"algo", "partial"},
    "text": {"encoding", "line_count", "truncated", "binary"},
    "image": {"width", "height", "format", "exif_datetime"},
    "pdf": {"encrypted", "pages"},
    "office": {"format", "pages", "slides"},
}


class Masker:
    def __init__(self, secret: bytes) -> None:
        if len(secret) < 16:
            raise ValueError("mask secret 至少需要 16 bytes")
        self._secret = secret

    def token(self, target_id: int, entry_id: int) -> str:
        mac = hmac.new(self._secret, f"{target_id}:{entry_id}".encode(), hashlib.sha256).digest()
        return base64.b32encode(mac).decode()[:8]

    def name(self, target_id: int, entry_id: int, kind: str, ext: str) -> str:
        prefix = "d_" if kind == "dir" else "f_"
        suffix = f".{ext}" if kind == "file" and ext else ""
        return f"{prefix}{self.token(target_id, entry_id)}{suffix}"


def filter_features(features: dict[str, dict | None]) -> dict[str, dict]:
    out = {}
    for extractor, data in features.items():
        allowed = FEATURE_WHITELIST.get(extractor)
        if allowed is None or data is None:
            continue
        out[extractor] = {k: v for k, v in data.items() if k in allowed}
    return out


def load_mask_secret(explicit: str | None) -> bytes:
    """FILEATLAS_MASK_SECRET 優先；否則讀使用者資料目錄下的檔案，不存在就產生一組並保存。

    secret 一旦變更，所有假名都會改變；請一併備份。
    """
    if explicit:
        return explicit.encode()
    path = Path(user_data_dir(APP_NAME, appauthor=False)) / "mask_secret"
    if path.exists():
        return bytes.fromhex(path.read_text().strip())
    path.parent.mkdir(parents=True, exist_ok=True)
    secret = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secret.hex())
    return secret
