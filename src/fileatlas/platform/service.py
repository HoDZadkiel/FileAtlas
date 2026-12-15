"""背景常駐（D36）：讓 `fileatlas serve` 在使用者登入後自動啟動。

- Windows：工作排程器，觸發條件為目前使用者登入；以目前使用者身分、一般權限執行，不需要系統管理員。
- Linux：systemd 使用者服務（`systemctl --user`）。
- macOS（launchd）留到 M14。

這裡只產生設定內容與要執行的指令；實際執行由 `run` 參數注入，測試可以換成假的。
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from xml.sax.saxutils import escape

from fileatlas.config import data_dir

TASK_NAME = "FileAtlas"
UNIT_NAME = "fileatlas.service"
LOG_NAME = "fileatlas.log"
LOG_MAX_BYTES = 10 * 1024 * 1024

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]


class ServiceError(Exception):
    pass


def _run(cmd: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, text=True, check=False)  # 參數固定、不經 shell


@dataclass(frozen=True)
class Command:
    """常駐時要執行的程式與參數。"""

    program: str
    args: tuple[str, ...]

    def argv(self) -> list[str]:
        return [self.program, *self.args]


def serve_command(config: Path, serve_args: Sequence[str] = ()) -> Command:
    """打包版：Windows 用同資料夾的無視窗版 fileatlasw.exe；其他情況用目前的 Python 執行 `-m fileatlas`
    （Windows 換成 pythonw.exe，登入時才不會跳出主控台視窗）。"""
    args = ("--config", str(config), "serve", *serve_args)
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        w = exe.with_name("fileatlasw.exe")
        return Command(str(w if sys.platform == "win32" and w.is_file() else exe), args)
    if sys.platform == "win32":
        w = exe.with_name("pythonw.exe")
        exe = w if w.is_file() else exe
    return Command(str(exe), ("-m", "fileatlas", *args))


# ---- Windows：工作排程器 --------------------------------------------------------


def windows_task_xml(cmd: Command, user: str) -> str:
    """登入時啟動、不限執行時間、不因改用電池而停止、失敗時每分鐘重試（最多 3 次）。"""
    args = subprocess.list2cmdline(cmd.args)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>FileAtlas：登入時啟動 fileatlas serve（由 fileatlas service install 建立）</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user)}</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(cmd.program)}</Command>
      <Arguments>{escape(args)}</Arguments>
      <WorkingDirectory>{escape(str(PureWindowsPath(cmd.program).parent))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _windows_user() -> str:
    domain, user = os.environ.get("USERDOMAIN"), os.environ.get("USERNAME")
    if not user:
        raise ServiceError("取不到目前的使用者名稱（USERNAME）")
    return f"{domain}\\{user}" if domain else user


def _check(res: subprocess.CompletedProcess, what: str) -> None:
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        raise ServiceError(f"{what}失敗（exit {res.returncode}）：{detail}")


def windows_install(cmd: Command, workdir: Path, start: bool, run: Runner = _run) -> None:
    xml = workdir / "fileatlas-task.xml"
    xml.write_text(windows_task_xml(cmd, _windows_user()), encoding="utf-16")
    try:
        _check(run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(xml), "/F"]), "建立排程工作")
    finally:
        xml.unlink(missing_ok=True)
    if start:
        _check(run(["schtasks", "/Run", "/TN", TASK_NAME]), "啟動排程工作")


def windows_uninstall(run: Runner = _run) -> bool:
    """回傳是否有移除；本來就沒有安裝時回傳 False。"""
    if not windows_state(run):
        return False
    run(["schtasks", "/End", "/TN", TASK_NAME])  # 沒在執行時會失敗，不影響移除
    _check(run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]), "刪除排程工作")
    return True


def windows_state(run: Runner = _run) -> str | None:
    """排程工作的狀態（Ready／Running／Disabled 等，不受系統語言影響）；沒有安裝時回傳 None。"""
    res = run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
               f"(Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue).State"])
    state = (res.stdout or "").strip()
    return state or None


# ---- Linux：systemd 使用者服務 -------------------------------------------------


def systemd_unit(cmd: Command) -> str:
    import shlex

    return f"""[Unit]
Description=FileAtlas（fileatlas serve，由 fileatlas service install 建立）
After=network-online.target

[Service]
ExecStart={shlex.join(cmd.argv())}
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
"""


def systemd_unit_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user" / UNIT_NAME


def systemd_install(cmd: Command, start: bool, run: Runner = _run) -> Path:
    path = systemd_unit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(systemd_unit(cmd), encoding="utf-8")
    _check(run(["systemctl", "--user", "daemon-reload"]), "重新載入 systemd")
    _check(run(["systemctl", "--user", "enable", *(["--now"] if start else []), UNIT_NAME]), "啟用服務")
    return path


def systemd_uninstall(run: Runner = _run) -> bool:
    path = systemd_unit_path()
    if not path.exists():
        return False
    run(["systemctl", "--user", "disable", "--now", UNIT_NAME])  # 已停用時會失敗，不影響移除
    path.unlink()
    _check(run(["systemctl", "--user", "daemon-reload"]), "重新載入 systemd")
    return True


def systemd_state(run: Runner = _run) -> str | None:
    """active／inactive／failed 等；沒有安裝時回傳 None。"""
    if not systemd_unit_path().exists():
        return None
    return (run(["systemctl", "--user", "is-active", UNIT_NAME]).stdout or "").strip() or "unknown"


# ---- 無主控台時的輸出 ------------------------------------------------------------


def log_path() -> Path:
    return data_dir() / "logs" / LOG_NAME


def redirect_output_if_detached() -> Path | None:
    """fileatlasw.exe 與 pythonw.exe 沒有主控台，sys.stderr 是 None，日誌會寫不出去：改寫到資料目錄的
    logs/fileatlas.log（超過 10 MB 時把舊的改名為 .1）。有主控台時不做任何事。"""
    if sys.stderr is not None and sys.stdout is not None:
        return None
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
        path.replace(path.with_suffix(".log.1"))
    f = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 — 整個行程期間都要用
    sys.stdout = sys.stdout or f
    sys.stderr = sys.stderr or f
    return path
