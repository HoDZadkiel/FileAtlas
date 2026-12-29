"""把一次性連結交給瀏覽器（D43、D60），不讓這台電腦的其他帳號看到。

Linux 開瀏覽器時，網址會出現在行程的命令列，其他帳號都讀得到，可以搶先用掉連結。
所以改為開啟一個只有本人能讀的暫存網頁，由它轉到連結；命令列上只有檔案位置。
Windows 的一般帳號看不到其他帳號的命令列，macOS 經 osascript 的標準輸入傳遞，都直接開啟網址。
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import threading
import webbrowser
from html import escape
from pathlib import Path

KEEP_SECONDS = 60  # 與登入連結的有效時間相同（services/webauth.py 的 TICKET_MAX_AGE）
PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="referrer" content="no-referrer"><title>FileAtlas</title>
<meta http-equiv="refresh" content="0;url={url}"></head><body></body></html>
"""


def open_private(url: str) -> bool:
    """在預設瀏覽器開啟帶有一次性 token 的網址；回傳有沒有開啟。"""
    if sys.platform in ("win32", "darwin"):
        return webbrowser.open(url)
    try:  # mkdtemp 建立的資料夾只有本人能進入。放家目錄：以 snap 安裝的瀏覽器讀不到 /tmp 與隱藏資料夾
        folder = tempfile.mkdtemp(prefix="fileatlas-", dir=Path.home())
    except (OSError, RuntimeError):
        folder = tempfile.mkdtemp(prefix="fileatlas-")
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    page = Path(folder) / "open.html"
    with os.fdopen(os.open(page, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(PAGE.format(url=escape(url)))
    timer = threading.Timer(KEEP_SECONDS, shutil.rmtree, (folder,), {"ignore_errors": True})
    timer.daemon = True
    timer.start()
    return webbrowser.open(page.as_uri())
