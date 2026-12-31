"""目前的作業系統使用者名稱，用於紀錄是誰核准、執行了什麼。"""

from __future__ import annotations

import getpass
import os


def current_user() -> str:
    """查不到名稱時回傳 uid：容器以 PUID 指定的使用者通常沒有帳號資料，getpass.getuser() 會引發例外
    （Python 3.12 為 KeyError、3.13 起為 OSError；沒有 pwd 模組的平台為 ImportError）。"""
    try:
        return getpass.getuser()
    except (KeyError, OSError, ImportError):
        return f"uid:{os.getuid()}" if hasattr(os, "getuid") else "unknown"
