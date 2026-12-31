"""FileAtlas 中唯一會改動被管理目錄的模組（Executor 與隔離區清除專用）。

原則：
- 不覆寫：目的地存在就失敗
- 不跨磁碟：os.rename 跨裝置會失敗，不退回成「複製 + 刪除」
- 真正的刪除只有 purge_path，且只能刪隔離區內的東西

不覆寫的 rename：POSIX 的 os.rename 會直接覆寫既有檔案，所以依平台改用原子操作：
- Windows：os.rename 本身遇到既有目的地就失敗
- Linux：renameat2(RENAME_NOREPLACE)；macOS：renameatx_np(RENAME_EXCL)
- 檔案系統不支援時（部分 SMB / NFS）：檔案改用 link + unlink（link 遇到既有目的地會失敗）；
  資料夾或不支援硬連結時，才退回「先檢查再 rename」，這時仍有極短的競態窗口

不經過連結：能寫入共享資料夾的人隨時可以把某一層資料夾換成連結，所以每個操作都由 _open_parent 從 root
逐層確認上層資料夾不是連結，並固定住它們直到操作結束，不只是事前檢查：
- POSIX：以 O_NOFOLLOW 逐層開啟，操作相對於上層資料夾的 fd，之後才換上的連結不會被跟隨
- Windows：逐層持有不允許他人改名、刪除的 handle。殘留的空檔：持有期間，空資料夾仍可能被原地改成 junction
- 兩者共同的殘留：確認來源（_check_expected）到 rename 之間，同一層資料夾裡的項目仍可能被調包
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
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import NamedTuple

from fileatlas.platform.fs import _kernel32


class FsOpError(Exception):
    pass


TMP_SUFFIX = ".fa-tmp"  # 只改大小寫時的暫存名稱（move）；行程中斷在中間時由 recover 改回來


class _At(NamedTuple):
    """一個項目的位置：fd 是已確認過的上層資料夾（POSIX）；Windows 沒有 dir_fd，為 None，改用完整路徑。"""

    path: str
    fd: int | None

    @property
    def arg(self) -> str:
        return self.path if self.fd is None else os.path.basename(self.path)

    def lstat(self) -> os.stat_result:
        return os.stat(self.arg, dir_fd=self.fd, follow_symlinks=False)


def is_link(path: str) -> bool:
    """symlink 或 junction（os.path.islink 認不出後者）。不存在時為 False；其他錯誤照樣拋出，不當成「不是連結」。"""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == _TAG_JUNCTION


_TAG_JUNCTION = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT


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
def _open_parent(path: str, root: str, create: bool = False) -> Iterator[_At]:
    """逐層確認並固定住 path 的上層資料夾（見模組說明），期間才能操作 path。root 本身可以是連結。
    create=True 時建立缺少的上層資料夾（隔離區用）；POSIX 上只有擁有者能進入，免得原本靠上層資料夾權限
    保護的檔案移進來之後反而讓其他人讀得到。Windows 的檔案在同磁碟搬移時保留自己的權限。"""
    *parents, _name = parts_below(path, root)
    opened: list[int] = []
    try:
        if sys.platform == "win32":
            cur = root
            opened.append(_hold(cur, follow=True))
            for part in parents:
                cur = os.path.join(cur, part)
                if create:
                    _mkdir_if_missing(cur)
                opened.append(_hold(cur))
                if is_link(cur):  # 已經固定住，結果不會再變
                    raise FsOpError(f"路徑中有連結，拒絕操作：{cur}")
            yield _At(path, None)
            return
        # O_PATH（Linux）不需要資料夾的讀取權限，和直接用路徑操作時的要求相同
        flags = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY
        cur = root
        opened.append(os.open(root, flags))
        for part in parents:
            cur = os.path.join(cur, part)
            if create:
                _mkdir_if_missing(part, opened[-1])
            try:
                opened.append(os.open(part, flags | os.O_NOFOLLOW, dir_fd=opened[-1]))
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise FsOpError(f"路徑中有連結或不是資料夾，拒絕操作：{cur}") from exc
                raise
        yield _At(path, opened[-1])
    finally:
        for h in reversed(opened):
            if sys.platform == "win32":
                _kernel32().CloseHandle(h)
            else:
                os.close(h)


def _mkdir_if_missing(path: str, dir_fd: int | None = None) -> None:
    try:
        if dir_fd is None:
            os.mkdir(path)
        else:
            os.mkdir(path, 0o700, dir_fd=dir_fd)
    except FileExistsError:
        pass


def _hold(path: str, follow: bool = False) -> int:
    """Windows：開啟資料夾但不分享刪除權，持有期間它和它的上層都不能被改名或刪除，也就不能換成別的東西。"""
    list_directory, share_read_write, open_existing = 0x1, 0x1 | 0x2, 3
    flags = 0x02000000 | (0 if follow else 0x00200000)  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT
    handle = _kernel32().CreateFileW(path, list_directory, share_read_write, None, open_existing, flags, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        err = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(err).strip(), path, err)
    return handle


def _ensure_absent(at: _At) -> None:
    try:
        at.lstat()
    except FileNotFoundError:
        return
    raise FsOpError(f"目的地已存在：{at.path}")


def make_dir(path: str, root: str) -> None:
    with _open_parent(path, root) as at:
        _ensure_absent(at)
        os.mkdir(at.arg, dir_fd=at.fd)


def make_parents(path: str, root: str) -> None:
    """建立 path 的上層資料夾（用於隔離區）。"""
    with _open_parent(path, root, create=True):
        pass


_FILE_ATTRIBUTE_HIDDEN = 0x2


def make_quarantine_root(path: str, root: str) -> None:
    """建立隔離區根目錄。Windows 上設隱藏屬性：檔案總管預設不顯示，但其他能存取共享的人仍看得到、打得開。
    設定屬性失敗不影響隔離本身，所以不引發例外。"""
    if os.path.isdir(path):
        return
    make_parents(os.path.join(path, "_"), root)
    if sys.platform == "win32":
        k32 = ctypes.windll.kernel32
        attrs = k32.GetFileAttributesW(path)
        if attrs != 0xFFFFFFFF:
            k32.SetFileAttributesW(path, attrs | _FILE_ATTRIBUTE_HIDDEN)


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


def move(src: str, dst: str, root: str, expect: os.stat_result | None = None, compare_inode: bool = True) -> None:
    """搬移 / 改名；兩者都必須在 root 底下且上層不經過連結。expect 是檢查來源時的狀態，來源已換成別的項目就拒絕。
    只改大小寫時（不分大小寫的檔案系統）經由暫存名稱兩段式完成。"""
    with _open_parent(src, root) as s, _open_parent(dst, root) as d:
        if expect is not None:
            _check_expected(s, expect, compare_inode)
        if src == dst or not is_case_variant(src, dst, s.fd, d.fd):
            _ensure_absent(d)
            _rename(s, d)
            return
        tmp = _At(dst + TMP_SUFFIX, d.fd)
        _ensure_absent(tmp)
        _rename(s, tmp)
        try:
            _rename(tmp, d)
        except (FsOpError, OSError) as exc:
            try:
                _rename(tmp, s)
            except (FsOpError, OSError):
                raise FsOpError(f"改名途中失敗，也無法改回原名；檔案目前的名稱是 {tmp.path}（{exc}）") from exc
            raise


def _check_expected(at: _At, expect: os.stat_result, compare_inode: bool) -> None:
    now = at.lstat()
    same = stat.S_IFMT(now.st_mode) == stat.S_IFMT(expect.st_mode)
    if compare_inode and now.st_ino and expect.st_ino:
        same = same and os.path.samestat(now, expect)
    if stat.S_ISREG(expect.st_mode):
        same = same and (now.st_size, now.st_mtime_ns) == (expect.st_size, expect.st_mtime_ns)
    if not same:
        raise FsOpError(f"檢查之後項目已被更換或修改，拒絕操作：{at.path}")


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
        os.rename(src.path, dst.path)  # Windows 不會覆寫既有目的地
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


def purge_path(path: str, quarantine_root: str, root: str) -> None:
    """真正刪除：只允許刪除隔離區底下的東西，且 root（被管理的目錄）以下的上層資料夾不得是連結。
    path 本身可以是連結（被移除的 symlink、junction）：只刪除連結，不碰它指向的東西。"""
    parent, name = os.path.split(path)
    q = os.path.normcase(os.path.realpath(quarantine_root))
    p = os.path.normcase(os.path.join(os.path.realpath(parent), name))  # 只解析上層：連結本身在隔離區內就可以刪
    if os.path.commonpath([q, p]) != q or p == q:
        raise FsOpError(f"拒絕刪除隔離區以外的路徑：{path}")
    refuse_links(parent, root)
    with _open_parent(path, root) as at:
        st = at.lstat()
        if stat.S_ISDIR(st.st_mode) and getattr(st, "st_reparse_tag", 0) != _TAG_JUNCTION:
            shutil.rmtree(at.arg, dir_fd=at.fd, onexc=_retry_writable)  # path 若在這之後才換成連結，rmtree 會拒絕
            return
        try:
            os.unlink(at.arg, dir_fd=at.fd)  # Windows 上也能移除 junction 與資料夾的 symlink 本身
        except PermissionError as exc:
            _retry_writable(os.unlink, at.arg, exc)


def _retry_writable(func: Callable[..., object], path: str, exc: BaseException) -> None:
    """Windows 拒絕刪除帶有唯讀屬性的項目：清掉屬性再試一次。其他錯誤與其他平台照樣拋出。"""
    if sys.platform != "win32" or not isinstance(exc, PermissionError) or func not in (os.unlink, os.rmdir):
        raise exc
    os.chmod(path, stat.S_IWRITE)
    func(path)
