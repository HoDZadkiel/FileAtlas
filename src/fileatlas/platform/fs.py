"""唯讀的檔案系統存取：列目錄、取 metadata。本模組不得出現任何寫入呼叫。"""

from __future__ import annotations

import errno
import functools
import os
import random
import re
import shutil
import stat as st_mod
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from itertools import islice
from typing import BinaryIO

from fileatlas.platform.names import normalize_name

IS_WINDOWS = sys.platform == "win32"
if IS_WINDOWS:
    from fileatlas.platform import winfs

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


def is_placeholder(st: os.stat_result) -> bool:
    """內容只在雲端：讀取會觸發下載。"""
    return bool((getattr(st, "st_file_attributes", 0) or 0) & WIN_PLACEHOLDER_ATTRS
                or (getattr(st, "st_flags", 0) or 0) & SF_DATALESS)


def _to_entry(os_name: str, st: os.stat_result, kind: str) -> FsEntry:
    n = normalize_name(os_name)
    win_attrs = getattr(st, "st_file_attributes", None)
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
        is_placeholder=is_placeholder(st),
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
    """已開啟的檔案實際所在的位置（途中的連結都已解開，寫法同 os.path.realpath）；問不到時回傳 None。"""
    try:
        if IS_WINDOWS:
            import ctypes
            import msvcrt

            buf = ctypes.create_unicode_buffer(32768)
            # 正規化的名稱；磁碟區沒有磁碟機代號時改用 GUID。共享上沒有權限讀取上層時只問得到開啟時的名稱
            for flags in (0x0, 0x1, 0x8):
                n = _kernel32().GetFinalPathNameByHandleW(msvcrt.get_osfhandle(fd), buf, len(buf), flags)
                if 0 < n < len(buf):
                    # 開啟時的名稱可能是 8.3 短檔名，看不出真正的名稱
                    return None if flags == 0x8 and re.search(r"~\d", buf.value) else buf.value
            return None
        if sys.platform == "darwin":
            import fcntl

            f_getpath = 50
            return os.fsdecode(fcntl.fcntl(fd, f_getpath, bytes(1024)).split(b"\0", 1)[0]) or None
        path = os.readlink(f"/proc/self/fd/{fd}")
        # 已經被刪除的檔案，核心會在原本的路徑後面加字，不是真正的名稱
        return None if path.endswith(" (deleted)") and not os.fstat(fd).st_nlink else path
    except OSError:
        return None


def _is_link(st: os.stat_result) -> bool:
    io_reparse_tag_mount_point = 0xA0000003  # junction；雲端佔位檔也是 reparse point，但不是連結
    return st_mod.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == io_reparse_tag_mount_point


_LIST_DIR = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
# 只是經過的資料夾：O_PATH（Linux）不需要讀取權限，網路檔案系統上也不必真的開啟
_PASS_DIR = getattr(os, "O_PATH", os.O_RDONLY) | getattr(os, "O_DIRECTORY", 0)


def _open_dir_posix(os_path: str, root: str | None, access: int = _LIST_DIR) -> int:
    """POSIX 逐層 openat 開啟資料夾，回傳目錄 fd（呼叫端負責關閉）；路徑超過 PATH_MAX 也能開啟。
    給定 root 時從 root 開始，以下各層都不跟隨連結；沒有給就和一般路徑解析一樣會跟隨 symlink。"""
    if root is None:
        start, parts = os.sep if os.path.isabs(os_path) else os.curdir, [p for p in os_path.split(os.sep) if p]
    else:
        start, parts = root, _parts_below(os_path, root)
    nofollow = 0 if root is None else os.O_NOFOLLOW
    fd = os.open(start, _PASS_DIR if parts else access)
    try:
        for i, part in enumerate(parts, 1):
            child = os.open(part, (_PASS_DIR if i < len(parts) else access) | nofollow, dir_fd=fd)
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
    parts = [] if root is None else _parts_below(os_dir, root)
    if IS_WINDOWS:
        if parts:
            return winfs.open_below(to_os_path(root), parts, winfs.LIST_FOLDER, winfs.FOLDER)
        return winfs.open_fd(to_os_path(os_dir), winfs.LIST_FOLDER, winfs.SHARE_ALL, winfs.FOLDER)
    if parts:
        return _open_dir_posix(os_dir, root)
    try:
        return os.open(os_dir, _LIST_DIR)
    except OSError as exc:
        if not _too_long(exc):
            raise
        return _open_dir_posix(os_dir, None)


def keep_folders() -> AbstractContextManager[None]:
    """讀取同一個目錄樹的許多檔案時使用：期間沿用已確認的上層資料夾（只影響 Windows 的網路共享）。"""
    return winfs.folders.keep() if IS_WINDOWS else nullcontext()


def open_readonly(os_path: str, root: str | None = None, follow_symlinks: bool = False,
                  refuse: Callable[[str], bool] | None = None) -> BinaryIO:
    """以唯讀方式開啟一般檔案。Windows 允許他人同時改名 / 刪除；Linux 盡量不更新 atime。

    root（被管理的目錄）以下不得經過連結；沒有給 root 時整條路徑都不行。從 root 逐層往下開啟，
    檢查與開啟的是同一個項目，所以在兩者之間把項目換掉也沒有用。FIFO 之類不是一般檔案的項目一律拒絕，
    也不會卡在開啟。follow_symlinks=True（target 設定跟隨連結）時不檢查途中的資料夾；此時 refuse 會收到
    已開啟的檔案實際所在的位置，回傳 True 就不讀取（列舉之後連結可能改指向別處）。問不到位置時也不讀取。"""
    if root is None:
        os_path = os.path.normpath(os.path.join(os.getcwd(), os_path))
        root = "".join(os.path.splitroot(os_path)[:2])
    parts = [] if follow_symlinks else _parts_below(os_path, root)
    if IS_WINDOWS:
        # 分享 DELETE：讀取期間不妨礙使用者改名、刪除
        fd = (winfs.open_below(to_os_path(root), parts, winfs.READ_FILE, winfs.FILE) if parts
              else winfs.open_fd(to_os_path(os_path), winfs.READ_FILE, winfs.SHARE_ALL, winfs.FILE))
    elif parts:
        fd = _open_file_below(os_path, root)
    else:
        try:
            fd = _open_file_posix(os_path, None)
        except OSError as exc:
            if not _too_long(exc):
                raise
            fd = _open_file_below(os_path, None)
    try:
        if not st_mod.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "不是一般檔案，不讀取", os_path)
        if follow_symlinks and refuse is not None:
            real = _final_path(fd)
            if real is None or refuse(real):
                raise OSError(errno.ELOOP, "連結指向不讀取內容的檔案，或無法確認實際的位置", os_path)
        if not IS_WINDOWS:
            os.set_blocking(fd, True)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _open_file_below(os_path: str, root: str | None) -> int:
    dir_fd = _open_dir_posix(os.path.dirname(os_path), root, _PASS_DIR)
    try:
        return _open_file_posix(os.path.basename(os_path), dir_fd)
    finally:
        os.close(dir_fd)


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
    need_inode=False 時，Windows 直接用列舉時取得的 metadata（沒有 inode），不逐檔查詢；
    在 SMB 共享上每次查詢都是一次網路往返（D35）。其他平台不受影響。
    progress：每處理一個子項呼叫一次（list_dir_timeout 用來分辨「很大」與「卡住」）。
    root 是掃描的根目錄（預設就是 os_dir）：沒有要跟隨連結時，root 以下到 os_dir 途中有連結就拋出 OSError，
    避免上層列舉之後才被換成連結的資料夾把掃描帶到範圍外。
    """
    entries: list[FsEntry] = []
    errors: list[EntryError] = []
    # 一律以 fd 列舉，子項的 stat 也相對於這個 fd：列到的就是已經確認過的那個資料夾
    dir_fd = _open_dir(os_dir, None if follow_symlinks else root)
    try:
        for name, lstat in _children(dir_fd, os_dir, need_inode):
            if progress is not None:
                progress()
            try:
                st = lstat()
                kind = "symlink" if _is_link(st) else _kind(st)
                if kind == "symlink" and follow_symlinks:
                    st = os.stat(os.path.join(os_dir, name)) if IS_WINDOWS else os.stat(name, dir_fd=dir_fd)
                    kind = _kind(st)
                entries.append(_to_entry(name, st, kind))
            except OSError as exc:
                errors.append(EntryError(name, classify_os_error(exc), str(exc)))
    finally:
        os.close(dir_fd)  # scandir(fd) 不會替我們關閉
    return entries, errors


def _children(dir_fd: int, os_dir: str, need_inode: bool) -> Iterator[tuple[str, Callable[[], os.stat_result]]]:
    """逐一回傳子項的 (名稱, 不跟隨連結的 stat)。"""
    if IS_WINDOWS:
        yield from winfs.children(dir_fd, need_inode, to_os_path(os_dir))
        return
    with os.scandir(dir_fd) as it:
        for de in it:
            yield de.name, functools.partial(os.stat, de.name, dir_fd=dir_fd, follow_symlinks=False)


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


CASE_VOTES = 7  # 每個資料夾實測的次數


def probe_case_sensitive(os_dir: str, limit: int = 200) -> bool | None:
    """以唯讀方式實測目錄所在的檔案系統是否區分大小寫：把子項名稱的大小寫反轉後 lstat，看找到的是不是同一個項目。

    其他人可以在實測當中改名、刪除或建立項目，所以從不同的名稱各取一次結果，依多數決定；
    結果分歧（沒有超過三分之二一致）或都無法判斷時回傳 None。"""
    with os.scandir(os_dir) as it:
        names = [de.name for de in islice(it, limit)]
    names = [n for n in names if _ascii_swapcase(n) != n]
    random.shuffle(names)
    listing: set[str] | None = None

    def everything() -> set[str]:
        nonlocal listing
        if listing is None:
            with os.scandir(os_dir) as it:
                listing = {de.name for de in it}
        return listing

    votes: list[bool] = []
    for name in (names * CASE_VOTES if len(names) < CASE_VOTES else names):
        found = _case_vote(os_dir, name, everything)
        if found is not None:
            votes.append(found)
            if len(votes) == CASE_VOTES:
                break
    yes, no = votes.count(True), votes.count(False)
    return True if yes > 2 * no else False if no > 2 * yes else None


def _case_vote(os_dir: str, name: str, listing: Callable[[], set[str]]) -> bool | None:
    path, swapped = (os.path.join(os_dir, n) for n in (name, _ascii_swapcase(name)))

    def lstat(p: str) -> os.stat_result | None:
        try:
            return os.stat(p, follow_symlinks=False)
        except FileNotFoundError:
            return None

    try:
        # 原本的名稱前後各確認一次：剛好被改名或刪除的項目不能用來判斷
        before, other, after = lstat(path), lstat(swapped), lstat(path)
        if before is None or after is None or not os.path.samestat(before, after):
            return None
        if other is None:
            return True if lstat(swapped) is None else None
        if before.st_ino and not os.path.samestat(before, other):
            return True  # 兩個名稱是不同的項目
        if before.st_ino and (st_mod.S_ISDIR(before.st_mode) or before.st_nlink == 1):
            return False
        # 沒有 inode，或有硬連結（兩個名稱可以是同一個檔案）：看資料夾裡是不是真的有另一個名稱
        return None if _ascii_swapcase(name) in listing() else False
    except OSError:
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
    return re.sub(r"\\([0-3][0-7]{2})", lambda m: chr(int(m[1], 8)), s)


def fstype_from_mountinfo(path: str, mountinfo: str) -> str | None:
    """依 mountinfo 內容找出 path 所在掛載點的 fstype（取最長的掛載點前綴）。
    核心只以換行分行、以空白分欄；掛載點名稱可以含有其他的換行與空白字元（例如 CR、U+2028），不能當成分隔。"""
    best, best_type = "", None
    for line in mountinfo.split("\n"):
        left, sep, right = line.partition(" - ")
        fields = left.split(" ")
        if not sep or len(fields) < 5 or not right:
            continue
        mnt = _unescape_mountinfo(fields[4])
        inside = path == mnt or path.startswith(mnt.rstrip("/") + "/")
        if inside and len(mnt) >= len(best):
            best, best_type = mnt, right.split(" ")[0]
    return best_type


def _read_mountinfo() -> str:
    with open("/proc/self/mountinfo", "rb") as f:  # 文字模式會把 CR 也當成換行
        return os.fsdecode(f.read())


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
        return fstype_from_mountinfo(p, _read_mountinfo())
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
        fstype = fstype_from_mountinfo(p, _read_mountinfo())
        return None if fstype is None else fstype in NETWORK_FSTYPES
    except OSError:
        return None
