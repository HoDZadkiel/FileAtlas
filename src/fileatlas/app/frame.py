"""設定視窗不顯示 Windows 的標題列（D57）：由網頁的頂列代替，拖曳與按鈕在 WindowControls.vue。

不用 pywebview 的 frameless：它會拿掉整個視窗框，不能從邊緣縮放，也沒有貼齊與陰影。這裡保留原本的視窗框，
只在 WM_NCCALCSIZE 把標題列那一條算進內容區；拖曳、連按兩下最大化由 WebView2 的 app-region 交給系統處理。
只有 Windows；設定不了時維持原本的標題列。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

WM_CLOSE, WM_WINDOWPOSCHANGING, WM_WINDOWPOSCHANGED, WM_NCCALCSIZE = 0x10, 0x46, 0x47, 0x83
SM_CYSIZEFRAME, SM_CXPADDEDBORDER = 33, 92
SWP_NOSIZE, SWP_NOMOVE = 1, 2
REFRAME = 0x37  # NOSIZE | NOMOVE | NOZORDER | NOACTIVATE | FRAMECHANGED
SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE = 3, 6, 9


class _WindowPos(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("after", wintypes.HWND), ("x", ctypes.c_int), ("y", ctypes.c_int),
                ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", wintypes.UINT)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def fit_to_screen(hwnd: int) -> None:
    """視窗要完整落在螢幕的可用範圍（不含工作列）：太大就縮小並置中，例如 1080p 縮放 150% 時高 760 的視窗；
    放得下但超出邊緣就移回來：Windows 依序排列新視窗的位置，不管底部會不會伸到工作列後面。"""
    u32 = ctypes.WinDLL("user32")
    u32.MonitorFromWindow.argtypes, u32.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HANDLE
    u32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]
    u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    info, rect = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo)), wintypes.RECT()
    u32.GetWindowRect(hwnd, ctypes.byref(rect))
    if not u32.GetMonitorInfoW(u32.MonitorFromWindow(hwnd, 2), ctypes.byref(info)):  # 2＝最近的螢幕
        return
    work, wide, high = info.work, rect.right - rect.left, rect.bottom - rect.top
    width, height = min(wide, work.right - work.left), min(high, work.bottom - work.top)
    if (width, height) != (wide, high):
        left, top = (work.left + work.right - width) // 2, (work.top + work.bottom - height) // 2
    else:
        left = max(work.left, min(rect.left, work.right - width))
        top = max(work.top, min(rect.top, work.bottom - height))
    if (left, top, width, height) != (rect.left, rect.top, wide, high):
        u32.SetWindowPos(hwnd, None, left, top, width, height, 0x14)  # NOZORDER | NOACTIVATE


class TitleBar:
    """拿掉一個視窗的標題列，並代替它的三個按鈕。要在視窗的執行緒建立。"""

    def __init__(self, hwnd: int) -> None:
        self._hwnd = hwnd
        self._u32 = u32 = ctypes.WinDLL("user32")
        self._ctl = ctl = ctypes.WinDLL("comctl32")
        for name in ("IsZoomed", "IsIconic", "GetDpiForWindow"):
            getattr(u32, name).argtypes = [wintypes.HWND]
        u32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
        proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                  ctypes.c_size_t, ctypes.c_size_t)
        ctl.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        ctl.DefSubclassProc.restype = ctypes.c_ssize_t
        ctl.SetWindowSubclass.argtypes = [wintypes.HWND, proc, ctypes.c_size_t, ctypes.c_size_t]
        self._state = self._show_state()
        self._restoring = False
        self._proc = proc(self._message)  # 要保留參照：被回收後視窗收到訊息就會當掉
        if not ctl.SetWindowSubclass(hwnd, self._proc, 1, 0):
            raise OSError("SetWindowSubclass 失敗")
        self._u32.SetWindowPos(self._hwnd, None, 0, 0, 0, 0, REFRAME)

    def _show_state(self) -> str:
        if self._u32.IsIconic(self._hwnd):
            return "minimized"
        return "maximized" if self._u32.IsZoomed(self._hwnd) else "normal"

    def _message(self, hwnd, msg, wparam, lparam, _id, _data):  # noqa: ANN001, ANN202
        if msg == WM_NCCALCSIZE and wparam:
            rect = ctypes.cast(lparam, ctypes.POINTER(wintypes.RECT))[0]
            top = rect.top
            result = self._ctl.DefSubclassProc(hwnd, msg, wparam, lparam)
            if self._u32.IsZoomed(hwnd):  # 最大化的視窗會超出螢幕一個邊框的寬度，不補回來頂列會被切掉
                dpi = self._u32.GetDpiForWindow(hwnd)
                top += sum(self._u32.GetSystemMetricsForDpi(m, dpi) for m in (SM_CYSIZEFRAME, SM_CXPADDEDBORDER))
            rect.top = top
            return result
        if msg == WM_WINDOWPOSCHANGING and self._restoring:
            ctypes.cast(lparam, ctypes.POINTER(_WindowPos))[0].flags |= SWP_NOSIZE | SWP_NOMOVE
        elif msg == WM_WINDOWPOSCHANGED:
            before, self._state = self._state, self._show_state()
            if self._state == "normal" != before:
                # WinForms 還原時會以「內容區＋標題列」重設大小，標題列已經算在內容區，每次還原都會多高一截
                self._restoring = True
                try:
                    return self._ctl.DefSubclassProc(hwnd, msg, wparam, lparam)
                finally:
                    self._restoring = False
        return self._ctl.DefSubclassProc(hwnd, msg, wparam, lparam)

    def act(self, action: str) -> None:
        """minimize／maximize（已最大化時還原）／close；可以從其他執行緒呼叫。"""
        if action == "close":
            self._u32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        elif action == "minimize":
            self._u32.ShowWindowAsync(self._hwnd, SW_MINIMIZE)
        else:
            self._u32.ShowWindowAsync(self._hwnd, SW_RESTORE if self._u32.IsZoomed(self._hwnd) else SW_MAXIMIZE)
