"""背景常駐（D36）：產生的排程工作／LaunchAgent／systemd 設定與呼叫順序。真正註冊到作業系統的測試在
src/tests/integration/test_service_register.py（marker service，只在 CI 執行）。"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fileatlas.cli import app
from fileatlas.platform import service

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class FakeRun:
    """記下呼叫的指令；依指令開頭決定回傳。"""

    def __init__(self, fail: str | None = None, stdout: dict[str, str] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.fail, self.stdout = fail, stdout or {}

    def __call__(self, cmd):  # noqa: ANN001, ANN204
        cmd = list(cmd)
        self.calls.append(cmd)
        key = " ".join(cmd[:2])
        code = 1 if self.fail and key.startswith(self.fail) else 0
        return subprocess.CompletedProcess(cmd, code, self.stdout.get(cmd[0], ""), "拒絕存取" if code else "")


def _cmd(program: str = r"C:\Apps\File Atlas\fileatlasw.exe") -> service.Command:
    return service.Command(program, ("--config", r"C:\Apps\File Atlas\fileatlas.yaml", "serve", "--port", "8765"))


# ---- 要執行什麼 -----------------------------------------------------------------


def test_packaged_windows_build_runs_the_windowless_exe(tmp_path, monkeypatch):
    # 主控台版 fileatlas.exe 會在登入時跳出黑色視窗，關掉就停止服務；排程要用同資料夾的 fileatlasw.exe
    (tmp_path / "fileatlas.exe").touch()
    (tmp_path / "fileatlasw.exe").touch()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "fileatlas.exe"))
    monkeypatch.setattr(sys, "platform", "win32")
    cmd = service.serve_command(tmp_path / "fileatlas.yaml", ["--port", "9000"])
    assert cmd.program == str(tmp_path / "fileatlasw.exe")
    assert cmd.args == ("--config", str(tmp_path / "fileatlas.yaml"), "serve", "--port", "9000")


def test_installed_package_runs_through_pythonw_on_windows(tmp_path, monkeypatch):
    (tmp_path / "python.exe").touch()
    (tmp_path / "pythonw.exe").touch()
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
    monkeypatch.setattr(sys, "platform", "win32")
    cmd = service.serve_command(tmp_path / "c.yaml")
    assert cmd.program == str(tmp_path / "pythonw.exe")
    assert cmd.args[:3] == ("-P", "-m", "fileatlas")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 的執行檔格式")
def test_the_service_never_starts_through_a_console_program(tmp_path):
    """uv 虛擬環境的 pythonw.exe 有主控台：只看檔名會在登入時跳出黑色視窗，關掉視窗服務就停了。"""
    system = Path(os.environ["SystemRoot"]) / "System32"
    assert service._is_console_exe(system / "cmd.exe") and not service._is_console_exe(system / "notepad.exe")
    cmd = service.serve_command(tmp_path / "c.yaml")
    assert not service._is_console_exe(Path(cmd.program))
    # 換了直譯器仍要載入得到同一份 FileAtlas
    r = subprocess.run([*cmd.argv()[:-3], "--help"], capture_output=True, text=True, encoding="utf-8", timeout=60,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0 and "serve" in r.stdout


def test_linux_uses_the_current_interpreter(tmp_path, monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", "/home/u/.venv/bin/python")
    monkeypatch.setattr(sys, "platform", "linux")
    cmd = service.serve_command(tmp_path / "c.yaml")
    assert Path(cmd.program) == Path("/home/u/.venv/bin/python")  # 在 Windows 上跑這個測試時分隔符號會不同
    assert cmd.args[:3] == ("-P", "-m", "fileatlas")


# ---- Windows 工作排程器 -----------------------------------------------------------


def test_task_starts_at_logon_of_this_user_without_admin_and_never_times_out():
    root = ET.fromstring(service.windows_task_xml(_cmd(), r"PC\alice").replace('encoding="UTF-16"', ""))
    assert root.find("t:Triggers/t:LogonTrigger/t:UserId", NS).text == r"PC\alice"
    assert root.find("t:Principals/t:Principal/t:RunLevel", NS).text == "LeastPrivilege"
    assert root.find("t:Principals/t:Principal/t:LogonType", NS).text == "InteractiveToken"
    # 預設 72 小時後強制結束、改用電池時停止：常駐服務都不能有
    assert root.find("t:Settings/t:ExecutionTimeLimit", NS).text == "PT0S"
    assert root.find("t:Settings/t:StopIfGoingOnBatteries", NS).text == "false"


def test_task_quotes_paths_with_spaces_and_escapes_xml():
    cmd = service.Command(r"C:\A & B\fileatlasw.exe", ("--config", r"C:\A & B\c.yaml", "serve"))
    root = ET.fromstring(service.windows_task_xml(cmd, "u").replace('encoding="UTF-16"', ""))
    assert root.find("t:Actions/t:Exec/t:Command", NS).text == r"C:\A & B\fileatlasw.exe"
    assert root.find("t:Actions/t:Exec/t:Arguments", NS).text == r'--config "C:\A & B\c.yaml" serve'
    assert root.find("t:Actions/t:Exec/t:WorkingDirectory", NS).text == r"C:\A & B"


def test_windows_install_registers_from_a_utf16_xml_and_cleans_it_up(tmp_path, monkeypatch):
    monkeypatch.setenv("USERDOMAIN", "PC")
    monkeypatch.setenv("USERNAME", "alice")
    run = FakeRun()
    seen = {}

    def spy(cmd):  # noqa: ANN001, ANN202
        if cmd[1] == "/Create":
            seen["xml"] = Path(cmd[cmd.index("/XML") + 1]).read_bytes()
        return run(cmd)

    service.windows_install(_cmd(), tmp_path, start=True, run=spy)
    assert [c[1] for c in run.calls] == ["/Create", "/Run"]
    assert "/F" in run.calls[0]  # 重複安裝時覆蓋
    assert seen["xml"].startswith(b"\xff\xfe")  # schtasks 要求 UTF-16（含 BOM），宣告與實際編碼要一致
    assert not list(tmp_path.iterdir())


def test_windows_install_failure_is_reported_and_nothing_is_started(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME", "alice")
    run = FakeRun(fail="schtasks /Create")
    with pytest.raises(service.ServiceError, match="拒絕存取"):
        service.windows_install(_cmd(), tmp_path, start=True, run=run)
    assert len(run.calls) == 1


def test_windows_state_is_a_name_not_the_number_windows_uses():
    """狀態直接顯示在設定 App 與 CLI，使用者看不懂「4」。"""
    assert service.windows_state(FakeRun(stdout={"powershell": "4\n"})) == "Running"
    assert service.windows_state(FakeRun(stdout={"powershell": "1\n"})) == "Disabled"
    assert service.windows_state(FakeRun()) is None


def test_windows_uninstall_does_nothing_when_not_installed():
    run = FakeRun()  # powershell 沒輸出 = 沒有這個工作
    assert service.windows_uninstall(run) is False
    assert all(c[0] == "powershell" for c in run.calls)


def test_windows_uninstall_stops_then_deletes():
    run = FakeRun(stdout={"powershell": "Running\n"})
    assert service.windows_uninstall(run) is True
    assert [(c[1], c[3]) for c in run.calls[1:]] == [
        ("/Query", "FileAtlas Icon"), ("/Delete", "FileAtlas Icon"), ("/End", "FileAtlas"), ("/Delete", "FileAtlas")]
    # 圖示只刪除、不 /End：使用者可能正從這個圖示開著設定視窗，按下關閉時視窗會跟著消失


def test_uninstall_works_when_an_older_version_never_created_the_icon():
    run = FakeRun(fail="schtasks /Query", stdout={"powershell": "Ready\n"})
    assert service.windows_uninstall(run) is True
    assert [c[1] for c in run.calls[1:]] == ["/Query", "/End", "/Delete"]


def test_the_icon_is_its_own_task_and_the_service_comes_first(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME", "alice")
    run = FakeRun()
    icon = service.Command(r"C:\Apps\fileatlasw.exe", ("--config", "c.yaml", "app", "--background"))
    service.windows_install(_cmd(), tmp_path, start=True, run=run, icon=icon)
    assert [(c[1], c[3]) for c in run.calls] == [("/Create", "FileAtlas"), ("/Run", "FileAtlas"),
                                                 ("/Create", "FileAtlas Icon"), ("/Run", "FileAtlas Icon")]


# ---- systemd --user ---------------------------------------------------------------


def test_systemd_unit_quotes_the_command_and_restarts_on_failure():
    unit = service.systemd_unit(service.Command("/opt/fa/python", ("-m", "fileatlas", "--config", "/home/u/my cfg.yaml", "serve")))
    assert "ExecStart=/opt/fa/python -m fileatlas --config '/home/u/my cfg.yaml' serve" in unit
    assert "Restart=on-failure" in unit and "WantedBy=default.target" in unit


def test_systemd_install_and_uninstall(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    run = FakeRun(stdout={"systemctl": "active\n"})
    path = service.systemd_install(_cmd("/usr/bin/python3"), start=True, run=run)
    assert path == tmp_path / "systemd" / "user" / "fileatlas.service" and path.is_file()
    assert run.calls == [["systemctl", "--user", "daemon-reload"],
                         ["systemctl", "--user", "enable", "--now", "fileatlas.service"]]
    assert service.systemd_state(run) == "active"
    assert service.systemd_uninstall(run) is True
    assert not path.exists() and service.systemd_state(run) is None
    assert service.systemd_uninstall(run) is False


# ---- macOS：launchd ----------------------------------------------------------------


class FakeLaunchctl:
    """模擬 launchctl：bootstrap 後 print 才查得到，bootout 後又查不到。"""

    def __init__(self, loaded: bool = False, state: str = "running") -> None:
        self.calls: list[list[str]] = []
        self.loaded, self.state = loaded, state

    def __call__(self, cmd):  # noqa: ANN001, ANN204
        cmd = list(cmd)
        self.calls.append(cmd)
        verb, out, code = cmd[1], "", 0
        if verb == "print":
            code = 0 if self.loaded else 113  # 113：找不到這個服務
            out = f"gui/501/{service.AGENT_LABEL} = {{\n\tactive count = 1\n\tstate = {self.state}\n}}\n"
        elif verb == "bootstrap":
            self.loaded = True
        elif verb == "bootout":
            self.loaded = False
        return subprocess.CompletedProcess(cmd, code, out if code == 0 else "", "")

    def verbs(self) -> list[str]:
        return [c[1] for c in self.calls]


@pytest.fixture
def mac_home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(service, "data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(service, "_gui_domain", lambda: "gui/501")
    return tmp_path


def test_agent_starts_at_login_and_restarts_only_after_a_crash():
    cmd = service.Command("/Apps/File Atlas/fileatlas", ("--config", "/Users/u/my cfg.yaml", "serve"))
    p = plistlib.loads(service.launchd_plist(cmd, Path("/Users/u/logs/fileatlas.log")))
    # 參數逐一傳給 launchd，路徑有空白也不需要引號
    assert p["ProgramArguments"] == ["/Apps/File Atlas/fileatlas", "--config", "/Users/u/my cfg.yaml", "serve"]
    assert p["RunAtLoad"] is True
    # 正常結束（例如使用者停止）不重啟；崩潰才重啟，且不會密集重啟
    assert p["KeepAlive"] == {"SuccessfulExit": False} and p["ThrottleInterval"] >= 10
    # launchd 行程沒有主控台，輸出要寫到檔案
    assert p["StandardOutPath"] == p["StandardErrorPath"] == str(Path("/Users/u/logs/fileatlas.log"))


def test_launchd_install_loads_the_agent_and_creates_the_log_folder(mac_home):
    run = FakeLaunchctl()
    path = service.launchd_install(_cmd("/Apps/fa/fileatlas"), start=True, run=run)
    assert path == mac_home / "Library" / "LaunchAgents" / f"{service.AGENT_LABEL}.plist"
    assert plistlib.loads(path.read_bytes())["Label"] == service.AGENT_LABEL
    assert (mac_home / "data" / "logs").is_dir()  # launchd 不會自己建
    assert run.calls[-1] == ["launchctl", "bootstrap", "gui/501", str(path)]
    assert service.launchd_state(run) == "running"


def test_reinstall_unloads_the_old_agent_first(mac_home):
    # 已載入的 agent 不卸載的話，bootstrap 會失敗，新設定也不會生效
    run = FakeLaunchctl(loaded=True)
    service.launchd_install(_cmd("/Apps/fa/fileatlas"), start=True, run=run)
    assert run.verbs() == ["print", "bootout", "bootstrap"]


def test_no_start_only_writes_the_plist_for_the_next_login(mac_home):
    run = FakeLaunchctl()
    path = service.launchd_install(_cmd("/Apps/fa/fileatlas"), start=False, run=run)
    assert path.is_file() and "bootstrap" not in run.verbs()
    assert service.launchd_state(run) == "not loaded"


def test_launchd_uninstall(mac_home):
    run = FakeLaunchctl()
    assert service.launchd_uninstall(run) is False and service.launchd_state(run) is None
    path = service.launchd_install(_cmd("/Apps/fa/fileatlas"), start=True, run=run)
    assert service.launchd_uninstall(run) is True
    assert not path.exists() and run.loaded is False
    assert service.launchd_uninstall(run) is False


# ---- 無主控台時的輸出 ---------------------------------------------------------------


def test_windowless_process_logs_to_a_file_instead_of_crashing(tmp_path, monkeypatch):
    # pythonw.exe／fileatlasw.exe 的 sys.stderr 是 None，logging 與 uvicorn 寫入時會出錯
    monkeypatch.setattr(service, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "stdout", None)
    path = service.redirect_output_if_detached()
    print("hello", file=sys.stderr)
    sys.stderr.close()
    assert path == tmp_path / "logs" / "fileatlas.log"
    assert path.read_text(encoding="utf-8") == "hello\n"


def test_big_log_is_rotated_once(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "LOG_MAX_BYTES", 3)
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "fileatlas.log").write_text("old log")
    monkeypatch.setattr(sys, "stderr", None)
    service.redirect_output_if_detached()
    sys.stderr.close()
    assert (tmp_path / "logs" / "fileatlas.log.1").read_text() == "old log"


def test_console_process_is_left_alone():
    assert service.redirect_output_if_detached() is None


# ---- CLI --------------------------------------------------------------------------


@pytest.fixture
def linux(monkeypatch):
    """CLI 測試固定走 Linux 分支（實際的安裝函式都換成假的），在 macOS 上跑才不會被「尚未支援」擋下。"""
    monkeypatch.setattr(sys, "platform", "linux")


def test_install_refuses_a_missing_config(tmp_path, linux):
    out = CliRunner().invoke(app, ["-c", str(tmp_path / "nope.yaml"), "service", "install"])
    assert out.exit_code == 1 and "找不到設定檔" in out.output


def test_install_points_the_service_at_the_absolute_config(tmp_path, monkeypatch, linux):
    cfg = tmp_path / "fileatlas.yaml"
    cfg.write_text("targets: []\n")
    got = {}
    monkeypatch.setattr(service, "windows_install", lambda cmd, workdir, start, icon: got.update(cmd=cmd, start=start))
    monkeypatch.setattr(service, "systemd_install", lambda cmd, start: got.update(cmd=cmd, start=start) or tmp_path)
    monkeypatch.chdir(tmp_path)
    out = CliRunner().invoke(app, ["-c", "fileatlas.yaml", "service", "install", "--port", "9000", "--no-start"])
    assert out.exit_code == 0, out.output
    # 排程啟動時的工作目錄不是這裡，相對路徑會找不到設定檔
    assert got["cmd"].args[-5:] == ("--config", str(cfg.resolve()), "serve", "--port", "9000")
    assert got["start"] is False


def test_status_exit_code_tells_whether_it_is_installed(monkeypatch, linux):
    monkeypatch.setattr(service, "systemd_state", lambda: None)
    assert CliRunner().invoke(app, ["service", "status"]).exit_code == 3
    monkeypatch.setattr(service, "systemd_state", lambda: "active")
    assert CliRunner().invoke(app, ["service", "status"]).exit_code == 0


@pytest.fixture
def macos(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(service, "data_dir", lambda: tmp_path / "data")  # 在其他平台上 platformdirs 不認得 darwin


def test_macos_install_uses_launchd_and_explains_secrets_and_permissions(tmp_path, monkeypatch, macos):
    cfg = tmp_path / "fileatlas.yaml"
    cfg.write_text("database_url: sqlite:///x.db\ntargets: []\n")  # 預設位置要問 platformdirs，在其他平台上不認得 darwin
    got = {}
    monkeypatch.setattr(service, "launchd_install", lambda cmd, start: got.update(cmd=cmd) or tmp_path / "x.plist")
    out = CliRunner().invoke(app, ["-c", str(cfg), "service", "install"])
    assert out.exit_code == 0, out.output
    assert got["cmd"].args[-3:] == ("serve", "--port", "8765")
    # launchd 不讀 ~/.zshrc，照 Windows/Linux 的提示設環境變數會讀不到
    assert "launchctl setenv" in out.output and "docs/usage.md" in out.output


def test_macos_status_reports_the_agent(monkeypatch, macos):
    monkeypatch.setattr(service, "launchd_state", lambda: "not loaded")
    out = CliRunner().invoke(app, ["service", "status"])
    assert out.exit_code == 0 and service.AGENT_LABEL in out.output and "not loaded" in out.output


def test_other_platforms_are_refused(monkeypatch):
    monkeypatch.setattr(sys, "platform", "freebsd14")
    out = CliRunner().invoke(app, ["service", "status"])
    assert out.exit_code == 1 and "還不支援" in out.output


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 的主控台視窗")
def test_state_queries_do_not_open_a_console_window():
    """設定 App 沒有主控台；子行程沒有指定不開視窗的話，每次切到「服務」頁都會閃出一個黑窗。"""
    child = "import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())"
    parent = ("import sys; from fileatlas.platform import service; "
              f"print(service._run([sys.executable, '-c', {child!r}]).stdout.strip())")
    # DETACHED_PROCESS：和 fileatlasw.exe 一樣沒有主控台；直接呼叫的話，子行程會沿用測試的主控台，測不出來
    res = subprocess.run([sys.executable, "-c", parent], capture_output=True, text=True, check=True,
                         creationflags=subprocess.DETACHED_PROCESS)
    assert res.stdout.strip() == "0"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 系統工具的輸出編碼")
def test_windows_error_reason_is_readable_in_utf8_mode():
    """打包版固定用 UTF-8 模式，schtasks、powershell 卻用系統的 OEM 字碼頁輸出：沒有指定編碼時，
    啟用常駐失敗只會留下 UnicodeDecodeError，使用者看不到原因。以 schtasks 實際的失敗訊息檢查。"""
    raw = subprocess.run(["schtasks", "/Query", "/TN", "FileAtlas-no-such-task"], capture_output=True, check=False,
                         creationflags=subprocess.CREATE_NO_WINDOW).stderr
    reason = raw.decode("oem").strip()
    child = ("from fileatlas.platform import service\n"
             "try: service._check(service._run(['schtasks', '/Query', '/TN', 'FileAtlas-no-such-task']), '查詢')\n"
             "except service.ServiceError as e: print(e)")
    res = subprocess.run([sys.executable, "-X", "utf8", "-c", child], capture_output=True, encoding="utf-8", check=True)
    assert reason and reason in res.stdout
    assert "UnicodeDecodeError" not in res.stderr
