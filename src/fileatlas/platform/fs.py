"""唯讀的檔案系統存取：列目錄、取 metadata。本模組不得出現任何寫入呼叫。"""

from __future__ import annotations

import errno
import functools
import os
import stat as st_mod
import sys
from dataclasses import dataclass
from typing import BinaryIO

from fileatlas.platform.names import normalize_name

IS_WINDOWS = sys.platform == "win32"

# Windows 雲端佔位檔：RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN | OFFLINE
WIN_PLACEHOLDER_ATTRS = 0x00400000 | 0x00040000 | 0x00001000
# macOS iCloud 未下載檔
SF_DATALESS = 0x40000000
# Windows ERROR_FILENAME_EXCED_RANGE
WIN_PATH_TOO_LONG = 206


def to_os_path(path: str) -> str:
    """Windows 一律加上 \\\\?\\ 前綴以支援超過 260 字元的路徑；其他平台原樣回傳。"""
    if not IS_WINDOWS:
        return path
    p = os.path.abspath(path)
    if p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def classify_os_error(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return "permission"
    if isinstance(exc, FileNotFoundError):
        return "vanished"
    if exc.errno == errno.ENAMETOOLONG or getattr(exc, "winerror", None) == WIN_PATH_TOO_LONG:
        return "too_long"
    return "io"


@functools.lru_cache(maxsize=4096)
def owner_name(uid: int) -> str | None:
    if IS_WINDOWS:
        return None
    try:
        import pwd

        return pwd.getpwuid(uid).pw_name
    except (KeyError, ImportError):
        return None


@dataclass(frozen=True, slots=True)
class FsEntry:
    os_name: str  # 原始名稱，用於 os 呼叫
    name: str  # NFC、合法 UTF-8
    name_raw: bytes | None
    name_encoding_ok: bool
    kind: str  # file / dir / symlink / other
    size: int
    mtime_ns: int
    ctime_ns: int | None
    birthtime_ns: int | None
    inode: str | None
    device: str | None
    uid: int | None
    gid: int | None
    owner: str | None
    mode: int
    win_attrs: int | None
    is_placeholder: bool


@dataclass(frozen=True, slots=True)
class EntryError:
    os_name: str
    error_type: str
    message: str


def _birthtime_ns(st: os.stat_result) -> int | None:
    ns = getattr(st, "st_birthtime_ns", None)
    if ns is not None:
        return ns
    bt = getattr(st, "st_birthtime", None)
    return int(bt * 1_000_000_000) if bt is not None else None


def _kind(st: os.stat_result) -> str:
    if st_mod.S_ISDIR(st.st_mode):
        return "dir"
    if st_mod.S_ISREG(st.st_mode):
        return "file"
    if st_mod.S_ISLNK(st.st_mode):
        return "symlink"
    return "other"


def _to_entry(os_name: str, st: os.stat_result, kind: str) -> FsEntry:
    n = normalize_name(os_name)
    win_attrs = getattr(st, "st_file_attributes", None)
    flags = getattr(st, "st_flags", 0) or 0
    placeholder = bool(win_attrs and win_attrs & WIN_PLACEHOLDER_ATTRS) or bool(flags & SF_DATALESS)
    uid = None if IS_WINDOWS else st.st_uid
    return FsEntry(
        os_name=os_name,
        name=n.name,
        name_raw=n.raw,
        name_encoding_ok=n.encoding_ok,
        kind=kind,
        size=st.st_size if kind == "file" else 0,
        mtime_ns=st.st_mtime_ns,
        # Windows 的 st_ctime 是（已棄用的）建立時間，不當作 ctime
        ctime_ns=None if IS_WINDOWS else st.st_ctime_ns,
        birthtime_ns=_birthtime_ns(st),
        inode=str(st.st_ino) if st.st_ino else None,
        device=str(st.st_dev) if st.st_dev else None,
        uid=uid,
        gid=None if IS_WINDOWS else st.st_gid,
        owner=owner_name(uid) if uid is not None else None,
        mode=st.st_mode,
        win_attrs=win_attrs,
        is_placeholder=placeholder,
    )


@functools.cache
def _kernel32():  # noqa: ANN202 — 只初始化一次；每次開檔都重建 ctypes 綁定會慢上千倍
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return k32


def _open_readonly_windows(os_path: str) -> BinaryIO:
    import ctypes
    import msvcrt

    k32 = _kernel32()
    generic_read = 0x80000000
    share_all = 0x1 | 0x2 | 0x4  # READ | WRITE | DELETE：讀取期間不妨礙使用者改名、刪除
    open_existing = 3
    flags = 0x80 | 0x08000000  # NORMAL | SEQUENTIAL_SCAN
    handle = k32.CreateFileW(os_path, generic_read, share_all, None, open_existing, flags, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        k32.CloseHandle(handle)
        raise
    return os.fdopen(fd, "rb")


def _open_dir_long(os_path: str) -> int:
    """POSIX 路徑超過 PATH_MAX 時，從根目錄逐層 openat 開啟資料夾，回傳唯讀的目錄 fd（呼叫端負責關閉）。
    中間層和一般路徑解析一樣會跟隨 symlink（walker 只會走進 follow_symlinks 允許的資料夾）。"""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(os.sep if os.path.isabs(os_path) else os.curdir, flags)
    try:
        for part in os_path.split(os.sep):
            if part:
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd


def _too_long(exc: OSError) -> bool:
    return not IS_WINDOWS and exc.errno == errno.ENAMETOOLONG


def open_readonly(os_path: str) -> BinaryIO:
    """以唯讀方式開檔。Windows 允許他人同時改名 / 刪除；Linux 盡量不更新 atime、不跟隨 symlink。
    POSIX 路徑超過 PATH_MAX 時改用上層資料夾的 fd 開啟。"""
    if IS_WINDOWS:
        return _open_readonly_windows(os_path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    noatime = getattr(os, "O_NOATIME", 0)

    def _open(name: str, dir_fd: int | None) -> int:
        try:
            return os.open(name, flags | noatime, dir_fd=dir_fd)
        except PermissionError:
            if not noatime:
                raise
            return os.open(name, flags, dir_fd=dir_fd)  # O_NOATIME 只允許檔案擁有者使用

    try:
        fd = _open(os_path, None)
    except OSError as exc:
        if not _too_long(exc):
            raise
        dir_fd = _open_dir_long(os.path.dirname(os_path))
        try:
            fd = _open(os.path.basename(os_path), dir_fd)
        finally:
            os.close(dir_fd)
    return os.fdopen(fd, "rb")


def stat_path(os_path: str) -> os.stat_result:
    """lstat 單一路徑（不跟隨連結）。"""
    return os.stat(os_path, follow_symlinks=False)


def list_dir(os_dir: str, follow_symlinks: bool = False) -> tuple[list[FsEntry], list[EntryError]]:
    """列出單一目錄的子項。目錄本身無法列舉時直接拋出 OSError，由呼叫端標記 unknown 子樹。

    單一子項的錯誤（權限、途中消失等）收集在第二個回傳值，不中斷整個目錄。
    junction 與 symlink 預設以 kind=symlink 記錄且不展開；follow_symlinks=True 時改用目標的 metadata。
    """
    entries: list[FsEntry] = []
    errors: list[EntryError] = []
    dir_fd = None
    try:
        it = os.scandir(os_dir)
    except OSError as exc:
        if not _too_long(exc):
            raise
        # 路徑超過 PATH_MAX：逐層開啟資料夾，以 fd 列舉（子項的 stat 也相對於這個 fd）
        dir_fd = _open_dir_long(os_dir)
        try:
            it = os.scandir(dir_fd)
        except BaseException:
            os.close(dir_fd)
            raise

    def lstat(de: os.DirEntry, follow: bool) -> os.stat_result:
        nonlocal dir_fd
        if dir_fd is not None:
            return os.stat(de.name, dir_fd=dir_fd, follow_symlinks=follow)
        try:
            # Windows 的 DirEntry.stat() 不含 inode / 建立時間，直接 lstat
            return os.stat(de.path, follow_symlinks=follow) if IS_WINDOWS or follow else de.stat(follow_symlinks=False)
        except OSError as exc:
            if not _too_long(exc):
                raise
            dir_fd = _open_dir_long(os_dir)  # 資料夾本身還在上限內，但子項的完整路徑超過
            return os.stat(de.name, dir_fd=dir_fd, follow_symlinks=follow)

    try:
        with it:
            for de in it:
                try:
                    is_link = de.is_symlink() or (IS_WINDOWS and de.is_junction())
                    if is_link and follow_symlinks:
                        st = lstat(de, follow=True)
                        kind = _kind(st)
                    elif is_link:
                        st = lstat(de, follow=False)
                        kind = "symlink"
                    else:
                        st = lstat(de, follow=False)
                        kind = _kind(st)
                    entries.append(_to_entry(de.name, st, kind))
                except OSError as exc:
                    errors.append(EntryError(de.name, classify_os_error(exc), str(exc)))
    finally:
        if dir_fd is not None:
            os.close(dir_fd)  # scandir(fd) 不會替我們關閉
    return entries, errors
