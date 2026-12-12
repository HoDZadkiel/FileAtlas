"""網路檔案系統（D35）的檔案系統層：錯誤分類、目錄列舉逾時、讀取節流。"""

from __future__ import annotations

import errno
import threading
import time

import pytest

from fileatlas.extractors.reader import Throttle
from fileatlas.platform import fs


def _winerror(code: int) -> OSError:
    # 在非 Windows 平台也能測：只設 winerror 屬性，errno 用不相干的值
    exc = OSError(errno.EINVAL, "simulated")
    exc.winerror = code
    return exc


@pytest.mark.parametrize("code", ["ETIMEDOUT", "ENOTCONN", "EHOSTDOWN", "ECONNRESET", "ESTALE"])
def test_connection_errnos_are_network(code):
    # 斷線、主機離線、SMB/NFS 控制代碼失效：這些都只會來自網路，連續發生時要中止 run
    assert fs.classify_os_error(OSError(getattr(errno, code), "x")) == "network"


@pytest.mark.parametrize("code", [53, 64, 67, 121])
def test_windows_network_errors_are_network(code):
    # BAD_NETPATH、NETNAME_DELETED（共享中斷）、BAD_NET_NAME、SEM_TIMEOUT
    assert fs.classify_os_error(_winerror(code)) == "network"


def test_eio_stays_io_because_local_disks_raise_it_too():
    # 本機壞軌也會 EIO；算成 network 會讓本機掃描因磁碟問題被誤判為斷線
    assert fs.classify_os_error(OSError(errno.EIO, "x")) == "io"


def test_permission_and_vanished_keep_their_meaning():
    assert fs.classify_os_error(PermissionError(errno.EACCES, "x")) == "permission"
    assert fs.classify_os_error(FileNotFoundError(errno.ENOENT, "x")) == "vanished"


def test_listing_that_hangs_raises_listtimeout_instead_of_blocking(monkeypatch, tmp_path):
    release = threading.Event()

    def hang(*_a, **_k):
        release.wait(10)  # 模擬卡在網路 I/O 的 scandir
        return [], []

    monkeypatch.setattr(fs, "list_dir", hang)
    t0 = time.monotonic()
    try:
        with pytest.raises(fs.ListTimeout):
            fs.list_dir_timeout(str(tmp_path), 0.2)
        assert time.monotonic() - t0 < 2  # 沒有等卡住的執行緒
    finally:
        release.set()


def test_listing_errors_are_reraised_in_caller_thread(monkeypatch, tmp_path):
    def broken(*_a, **_k):
        raise OSError(errno.ENOTCONN, "not connected")

    monkeypatch.setattr(fs, "list_dir", broken)
    with pytest.raises(OSError) as ei:
        fs.list_dir_timeout(str(tmp_path), 5)
    assert fs.classify_os_error(ei.value) == "network"


def test_listing_within_timeout_returns_entries(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    entries, errors = fs.list_dir_timeout(str(tmp_path), 5)
    assert [e.name for e in entries] == ["a.txt"] and errors == []


def test_throttle_spreads_reads_over_time():
    # 1000 B/s：第一次立即，之後每 100 bytes 要等 0.1 秒
    th = Throttle(1000)
    t0 = time.monotonic()
    for _ in range(4):
        th.consume(100)
    assert time.monotonic() - t0 >= 0.29


def test_throttle_is_shared_between_threads():
    # 兩個擷取執行緒共用同一個上限，總速度不會變成兩倍
    th = Throttle(1000)
    t0 = time.monotonic()
    workers = [threading.Thread(target=lambda: [th.consume(100) for _ in range(2)]) for _ in range(2)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    assert time.monotonic() - t0 >= 0.29
