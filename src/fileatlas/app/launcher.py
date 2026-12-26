"""`fileatlas app`（M15b，D43）：啟動本機管理端點，再開設定視窗。

- Windows／macOS：pywebview 視窗（WebView2／WKWebView）＋系統匣（另一個行程，見 tray.py）。
  關閉視窗只是隱藏，從系統匣「結束」才真的結束
- Linux（或 --browser）：用預設瀏覽器開同一個頁面，沒有系統匣；在終端機按 Ctrl+C 結束
- 管理端點只綁 127.0.0.1 的隨機埠；網址帶一次性 token，第一次開啟就換成 cookie 並失效
- 結束 App 不會停止服務：常駐服務照常執行，臨時服務閒置後自行結束
"""

from __future__ import annotations

import secrets
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path

from fileatlas.app.control import Controller
from fileatlas.app.server import create_admin_app, saved_language
from fileatlas.config import Settings
from fileatlas.i18n import SOURCE, text
from fileatlas.services.factory import build_sessions


ICON = Path(__file__).with_name("fileatlas.ico")  # 不指定時用執行檔的圖示，從原始碼執行會變成 Python 的


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def use_window(force_browser: bool) -> bool:
    """有原生視窗可用嗎（Windows／macOS 且裝了 pywebview）？"""
    if force_browser or sys.platform not in ("win32", "darwin"):
        return False
    try:
        import webview  # noqa: F401
    except ImportError:
        return False
    return True


class WindowBlocked(Exception):
    """免安裝版的檔案還帶著「從網際網路下載」標記，設定視窗無法開啟。"""


def check_not_blocked(config: Path | None = None) -> None:
    """.NET 拒絕載入帶下載標記的 DLL，視窗會以看不懂的錯誤結束；先檢查，並告訴使用者怎麼解除。"""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    dll = Path(sys._MEIPASS) / "pythonnet" / "runtime" / "Python.Runtime.dll"  # type: ignore[attr-defined]
    try:
        mark = Path(f"{dll}:Zone.Identifier").read_text(encoding="utf-8", errors="replace")
    except OSError:  # 沒有標記，或檔案系統不支援
        return
    if "ZoneId=3" not in mark and "ZoneId=4" not in mark:
        return
    folder = str(Path(sys.executable).parent).replace("'", "''")
    lang = saved_language(config) if config else SOURCE
    command = f"Get-ChildItem -LiteralPath '{folder}' -Recurse | Unblock-File"
    raise WindowBlocked(text(lang, "server.blocked_download", command=command))


def show_error(message: str) -> None:
    """無視窗版（fileatlasw.exe）的輸出只進日誌，使用者看不到，所以另外跳出訊息框。"""
    if sys.platform == "win32" and Path(sys.executable).stem.lower() == "fileatlasw":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "FileAtlas", 0x10)  # MB_ICONERROR


def tray_command(lang: str) -> list[str]:
    """啟動系統匣行程的指令：打包版用同一個執行檔，原始碼用目前的 Python。"""
    if getattr(sys, "frozen", False):
        return [sys.executable, "app", "--tray-helper", "--lang", lang]
    return [sys.executable, "-m", "fileatlas", "app", "--tray-helper", "--lang", lang]


class AdminServer:
    """在背景執行緒跑管理端點（uvicorn）。"""

    def __init__(self, settings: Settings, config: Path, service_port: int, approvals: bool = False) -> None:
        import uvicorn

        self.port = free_port()
        self.token = secrets.token_urlsafe(32)
        self.app = app = create_admin_app(build_sessions(settings), settings, Controller(config, service_port), self.port,
                               self.token, approvals=approvals)
        self._server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning",
                                                     access_log=False))
        self._thread = threading.Thread(target=self._server.run, name="fileatlas-app-admin", daemon=True)

    @property
    def launch_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/auth?t={self.token}"

    def start(self, timeout: float = 15) -> None:
        self._thread.start()
        deadline = time.monotonic() + timeout
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("設定 App 的本機管理端點無法啟動")
            time.sleep(0.05)

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)


def run_browser(server: AdminServer, echo: Callable[[str], None]) -> None:
    webbrowser.open(server.launch_url)
    echo("已在瀏覽器開啟 FileAtlas 設定（只在這台電腦、這次啟動有效）。")
    echo(f"沒有自動開啟時，請在本機瀏覽器開這個網址（只能用一次）：{server.launch_url}")
    echo("按 Ctrl+C 結束。")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


def run_window(server: AdminServer, lang: str) -> None:
    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True  # 預設會默默取消下載，「匯出 CSV」就沒有反應
    state = {"quitting": False}
    window = webview.create_window(text(lang, "app.title"), server.launch_url, width=1180, height=820, min_size=(720, 560))

    def pick_folder() -> str | None:
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        chosen = window.create_file_dialog(kind)
        return chosen[0] if chosen else None

    server.app.state.pick_folder = pick_folder

    def on_closing() -> bool:
        if state["quitting"]:
            return True
        window.hide()  # 關閉視窗只隱藏，App 留在系統匣
        return False

    window.events.closing += on_closing

    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    tray = subprocess.Popen(tray_command(lang), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, **flags)

    def read_tray() -> None:
        for line in tray.stdout:  # type: ignore[union-attr]
            word = line.strip()
            if word == "show":
                window.show()
                window.restore()
            elif word == "quit":
                state["quitting"] = True
                window.destroy()
                return
        # 系統匣行程意外結束：沒辦法再叫出隱藏的視窗，所以之後關閉視窗就直接結束
        state["quitting"] = True

    threading.Thread(target=read_tray, name="fileatlas-tray-reader", daemon=True).start()
    try:
        webview.start(icon=str(ICON))
    finally:
        if tray.poll() is None:
            tray.terminate()


def run_approvals(settings: Settings, config: Path, service_port: int) -> None:
    """計畫確認視窗（D54）：由 serve 開啟，保持在最上層；關閉視窗就結束行程，沒有系統匣。"""
    import webview

    check_not_blocked(config)
    server = AdminServer(settings, config, service_port, approvals=True)
    server.start()
    try:
        window = webview.create_window(text(saved_language(config), "app.approve.window"), server.launch_url,
                                       width=860, height=760, min_size=(480, 480), on_top=True)
        # 等回應送出後才關閉：在處理要求的執行緒裡直接關，網頁還在等回應
        server.app.state.close_window = lambda: threading.Timer(0.2, window.destroy).start()
        webview.start(icon=str(ICON))
    finally:
        server.stop()


def run_app(settings: Settings, config: Path, service_port: int, force_browser: bool,
            echo: Callable[[str], None] = print) -> None:
    window = use_window(force_browser)
    if window:
        check_not_blocked(config)
    server = AdminServer(settings, config, service_port)
    server.start()
    try:
        if window:
            run_window(server, saved_language(config))
        else:
            run_browser(server, echo)
    finally:
        server.stop()
