"""背景常駐（D36）：讓 `fileatlas serve` 在使用者登入後自動啟動。

- Windows：工作排程器，觸發條件為目前使用者登入；以目前使用者身分、一般權限執行，不需要系統管理員。
- Linux：systemd 使用者服務（`systemctl --user`）。
- macOS：launchd LaunchAgent（`~/Library/LaunchAgents`，登入時由 launchd 載入）。

這裡只產生設定內容與要執行的指令；實際執行由 `run` 參數注入，測試可以換成假的。
"""

from __future__ import annotations

import io
import os
import re
import secrets
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from xml.sax.saxutils import escape

from fileatlas.config import data_dir
from fileatlas.i18n import Message

TASK_NAME = "FileAtlas"
UNIT_NAME = "fileatlas.service"
AGENT_LABEL = "com.github.hodzadkiel.fileatlas"
LOG_NAME = "fileatlas.log"
LOG_MAX_BYTES = 10 * 1024 * 1024

# -P：不從目前資料夾匯入。少了它，在別人能寫入的資料夾裡啟動時，會執行那裡同名的 fileatlas 或其他套件
RUN_MODULE = ("-P", "-m", "fileatlas")

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]


class ServiceError(Exception):
    pass


def system_tool(name: str) -> str:
    """Windows 內建工具的完整路徑。只給名稱的話，Windows 會先找目前資料夾，那裡可能有別人放的同名程式。"""
    import ctypes

    buf = ctypes.create_unicode_buffer(260)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf)):
        raise ctypes.WinError()
    folder = Path(buf.value)
    return str((folder / "WindowsPowerShell" / "v1.0" if name == "powershell" else folder) / f"{name}.exe")


def _run(cmd: Sequence[str]) -> subprocess.CompletedProcess:
    if sys.platform == "win32":
        cmd = [cmd[0] if Path(cmd[0]).is_absolute() else system_tool(cmd[0]), *cmd[1:]]
    # 設定 App 沒有主控台：不加這個旗標，Windows 會為 powershell、schtasks 另開一個黑窗
    # 系統工具用 OEM 字碼頁輸出（繁中為 cp950）；打包版是 UTF-8 模式，不指定會解碼失敗而看不到錯誤原因
    flags = ({"creationflags": subprocess.CREATE_NO_WINDOW, "encoding": "oem", "errors": "replace"}
             if sys.platform == "win32" else {})
    return subprocess.run(list(cmd), capture_output=True, text=True, check=False, **flags)  # 參數固定、不經 shell


@dataclass(frozen=True)
class Command:
    """常駐時要執行的程式與參數。"""

    program: str
    args: tuple[str, ...]

    def argv(self) -> list[str]:
        return [self.program, *self.args]


def serve_command(config: Path, serve_args: Sequence[str] = ()) -> Command:
    return background_command(config, "serve", *serve_args)


def background_command(config: Path, *command: str) -> Command:
    """不開主控台視窗、在背景執行 fileatlas 的一個指令。打包版：Windows 用同資料夾的無視窗版 fileatlasw.exe；其他情況用目前的 Python 執行 `-P -m fileatlas`
    （Windows 換成 pythonw.exe，登入時才不會跳出主控台視窗）。"""
    args = ("--config", str(config), *command)
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        w = exe.with_name("fileatlasw.exe")
        return Command(str(w if sys.platform == "win32" and w.is_file() else exe), args)
    if sys.platform == "win32":
        w = exe.with_name("pythonw.exe")
        base = Path(sys.base_prefix) / "pythonw.exe"
        if _is_console_exe(w) and base.is_file() and not _is_console_exe(base):
            # uv 建立的虛擬環境，pythonw.exe 其實是有主控台的程式：改用原本的 pythonw.exe，再載入虛擬環境的套件
            packages = str(Path(sys.prefix) / "Lib" / "site-packages")
            code = (f"import runpy, site; site.addsitedir({packages!r}); "
                    "runpy.run_module('fileatlas', run_name='__main__', alter_sys=True)")
            return Command(str(base), ("-P", "-c", code, *args))
        exe = w if w.is_file() else exe
    return Command(str(exe), (*RUN_MODULE, *args))


def icon_command(config: Path) -> Command | None:
    """登入時只放系統匣圖示、不開視窗的指令（D56）；只有 Windows，沒有安裝 app extra 時為 None。"""
    from importlib.util import find_spec

    if sys.platform != "win32" or not (find_spec("webview") and find_spec("pystray")):
        return None
    return background_command(config, "app", "--background")


def _is_console_exe(path: Path) -> bool:
    """Windows 執行檔是不是主控台程式（執行時會開啟黑色視窗）；讀不出來時當成不是。"""
    try:
        with path.open("rb") as f:
            head = f.read(4096)
        pe = int.from_bytes(head[60:64], "little")
        return head[pe:pe + 4] == b"PE\0\0" and int.from_bytes(head[pe + 92:pe + 94], "little") == 3
    except OSError:
        return False


def console_command(*args: str) -> Command:
    """以標準輸出入通訊的子程序用的指令。要用有主控台的執行檔：無視窗版的 stdin／stdout 不能通訊。"""
    exe = Path(sys.executable)
    frozen = getattr(sys, "frozen", False)
    if sys.platform == "win32":
        console = exe.with_name("fileatlas.exe") if frozen else _venv_python() or exe.with_name("python.exe")
        exe = console if console.is_file() else exe
    return Command(str(exe), args if frozen else (*RUN_MODULE, *args))


def _venv_python() -> Path | None:
    """background_command 改用原本的 pythonw.exe 執行時，sys.executable 不在虛擬環境裡，那裡沒有安裝 fileatlas；
    由載入的套件位置找回虛擬環境的 python.exe。"""
    for p in map(Path, sys.path):
        venv = p.parent.parent
        if p.name == "site-packages" and (venv / "pyvenv.cfg").is_file():
            return venv / "Scripts" / "python.exe"
    return None


def mcp_command() -> Command:
    """agent 啟動 stdio MCP 用的指令。"""
    return console_command("mcp")


def shared_program_warning() -> Message | None:
    """這份 FileAtlas 的程式能被這台電腦的其他帳號改寫時，要給使用者看的警告（只檢查 Windows）。
    只警告、不拒絕：升級、改埠時都會重新安裝常駐，拒絕會讓原本能用的服務停掉。"""
    from fileatlas.platform.acl import replaceable_by_others

    exe = Path(sys.executable)
    package = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    folder = replaceable_by_others([exe.parent, exe, package])
    if folder is None:
        return None
    local = os.environ.get("LOCALAPPDATA")
    advised = Path(local) / "Programs" if local else None
    # 已經在建議的位置底下，或連建議的位置都能被換掉：再搬也沒有用，要改的是那個資料夾的權限
    if advised and (exe.is_relative_to(advised) or advised.is_relative_to(folder)):
        return Message("server.shared_parent", path=folder)
    return Message("server.shared_program", path=folder)


# ---- Windows：工作排程器 --------------------------------------------------------


def windows_task_xml(cmd: Command, user: str, what: str = "啟動 fileatlas serve", priority: int = 7) -> str:
    """登入時啟動、不限執行時間、不因改用電池而停止、失敗時每分鐘重試（最多 3 次）。priority 7 是排程工作的預設（低於一般程式）。"""
    args = subprocess.list2cmdline(cmd.args)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>FileAtlas：登入時{what}（由 fileatlas service install 建立）</Description>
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
    <Priority>{priority}</Priority>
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
        raise ServiceError(Message("server.no_username"))
    return f"{domain}\\{user}" if domain else user


def _check(res: subprocess.CompletedProcess, what: Message) -> None:
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        raise ServiceError(Message("server.service_step_failed", step=what, code=res.returncode, detail=detail))


def _icon_task() -> str:
    """登入時在系統匣放圖示的排程工作（D56）。和服務分開，結束圖示或重新啟動服務才不會互相影響；
    由 TASK_NAME 組成，測試換掉名稱時才不會動到使用者真正的工作。"""
    return f"{TASK_NAME} Icon"


def _spare_name(base: str) -> str:
    return f"{base} ({secrets.token_hex(4)})"


def _find_task(base: str, run: Runner) -> tuple[str | None, str]:
    """目前使用者的工作：（狀態, 名稱）；沒有時狀態為 None，名稱是可以用來建立的。

    工作排程器的根資料夾由這台電腦的所有帳號共用，所以同名的工作不一定是自己的，只認以目前使用者身分執行的。
    名稱被別人用掉時改用後面加上代號的（deploy/inno/fileatlas.iss 的 IsTaskName 也認得）；沒有衝突就維持原名，
    既有的安裝不必移轉。"""
    # 直接用 COM：Get-ScheduledTask 要先載入模組，慢約三倍，設定 App 的「服務」頁會等它
    res = run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "$s = New-Object -ComObject Schedule.Service; $s.Connect(); "
               "$me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value; $taken = $false; "
               "foreach ($t in $s.GetFolder('\\').GetTasks(1)) { "
               f"if ($t.Name -notmatch '^{re.escape(base)}( \\([0-9a-f]{{8}}\\))?$') {{ continue }}; "
               # 用 XML 裡的 SID：Principal.UserId 只有帳號名稱，不同網域可能同名
               "if (([xml]$t.Xml).Task.Principals.Principal.UserId -eq $me) { [int]$t.State; $t.Name; exit }; "
               f"if ($t.Name -eq '{base}') {{ $taken = $true }} }}; "
               "if ($taken) { 'taken' }"])
    lines = (res.stdout or "").split("\n")
    state, name = lines[0].strip(), (lines[1].strip() if len(lines) > 1 else "")
    if state == "taken":
        return None, _spare_name(base)
    return _TASK_STATES.get(state, state) or None, name or base


def _windows_create(base: str, xml_text: str, workdir: Path, run: Runner) -> str:
    """建立或覆蓋目前使用者的工作；回傳實際的名稱。"""
    state, name = _find_task(base, run)
    xml = workdir / "fileatlas-task.xml"
    xml.write_text(xml_text, encoding="utf-16")
    try:
        res = run(["schtasks", "/Create", "/TN", name, "/XML", str(xml), "/F"])
        if res.returncode != 0 and state is None and name == base:
            # 別人的工作通常讀不到，看起來像沒有這個名稱，建立時才會被拒絕
            name = _spare_name(base)
            res = run(["schtasks", "/Create", "/TN", name, "/XML", str(xml), "/F"])
        _check(res, Message("server.service_step.task_create"))
    finally:
        xml.unlink(missing_ok=True)
    return name


def windows_install(cmd: Command, workdir: Path, start: bool, run: Runner = _run, icon: Command | None = None) -> str:
    """回傳服務的工作名稱。"""
    name = _windows_create(TASK_NAME, windows_task_xml(cmd, _windows_user()), workdir, run)
    if start:
        _check(run(["schtasks", "/Run", "/TN", name]), Message("server.service_step.task_start"))
    if icon is not None:
        windows_install_icon(icon, workdir, start, run)
    return name


def windows_install_icon(icon: Command, workdir: Path, start: bool, run: Runner = _run) -> None:
    """系統匣圖示的排程工作（D56）。設定 App 已經開著時，start 啟動的那一個會自己結束，不會有兩個圖示。"""
    name = _windows_create(_icon_task(), windows_task_xml(icon, _windows_user(), "在系統匣放圖示", 5), workdir, run)
    if start:
        _check(run(["schtasks", "/Run", "/TN", name]), Message("server.service_step.task_start"))


def windows_uninstall(run: Runner = _run) -> bool:
    """回傳是否有移除服務；本來就沒有安裝時回傳 False。"""
    # 服務的工作可能已經被使用者刪掉：圖示的仍要移除，否則每次登入都會執行原本位置的程式
    icon, name = _find_task(_icon_task(), run)
    if icon:  # 只刪除、不結束：使用者可能正從這個圖示開著設定視窗操作
        _check(run(["schtasks", "/Delete", "/TN", name, "/F"]), Message("server.service_step.task_delete"))
    state, name = _find_task(TASK_NAME, run)
    if not state:
        return False
    run(["schtasks", "/End", "/TN", name])  # 沒在執行時會失敗，不影響移除
    _check(run(["schtasks", "/Delete", "/TN", name, "/F"]), Message("server.service_step.task_delete"))
    return True


_TASK_STATES = {"0": "Unknown", "1": "Disabled", "2": "Queued", "3": "Ready", "4": "Running"}  # TASK_STATE


def windows_state(run: Runner = _run) -> str | None:
    """排程工作的狀態（Ready／Running／Disabled 等，不受系統語言影響）；沒有安裝時回傳 None。"""
    return _find_task(TASK_NAME, run)[0]


# ---- Linux：systemd 使用者服務 -------------------------------------------------


def systemd_unit(cmd: Command) -> str:
    import shlex

    # Nice：掃描在背景進行，CPU 先讓給使用者正在用的程式（D63）
    return f"""[Unit]
Description=FileAtlas（fileatlas serve，由 fileatlas service install 建立）
After=network-online.target

[Service]
ExecStart={shlex.join(cmd.argv())}
Restart=on-failure
RestartSec=10
Nice=10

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
    _check(run(["systemctl", "--user", "daemon-reload"]), Message("server.service_step.systemd_reload"))
    _check(run(["systemctl", "--user", "enable", *(["--now"] if start else []), UNIT_NAME]), Message("server.service_step.unit_enable"))
    return path


def systemd_uninstall(run: Runner = _run) -> bool:
    path = systemd_unit_path()
    if not path.exists():
        return False
    run(["systemctl", "--user", "disable", "--now", UNIT_NAME])  # 已停用時會失敗，不影響移除
    path.unlink()
    _check(run(["systemctl", "--user", "daemon-reload"]), Message("server.service_step.systemd_reload"))
    return True


def systemd_state(run: Runner = _run) -> str | None:
    """active／inactive／failed 等；沒有安裝時回傳 None。"""
    if not systemd_unit_path().exists():
        return None
    return (run(["systemctl", "--user", "is-active", UNIT_NAME]).stdout or "").strip() or "unknown"


# ---- macOS：launchd LaunchAgent ------------------------------------------------


def launchd_plist(cmd: Command, log: Path) -> bytes:
    """登入時啟動（RunAtLoad）；非正常結束時重啟，間隔至少 10 秒。launchd 的行程沒有主控台，
    輸出直接寫到日誌檔（啟動後由 redirect_output_if_detached 接手，才會限制大小）。"""
    import plistlib

    return plistlib.dumps({
        "Label": AGENT_LABEL,
        "ProgramArguments": cmd.argv(),
        "WorkingDirectory": str(Path(cmd.program).parent),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 10,
        "ProcessType": "Background",
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    })


def launchd_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{AGENT_LABEL}.plist"


def _gui_domain() -> str:
    return f"gui/{os.getuid()}"


def _launchd_loaded(run: Runner) -> bool:
    return run(["launchctl", "print", f"{_gui_domain()}/{AGENT_LABEL}"]).returncode == 0


def launchd_install(cmd: Command, start: bool, run: Runner = _run) -> Path:
    """寫入 plist；start 時立即載入（RunAtLoad 會順便啟動），否則等下次登入才由 launchd 載入。
    已經載入時先卸載，新設定才會生效。"""
    path = launchd_plist_path()
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)  # launchd 不會建立日誌的上層資料夾
    path.parent.mkdir(parents=True, exist_ok=True)
    if _launchd_loaded(run):
        _check(run(["launchctl", "bootout", f"{_gui_domain()}/{AGENT_LABEL}"]), Message("server.service_step.agent_unload_old"))
    path.write_bytes(launchd_plist(cmd, log))
    if start:
        _check(run(["launchctl", "bootstrap", _gui_domain(), str(path)]), Message("server.service_step.agent_load"))
    return path


def launchd_uninstall(run: Runner = _run) -> bool:
    path = launchd_plist_path()
    loaded = _launchd_loaded(run)
    if not path.exists() and not loaded:
        return False
    if loaded:
        _check(run(["launchctl", "bootout", f"{_gui_domain()}/{AGENT_LABEL}"]), Message("server.service_step.agent_unload"))
    path.unlink(missing_ok=True)
    return True


def launchd_state(run: Runner = _run) -> str | None:
    """running／waiting 等（`launchctl print` 的 state）；有 plist 但還沒載入時為 not loaded；
    沒有安裝時回傳 None。"""
    if not launchd_plist_path().exists():
        return None
    res = run(["launchctl", "print", f"{_gui_domain()}/{AGENT_LABEL}"])
    if res.returncode != 0:
        return "not loaded"
    for line in (res.stdout or "").splitlines():
        key, _, value = line.strip().partition(" = ")
        if key == "state":
            return value.strip()
    return "unknown"


# ---- 無主控台時的輸出 ------------------------------------------------------------


def log_path() -> Path:
    return data_dir() / "logs" / LOG_NAME


class _CappedLog(io.FileIO):
    """超過 LOG_MAX_BYTES 就把內容複製到 .1 再清空：常駐服務可能好幾個月不重開，只在啟動時檢查擋不住寫滿磁碟。
    不改名：服務、系統匣與設定視窗同時開著同一個檔，Windows 不能改名其他行程開著的檔案。"""

    def __init__(self, path: Path) -> None:
        super().__init__(path, "a")
        self._path = path
        self.trim()

    def trim(self) -> bool:
        """回傳還能不能寫入。"""
        try:
            if os.fstat(self.fileno()).st_size > LOG_MAX_BYTES:
                try:
                    shutil.copyfile(self._path, self._path.with_suffix(".log.1"))
                except OSError:
                    pass  # 留不下舊的內容也要清空，大小才不會超過
                self.truncate(0)
        except OSError:
            return False
        return True

    def write(self, data) -> int:  # noqa: ANN001
        return super().write(data) if self.trim() else len(data)


def _open_log(path: Path) -> io.TextIOBase:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = _CappedLog(path)
    except OSError:  # 沒有日誌也要能啟動，不能讓服務跟著停擺
        return open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    return io.TextIOWrapper(io.BufferedWriter(raw), encoding="utf-8", line_buffering=True)


def _is_file(stream, path: Path) -> bool:  # noqa: ANN001
    try:
        return os.path.samestat(os.fstat(stream.fileno()), path.stat())
    except (OSError, ValueError, AttributeError):
        return False


def redirect_output_if_detached() -> Path | None:
    """fileatlasw.exe 與 pythonw.exe 沒有主控台，sys.stderr 是 None，日誌會寫不出去：改寫到資料目錄的
    logs/fileatlas.log，並限制大小。macOS 的 launchd 直接把輸出接到同一個檔案，也要換成會限制大小的。
    有主控台、或輸出導向別處時不做任何事。"""
    path = log_path()
    replace = [n for n in ("stdout", "stderr") if getattr(sys, n) is None or _is_file(getattr(sys, n), path)]
    if not replace:
        return None
    f = _open_log(path)
    for name in replace:
        setattr(sys, name, f)
    return path
