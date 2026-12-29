"""唯讀的檔案系統存取：列目錄、取 metadata。本模組不得出現任何寫入呼叫。"""

from __future__ import annotations

import errno
import functools
import os
import shutil
import stat as st_mod
import sys
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from itertools import islice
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
    """Windows 一律加上 \\\\?\\ 前綴以支援超過 260 字元的路徑；其他平台原樣回傳。

    名稱必須照磁碟上的原樣保留：os.path.abspath 會去掉結尾的空白與句點，"Reports " 就變成旁邊的另一個
    資料夾 "Reports"。所以只用它取得目前所在的位置，其餘用不改動名稱的 normpath。"""
    if not IS_WINDOWS:
        return path
    drive, sep, _ = os.path.splitroot(path)
    if not sep and not drive.startswith(("\\\\", "//")) or not drive:
        path = os.path.join(os.path.abspath(drive + sep + "."), path[len(drive) + len(sep):])
    p = os.path.normpath(path)
    if p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


# 只會來自網路連線的錯誤（D35）。本機磁碟不會產生這些，所以不論 target 在哪都歸類為 network；
# EIO 本機磁碟也會發生，不列入
NETWORK_ERRNOS = frozenset(
    getattr(errno, n) for n in (
        "ETIMEDOUT", "ENOTCONN", "EHOSTDOWN", "EHOSTUNREACH", "ENETDOWN", "ENETUNREACH",
        "ENETRESET", "ECONNRESET", "ECONNABORTED", "ECONNREFUSED", "ESTALE",
    ) if hasattr(errno, n)
)
# ERROR_REM_NOT_LIST、BAD_NETPATH、UNEXP_NET_ERR、NETNAME_DELETED、BAD_NET_NAME、SEM_TIMEOUT、
# NETWORK_UNREACHABLE、CONNECTION_ABORTED
NETWORK_WINERRORS = frozenset({51, 53, 59, 64, 67, 121, 1231, 1236})


def classify_os_error(exc: OSError) -> str:
    if getattr(exc, "winerror", None) in NETWORK_WINERRORS or exc.errno in NETWORK_ERRNOS:
        return "network"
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


def clamp_ns(ns: int) -> int:
    """把時間限制在有號 64 位元內（1677～2262 年）：檔案系統能存更遠的日期，資料庫欄位放不下。"""
    return max(-(2**63), min(ns, 2**63 - 1))


def _birthtime_ns(st: os.stat_result) -> int | None:
    ns = getattr(st, "st_birthtime_ns", None)
    if ns is not None:
        return clamp_ns(ns)
    bt = getattr(st, "st_birthtime", None)
    return clamp_ns(int(bt * 1_000_000_000)) if bt is not None else None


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
        mtime_ns=clamp_ns(st.st_mtime_ns),
        # Windows 的 st_ctime 是（已棄用的）建立時間，不當作 ctime
        ctime_ns=None if IS_WINDOWS else clamp_ns(st.st_ctime_ns),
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
    k32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    k32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    return k32


_SHARE_READ_WRITE, _SHARE_DELETE = 0x1 | 0x2, 0x4
ERROR_SHARING_VIOLATION = 32


def _open_fd_windows(os_path: str, access: int, share: int, flags: int) -> int:
    import ctypes
    import msvcrt

    k32 = _kernel32()
    open_existing = 3
    handle = k32.CreateFileW(os_path, access, share, None, open_existing, flags, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        code = ctypes.get_last_error()
        raise OSError(0, ctypes.FormatError(code), os_path, code)
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        k32.CloseHandle(handle)
        raise


def _open_dir_windows(os_dir: str, share: int) -> int:
    file_list_directory, backup_semantics = 0x1, 0x02000000
    return _open_fd_windows(os_dir, file_list_directory, share, backup_semantics)


# ---- 不經過連結（列舉之後、開啟之前，項目可能被換成連結）--------------------------


def _parts_below(os_path: str, root: str) -> list[str]:
    """os_path 在 root 以下的每一段；兩者必須是同一種寫法（都由 root 逐段接上原始名稱而來）。"""
    if os_path == root:
        return []
    base = root.rstrip(os.sep) + os.sep
    parts = os_path[len(base):].split(os.sep)
    if not os_path.startswith(base) or any(p in ("", os.curdir, os.pardir) for p in parts):
        raise OSError(errno.EINVAL, "路徑不在掃描的資料夾底下", os_path)
    return parts


def _final_path(fd: int) -> str | None:
    """已開啟的檔案或資料夾實際所在的位置（途中的連結都已解開）；作業系統問不到時回傳 None。"""
    try:
        if IS_WINDOWS:
            import ctypes
            import msvcrt

            # FILE_NAME_OPENED：不必逐層向 SMB 伺服器查詢；VOLUME_NAME_NT：沒有磁碟機代號的磁碟區也問得到
            buf = ctypes.create_unicode_buffer(32768)
            n = _kernel32().GetFinalPathNameByHandleW(msvcrt.get_osfhandle(fd), buf, len(buf), 0x8 | 0x2)
            return buf.value if 0 < n < len(buf) else None
        if sys.platform == "darwin":
            import fcntl

            f_getpath = 50
            return os.fsdecode(fcntl.fcntl(fd, f_getpath, bytes(1024)).split(b"\0", 1)[0]) or None
        return os.readlink(f"/proc/self/fd/{fd}")
    except OSError:
        return None


@functools.lru_cache(maxsize=64)
def _final_root(root: str) -> str | None:
    """root 本身可以是連結或網路磁碟機，所以先問出它實際的位置。過期（例如磁碟機重新對應）只會讓
    _refuse_links 改走逐層檢查，不影響結論。"""
    try:
        fd = (_open_dir_windows(root, _SHARE_READ_WRITE | _SHARE_DELETE) if IS_WINDOWS
              else os.open(root, os.O_RDONLY | os.O_DIRECTORY))
    except OSError:
        return None
    try:
        return _final_path(fd)
    finally:
        os.close(fd)


def _fold(path: str) -> str:
    # Windows 與 macOS 問到的大小寫、正規化形式可能與列舉時不同
    return unicodedata.normalize("NFC", path).casefold() if IS_WINDOWS or sys.platform == "darwin" else path


def _is_link(st: os.stat_result) -> bool:
    io_reparse_tag_mount_point = 0xA0000003  # junction；雲端佔位檔也是 reparse point，但不是連結
    return st_mod.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == io_reparse_tag_mount_point


def _refuse_links(fd: int, os_path: str, root: str) -> None:
    """確認已開啟的 fd 就是 root 底下的 os_path，途中沒有經過連結（root 本身可以是）；否則拋出 OSError。
    檢查的是開啟之後的實際位置，所以在檢查與開啟之間把項目換掉也沒有用。"""
    parts = _parts_below(os_path, root)
    if not parts:
        return
    base, actual = _final_root(root), _final_path(fd)
    if base and actual and _fold(actual) == _fold(base.rstrip(os.sep) + os.sep + os.sep.join(parts)):
        return
    # 問不到，或寫法不同（例如 DFS）：逐層確認都不是連結，而且目前在這個路徑上的就是已開啟的那一個
    cur = root
    for part in parts:
        cur = os.path.join(cur, part)
        st = os.lstat(cur)
        if _is_link(st):
            raise OSError(errno.ELOOP, "路徑經過連結，不讀取", os_path)
    if st.st_ino and not os.path.samestat(st, os.fstat(fd)):
        raise OSError(errno.ELOOP, "開啟時項目已被更換，不讀取", os_path)
    _final_root.cache_clear()


def _open_dir_long(os_path: str, root: str | None = None) -> int:
    """POSIX 路徑超過 PATH_MAX 時，逐層 openat 開啟資料夾，回傳唯讀的目錄 fd（呼叫端負責關閉）。
    給定 root 時從 root 開始，以下各層都不跟隨連結；沒有給就和一般路徑解析一樣會跟隨 symlink。"""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    if root is None:
        start, parts = os.sep if os.path.isabs(os_path) else os.curdir, [p for p in os_path.split(os.sep) if p]
    else:
        start, parts = root, _parts_below(os_path, root)
    fd = os.open(start, flags)
    if root is not None:
        flags |= os.O_NOFOLLOW
    try:
        for part in parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd


def _too_long(exc: OSError) -> bool:
    return not IS_WINDOWS and exc.errno == errno.ENAMETOOLONG


def _open_dir(os_dir: str, root: str | None) -> int:
    """開啟要列舉的資料夾，回傳唯讀的 fd；給定 root 時，root 以下不得經過連結。"""
    if IS_WINDOWS:
        try:
            # 不分享 DELETE：列舉期間（列舉只能以路徑進行）這個資料夾不會被改名換成連結
            fd = _open_dir_windows(os_dir, _SHARE_READ_WRITE)
        except OSError as exc:
            if exc.winerror != ERROR_SHARING_VIOLATION:
                raise
            fd = _open_dir_windows(os_dir, _SHARE_READ_WRITE | _SHARE_DELETE)
    else:
        try:
            fd = os.open(os_dir, os.O_RDONLY | os.O_DIRECTORY)
        except OSError as exc:
            if not _too_long(exc):
                raise
            return _open_dir_long(os_dir, root)
    try:
        if root is not None:
            _refuse_links(fd, os_dir, root)
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_readonly(os_path: str, root: str | None = None, follow_symlinks: bool = False) -> BinaryIO:
    """以唯讀方式開啟一般檔案。Windows 允許他人同時改名 / 刪除；Linux 盡量不更新 atime。
    POSIX 路徑超過 PATH_MAX 時改用上層資料夾的 fd 開啟。

    root（被管理的目錄）以下不得經過連結；沒有給 root 時整條路徑都不行。follow_symlinks=True
    （target 設定跟隨連結）時不檢查途中的資料夾。FIFO 之類不是一般檔案的項目一律拒絕，也不會卡在開啟。"""
    if root is None:
        os_path = os.path.normpath(os.path.join(os.getcwd(), os_path))
        root = "".join(os.path.splitroot(os_path)[:2])
    check = not follow_symlinks
    if IS_WINDOWS:
        generic_read = 0x80000000
        flags = 0x80 | 0x08000000  # NORMAL | SEQUENTIAL_SCAN
        # 分享 DELETE：讀取期間不妨礙使用者改名、刪除
        fd = _open_fd_windows(os_path, generic_read, _SHARE_READ_WRITE | _SHARE_DELETE, flags)
    else:
        try:
            fd = _open_file_posix(os_path, None)
        except OSError as exc:
            if not _too_long(exc):
                raise
            dir_fd = _open_dir_long(os.path.dirname(os_path), root if check else None)
            check = False  # 已逐層以不跟隨連結的方式開啟
            try:
                fd = _open_file_posix(os.path.basename(os_path), dir_fd)
            finally:
                os.close(dir_fd)
    try:
        if not st_mod.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "不是一般檔案，不讀取", os_path)
        if check:
            _refuse_links(fd, os_path, root)
        if not IS_WINDOWS:
            os.set_blocking(fd, True)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _open_file_posix(name: str, dir_fd: int | None) -> int:
    # O_NONBLOCK：列舉之後被換成 FIFO 時，唯讀開啟會一直等到有人寫入
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    noatime = getattr(os, "O_NOATIME", 0)
    deadline = time.monotonic() + 5
    while True:
        try:
            return os.open(name, flags | noatime, dir_fd=dir_fd)
        except PermissionError:
            if not noatime:
                raise
            noatime = 0  # O_NOATIME 只允許檔案擁有者使用
        except BlockingIOError:  # 別的程式（例如 Samba）持有檔案租約，正在交還
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def stat_path(os_path: str) -> os.stat_result:
    """lstat 單一路徑（不跟隨連結）。"""
    return os.stat(os_path, follow_symlinks=False)


def list_dir(os_dir: str, follow_symlinks: bool = False, need_inode: bool = True,
             progress: Callable[[], object] | None = None,
             root: str | None = None) -> tuple[list[FsEntry], list[EntryError]]:
    """列出單一目錄的子項。目錄本身無法列舉時直接拋出 OSError，由呼叫端標記 unknown 子樹。

    單一子項的錯誤（權限、途中消失等）收集在第二個回傳值，不中斷整個目錄。
    junction 與 symlink 預設以 kind=symlink 記錄且不展開；follow_symlinks=True 時改用目標的 metadata。
    need_inode=False 時，Windows 直接用列舉時取得的 metadata（沒有 inode），不逐檔 lstat；
    在 SMB 共享上每次 lstat 都是一次網路往返（D35）。其他平台不受影響。
    progress：每處理一個子項呼叫一次（list_dir_timeout 用來分辨「很大」與「卡住」）。
    root 是掃描的根目錄（預設就是 os_dir）：沒有要跟隨連結時，root 以下到 os_dir 途中有連結就拋出 OSError，
    避免上層列舉之後才被換成連結的資料夾把掃描帶到範圍外。
    """
    per_entry_stat = IS_WINDOWS and need_inode
    entries: list[FsEntry] = []
    errors: list[EntryError] = []
    checked = None if follow_symlinks or root is None or os_dir == root else root
    # POSIX 以 fd 列舉，子項的 stat 也相對於這個 fd；Windows 只能以路徑列舉，fd 用來固定資料夾
    dir_fd = _open_dir(os_dir, checked) if checked is not None or not IS_WINDOWS else None

    def stat(de: os.DirEntry, follow: bool) -> os.stat_result:
        if not IS_WINDOWS:
            return os.stat(de.name, dir_fd=dir_fd, follow_symlinks=follow)
        # Windows 的 DirEntry.stat() 不含 inode（建立時間與屬性有），需要 inode 時才逐檔 lstat
        return os.stat(de.path, follow_symlinks=follow) if per_entry_stat or follow else de.stat(follow_symlinks=False)

    try:
        with os.scandir(os_dir if IS_WINDOWS else dir_fd) as it:
            for de in it:
                if progress is not None:
                    progress()
                try:
                    is_link = de.is_symlink() or (IS_WINDOWS and de.is_junction())
                    if is_link and follow_symlinks:
                        st = stat(de, follow=True)
                        kind = _kind(st)
                    elif is_link:
                        st = stat(de, follow=False)
                        kind = "symlink"
                    else:
                        st = stat(de, follow=False)
                        kind = _kind(st)
                    entries.append(_to_entry(de.name, st, kind))
                except OSError as exc:
                    errors.append(EntryError(de.name, classify_os_error(exc), str(exc)))
        if IS_WINDOWS and dir_fd is not None and _is_link(os.lstat(os_dir)):
            raise OSError(errno.ELOOP, "列舉期間資料夾被換成連結", os_dir)  # 空資料夾可以原地變成 junction
    finally:
        if dir_fd is not None:
            os.close(dir_fd)  # scandir(fd) 不會替我們關閉
    return entries, errors


class ListTimeout(Exception):
    """目錄列舉超過時限沒有進展（D35）。卡住的列舉無法取消，呼叫端應中止整個 run。"""


def list_dir_timeout(os_dir: str, timeout: float, follow_symlinks: bool = False,
                     need_inode: bool = True, root: str | None = None) -> tuple[list[FsEntry], list[EntryError]]:
    """在背景執行緒執行 list_dir，連續 timeout 秒沒有進展就拋出 ListTimeout。
    只是檔案很多、仍持續讀到子項的資料夾不算逾時：否則一個很大的資料夾會讓整個 target 都無法更新。
    用 daemon 執行緒：卡在網路 I/O 的執行緒收不回來，不能讓它擋住行程結束。"""
    done = threading.Event()
    box: list = []
    seen = 0

    def progress() -> None:
        nonlocal seen
        seen += 1

    def work() -> None:
        try:
            box.append(list_dir(os_dir, follow_symlinks, need_inode, progress, root))
        except BaseException as exc:  # noqa: BLE001 — 交回呼叫端的執行緒再拋出
            box.append(exc)
        finally:
            done.set()

    threading.Thread(target=work, name="list-dir", daemon=True).start()
    before = 0
    while not done.wait(timeout):
        if seen == before:
            raise ListTimeout(f"目錄列舉超過 {timeout:g} 秒沒有進展：{os_dir}")
        before = seen
    if isinstance(box[0], BaseException):
        raise box[0]
    return box[0]


def disk_total_bytes(path: str) -> int:
    """path 所在檔案系統的總容量。掛載消失時常見的症狀是讀不到或為 0（D35 掃描前檢查）。"""
    return shutil.disk_usage(path).total


# ---- 大小寫實測與網路檔案系統（D34、D35）-----------------------------------


def _ascii_swapcase(name: str) -> str:
    # 只換 ASCII 字母：ß、土耳其 i 等字元的大小寫對應在各檔案系統不一致
    return "".join(c.swapcase() if c.isascii() else c for c in name)


def probe_case_sensitive(os_dir: str, limit: int = 200) -> bool | None:
    """以唯讀方式實測目錄所在的檔案系統是否區分大小寫：把某個子項名稱的大小寫反轉後 lstat，
    找得到就是不區分。名稱反轉後與另一個子項相同時不能判斷，換下一個；都無法判斷時回傳 None。"""
    with os.scandir(os_dir) as it:
        names = [de.name for de in islice(it, limit)]
    present = set(names)
    for name in names:
        swapped = _ascii_swapcase(name)
        if swapped == name or swapped in present:
            continue
        try:
            os.stat(os.path.join(os_dir, swapped), follow_symlinks=False)
        except FileNotFoundError:
            try:
                os.stat(os.path.join(os_dir, name), follow_symlinks=False)
            except OSError:
                continue  # 原本的項目剛好被刪除或改名：兩種寫法當然都找不到，不能據此判斷
            return True
        except OSError:
            continue
        return False
    return None


# 視為網路檔案系統的 Linux fstype（/proc/self/mountinfo）
NETWORK_FSTYPES = frozenset({
    "cifs", "smb3", "smbfs", "nfs", "nfs4", "afs", "ceph", "glusterfs", "fuse.glusterfs",
    "fuse.sshfs", "fuse.rclone", "davfs", "fuse.davfs2", "lustre", "gpfs",
})


def _existing_ancestor(path: str) -> str:
    p = to_os_path(path) if IS_WINDOWS else os.path.abspath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return os.path.realpath(p)


def _unescape_mountinfo(s: str) -> str:
    # mountinfo 以 \\ooo（八進位）表示空白、tab、換行與反斜線
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and len(s[i + 1:i + 4]) == 3 and s[i + 1:i + 4].isdigit():
            out.append(chr(int(s[i + 1:i + 4], 8)))
            i += 4
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def fstype_from_mountinfo(path: str, mountinfo: str) -> str | None:
    """依 mountinfo 內容找出 path 所在掛載點的 fstype（取最長的掛載點前綴）。"""
    best, best_type = "", None
    for line in mountinfo.splitlines():
        left, sep, right = line.partition(" - ")
        fields = left.split()
        if not sep or len(fields) < 5 or not right.split():
            continue
        mnt = _unescape_mountinfo(fields[4])
        inside = path == mnt or path.startswith(mnt.rstrip("/") + "/")
        if inside and len(mnt) >= len(best):
            best, best_type = mnt, right.split()[0]
    return best_type


def _darwin_is_local(path: str) -> bool | None:
    r = _darwin_statfs(path)
    return None if r is None else bool(r[0] & 0x00001000)  # MNT_LOCAL


def _darwin_statfs(path: str) -> tuple[int, str] | None:
    """回傳 (f_flags, f_fstypename)；失敗時 None。"""
    import ctypes
    import ctypes.util

    class _Statfs(ctypes.Structure):  # <sys/mount.h>，64 位元 inode 版本
        _fields_ = [
            ("f_bsize", ctypes.c_uint32), ("f_iosize", ctypes.c_int32),
            ("f_blocks", ctypes.c_uint64), ("f_bfree", ctypes.c_uint64), ("f_bavail", ctypes.c_uint64),
            ("f_files", ctypes.c_uint64), ("f_ffree", ctypes.c_uint64), ("f_fsid", ctypes.c_int32 * 2),
            ("f_owner", ctypes.c_uint32), ("f_type", ctypes.c_uint32), ("f_flags", ctypes.c_uint32),
            ("f_fssubtype", ctypes.c_uint32), ("f_fstypename", ctypes.c_char * 16),
            ("f_mntonname", ctypes.c_char * 1024), ("f_mntfromname", ctypes.c_char * 1024),
            ("f_flags_ext", ctypes.c_uint32), ("f_reserved", ctypes.c_uint32 * 7),
        ]

    libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    for symbol in ("statfs$INODE64", "statfs"):  # x86_64 需要 $INODE64 版本；arm64 只有 statfs
        try:
            fn = libc[symbol]
        except AttributeError:
            continue
        buf = _Statfs()
        if fn(os.fsencode(path), ctypes.byref(buf)) != 0:
            return None
        return buf.f_flags, buf.f_fstypename.decode("ascii", "replace")
    return None


def filesystem_type(path: str) -> str | None:
    """path 所在檔案系統的類型名稱（Linux 為 mountinfo 的 fstype，macOS 為 f_fstypename，
    Windows 為磁碟區的檔案系統名稱；SMB 共享在 Windows 上通常也回報 NTFS）。無法判斷時回傳 None。"""
    p = _existing_ancestor(path)
    try:
        if IS_WINDOWS:
            import ctypes

            plain = p[8:] if p.startswith("\\\\?\\UNC\\") else p[4:] if p.startswith("\\\\?\\") else p
            if plain.startswith("\\\\"):
                parts = plain[2:].split("\\")
                vol = "\\\\" + "\\".join(parts[:2]) + "\\"
            else:
                drive = os.path.splitdrive(plain)[0]
                if not drive:
                    return None
                vol = drive + "\\"
            buf = ctypes.create_unicode_buffer(64)
            ok = ctypes.windll.kernel32.GetVolumeInformationW(vol, None, 0, None, None, None, buf, len(buf))
            return (buf.value or None) if ok else None
        if sys.platform == "darwin":
            r = _darwin_statfs(p)
            return None if r is None else r[1] or None
        with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
            return fstype_from_mountinfo(p, f.read())
    except OSError:
        return None


def is_network_path(path: str) -> bool | None:
    """path（不存在時取最近的既有上層）是否位於網路檔案系統。無法判斷時回傳 None。"""
    p = _existing_ancestor(path)
    try:
        if IS_WINDOWS:
            import ctypes

            plain = p[8:] if p.startswith("\\\\?\\UNC\\") else p[4:] if p.startswith("\\\\?\\") else p
            if plain.startswith("\\\\"):
                return True
            drive = os.path.splitdrive(plain)[0]
            if not drive:
                return None
            return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4  # DRIVE_REMOTE
        if sys.platform == "darwin":
            local = _darwin_is_local(p)
            return None if local is None else not local
        with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
            fstype = fstype_from_mountinfo(p, f.read())
        return None if fstype is None else fstype in NETWORK_FSTYPES
    except OSError:
        return None
