"""PDF 在另一個程序解析：解析時出任何狀況，只影響那一個檔案；讀檔仍由主程序負責。"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import time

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
p._ops = lambda: ops | dict(crash=crash, hang=hang, hog=hog, noisy=noisy, env=env)
p.serve()
"""


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    def stop():
        with pdf_process._lock:
            if pdf_process._worker is not None:
                pdf_process._worker.close()
                pdf_process._worker = None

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
    first = pdf_process._worker.proc.pid
    assert "Quarterly revenue" in run(p, ContentExtractor())[0].text
    assert pdf_process._worker.proc.pid == first != os.getpid()  # 不必每個檔案都重新啟動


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
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "next file")
    assert "next file" in run(p, ContentExtractor())[0].text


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
    w = pdf_process._worker
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "ok")
    assert run(p, PdfExtractor())[1].data["pages"] == 1 and pdf_process._worker is w


@pytest.mark.parametrize("command", [["fileatlas-no-such-program"], [sys.executable, "-c", "pass"]])
def test_parses_here_when_the_child_cannot_start(tmp_path, monkeypatch, caplog, command):
    """環境問題不能讓每個 PDF 都記成錯誤（檔案沒變就不會再試）；要留下警告，也不要每個檔案都重試。"""
    started = []
    monkeypatch.setattr(pdf_process, "_command", lambda: started.append(1) or command)
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "still indexed")
    for _ in range(2):
        assert "still indexed" in run(p, ContentExtractor())[0].text
    assert len(started) == 1 and "無法啟動 PDF 子程序" in caplog.text


def test_child_stops_when_idle(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf_process, "IDLE_S", 0.5)
    p = doc_samples.pdf_with_text(tmp_path / "a.pdf", "x")
    run(p, PdfExtractor())
    proc = pdf_process._worker.proc
    assert proc.wait(20) is not None
    assert run(p, PdfExtractor())[1].error is None  # 之後需要時再啟動


def test_child_stops_with_the_parent():
    """服務被強制結束時，解析到一半的子程序不能留下來（安裝程式升級時會鎖住檔案）。"""
    code = ("import os, sys, subprocess, threading, time\n"
            "from fileatlas.extractors import pdf_process as p\n"
            f"p._command = lambda: [sys.executable, '-P', '-c', {STUB!r}]\n"
            "import io\nfrom fileatlas.extractors.reader import BoundedReader\n"
            "threading.Thread(target=lambda: p.parse('hang', BoundedReader(io.BytesIO(b'x'), 1, 1), None), daemon=True).start()\n"
            "while p._worker is None: time.sleep(0.05)\n"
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
