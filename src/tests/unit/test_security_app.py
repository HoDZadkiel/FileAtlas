"""設定 App、常駐與日誌的安全邊界：程式從哪裡載入、一次性連結給了誰、程式檔案誰能改。"""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from fileatlas.app import handoff, launcher
from fileatlas.app.control import Controller
from fileatlas.platform import service
from fileatlas.platform.acl import replaceable_by_others

WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="Windows 的行為")
EVERY_ACCOUNT = "*S-1-5-11"  # Authenticated Users


# ---- 目前資料夾裡的程式不能被執行 ------------------------------------------------------


@WINDOWS
def test_system_tools_never_come_from_the_current_folder(tmp_path, monkeypatch):
    """使用者可能在共用資料夾開終端機：那裡同名的 powershell.exe 不能代替系統的。"""
    system = Path(os.environ["SystemRoot"]) / "System32"
    (tmp_path / "powershell.exe").write_bytes((system / "whoami.exe").read_bytes())  # 被執行的話會印出帳號
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)  # 有些工具會設，設了就測不出來
    monkeypatch.chdir(tmp_path)
    out = service._run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "'real'"])
    assert out.stdout.strip() == "real"
    for name in ("powershell", "schtasks", "notepad"):
        tool = Path(service.system_tool(name))
        assert tool.is_file() and os.path.normcase(system) in os.path.normcase(tool)


@WINDOWS
def test_the_editor_is_started_from_the_system_folder(tmp_path):
    config, started = tmp_path / "c.yaml", []
    config.touch()
    Controller(config, popen=lambda argv, **_k: started.append(argv)).open_config()
    assert Path(started[0][0]).is_absolute()


@pytest.mark.parametrize("which", ["background", "mcp", "tray"])
def test_starting_from_source_does_not_import_from_the_current_folder(tmp_path, monkeypatch, which):
    """agent 常在剛下載的專案裡啟動 MCP，那裡的 fileatlas 套件或 typer.py 不能被匯入。"""
    monkeypatch.delattr(sys, "frozen", raising=False)
    bad = "import pathlib; pathlib.Path('ran').touch(); raise SystemExit(9)\n"
    (tmp_path / "fileatlas").mkdir()
    for name in ("fileatlas/__init__.py", "fileatlas/__main__.py", "typer.py", "runpy.py"):
        (tmp_path / name).write_text(bad, encoding="utf-8")
    argv = {"background": lambda: service.background_command(tmp_path / "c.yaml", "app").argv(),
            "mcp": lambda: service.mcp_command().argv(),
            "tray": lambda: launcher.tray_command("en")}[which]()
    subprocess.run([*argv, "--help"], cwd=tmp_path, capture_output=True, timeout=60, check=False)
    assert not (tmp_path / "ran").exists()


# ---- 一次性連結 ------------------------------------------------------------------


def test_the_one_time_link_is_not_on_a_command_line_on_linux(tmp_path, monkeypatch):
    """其他帳號看得到命令列，搶先開啟連結就能取得管理權限；命令列上只能有私人檔案的位置。"""
    opened = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(handoff.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(handoff, "KEEP_SECONDS", 0.5)
    timers = []
    real = handoff.threading.Timer
    monkeypatch.setattr(handoff.threading, "Timer", lambda *a: timers.append(real(*a)) or timers[-1])
    assert handoff.open_private("http://127.0.0.1:1/auth?t=SECRET&x=1")
    assert "SECRET" not in opened[0] and opened[0].startswith("file:")
    page = next(tmp_path.glob("fileatlas-*/open.html"))
    assert "url=http://127.0.0.1:1/auth?t=SECRET&amp;x=1" in page.read_text(encoding="utf-8")
    if os.name == "posix":
        assert page.stat().st_mode & 0o077 == 0 and page.parent.stat().st_mode & 0o077 == 0
    timers[0].join(timeout=10)
    assert not page.parent.exists()  # 用完要刪除


# ---- 其他帳號不能讓設定 App 開不起來 ----------------------------------------------------


@WINDOWS
def test_an_object_with_a_known_name_cannot_keep_the_app_from_opening(tmp_path):
    """同一個工作階段的其他帳號看得到上次的名稱；預先建立同名的物件，不能讓 App 以為已經開著。"""
    import ctypes

    config = tmp_path / "fileatlas.yaml"
    first = launcher.SingleInstance(config)
    names = [p.read_bytes()[:200] for p in tmp_path.glob("*.lock")]
    first.close()
    create = ctypes.WinDLL("kernel32").CreateEventW
    create.restype = ctypes.c_void_p
    assert names and all(create(None, False, False, ctypes.c_wchar_p(n.decode())) for n in names)
    again = launcher.SingleInstance(config)
    try:
        assert again.first
    finally:
        again.close()


# ---- 誰能改寫程式 -----------------------------------------------------------------


def _private(path: Path) -> Path:
    """測試的暫存資料夾可能繼承了其他工具加的權限，先收緊成只有自己。"""
    path.mkdir()
    _icacls(path, "/inheritance:r", "/grant:r", f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}:(OI)(CI)F")
    return path


def _icacls(path: Path, *args: str) -> None:
    subprocess.run([service.system_tool("icacls"), str(path), *args], check=True, capture_output=True)


@WINDOWS
def test_a_program_other_accounts_can_modify_is_reported(tmp_path):
    """直接在 C:\\ 底下建立的資料夾就是這種權限；登入時會執行那裡的程式。"""
    app = _private(tmp_path / "Apps") / "fileatlas"
    exe = app / "fileatlasw.exe"
    app.mkdir()
    exe.touch()
    ours = {app, exe, app.parent}
    assert replaceable_by_others([app, exe]) not in ours  # 使用者自己的資料夾不能誤報
    _icacls(app, "/grant", f"{EVERY_ACCOUNT}:(OI)(CI)RX")
    assert replaceable_by_others([app, exe]) not in ours  # 只能讀取不算
    _icacls(app, "/grant", f"{EVERY_ACCOUNT}:(OI)(CI)M")
    assert replaceable_by_others([app, exe]) == app


@WINDOWS
def test_a_parent_folder_that_others_can_rename_is_reported(tmp_path):
    """資料夾本身收緊了，上層還能被改名的話，整個程式仍可以被換掉。"""
    parent = _private(tmp_path / "Apps")
    app = parent / "fileatlas"
    app.mkdir()
    _icacls(app, "/inheritance:d")
    _icacls(parent, "/grant", f"{EVERY_ACCOUNT}:(AD)")
    assert replaceable_by_others([app]) not in (app, parent)  # 只能新增別的資料夾：換不掉這一個
    _icacls(parent, "/grant", f"{EVERY_ACCOUNT}:M")
    assert replaceable_by_others([app]) == parent


# ---- 日誌大小 --------------------------------------------------------------------


def test_the_log_stays_within_the_limit_while_the_process_runs(tmp_path, monkeypatch):
    """常駐服務可能好幾個月不重開；沒有 key 的人也能讓它一直寫紀錄。"""
    monkeypatch.setattr(service, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "LOG_MAX_BYTES", 1000)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "stdout", None)
    path = service.redirect_output_if_detached()
    for i in range(200):
        print(f"{i:04}" + "x" * 95, file=sys.stderr)
        assert path.stat().st_size <= 1200
    sys.stderr.close()
    assert "0199" in path.read_text(encoding="utf-8")  # 最新的還在，前一段在 .1
    assert path.with_suffix(".log.1").stat().st_size <= 1200


def test_a_big_log_held_open_by_another_process_does_not_stop_the_start(tmp_path, monkeypatch):
    """系統匣還開著日誌時重新啟動服務：Windows 不能改名使用中的檔案，不能因此啟動失敗。"""
    monkeypatch.setattr(service, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "LOG_MAX_BYTES", 3)
    path = service.log_path()
    path.parent.mkdir()
    path.write_text("old log", encoding="utf-8")
    monkeypatch.setattr(sys, "stderr", None)
    holder = subprocess.Popen([sys.executable, "-c", "import sys; f = open(sys.argv[1], 'a'); print('ok', flush=True); sys.stdin.read()",
                               str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        holder.stdout.readline()
        service.redirect_output_if_detached()
        print("new", file=sys.stderr)
        sys.stderr.close()
    finally:
        holder.communicate()
    assert path.read_text(encoding="utf-8") == "new\n"
    assert path.with_suffix(".log.1").read_text(encoding="utf-8") == "old log"


def test_a_log_that_cannot_be_opened_does_not_stop_the_start(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "data_dir", lambda: tmp_path)
    service.log_path().mkdir(parents=True)  # 開不起來
    monkeypatch.setattr(sys, "stderr", None)
    service.redirect_output_if_detached()
    print("x", file=sys.stderr)
    sys.stderr.close()


def test_output_that_launchd_sends_to_the_log_is_limited_too(tmp_path, monkeypatch):
    """launchd 先開好日誌檔再接給行程，sys.stderr 不是 None；不接手的話永遠不會清。"""
    monkeypatch.setattr(service, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "LOG_MAX_BYTES", 1000)
    path = service.log_path()
    path.parent.mkdir()
    other = tmp_path / "other.txt"
    with path.open("a") as err, other.open("a") as out:
        monkeypatch.setattr(sys, "stderr", err)
        monkeypatch.setattr(sys, "stdout", out)
        assert service.redirect_output_if_detached() == path
        assert sys.stdout is out  # 使用者自己導向的輸出不動
        for _ in range(100):
            print("x" * 99, file=sys.stderr)
        assert isinstance(sys.stderr, io.TextIOWrapper) and path.stat().st_size <= 1200
        sys.stderr.close()


@WINDOWS
@pytest.mark.parametrize(("program", "folder", "key"), [
    (r"C:\Apps\fileatlas", r"C:\Apps", "server.shared_program"),
    (r"C:\Users\u\AppData\Local\Programs\FileAtlas", r"C:\Users\u\AppData\Local", "server.shared_parent"),
    (r"C:\Users\u\AppData\Local\Programs\FileAtlas", r"C:\Users\u\AppData\Local\Programs\FileAtlas", "server.shared_parent"),
    (r"C:\Users\u\Desktop\fileatlas", r"C:\Users\u", "server.shared_parent"),
])
def test_the_warning_does_not_advise_a_move_that_would_not_help(monkeypatch, program, folder, key):
    """已經裝在建議的位置，或建議的位置也在同一個不安全的資料夾裡：叫使用者搬過去，警告永遠不會消失。"""
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\u\AppData\Local")
    monkeypatch.setattr(service.sys, "executable", program + r"\fileatlasw.exe")
    monkeypatch.setattr("fileatlas.platform.acl.replaceable_by_others", lambda _paths: Path(folder))
    warning = service.shared_program_warning()
    assert warning is not None and warning.key == key and folder in str(warning)
