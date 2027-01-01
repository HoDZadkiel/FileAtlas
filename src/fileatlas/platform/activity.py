"""這台電腦現在有沒有人在用（D63）：決定能不能全速讀檔案內容。

回傳 True（閒置）、False（有人在用，或正在使用電池）、None（無法判斷）。無法判斷時呼叫端要當成可能有人在用。
- Linux 桌面：systemd-logind 的 IdleHint，由桌面環境在沒有鍵盤滑鼠輸入一段時間後設定（GNOME 預設 5 分鐘；
  播放影片時桌面環境通常不會設定）。沒有桌面的主機與容器是 None。
- Windows：目前登入的使用者 5 分鐘沒有操作，而且沒有程式要求螢幕保持開啟（播放影片、簡報、視訊會議）。
  螢幕一直保持開啟、但 30 分鐘沒有操作時是 None：可能在看影片，也可能只是某個程式忘了放開。
  畫面切換到別的使用者、遠端桌面已中斷，或不是由登入的使用者執行時是 None：看不到別人有沒有在操作。
- macOS 是 None。
只讀狀態，不改變任何設定。
"""

from __future__ import annotations

import ctypes
import functools
import logging
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

log = logging.getLogger("fileatlas.activity")

CHECK_SECONDS = 15  # 多久重新判斷一次；有人回來之後最慢這麼久就會降速
IDLE_MS = 5 * 60 * 1000  # Windows：這麼久沒有鍵盤、滑鼠、觸控輸入才算閒置
DISPLAY_HELD_MS = 30 * 60 * 1000  # Windows：有程式要求螢幕保持開啟時，這麼久沒有輸入就當成無法判斷
_GRAPHICAL = ("x11", "wayland", "mir")
_POWER = Path("/sys/class/power_supply")

Run = Callable[[list[str]], str]


def _run(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, timeout=5, check=True, stdin=subprocess.DEVNULL).stdout


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def on_battery(power: Path = _POWER) -> bool:
    """電腦本身的電池正在放電。滑鼠、耳機等周邊的電池（scope 為 Device）不算。"""
    try:
        supplies = list(power.iterdir())
    except OSError:
        return False
    return any(_read(d / "type") == "Battery" and _read(d / "scope") != "Device" and _read(d / "status") == "Discharging"
               for d in supplies)


def _logind_idle(run: Run) -> bool | None:
    """登入中的桌面都閒置（或已鎖定）才算閒置；沒有任何桌面登入時回傳 None。"""
    ids = [line.split()[0] for line in run(["loginctl", "list-sessions", "--no-legend", "--no-pager"]).splitlines()
           if line.strip()]
    found = False
    for sid in ids:
        out = run(["loginctl", "show-session", sid, "-p", "Type", "-p", "Class", "-p", "State", "-p", "IdleHint",
                   "-p", "LockedHint"])
        p = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        # greeter 是登入畫面；online 是切換到別的使用者之後留在背景的桌面，closing 是正在登出
        if p.get("Type") not in _GRAPHICAL or p.get("Class") != "user" or p.get("State") != "active":
            continue
        found = True
        if p.get("IdleHint") != "yes" and p.get("LockedHint") != "yes":
            return False
    return True if found else None


class WinState(NamedTuple):
    session_active: bool  # 這個行程所在的登入工作階段正在使用主機的螢幕，或遠端桌面連線中
    since_input_ms: int
    display_required: bool  # 有程式要求螢幕保持開啟
    on_battery: bool


@functools.cache
def _win_api() -> tuple:
    """ctypes 的函式只準備一次。"""
    k32, u32, wts, power = (ctypes.WinDLL(n, use_last_error=True) for n in ("kernel32", "user32", "wtsapi32", "powrprof"))
    k32.GetTickCount.restype = ctypes.c_uint32
    wts.WTSQuerySessionInformationW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int,
                                                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32)]
    wts.WTSFreeMemory.argtypes, wts.WTSFreeMemory.restype = [ctypes.c_void_p], None
    power.CallNtPowerInformation.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                             ctypes.c_uint32]
    return k32, u32, wts, power


def _session_active(wts) -> bool:  # noqa: ANN001
    buf, size = ctypes.c_void_p(), ctypes.c_uint32()
    current_session, connect_state, active = 0xFFFFFFFF, 8, 0
    if not wts.WTSQuerySessionInformationW(None, current_session, connect_state, ctypes.byref(buf), ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.cast(buf, ctypes.POINTER(ctypes.c_int))[0] == active
    finally:
        wts.WTSFreeMemory(buf)


def _windows_state() -> WinState:
    k32, u32, wts, power = _win_api()
    last = (ctypes.c_uint32 * 2)(8, 0)  # LASTINPUTINFO：結構大小、最後一次輸入時的 GetTickCount
    if not u32.GetLastInputInfo(ctypes.byref(last)):
        raise ctypes.WinError(ctypes.get_last_error())
    since = (k32.GetTickCount() - last[1]) & 0xFFFFFFFF  # 計數器每 49.7 天歸零一次
    if since > 0x7FFFFFFF:  # 讀取計數器之前剛好又有輸入
        since = 0
    state, execution_state, display = ctypes.c_uint32(), 16, 0x2  # ES_DISPLAY_REQUIRED
    if status := power.CallNtPowerInformation(execution_state, None, 0, ctypes.byref(state), 4):
        raise OSError(f"CallNtPowerInformation: {status & 0xFFFFFFFF:#x}")
    battery = (ctypes.c_uint8 * 12)()  # SYSTEM_POWER_STATUS：第一個 byte 是 0 代表沒有接電源
    if not k32.GetSystemPowerStatus(ctypes.byref(battery)):
        raise ctypes.WinError(ctypes.get_last_error())
    return WinState(_session_active(wts), since, bool(state.value & display), battery[0] == 0)


def _windows_idle(read: Callable[[], WinState]) -> bool | None:
    st = read()
    if not st.session_active:
        return None
    if st.on_battery or st.since_input_ms < IDLE_MS:
        return False
    if st.display_required:
        return None if st.since_input_ms >= DISPLAY_HELD_MS else False
    return True


def detect(run: Run = _run, platform: str = sys.platform, power: Path = _POWER,
           windows: Callable[[], WinState] = _windows_state) -> bool | None:
    if platform == "win32":
        try:
            return _windows_idle(windows)
        except OSError:
            log.debug("無法取得 Windows 的閒置狀態", exc_info=True)
            return None
    if not platform.startswith("linux"):
        return None
    try:
        idle = _logind_idle(run)
    except (OSError, subprocess.SubprocessError, IndexError):  # 沒有 systemd-logind，例如容器
        return None
    return False if idle and on_battery(power) else idle


class Activity:
    """記住判斷結果 CHECK_SECONDS 秒，讀檔時才能頻繁詢問。多個執行緒同時過期時最多各問一次。"""

    def __init__(self, probe: Callable[[], bool | None] = detect, clock: Callable[[], float] = time.monotonic) -> None:
        self._probe, self._clock = probe, clock
        self._at: float | None = None
        self._idle: bool | None = None

    def idle(self) -> bool | None:
        now = self._clock()
        if self._at is None or now - self._at >= CHECK_SECONDS:
            self._at = now  # 先更新時間：其他執行緒沿用上一次的結果，不一起等
            try:
                self._idle = self._probe()
            except Exception:  # noqa: BLE001 — 判斷失敗不能讓掃描停下來
                log.exception("判斷電腦是否閒置失敗")
                self._idle = None
        return self._idle
