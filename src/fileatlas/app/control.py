"""本機設定 App（M15b，D43）的服務控制：常駐交給系統服務（M13／M14 的 service），臨時由 App 啟動子行程。

兩種模式互斥：同一個資料庫只能有一個 worker（租約），所以常駐服務在執行時不能再開臨時行程，反之亦然。
是否有服務在跑以 `/healthz` 判斷（資料庫租約不夠：只開 api 的行程沒有租約），再請它證明讀得到同一個資料庫：
服務沒有執行時，這台電腦的任何帳號都能先占用這個埠、模仿 /healthz，收下 agent 送來的 API key。
停止臨時服務時經 stdin 寫 `stop`（`serve --stop-on-stdin`）讓它正常結束：Windows 的 terminate() 是強制終止，
worker 來不及釋放租約，2 分鐘內就無法再啟動 worker，執行中的 Plan 步驟也會被中斷。
"""

from __future__ import annotations

import hmac
import http.client
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from fileatlas.i18n import Message
from fileatlas.platform import service
from fileatlas.services import webauth
from fileatlas.web import is_lan

log = logging.getLogger(__name__)

STOP_LINE = "stop"  # 與 serve --stop-on-stdin 相同
RUNNING = {"Running", "Queued", "active", "activating", "running"}  # 系統服務正在執行或啟動中的狀態
PROOF_TICKET_SECONDS = 30  # 確認服務身分用的連結沿用多久：狀態頁定期更新，不必每次都寫資料庫
LOG_PREFIX = re.compile(r"^\S+ \S+ [A-Z]+ [\w.]+: ")  # 日誌行的「時間 等級 logger:」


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """真正的服務不會轉址；跟著轉就變成在問別的位址。"""

    def redirect_request(self, *_args: object) -> None:
        return None


_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)  # 本機服務不經過系統或環境變數設定的代理


def probe(port: int, timeout: float = 1.0) -> str | None:
    """本機這個埠上的 FileAtlas 版本；沒有回應或不是 FileAtlas 時為 None。"""
    try:
        with _DIRECT.open(f"http://127.0.0.1:{port}/healthz", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    # HTTPException：回應不是 HTTP。埠在系統的動態埠範圍內又沒有服務時，可能連到自己，收到自己送出的請求
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        return None
    return data.get("version") if isinstance(data, dict) and data.get("status") == "ok" else None


def ask_proof(port: int, ticket_id: int, nonce: str, timeout: float = 5.0) -> str | None:
    """請埠上的服務證明它讀得到同一個資料庫（webauth.ticket_proof）；答不出來時為 None。"""
    try:
        with _DIRECT.open(f"http://127.0.0.1:{port}/ui/open/check?id={ticket_id}&nonce={nonce}", timeout=timeout) as r:
            data = json.loads(r.read(4096).decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        return None
    proof = data.get("proof") if isinstance(data, dict) else None
    return proof if isinstance(proof, str) and proof.isascii() else None


@dataclass
class Status:
    platform: str | None
    resident: str | None  # 系統服務的狀態文字；None＝沒有安裝
    ephemeral_pid: int | None  # 這個 App 啟動、仍在執行的臨時行程
    port: int
    responding: str | None  # 埠上的 FileAtlas 版本；要證明過是這台電腦、這個使用者的才算
    foreign: bool = False  # 埠被別的程式使用，或無法證明是自己的 FileAtlas

    def as_dict(self) -> dict:
        return {"platform": self.platform, "resident": self.resident, "resident_installed": self.resident is not None,
                "ephemeral_running": self.ephemeral_pid is not None, "ephemeral_pid": self.ephemeral_pid,
                "port": self.port, "responding": self.responding is not None, "version": self.responding,
                "foreign": self.foreign}


def lan_addresses() -> list[str]:
    """這台電腦在區域網路上的位址，對外連線使用的那一張網卡排最前面（其餘可能是虛擬網卡）。"""
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # UDP 的 connect 只選路由，不會送出封包
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        found += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return [a for a in dict.fromkeys(found) if is_lan(a) and not a.startswith("169.254.")]


def in_use(port: int) -> bool:
    """本機這個埠上有程式在聽嗎？"""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as s:
            return s.getsockname() != s.getpeername()  # 動態埠範圍內沒有程式在聽時，可能連到自己
    except OSError:
        return False


def port_free(port: int) -> bool:
    """這個埠現在能不能給服務使用；被其他程式使用或被系統保留時為 False。"""
    for host in ("0.0.0.0", "127.0.0.1"):  # Windows 允許兩個程式分別聽這兩個位址，只試一個會漏掉
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if sys.platform == "win32":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:  # 剛關閉的連線（TIME_WAIT）不算被使用
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
            except OSError:
                return False
    return True


class Controller:
    """服務控制。runner／popen／prober 可替換，測試不必真的安裝服務或啟動行程。"""

    def __init__(self, config: Path, port: int = 8765, run: service.Runner | None = None,
                 popen: Callable[..., subprocess.Popen] = subprocess.Popen,
                 prober: Callable[[int], str | None] = probe, start_timeout: float = 30,
                 stop_timeout: float = 30, sleep: Callable[[float], None] = time.sleep,
                 asker: Callable[[int, int, str], str | None] = ask_proof,
                 sf: sessionmaker[Session] | None = None, listening: Callable[[int], bool] = in_use) -> None:
        """sf：確認埠上的是自己的 FileAtlas 用；沒有時一律當成無法證明。"""
        self.config, self.port, self.sf = config, port, sf
        self._listening = listening
        self._ticket: tuple[str, float] | None = None  # (確認身分用的連結, 建立時間)
        self._run = run
        self._popen, self._probe, self._sleep, self._ask = popen, prober, sleep, asker
        self._start_timeout, self._stop_timeout = start_timeout, stop_timeout
        self._child: subprocess.Popen | None = None
        self._log_start = 0  # 臨時行程開始寫日誌的位置，啟動失敗時取之後的最後一行當原因

    def _kw(self) -> dict:
        return {} if self._run is None else {"run": self._run}

    def _command(self, run_mode: str, *extra: str) -> service.Command:
        return service.serve_command(self.config, ["--port", str(self.port), "--run-mode", run_mode, *extra])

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

    def responding(self) -> str | None:
        """埠上回應的版本，還沒有確認身分；沒有回應時為 None。"""
        return self._probe(self.port)

    def holder(self) -> tuple[str | None, bool]:
        """埠現在是誰在用：(自己的 FileAtlas 的版本, 是不是被別的程式占用)。沒有人在用時為 (None, False)。"""
        version = self._probe(self.port)
        if version is not None:
            try:
                genuine = self._genuine()
            except SQLAlchemyError as exc:  # 例如資料庫忙碌中：不知道是不是自己的，不能說是，也不能誤報
                log.warning("無法確認埠 %s 上的服務：%s", self.port, exc)
                return None, False
            return (version, False) if genuine else (None, True)
        # 自己啟動的服務可能還在啟動或正忙，不算
        return None, self._listening(self.port) and self.child_pid() is None and self.resident_state() not in RUNNING

    def _genuine(self) -> bool:
        if self.sf is None:
            return False
        now = time.monotonic()
        if self._ticket is not None and now - self._ticket[1] < PROOF_TICKET_SECONDS:
            try:
                if self.verify(self.sf, self._ticket[0]):
                    return True
            except SQLAlchemyError:
                pass  # 連結可能已被清除，換一個新的再問一次
        with self.sf() as s:
            self._ticket = webauth.create_ticket(s, check=True), now
        return self.verify(self.sf, self._ticket[0])

    def _refuse_busy(self, ours: Message) -> None:
        """埠已經有人在用就不啟動服務；ours：用著它的是自己的 FileAtlas 時的訊息。"""
        version, foreign = self.holder()
        if version is not None or foreign:
            raise ControlError(Message("server.port_foreign", port=self.port) if foreign else ours)

    def verify(self, sf: sessionmaker[Session], ticket: str) -> bool:
        """埠上的真的是這台電腦的 FileAtlas 嗎？/healthz 任何程式都能模仿，所以要它用資料庫裡的內容回答。"""
        nonce = secrets.token_urlsafe(24)
        with sf() as s:
            ticket_id, expected = webauth.ticket_challenge(s, ticket, nonce, self.port)
        answer = self._ask(self.port, ticket_id, nonce)
        return answer is not None and hmac.compare_digest(answer, expected)

    def status(self) -> Status:
        with ThreadPoolExecutor(1) as pool:  # 兩個都可能要一秒左右，同時查
            resident = pool.submit(self.resident_state)
            responding, foreign = self.holder()
            return Status(service_platform(), resident.result(), self.child_pid(), self.port, responding, foreign)

    def open_config(self) -> None:
        """用文字編輯器開啟設定檔（進階設定只能在那裡改）。"""
        if not self.config.is_file():
            raise ControlError(Message("server.config_not_found", path=self.config))
        if sys.platform == "win32":
            cmd = [service.system_tool("notepad")]
        else:
            cmd = ["open", "-t"] if sys.platform == "darwin" else ["xdg-open"]
        try:
            self._popen([*cmd, str(self.config)])
        except OSError as exc:
            raise ControlError(Message("server.editor_failed", path=self.config)) from exc

    def enable_resident(self) -> None:
        """註冊成登入時自動啟動的系統服務並立即啟動（以目前使用者身分）。"""
        plat = service_platform()
        if plat is None:
            raise ControlError(Message("server.resident_unsupported", platform=sys.platform))
        if self.child_pid() is not None:
            raise ControlError(Message("server.stop_ephemeral_first"))
        self._refuse_busy(Message("server.foreign_running", port=self.port))
        if not self.config.is_file():
            raise ControlError(Message("server.config_not_found", path=self.config))
        cmd = self._command("resident")
        try:
            if plat == "windows":
                import tempfile

                with tempfile.TemporaryDirectory() as tmp:
                    service.windows_install(cmd, Path(tmp), True, icon=service.icon_command(self.config), **self._kw())
            elif plat == "macos":
                service.launchd_install(cmd, True, **self._kw())
            else:
                service.systemd_install(cmd, True, **self._kw())
        except service.ServiceError as exc:
            raise ControlError(*exc.args) from exc

    def disable_resident(self) -> bool:
        """停止並移除系統服務，等它不再回應；回傳原本是否有安裝。"""
        plat = service_platform()
        if plat is None:
            return False
        uninstall = {"windows": service.windows_uninstall, "macos": service.launchd_uninstall,
                     "linux": service.systemd_uninstall}[plat]
        try:
            removed = uninstall(**self._kw())
        except service.ServiceError as exc:
            raise ControlError(*exc.args) from exc
        # 還沒結束就回報：畫面會當成別人啟動的服務；重新啟動時新的會因為 worker 租約被占用而結束
        deadline = time.monotonic() + self._stop_timeout
        while removed and self._probe(self.port) is not None and time.monotonic() < deadline:
            self._sleep(0.5)
        return removed

    def start_ephemeral(self) -> int:
        """啟動臨時服務（閒置 ephemeral_idle_minutes 後自行結束），等到它回應或失敗；回傳 pid。"""
        if self.child_pid() is not None:
            return self._child.pid  # type: ignore[union-attr]
        if self.resident_state() is not None:
            raise ControlError(Message("server.resident_installed"))
        self._refuse_busy(Message("server.already_running", port=self.port))
        if not self.config.is_file():
            raise ControlError(Message("server.config_not_found", path=self.config))
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        # 和常駐服務寫同一個日誌：行程看到自己的輸出是那個檔案，就會接手並限制大小（redirect_output_if_detached）
        with self._open_log() as err:
            self._child = self._popen(self._command("ephemeral", "--stop-on-stdin").argv(), stdin=subprocess.PIPE,
                                      stdout=subprocess.DEVNULL, stderr=err, text=True, encoding="utf-8",
                                      env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **flags)
        deadline = time.monotonic() + self._start_timeout
        while True:
            if self._child.poll() is not None:
                raise ControlError(Message("server.ephemeral_failed", error=self._last_error()))
            if self.holder()[0] is not None or time.monotonic() >= deadline:
                return self._child.pid  # 逾時仍在執行：可能還在啟動，狀態頁會再確認
            self._sleep(0.5)

    def change_port(self, port: int, save: Callable[[], object]) -> bool:
        """改用另一個埠；save 寫入設定檔。由這個 App 管理的服務會換到新的埠；回傳有沒有重新啟動服務。"""
        if port == self.port:
            save()
            return False
        self._check_managed(leave_foreign=True)
        if not port_free(port):
            raise ControlError(Message("server.port_in_use", port=port))
        save()
        return self._restart(port, Message("server.port_saved", port=port))

    def change_settings(self, save: Callable[[], object]) -> bool:
        """修改服務啟動時才讀取的設定（監聽位址、保留天數、日誌等），所以要重新啟動。"""
        self._check_managed()
        save()
        return self._restart(self.port, Message("server.settings_saved"))

    def _check_managed(self, leave_foreign: bool = False) -> None:
        """leave_foreign：埠上的程式無法證明是自己的服務時仍可繼續（換埠就是為了離開它）。其他設定不行：
        它也可能是升級前啟動的服務，使用者會以為新的設定（例如關閉區域網路）已經生效。"""
        if self.resident_state() is not None or self.child_pid() is not None:
            return
        version, foreign = self.holder()
        if foreign and not leave_foreign:
            raise ControlError(Message("server.port_foreign", port=self.port))
        if version is not None:
            raise ControlError("執行中的 FileAtlas 不是從這個 App 啟動的，無法替它重新啟動；請先停止它，再修改")

    def _restart(self, port: int, saved: Message) -> bool:
        """讓由這個 App 管理的服務以新的設定重新啟動；沒有在執行就不啟動，回傳 False。"""
        resident, ephemeral = self.resident_state() is not None, self.child_pid() is not None
        try:
            if resident:
                self.disable_resident()
            elif ephemeral:
                self.stop_ephemeral()
            self.port = port
            if resident:
                self.enable_resident()
            elif ephemeral:
                self.start_ephemeral()
        except ControlError as exc:
            raise ControlError(
                Message("server.restart_failed", saved=saved, error=exc)) from exc
        return resident or ephemeral

    def _last_error(self) -> str:
        try:
            with service.log_path().open("rb") as f:
                size = f.seek(0, os.SEEK_END)
                start = self._log_start if self._log_start <= size else 0  # 變小了：超過上限被清空過
                f.seek(max(start, size - 65536))
                lines = [ln for ln in f.read().decode("utf-8", "replace").splitlines() if ln.strip()]
        except OSError:
            lines = []
        lines = [ln for ln in lines if "ERROR" in ln] or lines  # uvicorn 記下原因後還會再印幾行正常結束的訊息
        if lines:
            return LOG_PREFIX.sub("", lines[-1])
        return Message("server.exit_code", code=self._child.poll())  # type: ignore[union-attr]

    def _open_log(self) -> BinaryIO:
        path = service.log_path()
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            log_file = path.open("ab")
        except OSError as exc:  # 沒有日誌也要能啟動
            log.warning("無法開啟日誌 %s：%s", path, exc)
            return open(os.devnull, "wb")
        self._log_start = log_file.tell()
        return log_file

    def stop_ephemeral(self) -> bool:
        """停止這個 App 啟動的臨時服務；回傳原本是否在執行。"""
        if self.child_pid() is None:
            return False
        child = self._child
        try:
            child.stdin.write(STOP_LINE + "\n")  # type: ignore[union-attr]
            child.stdin.flush()  # type: ignore[union-attr]
        except (OSError, ValueError, AttributeError):
            pass  # 管線已關閉：直接走下面的強制結束
        try:
            child.wait(timeout=self._stop_timeout)  # type: ignore[union-attr]
        except subprocess.TimeoutExpired:
            child.terminate()  # type: ignore[union-attr]  # 正常結束沒有完成，才強制
            try:
                child.wait(timeout=5)  # type: ignore[union-attr]
            except subprocess.TimeoutExpired:
                child.kill()  # type: ignore[union-attr]
                child.wait()  # type: ignore[union-attr]
        return True
