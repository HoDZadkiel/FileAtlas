"""把 PDF 交給另一個程序解析：解析時記憶體暴增、卡住或當掉，只影響那一個檔案，不影響服務。

檔案仍由主程序開啟並經 BoundedReader 讀取（限速、讀取量上限、連結檢查都不變）；子程序收不到路徑，
只能透過標準輸出入要求某個位置的內容。同時最多 MAX_WORKERS 個子程序，各自一次處理一個檔案，閒置一段時間後結束。
兩邊以「1 byte 種類＋4 bytes 長度＋內容」通訊，結果用 JSON。
"""

from __future__ import annotations

import contextlib
import gc
import io
import json
import logging
import os
import queue
import signal
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import BinaryIO

from fileatlas.extractors.reader import BoundedReader

ARG = "--pdf-worker"  # `fileatlas --pdf-worker`：由 __main__ 攔下，不經過 CLI
MIB = 1024 * 1024
MAX_WORKERS = 2  # 一個檔案很慢時，其他檔案還能繼續；不再多是因為每個都可能用到 MAX_MEMORY
MAX_MEMORY = 1024 * MIB  # 每個子程序的記憶體上限；macOS 沒有可用的限制方式
MAX_WAIT_S = 120  # 等子程序回應的時間合計（不含主程序讀檔）；正常情況子程序自己會在 30 秒 CPU 時間內停止
START_S = 60
IDLE_S = 30
RETRY_START_S = 600  # 無法啟動時，隔多久再試
MAX_REPLY = 4 * MIB
BLOCK = 4096
MAX_RUN = MIB // BLOCK  # 一次最多要求幾個區塊

READY, TASK, READ, DATA, DONE, FAILED = b"H", b"T", b"R", b"D", b"O", b"E"
log = logging.getLogger(__name__)


class PdfError(Exception):
    """子程序回報的錯誤；實際拋出的是以原本的例外名稱建立的子類別。"""


class _Gone(Exception):
    """另一端已經結束，或傳來看不懂的內容。"""


def _send(f: BinaryIO, kind: bytes, payload: bytes = b"") -> None:
    try:
        f.write(struct.pack(">cI", kind, len(payload)) + payload)
        f.flush()
    except (OSError, ValueError) as exc:  # ValueError：已經關閉
        raise _Gone from exc


def _recv(f: BinaryIO, limit: int) -> tuple[bytes, bytes]:
    try:
        head = f.read(5)
        if len(head) == 5:
            kind, size = struct.unpack(">cI", head)
            if size <= limit and len(payload := f.read(size)) == size:
                return kind, payload
    except (OSError, ValueError) as exc:
        raise _Gone from exc
    raise _Gone


# ---- 主程序 ------------------------------------------------------------------


def _command() -> list[str]:
    from fileatlas.platform.service import console_command

    return console_command(ARG).argv()


def _env() -> dict[str, str]:
    """資料庫密碼、假名密鑰等設定不交給子程序。"""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("FILEATLAS_")}


class _Worker:
    def __init__(self) -> None:
        flags = ({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32"
                 else {"start_new_session": True})  # 終端機按 Ctrl+C 時由主程序決定何時結束
        self.proc = subprocess.Popen(_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,  # noqa: S603
                                     stderr=subprocess.DEVNULL, env=_env(), **flags)
        self._guard = threading.Lock()  # 保護以下兩項：判定逾時與收到回應只能有一個先發生
        self._waiting = False
        self._left = float(START_S)  # 這個檔案還能等多久
        self.timed_out = False
        self.spent = False  # 不能再處理下一個檔案
        self.idle_since = time.monotonic()
        threading.Thread(target=self._watch, name="fileatlas-pdf", daemon=True).start()
        try:
            kind, limited = self._wait()
            if kind != READY:
                raise _Gone
        except _Gone:
            self.close()
            raise OSError(f"PDF 子程序沒有回應（結束代碼 {self.proc.returncode}）") from None
        if limited != b"1" and sys.platform != "darwin":
            log.warning("無法限制 PDF 子程序的記憶體")

    def _watch(self) -> None:
        last = time.monotonic()
        while self.proc.poll() is None:
            time.sleep(0.5)
            now = time.monotonic()
            passed, last = min(now - last, 1.0), now  # 電腦睡眠的時間不算（Windows 的時鐘在睡眠時照走）
            with self._guard:
                if self._waiting:
                    self._left -= passed
                    if self._left <= 0:
                        self.timed_out = True
                        self.proc.kill()
            if _lock.acquire(blocking=False):  # 不能等：啟動子程序時一直握著，等的話就不會判定逾時
                try:
                    if self in _idle and now - self.idle_since > IDLE_S:
                        _idle.remove(self)
                        self.close()
                finally:
                    _lock.release()

    def _wait(self) -> tuple[bytes, bytes]:
        with self._guard:
            self._waiting = True
        try:
            return _recv(self.proc.stdout, MAX_REPLY)
        finally:
            with self._guard:
                self._waiting = False

    def parse(self, op: str, reader: BoundedReader) -> object:
        self._left = float(MAX_WAIT_S)
        self.spent = True  # 完整收到結果才能再用
        failed: Exception | None = None  # 主程序讀檔時的錯誤，例如網路磁碟斷線
        _send(self.proc.stdin, TASK, json.dumps({"op": op, "size": reader.size, "limit": reader.limit}).encode())
        while True:
            kind, payload = self._wait()
            if kind == READ:
                number, offset, n = struct.unpack(">QQI", payload)
                try:
                    data = _read(reader, offset, n)
                except Exception as exc:  # noqa: BLE001 — 交給子程序結束這個檔案，再由下面原樣拋出
                    failed = exc
                    _send(self.proc.stdin, FAILED, struct.pack(">Q", number))
                else:
                    _send(self.proc.stdin, DATA, struct.pack(">Q", number) + data)
            elif kind in (DONE, FAILED):
                result, self.spent = json.loads(payload)
                if kind == DONE:
                    return result
                if failed is not None:
                    raise failed
                name, message = result
                raise type(name, (PdfError,), {})(message)
            else:
                raise _Gone

    def close(self) -> None:
        self.proc.kill()
        self.proc.wait()
        for f in (self.proc.stdin, self.proc.stdout):
            try:
                f.close()
            except OSError:  # 還有沒送出的內容，對方已經結束
                pass


def _read(reader: BoundedReader, offset: int, n: int) -> bytes:
    reader.seek(offset)
    out = bytearray()
    while len(out) < n and (chunk := reader.read(n - len(out))):
        out += chunk
    return bytes(out)


_slots = threading.BoundedSemaphore(MAX_WORKERS)
_lock = threading.Lock()  # 保護以下兩項
_idle: list[_Worker] = []  # 可以接下一個檔案的子程序
_retry_at = 0.0


def _take() -> _Worker | None:
    global _retry_at
    with _lock:
        while _idle:
            w = _idle.pop()
            if w.proc.poll() is None:
                return w
            w.close()
        if time.monotonic() < _retry_at:
            return None
        try:
            return _Worker()
        except OSError as exc:
            _retry_at = time.monotonic() + RETRY_START_S
            log.warning("無法啟動 PDF 子程序，暫時在主程序解析 PDF：%s", exc)
            return None


def _give_back(w: _Worker) -> None:
    if w.spent or w.timed_out:
        w.close()
        return
    w.idle_since = time.monotonic()
    with _lock:
        _idle.append(w)


def parse(op: str, reader: BoundedReader, here: Callable[[BoundedReader], object]) -> object:
    """在子程序執行 OPS[op]；here 是同一個函式，子程序無法啟動時改在這裡執行。"""
    with _slots:
        w = _take()
        if w is not None:
            try:
                return w.parse(op, reader)
            except _Gone:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    w.proc.wait(2)  # 剛斷線時可能還沒完全結束；等到才有真正的結束代碼
                w.close()
                if w.timed_out:
                    raise ValueError("PDF 處理時間過長") from None
                raise ValueError(f"PDF 子程序異常結束（結束代碼 {w.proc.returncode}）") from None
            finally:
                _give_back(w)
    return here(reader)


# ---- 子程序 ------------------------------------------------------------------

out_of_memory = False  # 解析途中記憶體不足過（即使只是略過一頁）：這個子程序處理完目前的檔案就不再用


class _RemoteFile(io.RawIOBase):
    """向主程序要求內容的檔案。讀過的區塊留著：pypdf 會反覆回到同一個位置，不必每次都再讀一次磁碟。"""

    def __init__(self, size: int, ask: Callable[[int, int], bytes]) -> None:
        super().__init__()
        self._size, self._ask = size, ask
        self._pos = 0
        self._blocks: dict[int, bytes] = {}

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._pos = max(0, offset + {io.SEEK_SET: 0, io.SEEK_CUR: self._pos, io.SEEK_END: self._size}[whence])
        return self._pos

    def tell(self) -> int:
        return self._pos

    def readinto(self, b) -> int:  # noqa: ANN001
        want = min(len(b), self._size - self._pos)
        if want <= 0:
            return 0
        i, at = divmod(self._pos, BLOCK)
        if i not in self._blocks:
            n = 1
            while n < MAX_RUN and (i + n) * BLOCK < self._pos + want and i + n not in self._blocks:
                n += 1
            data = self._ask(i * BLOCK, n * BLOCK)
            for k in range(n):
                self._blocks[i + k] = data[k * BLOCK:(k + 1) * BLOCK]
        chunk = self._blocks[i][at:at + want]
        b[:len(chunk)] = chunk
        self._pos += len(chunk)
        return len(chunk)


def _limit_memory() -> bool:
    if sys.platform == "win32":
        return _limit_memory_windows()
    import resource

    try:
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    except (ValueError, OSError):
        return False
    return sys.platform != "darwin"  # macOS 接受這個設定，但不會照做


def _limit_memory_windows() -> bool:
    import ctypes
    from ctypes import wintypes as w

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", w.LARGE_INTEGER), ("PerJobUserTimeLimit", w.LARGE_INTEGER),
                    ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("IoInfo", ctypes.c_ulonglong * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.GetCurrentProcess.restype = w.HANDLE
    job = k.CreateJobObjectW(None, None)  # 不關閉：限制在行程結束前都要有效
    info = Extended()
    info.Basic.LimitFlags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    info.ProcessMemoryLimit = MAX_MEMORY
    return bool(job and k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
                and k.AssignProcessToJobObject(job, k.GetCurrentProcess()))


def _ops() -> dict[str, Callable[[BoundedReader], object]]:
    from fileatlas.extractors.plugins.content import read_pdf_text
    from fileatlas.extractors.plugins.pdf import read_info

    return {"info": read_info, "text": read_pdf_text}


def serve() -> None:
    """子程序的進入點。"""
    global out_of_memory
    if sys.platform != "win32":
        # systemd 停止服務時也會送給子程序，但主程序還在收尾：等主程序結束（管線關閉）再跟著結束
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr  # 函式庫印出的文字不能混進通訊內容
    ops = _ops()
    frames: queue.Queue[tuple[bytes, bytes]] = queue.Queue()
    asked = 0

    def receive() -> None:
        """主程序結束（管線關閉）時立刻跟著結束，即使正在解析。"""
        try:
            while True:
                frames.put(_recv(inp, MAX_REPLY))
        finally:
            os._exit(0)

    def ask(offset: int, n: int) -> bytes:
        nonlocal asked
        asked += 1
        number = struct.pack(">Q", asked)
        _send(out, READ, number + struct.pack(">QI", offset, n))
        while True:
            kind, payload = frames.get()
            if payload[:8] == number:  # 不是的話，是先前記憶體不足、沒有取走的內容
                break
        if kind != DATA:
            raise OSError("讀取失敗")
        return payload[8:]

    threading.Thread(target=receive, daemon=True).start()
    limited = _limit_memory()
    gc.freeze()
    _send(out, READY, b"1" if limited else b"0")
    while True:
        task = json.loads(frames.get()[1])
        f = io.BufferedReader(_RemoteFile(task["size"], ask), BLOCK)
        try:
            reply = DONE, ops[task["op"]](BoundedReader(f, task["size"], task["limit"]))
        except MemoryError:
            out_of_memory = True
            reply = FAILED, ("MemoryError", "PDF 需要的記憶體超過上限")
        except Exception as exc:  # noqa: BLE001 — 記成這個檔案的錯誤
            reply = FAILED, (type(exc).__name__, str(exc)[:10_000])
        del f
        gc.collect()  # 上一個檔案留下的循環參照不能算進下一個檔案的記憶體
        _send(out, reply[0], json.dumps((reply[1], out_of_memory)).encode())
