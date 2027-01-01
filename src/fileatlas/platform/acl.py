"""Windows：找出這台電腦的其他一般帳號可以改寫的程式位置。

登入時會自動執行程式，所以能改寫執行檔或程式庫的帳號，就能以使用者的身分執行任何程式。
直接在 C:\\ 或資料磁碟底下建立的資料夾，預設就讓所有登入的帳號修改。只讀取權限，不更動。
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path

DELETE = 0x10000
# 新增檔案、新增資料夾、刪除其中的項目、刪除、改權限、改擁有者、一般寫入、完全控制
WRITE = 0x2 | 0x4 | 0x40 | DELETE | 0x40000 | 0x80000 | 0x40000000 | 0x10000000
# 上層資料夾只看能不能把底下的整個換掉：能新增別的項目不影響
REPLACE = 0x40 | DELETE | 0x40000 | 0x80000 | 0x10000000


def _sid(authority: int, *parts: int) -> bytes:
    return bytes([1, len(parts)]) + authority.to_bytes(6, "big") + b"".join(p.to_bytes(4, "little") for p in parts)


# SYSTEM、Administrators、TrustedInstaller：本來就能控制整台電腦；OWNER RIGHTS 是擁有者，另外檢查
TRUSTED = {_sid(5, 18), _sid(5, 32, 544), _sid(3, 4),
           _sid(5, 80, 956008885, 3418522649, 1831038044, 1853292631, 2271478464)}


def _security(path: Path) -> bytes | None:
    """擁有者與 DACL（self-relative security descriptor）；path 不存在時為 None，讀不到時拋出 OSError。"""
    import ctypes
    from ctypes import wintypes

    get = ctypes.WinDLL("advapi32", use_last_error=True).GetFileSecurityW
    get.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    size = wintypes.DWORD()
    get(str(path), 0x5, None, 0, ctypes.byref(size))  # OWNER | DACL
    buf = ctypes.create_string_buffer(size.value)
    if size.value and get(str(path), 0x5, buf, size, ctypes.byref(size)):
        return buf.raw
    error, file_not_found, path_not_found = ctypes.get_last_error(), 2, 3
    if error in (file_not_found, path_not_found):
        return None
    raise ctypes.WinError(error)


def _current_user() -> bytes:
    import ctypes
    from ctypes import wintypes

    k32, adv = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    adv.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    adv.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                        ctypes.POINTER(wintypes.DWORD))
    token, size = wintypes.HANDLE(), wintypes.DWORD()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x8, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buf = ctypes.create_string_buffer(256)
        if not adv.GetTokenInformation(token, 1, buf, len(buf), ctypes.byref(size)):  # TokenUser
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        return ctypes.string_at(sid, 8 + 4 * ctypes.string_at(sid, 2)[1])
    finally:
        k32.CloseHandle(token)


def _others_have(sd: bytes, rights: int, trusted: set[bytes]) -> bool:
    def u16(at: int) -> int:
        return int.from_bytes(sd[at:at + 2], "little")

    def u32(at: int) -> int:
        return int.from_bytes(sd[at:at + 4], "little")

    def sid(at: int) -> bytes:
        return sd[at:at + 8 + 4 * sd[at + 1]]

    owner, dacl = u32(4), u32(16)
    if owner and sid(owner) not in trusted:
        return True  # 擁有者隨時可以改權限
    if not dacl:
        return True  # 沒有 DACL（例如 FAT、exFAT）：所有人都能寫入
    at = dacl + 8
    for _ in range(u16(dacl + 4)):
        kind, flags = sd[at], sd[at + 1]
        if kind in (0, 9) and not flags & 0x8 and u32(at + 4) & rights:  # 允許；0x8 只給底下繼承
            who = sid(at + 8)
            if who not in trusted and who[7] != 15:  # S-1-15-…：Windows 應用程式的沙箱，不是帳號
                return True
        at += u16(at + 2)
    return False


def replaceable_by_others(paths: Iterable[Path]) -> Path | None:
    """第一個能被其他一般帳號改寫或整個換掉的位置（連同所有上層資料夾）；沒有、或不是 Windows 時為 None。
    連權限都不讓目前的使用者讀取的位置，是由別的帳號控制的，也算在內。"""
    if sys.platform != "win32":
        return None
    trusted = TRUSTED | {_current_user()}
    todo: dict[Path, int] = {}
    for path in paths:
        todo[path] = WRITE
        for parent in path.parents:  # 磁碟的根目錄不能刪除或改名
            todo.setdefault(parent, REPLACE if parent.parent != parent else REPLACE & ~DELETE)
    for path, rights in todo.items():
        try:
            sd = _security(path)
        except OSError:
            return path
        if sd is not None and _others_have(sd, rights, trusted):
            return path
    return None
