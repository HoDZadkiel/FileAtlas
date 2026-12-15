"""本機設定 App（M15b，D43）的服務控制：常駐交給系統服務（M13／M14 的 service），臨時由 App 啟動子行程。

兩種模式互斥：同一個資料庫只能有一個 worker（租約），所以常駐服務在執行時不能再開臨時行程，反之亦然。
是否有服務在跑以 `/healthz` 判斷（資料庫租約不夠：只開 api 的行程沒有租約）。
"""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fileatlas.platform import service


class ControlError(Exception):
    """無法執行的控制操作；訊息直接顯示給使用者。"""


def service_platform() -> str | None:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    return None


def probe(port: int, timeout: float = 1.0) -> str | None:
    """本機這個埠上的 FileAtlas 版本；沒有回應或不是 FileAtlas 時為 None。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=timeout) as r:  # noqa: S310 — 固定本機網址
            data = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return data.get("version") if isinstance(data, dict) and data.get("status") == "ok" else None


@dataclass
class Status:
    platform: str | None
    resident: str | None  # 系統服務的狀態文字；None＝沒有安裝
    ephemeral_pid: int | None  # 這個 App 啟動、仍在執行的臨時行程
    port: int
    responding: str | None  # 埠上回應的版本

    def as_dict(self) -> dict:
        return {"platform": self.platform, "resident": self.resident, "resident_installed": self.resident is not None,
                "ephemeral_running": self.ephemeral_pid is not None, "ephemeral_pid": self.ephemeral_pid,
                "port": self.port, "responding": self.responding is not None, "version": self.responding}


class Controller:
    """服務控制。runner／popen／prober 可替換，測試不必真的安裝服務或啟動行程。"""

    def __init__(self, config: Path, port: int = 8765, run: service.Runner | None = None,
                 popen: Callable[..., subprocess.Popen] = subprocess.Popen,
                 prober: Callable[[int], str | None] = probe) -> None:
        self.config, self.port = config, port
        self._run = run
        self._popen, self._probe = popen, prober
        self._child: subprocess.Popen | None = None

    def _kw(self) -> dict:
        return {} if self._run is None else {"run": self._run}

    def _command(self, run_mode: str) -> service.Command:
        return service.serve_command(self.config, ["--port", str(self.port), "--run-mode", run_mode])

    def child_pid(self) -> int | None:
        if self._child is not None and self._child.poll() is None:
            return self._child.pid
        return None

    def resident_state(self) -> str | None:
        plat = service_platform()
        if plat is None:
            return None
        state = {"windows": service.windows_state, "macos": service.launchd_state,
                 "linux": service.systemd_state}[plat]
        try:
            return state(**self._kw())
        except service.ServiceError:
            return None

    def status(self) -> Status:
        return Status(service_platform(), self.resident_state(), self.child_pid(), self.port, self._probe(self.port))

    def enable_resident(self) -> None:
        """註冊成登入時自動啟動的系統服務並立即啟動（以目前使用者身分）。"""
        plat = service_platform()
        if plat is None:
            raise ControlError(f"這個平台不支援背景常駐：{sys.platform}")
        if self.child_pid() is not None:
            raise ControlError("臨時服務正在執行；請先停止它，再改為常駐")
        if not self.config.is_file():
            raise ControlError(f"找不到設定檔：{self.config}")
        cmd = self._command("resident")
        try:
            if plat == "windows":
                import tempfile

                with tempfile.TemporaryDirectory() as tmp:
                    service.windows_install(cmd, Path(tmp), True, **self._kw())
            elif plat == "macos":
                service.launchd_install(cmd, True, **self._kw())
            else:
                service.systemd_install(cmd, True, **self._kw())
        except service.ServiceError as exc:
            raise ControlError(str(exc)) from exc

    def disable_resident(self) -> bool:
        """停止並移除系統服務；回傳原本是否有安裝。"""
        plat = service_platform()
        if plat is None:
            return False
        uninstall = {"windows": service.windows_uninstall, "macos": service.launchd_uninstall,
                     "linux": service.systemd_uninstall}[plat]
        try:
            return uninstall(**self._kw())
        except service.ServiceError as exc:
            raise ControlError(str(exc)) from exc

    def start_ephemeral(self) -> int:
        """啟動臨時服務（閒置 ephemeral_idle_minutes 後自行結束）；回傳 pid。"""
        if self.child_pid() is not None:
            return self._child.pid  # type: ignore[union-attr]
        if self.resident_state() is not None:
            raise ControlError("已安裝背景常駐；臨時模式與常駐不能同時使用，請先停用常駐")
        if self._probe(self.port) is not None:
            raise ControlError(f"埠 {self.port} 上已經有 FileAtlas 在執行")
        if not self.config.is_file():
            raise ControlError(f"找不到設定檔：{self.config}")
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        self._child = self._popen(self._command("ephemeral").argv(), stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
        return self._child.pid

    def stop_ephemeral(self) -> bool:
        """停止這個 App 啟動的臨時服務；回傳原本是否在執行。"""
        if self.child_pid() is None:
            return False
        self._child.terminate()  # type: ignore[union-attr]
        try:
            self._child.wait(timeout=10)  # type: ignore[union-attr]
        except subprocess.TimeoutExpired:
            self._child.kill()  # type: ignore[union-attr]
        return True
