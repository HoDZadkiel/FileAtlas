"""網路檔案系統上的掃描（D35）：斷線、掛載消失與逾時都要中止 run，且不能把看不到的項目記成刪除。

真正的 cifs 掛載由 CI 的 Samba 整合測試涵蓋；這裡以替換檔案系統層的方式注入錯誤。
"""

from __future__ import annotations

import errno
import os
import threading
import time

from fileatlas.platform import fs
from fileatlas.surveyor import runner as runner_mod
from tests.conftest import write_file
from tests.integration.test_scan import BASE_PATHS


def _as_network(monkeypatch, network=True, fstype="cifs"):
    monkeypatch.setattr(runner_mod, "is_network_path", lambda _p: network)
    monkeypatch.setattr(runner_mod, "filesystem_type", lambda _p: fstype)


def _fail_dirs(monkeypatch, names, exc_factory):
    real = fs.list_dir

    def flaky(os_dir, *args):
        if os.path.basename(os_dir) in names:
            raise exc_factory(os_dir)
        return real(os_dir, *args)

    monkeypatch.setattr(fs, "list_dir", flaky)  # 網路檔案系統上 runner 經 list_dir_timeout 呼叫
    monkeypatch.setattr(runner_mod, "list_dir", flaky)


def test_run_records_filesystem_type(tree, make_atlas, monkeypatch):
    _as_network(monkeypatch)
    run = make_atlas(tree).scan()
    assert run.status == "succeeded" and (run.fs_type, run.fs_network) == ("cifs", True)


def test_consecutive_network_errors_abort_without_deleting(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree, network_error_limit=2)
    atlas.scan()
    _as_network(monkeypatch)
    _fail_dirs(monkeypatch, {"docs", "photos"}, lambda p: OSError(errno.EHOSTDOWN, "host is down", p))
    run = atlas.scan()
    assert run.status == "failed" and "網路錯誤連續 2 次" in run.notes
    assert atlas.paths() == BASE_PATHS  # 斷線看不到的資料夾不能被當成刪除


def test_isolated_network_error_below_limit_only_skips_that_directory(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree, network_error_limit=2)
    atlas.scan()
    _as_network(monkeypatch)
    _fail_dirs(monkeypatch, {"photos"}, lambda p: OSError(errno.ETIMEDOUT, "timed out", p))
    run = atlas.scan()
    assert run.status == "succeeded" and run.errors == 1 and run.deleted == 0
    assert atlas.paths() == BASE_PATHS


def _child_network_errors(monkeypatch, per_dir):
    """讓指定資料夾的列舉成功，但附帶 n 個子項的網路錯誤（例如 stat 時連線逾時）。"""
    real = fs.list_dir

    def partial(os_dir, *args):
        entries, errors = real(os_dir, *args)
        n = per_dir.get(os.path.basename(os_dir), 0)
        return entries, errors + [fs.EntryError(f"lost{i}", "network", "timed out") for i in range(n)]

    monkeypatch.setattr(fs, "list_dir", partial)


def test_successful_listing_resets_the_error_streak(tree, make_atlas, monkeypatch):
    # 零星的網路錯誤之間只要有成功的列舉，就不是斷線：各 1 個錯誤、門檻 2，不能中止
    atlas = make_atlas(tree, network_error_limit=2)
    atlas.scan()
    _as_network(monkeypatch)
    _child_network_errors(monkeypatch, {"docs": 1, "photos": 1})
    run = atlas.scan()
    assert run.status == "succeeded" and run.errors == 2


def test_errors_without_a_successful_listing_in_between_abort(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree, network_error_limit=2)
    atlas.scan()
    _as_network(monkeypatch)
    _child_network_errors(monkeypatch, {"docs": 2})
    run = atlas.scan()
    assert run.status == "failed" and "網路錯誤連續 2 次" in run.notes
    assert atlas.paths() == BASE_PATHS


def test_share_not_mounted_anymore_is_detected_by_filesystem_change(tree, make_atlas, monkeypatch):
    # 共享沒掛上時，掛載點是本機上的一個資料夾，內容可能不是空的（例如殘留檔案）
    atlas = make_atlas(tree)
    _as_network(monkeypatch)
    assert atlas.scan().status == "succeeded"
    _as_network(monkeypatch, network=False, fstype="ext4")
    run = atlas.scan()
    assert run.status == "failed" and "掛載類型改變" in run.notes and "cifs" in run.notes
    assert atlas.paths() == BASE_PATHS


def test_zero_capacity_root_aborts(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree)
    atlas.scan()
    monkeypatch.setattr(runner_mod, "disk_total_bytes", lambda _p: 0)
    run = atlas.scan()
    assert run.status == "failed" and "容量為 0" in run.notes
    assert atlas.paths() == BASE_PATHS


def test_hung_directory_listing_aborts_the_run(tree, make_atlas, monkeypatch):
    atlas = make_atlas(tree, list_timeout_seconds=0.3)
    atlas.scan()
    _as_network(monkeypatch)
    release = threading.Event()
    real = fs.list_dir

    def hang_on_photos(os_dir, *args):
        if os.path.basename(os_dir) == "photos":
            release.wait(10)
        return real(os_dir, *args)

    monkeypatch.setattr(fs, "list_dir", hang_on_photos)
    try:
        t0 = time.monotonic()
        run = atlas.scan()
        assert time.monotonic() - t0 < 5
        assert run.status == "failed" and "目錄列舉超過" in run.notes
        assert atlas.paths() == BASE_PATHS
    finally:
        release.set()


def test_listing_timeout_only_applies_on_network_filesystems(tree, make_atlas, monkeypatch):
    # 本機掃描不經背景執行緒：沒有逾時，也不多付建立執行緒的成本
    atlas = make_atlas(tree, list_timeout_seconds=0.01)
    called = []
    monkeypatch.setattr(runner_mod, "list_dir_timeout", lambda *a, **k: called.append(a))
    _as_network(monkeypatch, network=False, fstype="ext4")
    assert atlas.scan().status == "succeeded" and called == []


def test_file_older_than_granularity_is_stable_without_skew(tree, make_atlas):
    write_file(tree / "fresh.txt", "x", mtime_ns=time.time_ns() - 5 * 10**9)
    atlas = make_atlas(tree)
    atlas.scan()
    assert not atlas.entry("fresh.txt").needs_recheck


def test_clock_skew_widens_the_recheck_window(tree, make_atlas):
    # 伺服器時鐘比本機慢時，剛寫入的檔案 mtime 看起來比實際舊；加上誤差後仍要標記為需要重新確認
    # 誤差遠大於檔案的時間：電腦忙碌時，建立資料庫與掃描可能要好幾秒
    write_file(tree / "fresh.txt", "x", mtime_ns=time.time_ns() - 60 * 10**9)
    atlas = make_atlas(tree, clock_skew_seconds=3600)
    atlas.scan()
    assert atlas.entry("fresh.txt").needs_recheck


def test_runs_show_tells_whether_the_scan_saw_a_network_share(tree, make_atlas, monkeypatch, tmp_path):
    # 使用者驗收掛載時，要能從 CLI 確認 FileAtlas 看到的是共享而不是底下的本機資料夾
    from typer.testing import CliRunner

    from fileatlas.cli import app

    _as_network(monkeypatch)
    atlas = make_atlas(tree)
    run = atlas.scan()
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets:\n  - name: t\n    root: {tree.as_posix()}\n", encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)
    out = CliRunner().invoke(app, ["-c", str(cfg), "runs", "show", str(run.id)]).output
    assert "檔案系統：cifs（網路）" in out
