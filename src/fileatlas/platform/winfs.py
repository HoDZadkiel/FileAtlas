"""Windows：以已開啟的資料夾為起點，一層一層開啟底下的項目（作用同 POSIX 的 openat）。唯讀。

以整條路徑開啟時，途中的資料夾可能在檢查之後、開啟之前被換成連結；從已確認的資料夾 handle 往下開啟就不會。
但網路共享的用戶端是把 handle 的路徑接上名稱、再整條交給伺服器解析，途中的 junction 也由伺服器跟隨，
用戶端看不出來。所以在共享上持有每一層的 handle 且不分享刪除權：持有期間它們都不能被改名，也就不能換成別的東西。
"""

from __future__ import annotations

import ctypes
import errno
import functools
import os
import stat as st_mod
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass, field, replace

# 要求的權限。SYNCHRONIZE 是同步讀取的必要條件
READ_ATTRIBUTES = 0x80 | 0x100000
LIST_FOLDER = 0x1 | READ_ATTRIBUTES
READ_FILE = 0x1 | 0x8 | 0x20000 | READ_ATTRIBUTES  # 與 GENERIC_READ 相同

SHARE_ALL = 0x1 | 0x2 | 0x4
SHARE_NO_DELETE = 0x1 | 0x2

# 開啟的方式
_SYNCHRONOUS, _COMPLETE_IF_OPLOCKED, _BACKUP_INTENT, _OPEN_REPARSE_POINT = 0x20, 0x100, 0x4000, 0x200000
FOLDER = 0x1 | _BACKUP_INTENT
FILE = 0x40 | 0x4  # NON_DIRECTORY | SEQUENTIAL_ONLY

_OPLOCK_BREAK_IN_PROGRESS = 0x108
_NO_MORE_FILES, _NO_SUCH_FILE = 0x80000006, 0xC000000F
_NOT_SUPPORTED = 0xC00000BB
_REFUSED = (0xC0000022, 0xC0000043)  # ACCESS_DENIED、SHARING_VIOLATION

_CANT_ACCESS_FILE = 1920
_RECALL_ON_OPEN, _PLACEHOLDER = 0x40000, 0x400000 | 0x40000 | 0x1000

SYMLINK, MOUNT_POINT = 0xA000000C, 0xA0000003  # MOUNT_POINT 即 junction；雲端佔位檔也是 reparse point，但不是連結
LINK_TAGS = (SYMLINK, MOUNT_POINT)

OPLOCK_WAIT = 5.0  # 等其他程式交還檔案的時間；正常的程式（例如檔案共享服務）很快就會交還
_OPLOCK_WAIT_AGAIN, _OPLOCK_MEMORY = 0.2, 60.0  # 剛有檔案逾時的話，其他檔案不再各等那麼久

# 由已開啟的資料夾往下找、不會重新解析整條路徑的本機檔案系統；其餘（網路共享、虛擬磁碟）一律持有每一層
_ANCHORED = frozenset({"NTFS", "ReFS", "FAT", "FAT32", "exFAT"})


class _UnicodeString(ctypes.Structure):
    _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]


class _ObjectAttributes(ctypes.Structure):
    _fields_ = [("Length", wintypes.ULONG), ("RootDirectory", wintypes.HANDLE),
                ("ObjectName", ctypes.c_void_p), ("Attributes", wintypes.ULONG),
                ("SecurityDescriptor", ctypes.c_void_p), ("SecurityQualityOfService", ctypes.c_void_p)]


class _IoStatusBlock(ctypes.Structure):
    _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_void_p)]


class _DirEntryInfo(ctypes.Structure):  # FILE_BOTH_DIR_INFORMATION；後面接著 FileNameLength 位元組的名稱
    _fields_ = [("NextEntryOffset", wintypes.ULONG), ("FileIndex", wintypes.ULONG),
                ("CreationTime", ctypes.c_int64), ("LastAccessTime", ctypes.c_int64),
                ("LastWriteTime", ctypes.c_int64), ("ChangeTime", ctypes.c_int64),
                ("EndOfFile", ctypes.c_int64), ("AllocationSize", ctypes.c_int64),
                ("FileAttributes", wintypes.ULONG), ("FileNameLength", wintypes.ULONG),
                ("EaSize", wintypes.ULONG),  # reparse point 時是它的 tag
                ("ShortNameLength", ctypes.c_byte), ("ShortName", ctypes.c_wchar * 12)]


class _StatBasicInfo(ctypes.Structure):  # FILE_STAT_BASIC_INFORMATION
    _fields_ = [("FileId", ctypes.c_int64),
                ("CreationTime", ctypes.c_int64), ("LastAccessTime", ctypes.c_int64),
                ("LastWriteTime", ctypes.c_int64), ("ChangeTime", ctypes.c_int64),
                ("AllocationSize", ctypes.c_int64), ("EndOfFile", ctypes.c_int64),
                ("FileAttributes", wintypes.ULONG), ("ReparseTag", wintypes.ULONG),
                ("NumberOfLinks", wintypes.ULONG), ("DeviceType", wintypes.ULONG),
                ("DeviceCharacteristics", wintypes.ULONG), ("Reserved", wintypes.ULONG),
                ("VolumeSerialNumber", ctypes.c_uint64), ("FileId128", ctypes.c_uint64 * 2)]


_NAME_OFFSET = _DirEntryInfo.ShortName.offset + _DirEntryInfo.ShortName.size


@functools.cache
def _nt():  # noqa: ANN202 — 只初始化一次；每次開檔都重建 ctypes 綁定會慢上千倍
    nt = ctypes.WinDLL("ntdll")
    nt.NtCreateFile.argtypes = [
        ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, ctypes.POINTER(_ObjectAttributes),
        ctypes.POINTER(_IoStatusBlock), ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG, wintypes.ULONG,
        wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
    ]
    nt.NtQueryDirectoryFile.argtypes = [
        wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_IoStatusBlock),
        ctypes.c_void_p, wintypes.ULONG, ctypes.c_int, wintypes.BOOLEAN, ctypes.c_void_p, wintypes.BOOLEAN,
    ]
    nt.NtQueryVolumeInformationFile.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_IoStatusBlock), ctypes.c_void_p, wintypes.ULONG, ctypes.c_int]
    nt.RtlNtStatusToDosError.argtypes = [wintypes.ULONG]
    nt.RtlNtStatusToDosError.restype = wintypes.ULONG
    called = [nt.NtCreateFile, nt.NtQueryDirectoryFile, nt.NtQueryVolumeInformationFile]
    if hasattr(nt, "NtQueryInformationByName"):  # Windows 10 1709 起才有
        nt.NtQueryInformationByName.argtypes = [
            ctypes.POINTER(_ObjectAttributes), ctypes.POINTER(_IoStatusBlock), ctypes.c_void_p, wintypes.ULONG,
            ctypes.c_int]
        called.append(nt.NtQueryInformationByName)
    for f in called:
        f.restype = wintypes.ULONG
    return nt


@functools.cache
def _k32():  # noqa: ANN202
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    k32.GetVolumeInformationByHandleW.argtypes = [
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.LPWSTR, wintypes.DWORD]
    return k32


def _handle(fd: int) -> int:
    import msvcrt

    return msvcrt.get_osfhandle(fd)


def _error(status: int, shown: str) -> OSError:
    code = _nt().RtlNtStatusToDosError(status)
    return OSError(0, ctypes.FormatError(code), shown, code)


def _object(name: str, parent: int | None, shown: str) -> _ObjectAttributes:
    buf = (name + "\0").encode("utf-16-le", "surrogatepass")
    size = len(buf) - 2
    if size > 0xFFFC:
        raise OSError(0, ctypes.FormatError(206), shown, 206)
    text = _UnicodeString(size, size, ctypes.cast(buf, ctypes.c_void_p).value)
    case_insensitive = 0x40  # 和一般開檔相同；設成區分大小寫的資料夾仍會區分
    obj = _ObjectAttributes(ctypes.sizeof(_ObjectAttributes), None if parent is None else _handle(parent),
                            ctypes.addressof(text), case_insensitive, None, None)
    obj.keep_alive = buf, text  # 結構裡只有位址，要自己留著
    return obj


_last_oplock_timeout = float("-inf")


def open_fd(name: str, access: int, share: int, options: int, parent: int | None = None, shown: str = "") -> int:
    """開啟既有的項目，回傳唯讀的 fd。parent 是上層資料夾的 fd，name 是其中的名稱；沒有 parent 時 name 是
    \\\\?\\ 開頭的完整路徑。別的程式獨占檔案（oplock）又遲遲不交還時拋出 BlockingIOError，不會一直等。"""
    global _last_oplock_timeout
    import msvcrt

    shown = shown or name
    if parent is None:
        name = "\\??\\" + name[4:]
    attrs = _object(name, parent, shown)
    handle, iosb, open_existing = wintypes.HANDLE(), _IoStatusBlock(), 1
    deadline = None
    while True:
        status = _nt().NtCreateFile(ctypes.byref(handle), access, ctypes.byref(attrs), ctypes.byref(iosb), None, 0,
                                    share, open_existing, options | _SYNCHRONOUS | _COMPLETE_IF_OPLOCKED, None, 0)
        if status >= 0x80000000:
            raise _error(status, shown)
        if status != _OPLOCK_BREAK_IN_PROGRESS:
            break
        # 已經通知對方交還；現在就讀取的話會一直等到對方回應，所以先關閉，稍後再開
        _k32().CloseHandle(handle)
        now = time.monotonic()
        if deadline is None:
            recent = now - _last_oplock_timeout < _OPLOCK_MEMORY
            deadline = now + (_OPLOCK_WAIT_AGAIN if recent else OPLOCK_WAIT)
        if now >= deadline:
            _last_oplock_timeout = now
            raise BlockingIOError(errno.EAGAIN, "其他程式獨占這個檔案，沒有在時限內交還", shown)
        time.sleep(0.05)
    try:
        return msvcrt.open_osfhandle(handle.value, os.O_RDONLY | os.O_BINARY)
    except OSError:
        _k32().CloseHandle(handle)
        raise


def _reparse_tag(fd: int) -> int | None:
    """不是 reparse point 時為 None；是、但問不到種類時為 0。每次都重新問，不用開啟當時的結果。"""
    info = (wintypes.DWORD * 2)()
    tag_info = 9
    if _k32().GetFileInformationByHandleEx(_handle(fd), tag_info, info, ctypes.sizeof(info)):
        return info[1] if info[0] & st_mod.FILE_ATTRIBUTE_REPARSE_POINT else None
    return 0 if os.fstat(fd).st_file_attributes & st_mod.FILE_ATTRIBUTE_REPARSE_POINT else None


def _anchored(fd: int) -> bool:
    """fd 所在的檔案系統是不是由 handle 本身往下找（見模組說明）；問不到時當作不是。"""
    device, iosb = (wintypes.ULONG * 2)(), _IoStatusBlock()
    device_info, remote = 4, 0x10
    if _nt().NtQueryVolumeInformationFile(_handle(fd), ctypes.byref(iosb), device, ctypes.sizeof(device), device_info):
        return False
    name = ctypes.create_unicode_buffer(64)
    ok = _k32().GetVolumeInformationByHandleW(_handle(fd), None, 0, None, None, None, name, len(name))
    return bool(ok) and not device[1] & remote and name.value in _ANCHORED


@dataclass(slots=True)
class _Folder:
    fd: int
    path: str  # 開頭是 \\?\ 的完整路徑
    anchored: bool
    users: int = 1
    last: float = 0.0

    def open(self, name: str, access: int, share: int, options: int) -> int:
        """開啟其中的 name。不是由 handle 往下找的檔案系統不一定支援相對開啟，改用完整路徑：途中各層都持有著。"""
        path = os.path.join(self.path, name)
        if self.anchored:
            return open_fd(name, access, share, options, self.fd, path)
        return open_fd(path, access, share, options)


def _open_child(parent: _Folder, name: str, access: int, share: int, options: int,
                allow_link: bool = False) -> tuple[int, int]:
    """開啟 parent 裡的 name，回傳 (fd, 連結的種類)；不是連結時種類是 0。allow_link=False 時遇到連結就拋出 OSError。
    雲端佔位檔、重複資料刪除之類的 reparse point 要交給系統處理才讀得到內容，所以確認不是連結之後重新開啟。"""
    fd, shown = parent.open(name, access, share, options | _OPEN_REPARSE_POINT), os.path.join(parent.path, name)
    try:
        tag = _reparse_tag(fd)
        if tag is None:
            return fd, 0
        if tag in LINK_TAGS:
            if not allow_link:
                raise OSError(errno.ELOOP, "路徑經過連結，不讀取", shown)
            return fd, tag
        try:
            real = parent.open(name, access, share, options)
        except OSError as exc:
            if allow_link and exc.winerror == _CANT_ACCESS_FILE:  # 系統也不處理的種類，例如應用程式執行別名
                return fd, tag
            raise
        try:
            a, b = os.fstat(fd), os.fstat(real)
            if not a.st_ino or not os.path.samestat(a, b):
                raise OSError(errno.ELOOP, "開啟時項目已被更換，不讀取", shown)
        except BaseException:
            os.close(real)
            raise
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return real, 0


@dataclass
class _HeldFolders:
    """網路共享上，同一個資料夾的檔案共用已確認的上層 handle，不必每個檔案都逐層問伺服器一次。
    只在 keep() 期間保留：持有的資料夾不能改名，掃描結束就要放開。閒置超過 IDLE 秒的在下次使用時關閉。"""

    IDLE = 1.0
    LIMIT = 64

    lock: threading.Lock = field(default_factory=threading.Lock)
    kept: OrderedDict[tuple[str, ...], _Folder] = field(default_factory=OrderedDict)
    keeping: int = 0

    @contextmanager
    def keep(self) -> Iterator[None]:
        with self.lock:
            self.keeping += 1
        try:
            yield
        finally:
            with self.lock:
                self.keeping -= 1
                closing = self._expired()
            _close_all(closing)

    @contextmanager
    def parent(self, root: str, parts: Sequence[str]) -> Iterator[_Folder]:
        """開啟 root 底下的資料夾 parts（每一層都不是連結；root 本身可以是），使用期間持有。"""
        keys = [(root, *parts[:i]) for i in range(len(parts) + 1)]
        held: list[_Folder] = []
        with self.lock:
            for key in keys:
                h = self.kept.get(key)
                if h is None:
                    break
                h.users += 1
                held.append(h)
        ok = False
        try:
            while len(held) < len(keys):  # 開啟時不持有 lock：伺服器沒有回應時不能連累其他執行緒
                held.append(_open_level(held[-1] if held else None, root, parts[:len(held)]))
            yield held[-1]
            ok = True
        finally:
            closing, now = [], time.monotonic()
            with self.lock:
                for key, h in reversed(list(zip(keys, held, strict=False))):  # 上層排在後面，比底下的晚關閉
                    h.users -= 1
                    h.last = now
                    if ok and self.keeping and not h.anchored and self.kept.setdefault(key, h) is h:
                        self.kept.move_to_end(key)
                        continue
                    if self.kept.get(key) is h:  # 出錯可能是連線中斷：不再沿用這個 handle
                        del self.kept[key]
                    if not h.users:
                        closing.append(h)
                closing += self._expired()
            _close_all(closing)

    def _expired(self) -> list[_Folder]:
        now = time.monotonic()
        over = len(self.kept) - self.LIMIT
        old = [k for i, (k, h) in enumerate(self.kept.items())
               if not h.users and (not self.keeping or i < over or now - h.last > self.IDLE)]
        return [self.kept.pop(k) for k in old]


def _close_all(held: list[_Folder]) -> None:
    for h in held:
        os.close(h.fd)


folders = _HeldFolders()


def _open_level(parent: _Folder | None, root: str, parts: Sequence[str]) -> _Folder:
    if parent is None:
        fd = open_fd(root, READ_ATTRIBUTES, SHARE_ALL, FOLDER)
        try:
            anchored = _anchored(fd)
            if not anchored:  # 只要求讀取屬性的 handle 不會妨礙改名，要持有就必須能列舉
                os.close(fd)
                fd = -1
                fd = open_fd(root, LIST_FOLDER, SHARE_NO_DELETE, FOLDER)
        except BaseException:
            if fd >= 0:
                os.close(fd)
            raise
        return _Folder(fd, root, anchored)
    access, share = (READ_ATTRIBUTES, SHARE_ALL) if parent.anchored else (LIST_FOLDER, SHARE_NO_DELETE)
    return _Folder(_open_in(parent, parts[-1], access, share, FOLDER), os.path.join(parent.path, parts[-1]),
                   parent.anchored)


def _open_in(parent: _Folder, name: str, access: int, share: int, options: int) -> int:
    fd, _ = _open_child(parent, name, access, share, options)
    # 持有中的資料夾不能改名，但清空之後仍可以原地變成 junction；開啟之後再確認一次
    if not parent.anchored and _reparse_tag(parent.fd) in LINK_TAGS:
        os.close(fd)
        raise OSError(errno.ELOOP, "路徑經過連結，不讀取", os.path.join(parent.path, name))
    return fd


def _opened_path(fd: int) -> str | None:
    """已開啟的項目目前的位置，途中的連結都已解開。以裝置名稱表示，沒有磁碟機代號的磁碟區也問得到。"""
    buf, opened_name, volume_nt = ctypes.create_unicode_buffer(32768), 0x8, 0x2
    n = _k32().GetFinalPathNameByHandleW(_handle(fd), buf, len(buf), opened_name | volume_nt)
    return buf.value if 0 < n < len(buf) else None


@functools.lru_cache(maxsize=64)
def _anchored_root(root: str) -> str | None:
    """root 實際的位置；所在的檔案系統不是由 handle 往下找時為 None。過期只會讓 open_below 改成逐層開啟。"""
    fd = open_fd(root, READ_ATTRIBUTES, SHARE_ALL, FOLDER)
    try:
        return _opened_path(fd) if _anchored(fd) else None
    finally:
        os.close(fd)


def open_below(root: str, parts: Sequence[str], access: int, options: int) -> int:
    """開啟 root 底下的 parts，途中與最後一層都不得是連結（root 本身可以是）。"""
    base = _anchored_root(root)
    if base is not None:
        # 本機磁碟會回報已開啟的項目真正的位置：和預期的完全相同就沒有經過連結，不必逐層開啟。
        # 只差大小寫或相近的字元也可能是別的項目，一律當作不同
        fd = open_fd(os.path.join(root, *parts), access, SHARE_ALL, options)
        if _opened_path(fd) == os.path.join(base, *parts):
            return fd
        os.close(fd)
        _anchored_root.cache_clear()
    with folders.parent(root, parts[:-1]) as parent:
        folder = access == LIST_FOLDER
        # 列舉共享上的資料夾時，子項也要靠它的路徑去問，所以同樣不能被改名
        share = SHARE_NO_DELETE if folder and not parent.anchored else SHARE_ALL
        return _open_in(parent, parts[-1], access, share, options)


# ---- 列舉 ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WinStat:
    """列舉時取得的 metadata，欄位名稱與 os.stat_result 相同。"""

    st_mode: int
    st_size: int
    st_mtime_ns: int
    st_birthtime_ns: int
    st_file_attributes: int
    st_reparse_tag: int
    st_ino: int = 0
    st_dev: int = 0


def _ns(filetime: int) -> int:
    return (filetime - 116_444_736_000_000_000) * 100


def _scan(fd: int, shown: str) -> Iterator[tuple[str, WinStat]]:
    """列舉 fd 這個資料夾：不經過路徑，列到的一定是已經確認過的那一個。"""
    buf = ctypes.create_string_buffer(65536)
    base = ctypes.addressof(buf)
    iosb, both_dir_info, first = _IoStatusBlock(), 3, True
    while True:
        status = _nt().NtQueryDirectoryFile(_handle(fd), None, None, None, ctypes.byref(iosb), buf, len(buf),
                                            both_dir_info, False, None, first)
        if status == _NO_MORE_FILES or first and status == _NO_SUCH_FILE:
            return
        if status:
            raise _error(status, shown)
        first, at = False, 0
        while True:
            info = _DirEntryInfo.from_buffer(buf, at)
            name = ctypes.wstring_at(base + at + _NAME_OFFSET, info.FileNameLength // 2)
            if name not in (".", ".."):
                yield name, _listed(info)
            if not info.NextEntryOffset:
                break
            at += info.NextEntryOffset


def _mode(attrs: int, tag: int) -> int:
    mode = st_mod.S_IFDIR | 0o111 if attrs & st_mod.FILE_ATTRIBUTE_DIRECTORY else st_mod.S_IFREG
    mode |= 0o444 if attrs & st_mod.FILE_ATTRIBUTE_READONLY else 0o666
    return st_mod.S_IMODE(mode) | st_mod.S_IFLNK if tag == SYMLINK else mode


def _listed(info: _DirEntryInfo) -> WinStat:
    attrs = info.FileAttributes
    tag = info.EaSize if attrs & st_mod.FILE_ATTRIBUTE_REPARSE_POINT else 0
    return WinStat(_mode(attrs, tag), info.EndOfFile, _ns(info.LastWriteTime), _ns(info.CreationTime), attrs, tag)


@functools.cache
def _query_by_name():  # noqa: ANN202 — 每個檔案都要查一次，不重複找函式
    return getattr(_nt(), "NtQueryInformationByName", None)


def _stat_by_name(folder: int, name: str) -> WinStat | int:
    """不開啟檔案就取得 metadata（Windows 11 24H2 起、本機磁碟）；不行時回傳錯誤碼。"""
    query = _query_by_name()
    if query is None:
        return _NOT_SUPPORTED
    info, iosb, stat_basic_info = _StatBasicInfo(), _IoStatusBlock(), 77
    status = query(_object(name, folder, name), iosb, ctypes.byref(info), ctypes.sizeof(info), stat_basic_info)
    if status:
        return status
    attrs, tag = info.FileAttributes, info.ReparseTag
    return WinStat(_mode(attrs, tag), info.EndOfFile, _ns(info.LastWriteTime), _ns(info.CreationTime), attrs, tag,
                   info.FileId128[0] | info.FileId128[1] << 64, info.VolumeSerialNumber)


def _stat_child(folder: _Folder, name: str, listed: WinStat) -> WinStat:
    """folder 裡的 name 目前的 metadata 與 inode（不跟隨連結）。列舉時附帶的可能是舊的（例如硬連結），也沒有 inode。"""
    executable = 0o111 if name.lower().endswith((".exe", ".bat", ".cmd", ".com")) else 0  # 與 os.stat 相同
    st = _stat_by_name(folder.fd, name) if folder.anchored else _NOT_SUPPORTED
    if isinstance(st, int) and st not in _REFUSED or isinstance(st, WinStat) and st.st_reparse_tag not in (0, *LINK_TAGS):
        try:
            fd, tag = _open_child(folder, name, READ_ATTRIBUTES, SHARE_ALL, _BACKUP_INTENT, allow_link=True)
        except PermissionError:  # 存取被拒、正由系統獨占（例如 pagefile.sys）
            st = 0
        else:
            try:
                r = os.fstat(fd)
            finally:
                os.close(fd)
            st = WinStat(_mode(r.st_file_attributes, tag), r.st_size, r.st_mtime_ns, r.st_birthtime_ns,
                         r.st_file_attributes, tag, r.st_ino, r.st_dev)
    if isinstance(st, int):
        st = listed
    # 0x40000 在列舉結果中是「開啟時要從雲端取回」，在其他查詢中卻是「有延伸屬性」：以列舉結果為準。
    # 其他的雲端屬性只要任一邊有就保留：讀取內容會觸發下載
    attrs = st.st_file_attributes & ~_RECALL_ON_OPEN | listed.st_file_attributes & _PLACEHOLDER
    if attrs == st.st_file_attributes and not executable:
        return st
    return replace(st, st_file_attributes=attrs, st_mode=st.st_mode | executable)


def children(fd: int, need_inode: bool, path: str) -> Iterator[tuple[str, Callable[[], WinStat]]]:
    """列出 fd 這個資料夾的子項：(名稱, 取得 metadata 的函式)。"""
    folder = _Folder(fd, path, _anchored(fd))
    for name, listed in _scan(fd, path):
        yield name, functools.partial(_stat_child, folder, name, listed) if need_inode else lambda listed=listed: listed
    if not folder.anchored and _reparse_tag(fd) in LINK_TAGS:  # 空資料夾可以原地變成 junction
        raise OSError(errno.ELOOP, "列舉期間資料夾被換成連結", path)
