"""真正的 cifs 掛載（M12，D35）：CI 的 samba job 在 Linux 上起 Samba，把同一個共享掛兩次
（唯讀＝root、可寫＝exec_root），並以停止／啟動 smbd 模擬斷線。

需要的環境變數（沒設定就 skip）：
- FILEATLAS_TEST_CIFS_RO、FILEATLAS_TEST_CIFS_RW：同一個共享的唯讀與可寫掛載點
- FILEATLAS_TEST_CIFS_DOWN、FILEATLAS_TEST_CIFS_UP：讓共享斷線、恢復的指令（例如 sudo systemctl stop smbd）
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from fileatlas.executor import fsops
from fileatlas.executor.runner import Executor
from fileatlas.platform import fs
from fileatlas.services import plan_admin
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key
from fileatlas.services.masking import Masker
from fileatlas.store.models import Plan
from tests.conftest import write_file
from tests.integration.test_executor import op_states

pytestmark = pytest.mark.cifs

_ENV = ("FILEATLAS_TEST_CIFS_RO", "FILEATLAS_TEST_CIFS_RW", "FILEATLAS_TEST_CIFS_DOWN", "FILEATLAS_TEST_CIFS_UP")


def _sh(cmd: str) -> None:
    subprocess.run(cmd, shell=True, check=True, timeout=60)


def _wait_reachable(path: str, seconds: float = 90) -> None:
    """smbd 恢復後 cifs 要重新連線，期間的操作會失敗；等到能列舉為止。"""
    deadline = time.monotonic() + seconds
    while True:
        try:
            os.listdir(path)
            return
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


class Share:
    def __init__(self, ro: Path, rw: Path, down: str, up: str) -> None:
        self.ro, self.rw, self._down, self._up = ro, rw, down, up
        self.is_down = False

    def down(self) -> None:
        _sh(self._down)
        self.is_down = True

    def up(self) -> None:
        _sh(self._up)
        self.is_down = False
        _wait_reachable(str(self.rw))
        _wait_reachable(str(self.ro))


@pytest.fixture
def share():
    if not all(os.environ.get(k) for k in _ENV):
        pytest.skip("未設定 FILEATLAS_TEST_CIFS_*（只在 CI 的 samba job 執行）")
    case = f"case-{uuid.uuid4().hex[:8]}"  # 每個測試用共享裡自己的子資料夾
    sh = Share(Path(os.environ["FILEATLAS_TEST_CIFS_RO"]) / case, Path(os.environ["FILEATLAS_TEST_CIFS_RW"]) / case,
               os.environ["FILEATLAS_TEST_CIFS_DOWN"], os.environ["FILEATLAS_TEST_CIFS_UP"])
    write_file(sh.rw / "inbox" / "a.txt", "aaa")
    write_file(sh.rw / "inbox" / "b.txt", "bbbb")
    for i in range(30):
        write_file(sh.rw / "photos" / f"d{i:02d}" / "p.jpg", "jpg")
    write_file(sh.rw / "keep.txt", "keep")
    yield sh
    if sh.is_down:
        sh.up()
    shutil.rmtree(sh.rw, ignore_errors=True)


def test_scan_through_a_read_only_mount_records_cifs(share, make_atlas):
    run = make_atlas(share.ro).scan()
    assert run.status == "succeeded"
    assert (run.fs_type, run.fs_network) == ("cifs", True)


def test_share_gone_before_scan_aborts_without_deleting(share, make_atlas):
    atlas = make_atlas(share.ro, network_error_limit=2, list_timeout_seconds=20)
    assert atlas.scan().status == "succeeded"
    before = atlas.paths()
    share.down()
    run = atlas.scan()
    assert run.status == "failed"
    assert atlas.paths() == before  # 看不到的項目不能被記成刪除


def test_disconnect_in_the_middle_of_a_scan_aborts_without_deleting(share, make_atlas, monkeypatch):
    atlas = make_atlas(share.ro, network_error_limit=2, list_timeout_seconds=20)
    assert atlas.scan().status == "succeeded"
    before = atlas.paths()
    real, calls = fs.list_dir, {"n": 0}

    def drop_after_root(os_dir, *args, **kw):
        calls["n"] += 1
        if calls["n"] == 2:  # 根目錄已列舉完，開始往下走時斷線
            share.down()
        return real(os_dir, *args, **kw)

    monkeypatch.setattr(fs, "list_dir", drop_after_root)
    run = atlas.scan(full=True)
    assert run.status == "failed"
    assert atlas.paths() == before


@pytest.fixture
def plans(share, make_atlas):
    """root＝唯讀掛載、exec_root＝可寫掛載：同一個共享的兩個掛載。"""
    atlas = make_atlas(share.ro, max_mode="full", exec_root=share.rw)
    assert atlas.scan().status == "succeeded"
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, key = create_key(s, "agent", None, "full", "clear", False)

    def plan(ops):
        r = svc.invoke("propose_plan", key, "test", target="t", title="t", ops=ops)
        with atlas.sf() as s:
            plan_admin.approve(s, r["plan_id"])
        return r["plan_id"]

    return atlas, plan, Executor(atlas.sf, atlas.settings)


def test_two_mounts_of_the_same_share_pass_the_item_check(share, plans):
    _atlas, plan, ex = plans
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    # inode 一併比對：同一個共享的兩個 cifs 掛載（serverino）回報相同的 inode
    assert ex.execute(pid) == "succeeded"
    assert (share.ro / "a.txt").exists()


def test_disconnect_during_execution_waits_for_recovery(share, plans, monkeypatch):
    atlas, plan, ex = plans
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""},
                {"op": "move", "source": "inbox/b.txt", "dest_dir": ""}])
    real, calls = fsops.move, {"n": 0}

    def drop_before_second(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            share.down()
        return real(src, dst)

    monkeypatch.setattr(fsops, "move", drop_before_second)
    assert ex.execute(pid) == "executing"
    assert op_states(atlas, pid) == [("move", "done"), ("move", "running")]

    reports = ex.recover()  # 共享還沒回來：不處理
    assert reports[0][1] is None
    assert op_states(atlas, pid) == [("move", "done"), ("move", "running")]

    share.up()
    ex.recover()
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "partially_done"
    assert op_states(atlas, pid) == [("move", "done"), ("move", "failed")]
    assert (share.rw / "a.txt").exists() and (share.rw / "inbox" / "b.txt").exists()
