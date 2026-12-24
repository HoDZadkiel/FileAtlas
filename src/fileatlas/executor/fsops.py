"""FileAtlas 中唯一會改動被管理目錄的模組（Executor 與隔離區清除專用）。

原則：
- 不覆寫：目的地存在就失敗
- 不跨磁碟：os.rename 跨裝置會失敗，不退回成「複製 + 刪除」
- 真正的刪除只有 purge_path，且只能刪隔離區內的東西

不覆寫的 rename：POSIX 的 os.rename 會直接覆寫既有檔案，所以依平台改用原子操作：
- Windows：os.rename 本身遇到既有目的地就失敗
- Linux：renameat2(RENAME_NOREPLACE)；macOS：renamex_np(RENAME_EXCL)
- 檔案系統不支援時（部分 SMB / NFS）：檔案改用 link + unlink（link 遇到既有目的地會失敗）；
  資料夾或不支援硬連結時，才退回「先檢查再 rename」，這時仍有極短的競態窗口
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import functools
import os
import shutil
import stat
import sys
from collections.abc import Callable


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


_FILE_ATTRIBUTE_HIDDEN = 0x2


def make_quarantine_root(path: str) -> None:
    """建立隔離區根目錄。Windows 上設隱藏屬性：檔案總管預設不顯示，但其他能存取共享的人仍看得到、打得開。
    設定屬性失敗不影響隔離本身，所以不引發例外。"""
    if os.path.isdir(path):
        return
    os.makedirs(path, exist_ok=True)
    if sys.platform == "win32":
        k32 = ctypes.windll.kernel32
        attrs = k32.GetFileAttributesW(path)
        if attrs != 0xFFFFFFFF:
            k32.SetFileAttributesW(path, attrs | _FILE_ATTRIBUTE_HIDDEN)


def is_case_variant(src: str, dst: str) -> bool:
    """dst 是否只是 src 換了大小寫、且在磁碟上就是同一個項目（不分大小寫的檔案系統）。
    以檔案系統實況判斷，不依平台：macOS 的 os.path.normcase 不轉小寫，但 APFS 預設不分大小寫。"""
    if src == dst:
        return True
    if src.casefold() != dst.casefold():
        return False
    try:
        a, b = os.lstat(src), os.lstat(dst)
    except FileNotFoundError:
        return False
    if a.st_ino == 0:  # 取不到 inode 的檔案系統：退回平台的大小寫規則
        return os.path.normcase(src) == os.path.normcase(dst)
    # 硬連結也會是同一個 inode；只差大小寫的硬連結只可能在區分大小寫的檔案系統上，排除
    return os.path.samestat(a, b) and (stat.S_ISDIR(a.st_mode) or a.st_nlink == 1)


def move(src: str, dst: str) -> None:
    """搬移 / 改名。只改大小寫時（不分大小寫的檔案系統）經由暫存名稱兩段式完成。"""
    if src == dst or not is_case_variant(src, dst):
        _ensure_absent(dst)
        _rename(src, dst)
        return
    tmp = dst + ".fa-tmp"
    _ensure_absent(tmp)
    _rename(src, tmp)
    try:
        _rename(tmp, dst)
    except (FsOpError, OSError) as exc:
        try:
            _rename(tmp, src)
        except (FsOpError, OSError):
            raise FsOpError(f"改名途中失敗，也無法改回原名；檔案目前的名稱是 {tmp}（{exc}）") from exc
        raise


def _rename(src: str, dst: str) -> None:
    try:
        rename_noreplace(src, dst)
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            raise FsOpError("來源與目的地不在同一個磁碟 / 掛載點，不支援跨裝置搬移") from exc
        if exc.errno == errno.EEXIST:
            raise FsOpError(f"目的地已存在：{dst}") from exc
        raise


# 檔案系統不支援原子的不覆寫 rename 時的錯誤碼
_UNSUPPORTED = {errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1  # Linux
_RENAME_EXCL = 0x4  # macOS


@functools.cache
def _native_noreplace() -> Callable[[bytes, bytes], int] | None:
    """回傳平台原生的不覆寫 rename（失敗回傳 -1 並設定 errno）；沒有就回傳 None。"""
    if sys.platform.startswith("linux"):
        libc = ctypes.CDLL(None, use_errno=True)
        fn = getattr(libc, "renameat2", None)  # glibc 2.28+
        if fn is None:
            return None
        fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        return lambda s, d: fn(_AT_FDCWD, s, _AT_FDCWD, d, _RENAME_NOREPLACE)
    if sys.platform == "darwin":
        libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        fn = getattr(libc, "renamex_np", None)  # macOS 10.12+
        if fn is None:
            return None
        fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        return lambda s, d: fn(s, d, _RENAME_EXCL)
    return None


def rename_noreplace(src: str, dst: str) -> None:
    """原子地 rename；目的地已存在時引發 errno=EEXIST 的 OSError，絕不覆寫。"""
    if sys.platform == "win32":
        os.rename(src, dst)  # Windows 不會覆寫既有目的地
        return
    fn = _native_noreplace()
    if fn is not None:
        if fn(os.fsencode(src), os.fsencode(dst)) == 0:
            return
        err = ctypes.get_errno()
        if err not in _UNSUPPORTED:
            raise OSError(err, os.strerror(err), src, None, dst)
    _rename_fallback(src, dst)


def _rename_fallback(src: str, dst: str) -> None:
    if not os.path.isdir(src) or os.path.islink(src):
        try:
            os.link(src, dst, follow_symlinks=False)  # 目的地存在就失敗（EEXIST）
        except OSError as exc:
            if exc.errno in (errno.EEXIST, errno.EXDEV, errno.ENOENT):
                raise
            # 不支援硬連結（EPERM、ENOTSUP 等）：改用下面的檢查 + rename
        else:
            os.unlink(src)
            return
    if os.path.lexists(dst):
        raise OSError(errno.EEXIST, os.strerror(errno.EEXIST), src, None, dst)
    os.rename(src, dst)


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
