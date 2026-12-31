"""這台電腦現在有沒有人在用（D63）：決定能不能全速讀檔案內容。

回傳 True（閒置）、False（有人在用，或正在使用電池）、None（無法判斷）。無法判斷時呼叫端要當成可能有人在用。
目前只有 Linux 桌面能判斷：systemd-logind 的 IdleHint，由桌面環境在沒有鍵盤滑鼠輸入一段時間後設定（GNOME 預設 5 分鐘；
播放影片時桌面環境通常不會設定）。沒有桌面的主機、容器、Windows 與 macOS 都是 None。只讀狀態，不改變任何設定。
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger("fileatlas.activity")

CHECK_SECONDS = 15  # 多久重新判斷一次；有人回來之後最慢這麼久就會降速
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


def detect(run: Run = _run, platform: str = sys.platform, power: Path = _POWER) -> bool | None:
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
