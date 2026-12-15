"""背景常駐真的註冊到作業系統（Windows 工作排程器、macOS launchd、Linux systemd --user）。

會改動執行者的排程工作／使用者服務，所以只在設定 FILEATLAS_TEST_SERVICE=1 時執行（CI 的 exe、macos-exe 與 systemd job）。
使用與正式名稱不同的工作名稱，不會動到使用者已安裝的 FileAtlas。
"""

from __future__ import annotations

import os
import sys
import time

import pytest

from fileatlas.platform import service

pytestmark = [
    pytest.mark.service,
    pytest.mark.skipif(os.environ.get("FILEATLAS_TEST_SERVICE") != "1", reason="未設定 FILEATLAS_TEST_SERVICE=1"),
]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 工作排程器")
def test_windows_task_is_registered_and_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "TASK_NAME", "FileAtlas-test")
    cmd = service.Command(os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe"), ("/c", "exit", "0"))
    try:
        service.windows_install(cmd, tmp_path, start=False)
        assert service.windows_state() == "Ready"
    finally:
        service.windows_uninstall()
    assert service.windows_state() is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="systemd --user")
def test_systemd_user_service_runs_and_is_removed(monkeypatch):
    monkeypatch.setattr(service, "UNIT_NAME", "fileatlas-test.service")
    try:
        path = service.systemd_install(service.Command("/bin/sleep", ("300",)), start=True)
        assert path.is_file()
        for _ in range(20):
            if service.systemd_state() == "active":
                break
            time.sleep(0.5)
        assert service.systemd_state() == "active"
    finally:
        service.systemd_uninstall()
    assert service.systemd_state() is None


@pytest.mark.skipif(sys.platform != "darwin", reason="launchd")
def test_launch_agent_runs_and_is_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "AGENT_LABEL", "com.github.hodzadkiel.fileatlas-test")
    monkeypatch.setattr(service, "data_dir", lambda: tmp_path)
    try:
        path = service.launchd_install(service.Command("/bin/sleep", ("300",)), start=True)
        assert path.is_file()
        for _ in range(20):
            if service.launchd_state() == "running":
                break
            time.sleep(0.5)
        assert service.launchd_state() == "running"
    finally:
        service.launchd_uninstall()
    assert service.launchd_state() is None
