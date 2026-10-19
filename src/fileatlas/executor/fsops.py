"""FileAtlas 中唯一會改動被管理目錄的模組（Executor 與隔離區清除專用）。

原則：
- 不覆寫：目的地存在就失敗
- 不跨磁碟：os.rename 跨裝置會失敗，不退回成「複製 + 刪除」
- 真正的刪除只有 purge_path，且只能刪隔離區內的東西

已知限制：POSIX 的 os.rename 會直接覆寫既有檔案，標準庫沒有「不覆寫的 rename」。
這裡在 rename 前一刻檢查目的地，但檢查與 rename 之間仍有極短的競態窗口。
"""

from __future__ import annotations

import os
import shutil


class FsOpError(Exception):
    pass


def _ensure_absent(path: str) -> None:
    if os.path.lexists(path):
        raise FsOpError(f"目的地已存在：{path}")


def make_dir(path: str) -> None:
    _ensure_absent(path)
    os.mkdir(path)


def make_parents(path: str) -> None:
    """建立 path 的上層資料夾（用於隔離區）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)


def move(src: str, dst: str) -> None:
    """搬移 / 改名。只改大小寫時（不分大小寫的檔案系統）經由暫存名稱兩段式完成。"""
    if os.path.normcase(src) != os.path.normcase(dst) or src == dst:
        _ensure_absent(dst)
        _rename(src, dst)
        return
    tmp = dst + ".fa-tmp"
    _ensure_absent(tmp)
    _rename(src, tmp)
    _rename(tmp, dst)


def _rename(src: str, dst: str) -> None:
    try:
        os.rename(src, dst)
    except OSError as exc:
        if exc.errno == 18:  # EXDEV
            raise FsOpError("來源與目的地不在同一個磁碟 / 掛載點，不支援跨裝置搬移") from exc
        raise


def purge_path(path: str, quarantine_root: str) -> None:
    """真正刪除：只允許刪除隔離區底下的東西。"""
    q = os.path.normcase(os.path.realpath(quarantine_root))
    p = os.path.normcase(os.path.realpath(path))
    if os.path.commonpath([q, p]) != q or p == q:
        raise FsOpError(f"拒絕刪除隔離區以外的路徑：{path}")
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)
