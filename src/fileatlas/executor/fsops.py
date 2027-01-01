"""FileAtlas 中唯一會改動被管理目錄的模組（Executor 與隔離區清除專用）。

原則：
- 不覆寫：目的地存在就失敗
- 不跨磁碟：os.rename 跨裝置會失敗，不退回成「複製 + 刪除」
- 真正的刪除只有 purge_path，且只能刪隔離區內的東西

不覆寫的 rename：POSIX 的 os.rename 會直接覆寫既有檔案，所以依平台改用原子操作：
- Windows：改名時不帶「取代」旗標，遇到既有目的地就失敗
- Linux：renameat2(RENAME_NOREPLACE)；macOS：renameatx_np(RENAME_EXCL)
- 檔案系統不支援時（部分 SMB / NFS）：檔案改用 link + unlink（link 遇到既有目的地會失敗）；
  資料夾或不支援硬連結時，才退回「先檢查再 rename」，這時仍有極短的競態窗口

不經過連結：能寫入共享資料夾的人隨時可以把某一層資料夾換成連結，所以每個操作都由 _open_parent 從 root
逐層確認上層資料夾不是連結，並開著它們直到操作結束；操作一律相對於已開啟的上層資料夾，不再解析完整路徑：
- POSIX：O_NOFOLLOW 與 dir_fd
- Windows：以 NtCreateFile 相對於上層的 handle 開啟（_nt_open），改名、刪除都作用在已開啟的項目上。handle 不分享
  刪除權，期間資料夾不能被改名；空資料夾仍可能被原地改成 junction，這時本機的 NTFS 會拒絕相對於它的操作，網路共享
  則由伺服器自己解析路徑，所以操作之後要再確認上層資料夾沒有變成連結（_refuse_link_fd），有的話就放回去並失敗
- 來源：搬移後再確認目的地就是檢查過的那一個項目，不是就搬回去並失敗（move）
- 殘留的空檔：網路共享上，連結若在操作與確認之間換上又換回來就看不出來；POSIX 刪除單一檔案時，同一層資料夾裡的項目
  仍可能在確認之後被調包（隔離區只有擁有者能進入，_check_private）
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import functools
import os
import secrets
import shutil
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import NamedTuple

from fileatlas.platform.fs import _kernel32, to_os_path


class FsOpError(Exception):
    pass


TMP_SUFFIX = ".fa-tmp"  # 只改大小寫時的暫存名稱（move）；行程中斷在中間時由 recover 改回來


class _At(NamedTuple):
    """一個項目的位置：fd 是已確認過的上層資料夾；None 表示沒有開啟上層，改用完整路徑。"""

    path: str
    fd: int | None

    @property
    def arg(self) -> str:
        return self.path if self.fd is None else os.path.basename(self.path)

    def lstat(self) -> os.stat_result:
        if sys.platform == "win32" and self.fd is not None:
            with _opened(self, 0) as fd:
                return _nt_stat(fd)
        return os.stat(self.arg, dir_fd=self.fd, follow_symlinks=False)


def is_link(path: str) -> bool:
    """symlink 或 junction（os.path.islink 認不出後者）。不存在時為 False；其他錯誤照樣拋出，不當成「不是連結」。"""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as exc:
        if getattr(exc, "winerror", None) == 123:  # ERROR_INVALID_NAME：Windows 不允許的名稱不可能存在
            return False
        raise
    return is_link_stat(st)


_TAG_JUNCTION = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT
_TAG_SYMLINK = 0xA000000C  # IO_REPARSE_TAG_SYMLINK


def _is_junction(st: os.stat_result) -> bool:
    return getattr(st, "st_reparse_tag", 0) == _TAG_JUNCTION


def is_link_stat(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or _is_junction(st)


def parts_below(path: str, root: str) -> list[str]:
    """path 在 root 底下的每一段名稱；不在底下、就是 root 本身或含有 .. 時拒絕。"""
    prefix = root.rstrip(_SEPARATORS) + os.sep
    parts = path[len(prefix):].split(os.sep) if path.startswith(prefix) else []
    if not parts or any(p in ("", os.curdir, os.pardir) for p in parts):
        raise FsOpError(f"路徑不在被管理的目錄底下，拒絕操作：{path}")
    return parts


_SEPARATORS = os.sep + (os.altsep or "")


def refuse_links(path: str, root: str) -> None:
    """root 以下到 path 為止，任何一段都不能是連結（root 本身可以是）。能寫入共享資料夾的人可以把隔離目錄
    換成指向別處的連結，這時隔離區與其中的項目會一起落在外面，只比對兩者的關係看不出來。"""
    cur = root
    for part in parts_below(path, root):
        cur = os.path.join(cur, part)
        if is_link(cur):
            raise FsOpError(f"路徑中有連結，拒絕操作：{cur}")


@contextmanager
def _open_parent(path: str, root: str, create: bool = False, private: str | None = None) -> Iterator[_At]:
    """逐層確認並固定住 path 的上層資料夾（見模組說明），期間才能操作 path。root 本身可以是連結。
    create=True 時建立缺少的上層資料夾（隔離區用）；POSIX 上只有擁有者能進入，免得原本靠上層資料夾權限
    保護的檔案移進來之後反而讓其他人讀得到。Windows 的檔案在同磁碟搬移時保留自己的權限。
    private：隔離區根目錄；它與底下的每一層在 POSIX 上都要確認是自己的（_check_private）。"""
    *parents, _name = parts_below(path, root)
    opened: list[int] = []
    # O_PATH（Linux）不需要資料夾的讀取權限，和直接用路徑操作時的要求相同
    flags = 0 if sys.platform == "win32" else getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY
    try:
        cur = root
        opened.append(_hold_root(root) if sys.platform == "win32" else os.open(root, flags))
        for part in parents:
            at = _At(os.path.join(cur, part), opened[-1])
            cur = at.path
            try:
                if sys.platform == "win32":
                    opened.append(_hold(at, create))
                    _refuse_link_fd(opened[-1], cur)
                else:
                    if create:
                        _mkdir_if_missing(part, opened[-1])
                    opened.append(os.open(part, flags | os.O_NOFOLLOW, dir_fd=opened[-1]))
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise FsOpError(f"路徑中有連結或不是資料夾，拒絕操作：{cur}") from exc
                raise
            if private is not None and sys.platform != "win32" and (cur == private or cur.startswith(private + os.sep)):
                _check_private(opened[-1], cur)
        yield _At(path, opened[-1])
    finally:
        for fd in reversed(opened):
            os.close(fd)


def _mkdir_if_missing(name: str, dir_fd: int) -> None:
    try:
        os.mkdir(name, 0o700, dir_fd=dir_fd)
    except FileExistsError:
        pass


def _check_private(fd: int, path: str) -> None:
    """隔離區的資料夾必須是自己的，而且只有自己能進入（POSIX）：移除的檔案可能原本靠上層資料夾的權限保護，
    不能移進別人先建好的資料夾。自己的資料夾權限太寬時收回；檔案系統不支援權限時（多數 NAS 掛載）改不了，照常使用。
    擁有者不是自己時，在裡面建一個暫存檔看它屬於誰：掛載把所有檔案都回報成同一個固定的擁有者時，擁有者沒有意義，
    能不能讀取由伺服器決定。"""
    st = os.fstat(fd)
    if st.st_uid != os.geteuid():
        if _new_file_owner(fd) != st.st_uid:
            raise FsOpError(f"安全移除目錄的擁有者不是執行 FileAtlas 的帳號，拒絕使用（請確認內容後移走或改擁有者）：{path}")
    elif stat.S_IMODE(st.st_mode) & 0o077:
        try:
            os.chmod(".", 0o700, dir_fd=fd)
        except OSError:
            pass  # 例如 vfat；擁有者能改權限的檔案系統不會走到這裡


def _new_file_owner(dir_fd: int) -> int:
    """在資料夾裡新建的檔案會屬於哪個 uid。看的是建立時取得的 fd，不是之後可能被換掉的名稱。"""
    name = f".fa-{secrets.token_hex(8)}"
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=dir_fd)
    try:
        return os.fstat(fd).st_uid
    finally:
        os.close(fd)
        os.unlink(name, dir_fd=dir_fd)


def _ensure_absent(at: _At) -> None:
    try:
        at.lstat()
    except FileNotFoundError:
        return
    raise FsOpError(f"目的地已存在：{at.path}")


def make_dir(path: str, root: str) -> None:
    with _open_parent(path, root) as at:
        _ensure_absent(at)
        if sys.platform == "win32":
            os.close(_nt_open(at, _LIST, disposition=_CREATE_NEW, directory=True))
        else:
            os.mkdir(at.arg, dir_fd=at.fd)


def make_parents(path: str, root: str, private: str | None = None) -> None:
    """建立 path 的上層資料夾（用於隔離區）。private：隔離區根目錄，見 _open_parent。"""
    with _open_parent(path, root, create=True, private=private):
        pass


_FILE_ATTRIBUTE_HIDDEN = 0x2


def make_quarantine_root(path: str, root: str) -> None:
    """建立隔離區根目錄。Windows 上設隱藏屬性：檔案總管預設不顯示，但其他能存取共享的人仍看得到、打得開。
    設定屬性失敗不影響隔離本身，所以不引發例外。"""
    existed = os.path.isdir(path)
    make_parents(os.path.join(path, "_"), root, private=path)
    if sys.platform == "win32" and not existed:
        with _open_parent(path, root) as at:
            try:
                _nt_set_attributes(at, at.lstat().st_file_attributes | _FILE_ATTRIBUTE_HIDDEN)
            except OSError:
                pass


def is_case_variant(src: str, dst: str, src_fd: int | None = None, dst_fd: int | None = None) -> bool:
    """dst 是否只是 src 換了大小寫、且在磁碟上就是同一個項目（不分大小寫的檔案系統）。
    以檔案系統實況判斷，不依平台：macOS 的 os.path.normcase 不轉小寫，但 APFS 預設不分大小寫。"""
    if src == dst:
        return True
    if src.casefold() != dst.casefold():
        return False
    try:
        a, b = _At(src, src_fd).lstat(), _At(dst, dst_fd).lstat()
    except FileNotFoundError:
        return False
    if a.st_ino == 0:  # 取不到 inode 的檔案系統：退回平台的大小寫規則
        return os.path.normcase(src) == os.path.normcase(dst)
    # 硬連結也會是同一個 inode；只差大小寫的硬連結只可能在區分大小寫的檔案系統上，排除
    return os.path.samestat(a, b) and (stat.S_ISDIR(a.st_mode) or a.st_nlink == 1)


def move(
    src: str, dst: str, root: str, expect: os.stat_result | None = None, compare_inode: bool = True,
    private: str | None = None,
) -> None:
    """搬移 / 改名；兩者都必須在 root 底下且上層不經過連結。expect 是檢查來源時的狀態，來源已換成別的項目就拒絕；
    搬移後以同一個 expect 再確認目的地，不符就搬回去並失敗：確認與搬移之間，來源的名稱可能已換成別的項目。
    private：隔離區根目錄（搬進隔離區時），見 _open_parent。
    只改大小寫時（不分大小寫的檔案系統）經由暫存名稱兩段式完成。"""
    with _open_parent(src, root) as s, _open_parent(dst, root, private=private) as d, _pinned(s, expect) as pin:
        if expect is not None:
            _check_expected(s, s.lstat() if pin is None else _fd_stat(pin), expect, compare_inode)
        if src == dst or not is_case_variant(src, dst, s.fd, d.fd):
            _ensure_absent(d)
            _rename(s, d)
            _check_moved(s, d, expect, compare_inode, pin)
            return
        tmp = _At(dst + TMP_SUFFIX, d.fd)
        _ensure_absent(tmp)
        _rename(s, tmp)
        _check_moved(s, tmp, expect, compare_inode, pin)
        try:
            _rename(tmp, d)
        except (FsOpError, OSError) as exc:
            try:
                _rename(tmp, s)
            except (FsOpError, OSError):
                raise FsOpError(f"改名途中失敗，也無法改回原名；檔案目前的名稱是 {tmp.path}（{exc}）") from exc
            raise


@contextmanager
def _pinned(at: _At, expect: os.stat_result | None) -> Iterator[int | None]:
    """開著來源本身直到搬移結束（不讀內容、不跟隨連結），搬移後才能確認目的地是不是同一個項目：有些檔案系統
    （FAT、mergerfs 的資料夾）改名後 inode 會變，不能只和搬移前的號碼比。macOS 沒有不需要讀取權限的開法，為 None。"""
    if expect is None or not (sys.platform == "win32" or hasattr(os, "O_PATH")):
        yield None
        return
    fd = _nt_open(at, 0) if sys.platform == "win32" else os.open(at.arg, os.O_PATH | os.O_NOFOLLOW, dir_fd=at.fd)
    try:
        yield fd
    finally:
        os.close(fd)


def _fd_stat(fd: int) -> os.stat_result:
    return _nt_stat(fd) if sys.platform == "win32" else os.fstat(fd)


def _check_expected(
    at: _At, now: os.stat_result, expect: os.stat_result, compare_inode: bool, same_as: os.stat_result | None = None,
) -> None:
    """now 是否仍是檢查時的項目。same_as：用來比對身分的狀態，省略時就是 expect。"""
    ident = expect if same_as is None else same_as
    same = stat.S_IFMT(now.st_mode) == stat.S_IFMT(expect.st_mode) and _is_junction(now) == _is_junction(expect)
    if compare_inode and now.st_ino and ident.st_ino:
        same = same and os.path.samestat(now, ident)
    if stat.S_ISREG(expect.st_mode):
        same = same and (now.st_size, now.st_mtime_ns) == (expect.st_size, expect.st_mtime_ns)
    if not same:
        raise FsOpError(f"檢查之後項目已被更換或修改，拒絕操作：{at.path}")


def _check_moved(src: _At, dst: _At, expect: os.stat_result | None, compare_inode: bool, pin: int | None) -> None:
    if expect is None:
        return
    try:
        _check_expected(src, dst.lstat(), expect, compare_inode, None if pin is None else _fd_stat(pin))
    except FileNotFoundError as exc:
        raise FsOpError(f"搬移後在目的地找不到項目，需要人工確認：{dst.path}") from exc
    except FsOpError as exc:
        try:
            _rename(dst, src)
        except (FsOpError, OSError) as back:
            raise FsOpError(f"{exc}；它已在 {dst.path}，無法搬回原位（{back}），需要人工確認") from exc
        raise


def _rename(src: _At, dst: _At) -> None:
    try:
        rename_noreplace(src, dst)
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            raise FsOpError("來源與目的地不在同一個磁碟 / 掛載點，不支援跨裝置搬移") from exc
        if exc.errno == errno.EEXIST:
            raise FsOpError(f"目的地已存在：{dst.path}") from exc
        raise


# 檔案系統不支援原子的不覆寫 rename 時的錯誤碼
_UNSUPPORTED = {errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)}
_RENAME_NOREPLACE = 1  # Linux
_RENAME_EXCL = 0x4  # macOS


@functools.cache
def _native_noreplace() -> Callable[[int, bytes, int, bytes], int] | None:
    """回傳平台原生的不覆寫 rename，參數為（來源的上層 fd、名稱、目的地的上層 fd、名稱）（失敗回傳 -1 並設定 errno）；沒有就回傳 None。"""
    if sys.platform.startswith("linux"):
        libc = ctypes.CDLL(None, use_errno=True)
        fn = getattr(libc, "renameat2", None)  # glibc 2.28+
        if fn is None:
            return None
        fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        return lambda sfd, s, dfd, d: fn(sfd, s, dfd, d, _RENAME_NOREPLACE)
    if sys.platform == "darwin":
        libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        fn = getattr(libc, "renameatx_np", None)  # macOS 10.12+
        if fn is None:
            return None
        fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        return lambda sfd, s, dfd, d: fn(sfd, s, dfd, d, _RENAME_EXCL)
    return None


def rename_noreplace(src: _At, dst: _At) -> None:
    """原子地 rename；目的地已存在時引發 errno=EEXIST 的 OSError，絕不覆寫。"""
    if sys.platform == "win32":
        _nt_rename(src, dst)
        return
    fn = _native_noreplace()
    if fn is not None:
        if fn(src.fd, os.fsencode(src.arg), dst.fd, os.fsencode(dst.arg)) == 0:
            return
        err = ctypes.get_errno()
        if err not in _UNSUPPORTED:
            raise OSError(err, os.strerror(err), src.path, None, dst.path)
    _rename_fallback(src, dst)


def _rename_fallback(src: _At, dst: _At) -> None:
    if not stat.S_ISDIR(src.lstat().st_mode):
        try:
            # 目的地存在就失敗（EEXIST）
            os.link(src.arg, dst.arg, src_dir_fd=src.fd, dst_dir_fd=dst.fd, follow_symlinks=False)
        except OSError as exc:
            if exc.errno in (errno.EEXIST, errno.EXDEV, errno.ENOENT):
                raise
            # 不支援硬連結（EPERM、ENOTSUP 等）：改用下面的檢查 + rename
        else:
            # unlink 是真的刪除：來源名稱在這期間可能已換成別的檔案（例如有人存了新版本），那就兩個都留著
            if not os.path.samestat(src.lstat(), dst.lstat()):
                raise FsOpError(f"搬移途中來源已被換成別的檔案，沒有刪除它；原本的檔案已在 {dst.path}")
            os.unlink(src.arg, dir_fd=src.fd)
            return
    try:
        dst.lstat()
    except FileNotFoundError:
        os.rename(src.arg, dst.arg, src_dir_fd=src.fd, dst_dir_fd=dst.fd)
        return
    raise OSError(errno.EEXIST, os.strerror(errno.EEXIST), src.path, None, dst.path)


def purge_path(
    path: str, quarantine_root: str, root: str, expect: os.stat_result | None = None, compare_inode: bool = True,
) -> None:
    """真正刪除：只允許刪除隔離區底下的東西，且 root（被管理的目錄）以下的上層資料夾不得是連結。
    path 本身可以是連結（被移除的 symlink、junction）：只刪除連結，不碰它指向的東西。
    expect 是比對內容時的狀態：已換成別的項目就拒絕。"""
    parent, name = os.path.split(path)
    q = os.path.normcase(os.path.realpath(quarantine_root))
    p = os.path.normcase(os.path.join(os.path.realpath(parent), name))  # 只解析上層：連結本身在隔離區內就可以刪
    if os.path.commonpath([q, p]) != q or p == q:
        raise FsOpError(f"拒絕刪除隔離區以外的路徑：{path}")
    refuse_links(parent, root)
    with _open_parent(path, root) as at:
        st = at.lstat()
        if expect is not None:
            _check_expected(at, st, expect, compare_inode)
        if sys.platform == "win32":
            _nt_delete(at, st)
        elif stat.S_ISDIR(st.st_mode):
            shutil.rmtree(at.arg, dir_fd=at.fd)  # path 若在這之後才換成連結，rmtree 會拒絕
        else:
            os.unlink(at.arg, dir_fd=at.fd)


# ---- Windows：相對於已開啟的上層資料夾操作 ------------------------------------------
#
# Win32 的函式只接受完整路徑，每次都重新解析，所以直接呼叫它們底下的 NtCreateFile 與 NtSetInformationFile。
# 相對開啟是 Win32 處理相對路徑（相對於目前目錄）本來就用的方式，所以不限於 NTFS。
# handle 包成 C runtime 的 fd，關閉與 fstat 就和 POSIX 相同。

_LIST, _WRITE_ATTRIBUTES, _DELETE = 0x1, 0x100, 0x10000
_READ_ATTRIBUTES, _SYNCHRONIZE = 0x80, 0x100000
_SHARE_READ_WRITE, _SHARE_ALL = 0x1 | 0x2, 0x1 | 0x2 | 0x4
_OPEN_EXISTING, _CREATE_NEW, _OPEN_OR_CREATE = 1, 2, 3  # NtCreateFile 的 CreateDisposition
_FILE_CREATED = 2
# 檔案系統的驅動程式不支援相對於 handle 的改名時的錯誤：INVALID_PARAMETER、NOT_SUPPORTED、NOT_IMPLEMENTED
_RELATIVE_RENAME_UNSUPPORTED = {0xC000000D, 0xC00000BB, 0xC0000002}


@functools.cache
def _ntdll():  # noqa: ANN202 — 只初始化一次，同 _kernel32
    from ctypes import wintypes

    nt = ctypes.WinDLL("ntdll")
    nt.NtCreateFile.argtypes = [
        ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.ULONG, wintypes.ULONG, wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
    ]
    nt.NtSetInformationFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG]
    for fn in (nt.NtCreateFile, nt.NtSetInformationFile):
        fn.restype = wintypes.ULONG  # NTSTATUS
    nt.RtlNtStatusToDosError.argtypes, nt.RtlNtStatusToDosError.restype = [wintypes.ULONG], wintypes.ULONG
    k32 = _kernel32()
    for fn in (k32.GetFileInformationByHandleEx, k32.SetFileInformationByHandle):
        fn.argtypes, fn.restype = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL
    return nt


def _win_error(code: int, path: str) -> OSError:
    return OSError(None, ctypes.FormatError(code).strip(), path, code)


def _nt_error(status: int, path: str) -> Exception:
    directory_is_a_reparse_point = 0xC0000280
    if status == directory_is_a_reparse_point:  # 上層資料夾開啟之後才變成 junction
        return FsOpError(f"路徑中有連結，拒絕操作：{path}")
    return _win_error(_ntdll().RtlNtStatusToDosError(status), path)


def _to_fd(handle: int) -> int:
    import msvcrt

    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        _kernel32().CloseHandle(handle)
        raise


def _handle(fd: int) -> int:
    import msvcrt

    return msvcrt.get_osfhandle(fd)


def _hold_root(root: str) -> int:
    """開啟 root（可以是連結）；分享方式同 _hold。"""
    open_existing, backup_semantics = 3, 0x02000000
    handle = _kernel32().CreateFileW(root, _LIST, _SHARE_READ_WRITE, None, open_existing, backup_semantics, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise _win_error(ctypes.get_last_error(), root)
    return _to_fd(handle)


def _hold(at: _At, create: bool = False) -> int:
    """開啟資料夾但不分享刪除權，持有期間它和它的上層都不能被改名或刪除，也就不能換成別的東西。"""
    return _nt_open(at, _LIST, _SHARE_READ_WRITE, _OPEN_OR_CREATE if create else _OPEN_EXISTING, directory=True)


def _nt_open(
    at: _At, access: int, share: int = _SHARE_ALL, disposition: int = _OPEN_EXISTING, directory: bool = False,
) -> int:
    """開啟（或建立）at 這個項目本身，不跟隨連結；at.fd 是已開啟的上層資料夾。"""
    fd, created = _nt_open_raw(at, access, share, disposition, directory)
    try:
        _refuse_link_fd(at.fd, os.path.dirname(at.path))
    except BaseException:
        try:
            if created:  # 建在連結的另一端了：收回剛建立的空資料夾
                with _opened(at, _DELETE, check=False) as again:
                    if os.path.samestat(os.fstat(again), os.fstat(fd)):
                        _nt_dispose(again, at.path)
        except OSError:
            pass  # 收不回來也只是多一個空資料夾；重要的是停下來
        finally:
            os.close(fd)
        raise
    return fd


def _nt_open_raw(at: _At, access: int, share: int, disposition: int, directory: bool) -> tuple[int, bool]:
    from ctypes import wintypes

    class UnicodeString(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

    class ObjectAttributes(ctypes.Structure):
        _fields_ = [("Length", wintypes.ULONG), ("RootDirectory", wintypes.HANDLE), ("ObjectName", ctypes.c_void_p),
                    ("Attributes", wintypes.ULONG), ("SecurityDescriptor", ctypes.c_void_p),
                    ("SecurityQualityOfService", ctypes.c_void_p)]

    name = _nt_name(at)
    buf = ctypes.create_string_buffer(name)
    text = UnicodeString(len(name), len(name), ctypes.addressof(buf))
    case_insensitive = 0x40
    attrs = ObjectAttributes(
        ctypes.sizeof(ObjectAttributes), _handle(at.fd), ctypes.addressof(text), case_insensitive, None, None)
    # OPEN_REPARSE_POINT | OPEN_FOR_BACKUP_INTENT | SYNCHRONOUS_IO_NONALERT；1 = DIRECTORY_FILE
    options = 0x200000 | 0x4000 | 0x20 | (0x1 if directory else 0)
    handle, io, normal = wintypes.HANDLE(), (ctypes.c_void_p * 2)(), 0x80
    status = _ntdll().NtCreateFile(
        ctypes.byref(handle), access | _READ_ATTRIBUTES | _SYNCHRONIZE, ctypes.byref(attrs), io, None, normal,
        share, disposition, options, None, 0)
    if status:
        raise _nt_error(status, at.path)
    return _to_fd(handle.value), disposition != _OPEN_EXISTING and io[1] == _FILE_CREATED


def _nt_name(at: _At) -> bytes:
    """單一一層的名稱：不能含分隔符號；冒號會指到檔案的另一個資料流。"""
    name = os.path.basename(at.path)
    if not name or any(c in name for c in ":\\/"):
        raise FsOpError(f"名稱不合法，拒絕操作：{at.path}")
    return name.encode("utf-16-le", "surrogatepass")


@contextmanager
def _opened(at: _At, access: int, check: bool = True) -> Iterator[int]:
    fd = _nt_open(at, access) if check else _nt_open_raw(at, access, _SHARE_ALL, _OPEN_EXISTING, False)[0]
    try:
        yield fd
    finally:
        os.close(fd)


def _reparse_tag(fd: int) -> int:
    file_attribute_tag_info = 9
    info = (ctypes.c_uint32 * 2)()
    _ntdll()  # 設定下面用到的函式型別
    if not _kernel32().GetFileInformationByHandleEx(_handle(fd), file_attribute_tag_info, info, ctypes.sizeof(info)):
        code = ctypes.get_last_error()
        if code in _UNSUPPORTED_INFO:
            return 0  # 檔案系統沒有連結（例如 FAT），同 os.lstat
        raise _win_error(code, "")
    return info[1] if info[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT else 0


_UNSUPPORTED_INFO = (1, 50, 87)  # ERROR_INVALID_FUNCTION、ERROR_NOT_SUPPORTED、ERROR_INVALID_PARAMETER


def _refuse_link_fd(fd: int, path: str) -> None:
    if _reparse_tag(fd) in (_TAG_JUNCTION, _TAG_SYMLINK):
        raise FsOpError(f"路徑中有連結，拒絕操作：{path}")


def _nt_stat(fd: int) -> os.stat_result:
    """已開啟的項目的狀態，與 os.lstat 相同（os.fstat 看不出連結）。"""
    st, tag = os.fstat(fd), _reparse_tag(fd)
    mode = stat.S_IFLNK | stat.S_IMODE(st.st_mode) if tag == _TAG_SYMLINK else st.st_mode
    return os.stat_result((mode, *st[1:]), {
        "st_mtime_ns": st.st_mtime_ns, "st_file_attributes": st.st_file_attributes, "st_reparse_tag": tag})


def _nt_rename(src: _At, dst: _At) -> None:
    """不覆寫的 rename：開啟來源本身，再把它改名到已開啟的目的地資料夾底下。"""
    with _opened(src, _DELETE) as fd:
        status = _nt_set_name(fd, dst.fd, _nt_name(dst))
        if status in _RELATIVE_RENAME_UNSUPPORTED:
            status = _nt_set_name(fd, None, _nt_full_name(dst))  # 完整路徑會重新解析，但下面同樣會確認
        if status:
            raise _nt_error(status, dst.path)
        try:
            _refuse_link_fd(dst.fd, os.path.dirname(dst.path))
        except FsOpError as exc:
            if _nt_set_name(fd, src.fd, _nt_name(src)) and _nt_set_name(fd, None, _nt_full_name(src)):
                raise FsOpError(f"{exc}；{src.path} 已被移到連結的另一端，無法搬回，需要人工確認") from exc
            raise


def _nt_full_name(at: _At) -> bytes:
    return ("\\??\\" + to_os_path(at.path)[4:]).encode("utf-16-le", "surrogatepass")


def _nt_set_name(fd: int, dir_fd: int | None, name: bytes) -> int:
    from ctypes import wintypes

    class RenameInformation(ctypes.Structure):
        _fields_ = [("ReplaceIfExists", wintypes.ULONG), ("RootDirectory", wintypes.HANDLE),
                    ("FileNameLength", wintypes.ULONG), ("FileName", ctypes.c_char * len(name))]

    info = RenameInformation(0, None if dir_fd is None else _handle(dir_fd), len(name))
    ctypes.memmove(ctypes.addressof(info) + RenameInformation.FileName.offset, name, len(name))
    file_rename_information = 10
    io = (ctypes.c_void_p * 2)()
    return _ntdll().NtSetInformationFile(
        _handle(fd), io, ctypes.byref(info), ctypes.sizeof(info), file_rename_information)


def _nt_set_attributes(at: _At, attributes: int) -> None:
    info = (ctypes.c_uint64 * 5)()  # FILE_BASIC_INFO：四個時間（0 表示不變）與屬性
    info[4] = attributes or stat.FILE_ATTRIBUTE_NORMAL
    file_basic_info = 0
    with _opened(at, _WRITE_ATTRIBUTES) as fd:
        if not _kernel32().SetFileInformationByHandle(_handle(fd), file_basic_info, info, ctypes.sizeof(info)):
            raise _win_error(ctypes.get_last_error(), at.path)


def _nt_dispose(fd: int, path: str) -> None:
    """刪除已開啟的項目本身。先用和 os.unlink 相同的 POSIX 語意（名稱立即消失），檔案系統不支援時用舊的方式。"""
    disposition_info, disposition_info_ex = 4, 21
    k32, handle = _kernel32(), _handle(fd)
    flags = ctypes.c_uint32(0x1 | 0x2)  # DELETE | POSIX_SEMANTICS
    if k32.SetFileInformationByHandle(handle, disposition_info_ex, ctypes.byref(flags), 4):
        return
    if ctypes.get_last_error() in _UNSUPPORTED_INFO:
        delete = ctypes.c_ubyte(1)
        if k32.SetFileInformationByHandle(handle, disposition_info, ctypes.byref(delete), 1):
            return
    raise _win_error(ctypes.get_last_error(), path)


def _nt_names(fd: int, path: str) -> list[str]:
    """列出已開啟的資料夾，不經過路徑。"""
    full_directory_info, restart, no_more = 14, 15, (18, 2)  # ERROR_NO_MORE_FILES；完全沒有項目時是 FILE_NOT_FOUND
    buf = ctypes.create_string_buffer(65536)
    names, info = [], restart
    while _kernel32().GetFileInformationByHandleEx(_handle(fd), info, buf, len(buf)):
        info, pos = full_directory_info, 0
        while True:
            step, size = (int.from_bytes(buf[pos + o:pos + o + 4], "little") for o in (0, 60))
            names.append(buf[pos + 68:pos + 68 + size].decode("utf-16-le", "surrogatepass"))
            if not step:
                break
            pos += step
    if ctypes.get_last_error() not in no_more:
        raise _win_error(ctypes.get_last_error(), path)
    return [n for n in names if n not in (os.curdir, os.pardir)]


def _nt_delete(at: _At, st: os.stat_result | None = None) -> None:
    """刪除 at（連結只刪除連結本身）。資料夾由自己走訪，每一層都開著並確認是同一個、不是連結，才列出與刪除底下的項目。
    st：之前確認過的狀態，已換成別的項目就拒絕。"""
    with _opened(at, _DELETE) as fd:
        now = _nt_stat(fd)
        _refuse_swapped(now, st, at.path)
        if not stat.S_ISDIR(now.st_mode) or _is_junction(now):
            _nt_unlink(at, fd, now)
            return
    folder = _hold(at)
    try:
        _refuse_swapped(_nt_stat(folder), now, at.path)
        for name in _nt_names(folder, at.path):
            _nt_delete(_At(os.path.join(at.path, name), folder))
    finally:
        os.close(folder)
    with _opened(at, _DELETE) as fd:
        _refuse_swapped(_nt_stat(fd), now, at.path)
        _nt_unlink(at, fd, now)


def _refuse_swapped(now: os.stat_result, before: os.stat_result | None, path: str) -> None:
    if before is not None and (_is_junction(now) != _is_junction(before)
                               or now.st_ino and before.st_ino and not os.path.samestat(now, before)):
        raise FsOpError(f"檢查之後項目已被更換或修改，拒絕操作：{path}")


def _nt_unlink(at: _At, fd: int, st: os.stat_result) -> None:
    if st.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:  # Windows 拒絕刪除唯讀的項目
        _nt_set_attributes(at, st.st_file_attributes & ~stat.FILE_ATTRIBUTE_READONLY)
    _nt_dispose(fd, at.path)
