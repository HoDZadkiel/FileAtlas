"""檢查並安裝新版（D58）：只由設定 App 使用，REST／MCP／`/ui` 都不能呼叫。

- 只在使用者按下按鈕時連線，而且只連 GitHub Releases；不自動檢查，也不送出任何使用者資料
- 直接升級只支援 Windows 安裝版：下載安裝程式、比對 SHA-256 後交給它，在原本的位置換成新版。
  設定、資料庫與常駐的處理、失敗時還原舊版都由安裝程式負責（deploy/inno/fileatlas.iss）
- 免安裝版、Linux、macOS 只告知有新版並開啟下載頁
- 沒有程式碼簽章（D36）：SHA-256 只能發現下載不完整或損壞，可信度等同這個 GitHub repo
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fileatlas import __version__
from fileatlas.app.control import ControlError
from fileatlas.config import data_dir, portable_dir
from fileatlas.i18n import Message

REPO = "HoDZadkiel/FileAtlas"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOAD = f"https://github.com/{REPO}/releases/download/"
PROJECT = f"https://github.com/{REPO}"
PAGE = f"{PROJECT}/releases/latest"
SUMS = "SHA256SUMS.txt"  # 與 src/scripts/release.py 相同
MAX_SIZE = 500 * 1024 * 1024
CHUNK = 256 * 1024
VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    setup_url: str | None  # 這個版本沒有 Windows 安裝程式或檢查碼時為 None
    sums_url: str | None


def parse_version(v: str) -> tuple[int, ...] | None:
    m = VERSION.fullmatch(v)
    return tuple(map(int, m.groups())) if m else None


def install_dir() -> Path | None:
    """安裝程式裝的這一份所在的資料夾；免安裝版、原始碼與其他平台為 None。"""
    if sys.platform != "win32" or not getattr(sys, "frozen", False) or portable_dir():
        return None
    d = Path(sys.executable).resolve().parent
    return d if (d / "unins000.exe").is_file() else None


def _open(url: str, timeout: float = 20):  # noqa: ANN202
    req = urllib.request.Request(url, headers={"User-Agent": "FileAtlas"})  # GitHub API 要求要有 User-Agent
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310  # 網址固定是 https 的 GitHub


def latest_release() -> Release | None:
    """GitHub 上最新的正式版；還沒有發行（或 repo 不公開）時為 None。"""
    try:
        with _open(LATEST) as r:
            data = json.loads(r.read(4 * 1024 * 1024))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise ControlError(Message("server.update_check_failed", error=f"HTTP {exc.code}")) from exc
    except (OSError, ValueError) as exc:
        raise ControlError(Message("server.update_check_failed", error=getattr(exc, "reason", None) or exc)) from exc
    tag = str(data.get("tag_name", ""))
    parsed = parse_version(tag)
    if parsed is None:
        raise ControlError(Message("server.update_check_failed", error=f"tag {tag!r}"))
    version = ".".join(map(str, parsed))
    assets = {a.get("name"): a for a in data.get("assets", [])}

    def url(name: str) -> str | None:
        u = str(assets.get(name, {}).get("browser_download_url", ""))
        return u if u == f"{DOWNLOAD}{tag}/{name}" else None  # 只接受這個 repo、這個版本的檔案

    setup = f"fileatlas-{version}-windows-x64-setup.exe"
    return Release(version, int(assets.get(setup, {}).get("size", 0)), url(setup), url(SUMS))


def child_env() -> dict[str, str]:
    """PyInstaller 用環境變數告訴子行程「你是我的一部分」；安裝程式之後會啟動新版的執行檔，不能讓它收到。"""
    return {k: v for k, v in os.environ.items() if not k.startswith("_PYI_") and k != "_MEIPASS2"}


def launch_setup(setup: Path, target: Path) -> int:
    """以安靜模式執行（只顯示進度；發生錯誤時會跳出訊息）。安裝程式會結束這個 App，完成後用 /REOPEN 重新開啟；
    所以等得到結束代碼就表示它沒有開始換檔。"""
    if getattr(sys, "frozen", False):
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)  # PyInstaller 設的 DLL 搜尋路徑也會傳給子行程
    p = subprocess.Popen([str(setup), "/SILENT", "/NORESTART", "/REOPEN", f"/DIR={target}"], env=child_env(),  # noqa: S603
                         cwd=setup.parent, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)
    return p.wait()


class Updater:
    """目前的狀態由畫面輪詢；下載在背景執行緒進行，才不會卡住其他要求。"""

    def __init__(self, folder: Path | None = None, fetch: Callable[[], Release | None] = latest_release,
                 opener: Callable = _open, launch: Callable[[Path, Path], int | None] = launch_setup,
                 target: Callable[[], Path | None] = install_dir) -> None:
        self.folder = folder or data_dir() / "updates"
        self._fetch, self._open, self._launch, self._target = fetch, opener, launch, target
        self._lock = threading.Lock()
        self._release: Release | None = None
        self._phase = "idle"  # idle → checked → downloading → installing；失敗時為 failed
        self._done = 0
        self._error: Message | str | None = None

    def state(self) -> dict:
        r = self._release
        newer = r is not None and parse_version(r.version) > (parse_version(__version__) or (0, 0, 0))
        return {"current": __version__, "phase": self._phase, "latest": r.version if r else None, "newer": newer,
                "size": r.size if r else 0, "done": self._done, "error": self._error,
                "installed": self._target() is not None, "available": bool(r and r.setup_url and r.sums_url)}

    def check(self) -> dict:
        self._not_busy()
        self._release = self._fetch()
        self._phase, self._error = "checked", None
        return self.state()

    def _not_busy(self) -> None:
        if self._phase in ("downloading", "installing"):
            raise ControlError(Message("server.update_busy"))

    def install(self, version: str) -> None:
        """version：使用者在畫面上同意的版本。"""
        with self._lock:
            self._not_busy()
            target, state = self._target(), self.state()
            if target is None:
                raise ControlError(Message("server.update_not_installed"))
            if self._release is None or not state["newer"] or not state["available"] or self._release.version != version:
                raise ControlError(Message("server.update_changed"))
            self._phase, self._done, self._error = "downloading", 0, None
        threading.Thread(target=self._run, args=(self._release, target), name="fileatlas-update", daemon=True).start()

    def _run(self, release: Release, target: Path) -> None:
        try:
            setup = self._download(release)
            self._phase = "installing"
            code = self._launch(setup, target)
            if code is not None:
                raise ControlError(Message("server.update_setup_ended", code=code))
        except ControlError as exc:
            self._error, self._phase = exc.args[0], "failed"
        except Exception as exc:  # noqa: BLE001  # 在背景執行緒：不記下來，畫面會一直停在下載中
            self._error = Message("server.update_failed", error=getattr(exc, "reason", None) or exc)
            self._phase = "failed"
        if self._phase == "failed":
            shutil.rmtree(self.folder, ignore_errors=True)

    def _download(self, release: Release) -> Path:
        name = release.setup_url.rsplit("/", 1)[1]  # type: ignore[union-attr]
        with self._open(release.sums_url) as r:
            lines = r.read(64 * 1024).decode("utf-8").splitlines()
        expected = next((p[0].lower() for p in (ln.split() for ln in lines) if len(p) == 2 and p[1] == name), None)
        if expected is None:
            raise ControlError(Message("server.update_bad_file"))
        shutil.rmtree(self.folder, ignore_errors=True)
        self.folder.mkdir(parents=True, exist_ok=True)
        path, digest = self.folder / name, hashlib.sha256()
        with self._open(release.setup_url) as r, path.open("wb") as f:
            while block := r.read(CHUNK):
                self._done += len(block)
                if self._done > MAX_SIZE:
                    raise ControlError(Message("server.update_bad_file"))
                digest.update(block)
                f.write(block)
        if digest.hexdigest() != expected:
            raise ControlError(Message("server.update_bad_file"))
        return path


def clean_downloads(folder: Path | None = None, wait: float = 120) -> threading.Thread:
    """升級完成後，新版第一次開啟設定 App 時刪除用過的安裝程式。它可能還在收尾而刪不掉，所以在背景重試；
    只刪開始時就有的檔案，不會碰到之後新下載的。逾時就等下次開啟再刪。"""
    folder = folder or data_dir() / "updates"
    old = list(folder.glob("*"))

    def run() -> None:
        deadline = time.monotonic() + wait
        while True:
            for f in old:
                with contextlib.suppress(OSError):
                    f.unlink(missing_ok=True)
            if not any(f.exists() for f in old) or time.monotonic() >= deadline:
                break
            time.sleep(1)
        with contextlib.suppress(OSError):  # 不存在，或裡面還有檔案
            folder.rmdir()

    thread = threading.Thread(target=run, name="fileatlas-update-clean", daemon=True)
    thread.start()
    return thread
