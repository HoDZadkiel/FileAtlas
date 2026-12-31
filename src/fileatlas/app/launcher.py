"""`fileatlas app`（M15b，D43）：啟動本機管理端點，再開設定視窗。

- Windows／macOS：pywebview 視窗（WebView2／WKWebView）＋系統匣（另一個行程，見 tray.py）。
  關閉視窗只是隱藏，從系統匣「結束」才真的結束。Windows 上已經開著時再開一次，會叫出原本的視窗
- `--background`（D56）：登入時只放系統匣圖示，點圖示才載入設定視窗
- Linux（或 --browser）：用預設瀏覽器開同一個頁面，沒有系統匣；在終端機按 Ctrl+C 結束
- 管理端點只綁 127.0.0.1 的隨機埠；網址帶一次性 token，第一次開啟就換成 cookie 並失效
- 結束 App 不會停止服務：常駐服務照常執行，臨時服務閒置後自行結束
"""

from __future__ import annotations

import os
import queue
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from fileatlas.app.control import Controller
from fileatlas.app.handoff import open_private
from fileatlas.app.server import create_admin_app, open_web_page, saved_language
from fileatlas.app.update import clean_downloads
from fileatlas.config import Settings, load_settings
from fileatlas.i18n import SOURCE, localize, text
from fileatlas.platform.service import RUN_MODULE
from fileatlas.platform.user import current_user
from fileatlas.services.factory import build_sessions
from fileatlas.store.models import AuditLog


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
    return [sys.executable, *RUN_MODULE, "app", "--tray-helper", "--lang", lang]


class SingleInstance:
    """同一份設定檔只開一個設定 App（Windows）：後來的叫出原本的視窗就結束，系統匣才不會有兩個圖示。

    以設定檔旁邊的鎖定檔判斷，行程結束時由系統放開。不用固定名稱的具名物件：同一個工作階段裡的其他帳號
    可以先建立，設定 App 就開不起來。喚醒用的事件每次名稱都不同，寫在鎖定檔裡，只有讀得到設定檔的帳號知道。"""

    LOCK_AT = 4096  # 鎖住內容以外的位置：Windows 鎖住的範圍，其他行程讀不到

    def __init__(self, config: Path) -> None:
        self.first = True
        if sys.platform != "win32":
            return
        import ctypes
        import msvcrt
        from ctypes import wintypes

        self._k32 = k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        k32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
        k32.OpenEventW.restype = k32.CreateEventW.restype = wintypes.HANDLE
        k32.SetEvent.argtypes = k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        session = wintypes.DWORD()
        k32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))  # 事件只在同一個工作階段內看得到，所以各開各的
        config.parent.mkdir(parents=True, exist_ok=True)
        self._lock = os.open(config.with_name(f"{config.name}.app-{session.value}.lock"),
                             os.O_RDWR | os.O_CREAT | os.O_BINARY, 0o600)
        os.lseek(self._lock, self.LOCK_AT, os.SEEK_SET)
        try:
            msvcrt.locking(self._lock, msvcrt.LK_NBLCK, 1)
        except OSError:
            self.first = False
            return
        name = f"Local\\FileAtlas-App-{secrets.token_hex(16)}"
        self._event = k32.CreateEventW(None, False, False, name)
        if not self._event:
            raise OSError("無法建立設定 App 的單一執行個體標記")
        os.lseek(self._lock, 0, os.SEEK_SET)
        os.write(self._lock, name.encode())

    def wake(self) -> None:
        """請已經開著的那一個顯示視窗。"""
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # 使用者剛啟動的是這個行程：把帶到最前面的權利讓出去
        for _ in range(20):  # 原本的那一個可能剛啟動，還沒寫下這次的名稱
            os.lseek(self._lock, 0, os.SEEK_SET)
            event = self._k32.OpenEventW(0x2, False, os.read(self._lock, 200).decode("ascii", "replace"))  # EVENT_MODIFY_STATE
            if event:
                self._k32.SetEvent(event)
                self._k32.CloseHandle(event)
                return
            time.sleep(0.1)
        print("設定 App 已經開著，但無法叫出它的視窗", file=sys.stderr)

    def listen(self, signals: queue.Queue[str]) -> None:
        def wait() -> None:
            while self._k32.WaitForSingleObject(self._event, 0xFFFFFFFF) == 0:
                signals.put("show")

        if sys.platform == "win32":
            threading.Thread(target=wait, name="fileatlas-app-wake", daemon=True).start()

    def close(self) -> None:
        if sys.platform == "win32":
            os.close(self._lock)  # 同時放開鎖定


def open_web_from_tray(config: Path, port: int | None) -> None:
    """系統匣的「開啟網頁」（D60）：不必先開設定視窗。圖示可能放了好幾天，所以每次都重新讀設定檔。"""
    t0, error = time.perf_counter(), None
    try:
        settings = load_settings(config)
        sf = build_sessions(settings)
        try:
            open_web_page(sf, Controller(config, port or settings.port))
        except Exception as exc:
            error = str(exc)
            raise
        finally:
            with sf() as s:
                s.add(AuditLog(api_key_id=None, caller=current_user(), interface="app", tool="app.web.open",
                               params={"from": "tray"}, duration_ms=int((time.perf_counter() - t0) * 1000),
                               status="error" if error else "ok", error=error))
                s.commit()
            sf.kw["bind"].dispose()
    except Exception as exc:  # noqa: BLE001 — 沒有視窗可以顯示錯誤，一定要讓使用者看到
        message = str(localize(exc, saved_language(config)))
        print(message, file=sys.stderr)
        show_error(message)


class Shell:
    """系統匣圖示，以及「顯示」「結束」的要求；設定視窗還沒載入時就能使用。「開啟網頁」直接在這裡處理。"""

    def __init__(self, instance: SingleInstance, lang: str, open_web: Callable[[], None]) -> None:
        self._instance = instance
        self._open_web = open_web
        self.signals: queue.Queue[str] = queue.Queue()  # show／quit；lost＝系統匣行程意外結束
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        self._tray = subprocess.Popen(tray_command(lang), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, text=True, **flags)
        threading.Thread(target=self._read_tray, name="fileatlas-tray-reader", daemon=True).start()
        instance.listen(self.signals)

    def _read_tray(self) -> None:
        for line in self._tray.stdout:  # type: ignore[union-attr]
            if (word := line.strip()) == "web":  # 另開執行緒：錯誤訊息框還沒關時，圖示的其他選項照常能用
                threading.Thread(target=self._open_web, name="fileatlas-tray-web", daemon=True).start()
            else:
                self.signals.put(word)
        self.signals.put("lost")

    def wait_open(self) -> bool:
        """等使用者要開設定視窗；選「結束」時回傳 False。"""
        word = self.signals.get()
        if word == "lost":
            raise RuntimeError("系統匣圖示意外結束")  # 排程工作會重試
        return word == "show"

    def close(self) -> None:
        if self._tray.poll() is None:
            self._tray.terminate()
        self._instance.close()


def open_shell(config: Path, background: bool, port: int | None = None) -> Shell | None:
    """None＝不用再開視窗：已經有一個開著，或使用者從圖示選了「結束」。"""
    instance = SingleInstance(config)
    if not instance.first:
        if not background:
            instance.wake()
        instance.close()
        return None
    shell = Shell(instance, saved_language(config), lambda: open_web_from_tray(config, port))
    try:
        if not background or shell.wait_open():
            return shell
    except BaseException:
        shell.close()
        raise
    shell.close()
    return None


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
    open_private(server.launch_url)
    echo("已在瀏覽器開啟 FileAtlas 設定（只在這台電腦、這次啟動有效）。")
    echo(f"沒有自動開啟時，請在本機瀏覽器開這個網址（只能用一次）：{server.launch_url}")
    echo("按 Ctrl+C 結束。")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


def bring_to_top(hwnd: int) -> None:
    """不用 window.on_top：它從這個執行緒設定 .NET 屬性時不放開 GIL，而視窗要執行 frame.py 的 Python 才能回應，會卡死。"""
    import ctypes
    from ctypes import wintypes

    move = ctypes.WinDLL("user32").SetWindowPos
    move.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    for after in (-1, -2):  # HWND_TOPMOST、HWND_NOTOPMOST
        move(hwnd, after, 0, 0, 0, 0, 0x3)  # NOSIZE | NOMOVE


def open_window(server: AdminServer, title: str, **options):  # noqa: ANN003, ANN201
    """建立視窗；Windows 上不顯示標題列，由頁面最上面那一列代替（D57）。"""
    import webview

    if sys.platform != "win32":
        return webview.create_window(title, server.launch_url, **options)
    window = webview.create_window(title, **options)

    def before_show() -> None:
        from fileatlas.app.frame import TitleBar, fit_to_screen

        fit_to_screen(window.native.Handle.ToInt64())

        def ready(sender, _args) -> None:  # noqa: ANN001
            try:
                sender.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = True  # 最上面那一列才能拖曳視窗
                server.app.state.window_action = TitleBar(window.native.Handle.ToInt64()).act
            except Exception as exc:  # noqa: BLE001  # 例如舊版 WebView2 不支援拖曳：保留原本的標題列
                print(f"保留 Windows 標題列：{exc}", file=sys.stderr)
            # 上面的設定從下一次載入頁面才生效（微軟文件），所以設好才載入
            sender.CoreWebView2.Navigate(server.launch_url)

        window.native.webview.CoreWebView2InitializationCompleted += ready

    window.events.before_show += before_show
    return window


def run_window(server: AdminServer, lang: str, shell: Shell) -> None:
    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True  # 預設會默默取消下載，「匯出 CSV」就沒有反應
    state = {"quitting": False}
    window = open_window(server, text(lang, "app.title"), width=1180, height=820, min_size=(720, 560))

    def pick_folder() -> str | None:
        kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        chosen = window.create_file_dialog(kind)
        return chosen[0] if chosen else None

    server.app.state.pick_folder = pick_folder

    def on_closing() -> bool:
        if state["quitting"]:
            return True
        window.hide()  # 關閉視窗只隱藏，App 留在系統匣
        shell.signals.put("hidden")
        return False

    window.events.closing += on_closing

    def tell_page(event: str) -> None:
        try:
            window.run_js(f"window.dispatchEvent(new Event('fileatlas:{event}'))")  # 不能用 evaluate_js：eval 不合 CSP
        except Exception as exc:  # noqa: BLE001  # 只影響畫面更新；這個執行緒停了，系統匣圖示就沒有反應
            print(f"無法通知設定頁面：{exc}", file=sys.stderr)

    def follow() -> None:
        while True:
            word = shell.signals.get()
            if word == "hidden":
                tell_page("hidden")
            elif word == "show":
                window.show()
                window.restore()
                if sys.platform == "win32":  # 要求來自另一個行程，Windows 不一定讓視窗跳到前面：切一次置頂就會在最上層
                    bring_to_top(window.native.Handle.ToInt64())
                tell_page("shown")
            elif word == "quit":
                state["quitting"] = True
                window.destroy()
                return
            else:  # 系統匣行程意外結束：沒有圖示可以叫出隱藏的視窗，所以之後關閉視窗就直接結束
                state["quitting"] = True

    threading.Thread(target=follow, name="fileatlas-app-signals", daemon=True).start()
    webview.start(icon=str(ICON))


def run_approvals(settings: Settings, config: Path, service_port: int) -> None:
    """計畫確認視窗（D54）：由 serve 開啟，保持在最上層；關閉視窗就結束行程，沒有系統匣。"""
    import webview

    check_not_blocked(config)
    server = AdminServer(settings, config, service_port, approvals=True)
    server.start()
    try:
        window = open_window(server, text(saved_language(config), "app.approve.window"),
                             width=860, height=760, resizable=False, on_top=True)
        # 等回應送出後才關閉：在處理要求的執行緒裡直接關，網頁還在等回應
        server.app.state.close_window = lambda: threading.Timer(0.2, window.destroy).start()
        webview.start(icon=str(ICON))
    finally:
        server.stop()


def run_app(settings: Settings, config: Path, service_port: int, shell: Shell | None,
            echo: Callable[[str], None] = print) -> None:
    """shell 為 None 時用瀏覽器開啟。"""
    clean_downloads()
    if shell is not None:
        check_not_blocked(config)
    server = AdminServer(settings, config, service_port)
    server.start()
    try:
        if shell is not None:
            run_window(server, saved_language(config), shell)
        else:
            run_browser(server, echo)
    finally:
        server.stop()
