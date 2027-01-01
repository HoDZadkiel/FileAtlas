"""PDF 在另一個程序解析：解析時出任何狀況，只影響那一個檔案；讀檔仍由主程序負責。"""

from __future__ import annotations

import io
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from fileatlas.extractors import pdf_process
from fileatlas.extractors.plugins import pdf as pdf_plugin
from fileatlas.extractors.plugins.content import ContentExtractor
from fileatlas.extractors.plugins.pdf import PdfExtractor
from fileatlas.extractors.reader import BoundedReader, ReadLimitExceeded
from fileatlas.platform.service import Command
from tests import doc_samples
from tests.unit.test_security_extract import MIB, pdf, run

# 在真正的子程序裡多放幾個會出狀況的工作；其餘（通訊、記憶體上限）都是實際的程式
STUB = """
import os, sys, time
from fileatlas.extractors import pdf_process as p
ops = p._ops()
def crash(reader): os._exit(7)
def hang(reader): time.sleep(90)
def hog(reader):
    keep = []
    while True: keep.append(bytearray(64 * 1024 * 1024))
def noisy(reader): print("hello"); return "ok"
def env(reader): return sorted(k for k in os.environ if k.upper().startswith("FILEATLAS"))
def nap(reader): time.sleep(2); return "ok"
def lost(reader):
    real = p.queue.Queue.get
    def get(self, *a):
        p.queue.Queue.get = real
        raise MemoryError
    p.queue.Queue.get = get  # 要求已經送出，還沒拿到內容就沒有記憶體了
    reader.read(10)
def swallow(reader):
    try: lost(reader)
    except MemoryError: pass
    reader.seek(8192)
    return reader.read(10).decode()
p._ops = lambda: ops | dict(crash=crash, hang=hang, hog=hog, noisy=noisy, env=env, nap=nap, lost=lost, swallow=swallow)
p.serve()
"""


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    def stop():
        with pdf_process._lock:
            while pdf_process._idle:
                pdf_process._idle.pop().close()

    stop()
    monkeypatch.setattr(pdf_process, "_retry_at", 0.0)
    yield
    stop()


@pytest.fixture
def stub(monkeypatch):
    monkeypatch.setattr(pdf_process, "_command", lambda: [sys.executable, "-P", "-c", STUB])


def reader(data: bytes = b"x" * 10_000, limit: int = MIB) -> BoundedReader:
    return BoundedReader(io.BytesIO(data), len(data), limit)


def here(_):
    raise AssertionError("不該在主程序解析")


def test_pdf_is_parsed_outside_this_process(tmp_path, monkeypatch):
    def boom(*_):
        raise AssertionError("不該在主程序解析")

    monkeypatch.setattr(pdf_plugin, "open_pdf", boom)
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "Quarterly revenue")
    assert run(p, PdfExtractor())[1].data["pages"] == 1
    first = pdf_process._idle[0].proc.pid
    assert "Quarterly revenue" in run(p, ContentExtractor())[0].text
    assert [w.proc.pid for w in pdf_process._idle] == [first] != [os.getpid()]  # 不必每個檔案都重新啟動


def test_error_keeps_its_original_name(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4\nbroken")
    f = run(tmp_path / "a.pdf", PdfExtractor())[1]
    assert f.data is None and f.error and "PdfError" not in f.error and "AssertionError" not in f.error


@pytest.mark.parametrize(("op", "message"), [("crash", "結束代碼 7"), ("hang", "時間過長"), ("hog", "記憶體")])
def test_failure_only_affects_that_file(tmp_path, stub, monkeypatch, op, message):
    if op == "hog" and sys.platform == "darwin":
        pytest.skip("macOS 沒有可用的記憶體上限")
    monkeypatch.setattr(pdf_process, "MAX_WAIT_S", 2 if op == "hang" else 60)
    with pytest.raises(Exception, match=message):
        pdf_process.parse(op, reader(), here)
    monkeypatch.setattr(pdf_process, "MAX_WAIT_S", 60)
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "next file")
    res, feature = run(p, ContentExtractor())
    assert feature.error is None and "next file" in res.text


def test_printed_text_does_not_break_the_connection(stub):
    assert pdf_process.parse("noisy", reader(), here) == "ok"


def test_settings_are_not_given_to_the_child(stub, monkeypatch):
    monkeypatch.setenv("FILEATLAS_MASK_SECRET", "secret")
    assert pdf_process.parse("env", reader(), here) == []


def test_read_limit_still_applies(tmp_path):
    raw = pdf(tmp_path / "a.pdf", [b"q Q" * 5000] * 20).read_bytes()
    r = reader(raw, limit=20_000)
    with pytest.raises(Exception) as e:
        pdf_process.parse("info", r, here)
    assert type(e.value).__name__ == ReadLimitExceeded.__name__ and r.bytes_read <= 20_000


def test_disk_error_is_reported_as_itself(tmp_path):
    """網路磁碟斷線是讀檔的問題，不能記成 PDF 壞掉；子程序也要能繼續用。"""
    class Broken(io.BytesIO):
        def readinto(self, b):
            raise OSError("network name is no longer available")

    with pytest.raises(OSError, match="network name"):
        pdf_process.parse("info", BoundedReader(Broken(b"x" * 9000), 9000, MIB), here)
    before = list(pdf_process._idle)
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "ok")
    assert run(p, PdfExtractor())[1].data["pages"] == 1 and pdf_process._idle == before


@pytest.mark.parametrize("command", [["fileatlas-no-such-program"], [sys.executable, "-c", "pass"]])
def test_parses_here_when_the_child_cannot_start(tmp_path, monkeypatch, caplog, command):
    """環境問題不能讓每個 PDF 都記成錯誤（檔案沒變就不會再試）；要留下警告，也不要每個檔案都重試。"""
    started = []
    monkeypatch.setattr(pdf_process, "_command", lambda: started.append(1) or command)
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "still indexed")
    for _ in range(2):
        assert "still indexed" in run(p, ContentExtractor())[0].text
    assert len(started) == 1 and "無法啟動 PDF 子程序" in caplog.text


def test_child_that_hangs_while_starting_is_given_up(monkeypatch):
    monkeypatch.setattr(pdf_process, "START_S", 2)
    monkeypatch.setattr(pdf_process, "_command", lambda: [sys.executable, "-c", "import time; time.sleep(20)"])
    start = time.monotonic()
    assert pdf_process.parse("info", reader(), lambda _: "here") == "here"
    assert time.monotonic() - start < 15


def test_child_stops_when_idle(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf_process, "IDLE_S", 0.5)
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "x")
    run(p, PdfExtractor())
    proc = pdf_process._idle[0].proc
    assert proc.wait(20) is not None
    assert run(p, PdfExtractor())[1].error is None  # 之後需要時再啟動


def test_child_stops_with_the_parent():
    """服務被強制結束時，解析到一半的子程序不能留下來（安裝程式升級時會鎖住檔案）。"""
    code = ("import os, sys, subprocess, threading, time\n"
            "from fileatlas.extractors import pdf_process as p\n"
            f"p._command = lambda: [sys.executable, '-P', '-c', {STUB!r}]\n"
            "import io\nfrom fileatlas.extractors.reader import BoundedReader\n"
            "busy, real = threading.Event(), p._Worker.parse\n"
            "p._Worker.parse = lambda *a: (busy.set(), real(*a))\n"
            "threading.Thread(target=lambda: p.parse('hang', BoundedReader(io.BytesIO(b'x'), 1, 1), None), daemon=True).start()\n"
            "busy.wait()\n"
            "print('ready', flush=True); time.sleep(0.5); os._exit(0)\n")
    # 子程序拿著同一個 stderr 管線，它結束後才讀得到結尾
    code = code.replace("import io\n", "import io\nq = subprocess.Popen\n"
                        "subprocess.Popen = lambda *a, **k: q(*a, **(k | {'stderr': 2}))\n", 1)
    start = time.monotonic()
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60)
    assert b"ready" in done.stdout and time.monotonic() - start < 40


def test_child_of_the_windowed_program_uses_the_console_one(tmp_path, monkeypatch):
    """無視窗版的標準輸出入不能通訊。"""
    from fileatlas.platform import service

    for n in ("fileatlas.exe", "fileatlasw.exe"):
        (tmp_path / n).write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "fileatlasw.exe"))
    assert service.console_command(pdf_process.ARG) == Command(str(tmp_path / "fileatlas.exe"), (pdf_process.ARG,))


def test_sleeping_computer_does_not_use_up_the_time(stub, monkeypatch):
    """Windows 的時鐘在電腦睡眠時照走；醒來就當成逾時的話，正常的檔案會一直留著錯誤。"""
    asleep = []
    assert pdf_process.parse("noisy", reader(), here) == "ok"
    monkeypatch.setattr(pdf_process, "time", SimpleNamespace(
        sleep=time.sleep, monotonic=lambda: time.monotonic() + 36_000 * len(asleep)))
    threading.Timer(1, lambda: asleep.append(1)).start()
    assert pdf_process.parse("nap", reader(), here) == "ok" and asleep


def test_timeout_does_not_hit_the_next_file(stub, monkeypatch):
    """正要判定逾時的時候剛好解析完：不能把已經換成下一個檔案的子程序結束掉。"""
    waiting, finished = threading.Event(), threading.Event()

    def monotonic():
        if threading.current_thread().name == "fileatlas-pdf" and waiting.is_set() and not finished.is_set():
            finished.wait(20)
            return time.monotonic() + 36_000
        return time.monotonic()

    assert pdf_process.parse("noisy", reader(), here) == "ok"
    monkeypatch.setattr(pdf_process, "time", SimpleNamespace(sleep=time.sleep, monotonic=monotonic))
    waiting.set()
    assert pdf_process.parse("nap", reader(), here) == "ok"
    finished.set()
    assert pdf_process.parse("nap", reader(), here) == "ok"


@pytest.mark.parametrize("op", ["lost", "hog"])
def test_out_of_memory_does_not_affect_the_next_file(stub, op):
    """記憶體不足的子程序可能留著碎片，或還有沒取走的內容。"""
    if op == "hog" and sys.platform == "darwin":
        pytest.skip("macOS 沒有可用的記憶體上限")
    with pytest.raises(Exception, match="記憶體"):
        pdf_process.parse(op, reader(), here)
    assert not pdf_process._idle
    assert pdf_process.parse("noisy", reader(), here) == "ok"


def test_late_content_is_not_taken_for_another_part(stub):
    """某一頁記憶體不足而略過後，晚到的內容不能當成下一次要求的內容。"""
    data = b"a" * 8192 + b"b" * 8192
    assert pdf_process.parse("swallow", reader(data), here) == "b" * 10
    assert pdf_process.parse("noisy", reader(), here) == "ok"


def test_skipped_page_out_of_memory_replaces_the_child(tmp_path, monkeypatch):
    code = ("from fileatlas.extractors import pdf_process as p\n"
            "from pypdf import PageObject\n"
            "def no_memory(*a, **k): raise MemoryError\n"
            "PageObject.extract_text = no_memory\n"
            "p.serve()\n")
    monkeypatch.setattr(pdf_process, "_command", lambda: [sys.executable, "-P", "-c", code])
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "x")
    assert run(p, ContentExtractor())[1].data["truncated"] is True
    assert not pdf_process._idle


def test_slow_file_does_not_hold_up_the_others(stub):
    """大檔案或慢的網路磁碟不能讓其他 PDF 都停著等；同時執行的子程序也要有上限，記憶體才不會一直增加。"""
    for _ in range(2):  # 先啟動好，不把啟動時間算進去
        threads = [threading.Thread(target=pdf_process.parse, args=("nap", reader(), here)) for _ in range(5)]
        for t in threads:
            t.start()
        time.sleep(0.5)
        start = time.monotonic()
        for t in threads:
            t.join()
        assert len(pdf_process._idle) == pdf_process.MAX_WORKERS == 2
    assert time.monotonic() - start < 8  # 一次一個要 10 秒


@pytest.mark.skipif(sys.platform == "win32", reason="systemd 只在 Linux")
def test_stopping_the_service_does_not_fail_the_file_being_read(stub):
    """systemd 停止服務時也會把 SIGTERM 送給子程序；主程序還在收尾，不能因此把正常的檔案記成錯誤。"""
    assert pdf_process.parse("noisy", reader(), here) == "ok"
    pid = pdf_process._idle[0].proc.pid
    threading.Timer(0.5, lambda: os.kill(pid, signal.SIGTERM)).start()
    assert pdf_process.parse("nap", reader(), here) == "ok"


@pytest.mark.skipif(sys.platform != "win32" or sys.prefix == sys.base_prefix, reason="只有 Windows 的虛擬環境")
def test_works_when_the_service_runs_outside_the_virtual_environment(tmp_path):
    """uv 環境的常駐用原本的 Python 加上虛擬環境的套件執行（background_command），子程序也要找得到套件。"""
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "x")
    packages = str(Path(sys.prefix) / "Lib" / "site-packages")
    code = (f"import site; site.addsitedir({packages!r})\n"
            "from fileatlas.extractors import pdf_process as p\n"
            "from fileatlas.extractors.reader import BoundedReader\n"
            f"f = open({str(p)!r}, 'rb')\n"
            "print(p.parse('info', BoundedReader(f, 10**6, 10**6), lambda _: 'here'))\n")
    res = subprocess.run([str(Path(sys.base_prefix) / "python.exe"), "-P", "-c", code], capture_output=True, text=True,
                         timeout=90, check=False)
    assert "'pages': 1" in res.stdout, res.stdout + res.stderr
