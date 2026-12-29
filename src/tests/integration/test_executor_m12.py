"""M12 B：Executor 在共享儲存上的安全措施。

- min_idle_minutes：別人正在上傳或編輯的項目不動（提出與執行各檢查一次）
- root／exec_root 逐項一致性：兩個掛載不是同一份資料時，連根目錄看起來一樣的情況也要擋下
- 可設定的隔離區位置
- 執行中共享斷線：停下、留給 D26 復原，而且復原要等掛載恢復
- undo 中共享斷線：比照執行，復原依實況判斷那一步還原了沒有
"""

from __future__ import annotations

import errno
import os
import shutil
import sys
import time

import pytest
from sqlalchemy import select

from fileatlas.executor import fsops, quarantine
from fileatlas.executor import runner as runner_mod
from fileatlas.executor.runner import Executor
from fileatlas.services import plan_admin
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key
from fileatlas.services.errors import BadRequest
from fileatlas.services.masking import Masker
from fileatlas.store.models import Entry, Plan, PlanOp, QuarantineItem, ScanRun
from tests.conftest import OLD_NS, write_file
from tests.integration.test_executor import op_states


@pytest.fixture
def ws(tmp_path, make_atlas):
    root = tmp_path / "ws"
    write_file(root / "inbox" / "a.txt", "aaa")
    write_file(root / "inbox" / "sub" / "c.txt", "c")
    write_file(root / "keep.txt", "keep")
    for d in (root / "inbox" / "sub", root / "inbox"):  # 資料夾也設成很久以前，才不會被閒置檢查擋下
        os.utime(d, ns=(OLD_NS, OLD_NS))
    atlas = make_atlas(root, max_mode="full")
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, key = create_key(s, "agent", None, "full", "clear", False)

    def plan(ops):
        r = svc.invoke("propose_plan", key, "test", target="t", title="t", ops=ops)
        with atlas.sf() as s:
            plan_admin.approve(s, r["plan_id"])
        return r["plan_id"]

    def configure(**kw):
        atlas.reconfigure(max_mode="full", **kw)
        return Executor(atlas.sf, atlas.settings)

    return atlas, root, plan, configure


def plan_row(atlas, pid):
    with atlas.sf() as s:
        p = s.get(Plan, pid)
        return p.status, p.notes or ""


# ---- min_idle_minutes ---------------------------------------------------------


def test_recently_modified_file_cannot_be_proposed(ws):
    atlas, root, plan, configure = ws
    write_file(root / "fresh.txt", "new", mtime_ns=time.time_ns())  # 剛上傳完
    configure(min_idle_minutes=10)
    atlas.scan()
    with pytest.raises(BadRequest, match="10 分鐘內有修改"):
        plan([{"op": "move", "source": "fresh.txt", "dest_dir": "inbox"}])
    plan([{"op": "move", "source": "keep.txt", "dest_dir": "inbox"}])  # 舊檔照常可以


def test_folder_is_busy_when_anything_inside_was_just_modified(ws):
    atlas, root, plan, configure = ws
    write_file(root / "inbox" / "sub" / "c.txt", "cc", mtime_ns=time.time_ns())
    os.utime(root / "inbox" / "sub", ns=(OLD_NS, OLD_NS))
    os.utime(root / "inbox", ns=(OLD_NS, OLD_NS))
    configure(min_idle_minutes=10)
    atlas.scan()
    # 資料夾本身很舊，但底下有人剛改過檔案：整個資料夾都不該被搬
    with pytest.raises(BadRequest, match="分鐘內有修改"):
        plan([{"op": "rename", "source": "inbox", "name": "x"}])


def test_folder_that_became_busy_after_approval_is_not_moved(ws):
    _atlas, root, plan, configure = ws
    ex = configure(min_idle_minutes=10)
    pid = plan([{"op": "rename", "source": "inbox", "name": "archive"}])
    write_file(root / "inbox" / "uploading.part", "…", mtime_ns=time.time_ns())  # 核准後有人開始上傳
    assert ex.execute(pid) == "failed"
    assert (root / "inbox").is_dir() and not (root / "archive").exists()


def test_idle_check_is_off_by_default(ws):
    atlas, root, plan, configure = ws
    write_file(root / "fresh.txt", "new", mtime_ns=time.time_ns())
    ex = configure()
    atlas.scan()
    pid = plan([{"op": "move", "source": "fresh.txt", "dest_dir": "inbox"}])
    assert ex.execute(pid) == "succeeded"


# ---- root／exec_root 逐項一致性（D33）------------------------------------------


def test_exec_root_whose_item_differs_is_refused_even_if_top_level_matches(ws, tmp_path):
    atlas, root, plan, configure = ws
    copy = tmp_path / "copy"
    shutil.copytree(root, copy)  # copy2 保留 mtime：根目錄子項的比對會通過
    write_file(copy / "inbox" / "a.txt", "different size")
    ex = configure(exec_root=copy, inode_stable=False)
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    assert ex.execute(pid) == "failed"
    _status, notes = plan_row(atlas, pid)
    assert "inbox/a.txt" in notes and "大小或修改時間不同" in notes
    assert (copy / "inbox" / "a.txt").exists() and not (copy / "a.txt").exists()


def test_identical_copy_is_told_apart_by_inode(ws, tmp_path):
    atlas, root, plan, configure = ws
    copy = tmp_path / "copy"
    shutil.copytree(root, copy)  # 內容、大小、mtime 都相同，但不是同一份資料
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    assert configure(exec_root=copy).execute(pid) == "failed"
    assert "inode 不同" in plan_row(atlas, pid)[1]
    assert not (copy / "a.txt").exists()


def test_inode_is_not_compared_when_target_says_it_is_unstable(ws, tmp_path):
    _atlas, root, plan, configure = ws
    copy = tmp_path / "copy"
    shutil.copytree(root, copy)
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    # 兩個掛載回報的 inode 不可靠時（例如 cifs noserverino），只能靠大小與 mtime
    assert configure(exec_root=copy, inode_stable=False).execute(pid) == "succeeded"
    assert (copy / "a.txt").exists()


# ---- 隔離區位置 ---------------------------------------------------------------


def test_quarantine_dir_is_configurable_and_never_indexed(ws):
    atlas, root, plan, configure = ws
    ex = configure(quarantine_dir="_admin/trash")
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "succeeded"
    moved = root / "_admin" / "trash" / str(pid) / "inbox" / "a.txt"
    assert moved.read_text() == "aaa"
    atlas.scan()
    assert atlas.entry(f"_admin/trash/{pid}/inbox/a.txt") is None
    assert atlas.entry("_admin") is not None  # 只排除隔離區本身，不排除它的上層
    if sys.platform == "win32":
        import stat

        assert os.stat(root / "_admin" / "trash").st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN


def test_items_quarantined_before_moving_the_quarantine_can_still_be_purged(ws):
    atlas, root, plan, configure = ws
    ex = configure()
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "succeeded"
    configure(quarantine_dir="_admin/trash")
    with atlas.sf() as s:
        item = s.scalar(select(QuarantineItem))
        quarantine.purge(s, atlas.settings, item)
    assert not (root / ".fileatlasdelete" / str(pid) / "inbox" / "a.txt").exists()


@pytest.mark.parametrize("bad", ["../outside", "/abs", "C:/x", "a/../b"])
def test_quarantine_dir_must_stay_inside_the_root(ws, bad):
    _atlas, _root, _plan, configure = ws
    with pytest.raises(ValueError, match="quarantine_dir"):
        configure(quarantine_dir=bad)


# ---- 執行中共享斷線 -----------------------------------------------------------


def _drop_share_on_move(monkeypatch, after_calls: int = 0, moved: bool = False) -> None:
    """第 after_calls 次之後的搬移遇到斷線；moved=True 表示伺服器其實已完成搬移、只是回應沒送回來。"""
    real, calls = fsops.move, {"n": 0}

    def fake(src, *args):
        calls["n"] += 1
        if calls["n"] > after_calls:
            if moved:
                real(src, *args)
            raise OSError(errno.ETIMEDOUT, "Connection timed out", src)
        return real(src, *args)

    monkeypatch.setattr(fsops, "move", fake)


def test_network_error_stops_the_plan_and_leaves_it_for_recovery(ws, monkeypatch):
    atlas, root, plan, configure = ws
    ex = configure()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""},
                {"op": "move", "source": "keep.txt", "dest_dir": "inbox"}])
    _drop_share_on_move(monkeypatch, after_calls=1)
    # 不能當一般失敗：斷線時無法確認這一步做了沒，交給復原依實況判斷；也不能繼續下一步
    assert ex.execute(pid) == "executing"
    assert op_states(atlas, pid) == [("move", "done"), ("move", "running")]
    with atlas.sf() as s:
        assert "共享斷線" in s.scalar(select(PlanOp.error).where(PlanOp.plan_id == pid, PlanOp.seq == 2))

    monkeypatch.undo()
    reports = ex.recover()  # 心跳已清空：不必等 10 分鐘
    assert reports[0][1] == "t"
    assert plan_row(atlas, pid)[0] == "partially_done"
    assert op_states(atlas, pid) == [("move", "done"), ("move", "failed")]
    assert (root / "a.txt").exists() and (root / "keep.txt").exists()


def test_recovery_waits_until_the_share_is_back(ws, monkeypatch):
    atlas, root, plan, configure = ws
    ex = configure()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    _drop_share_on_move(monkeypatch)
    assert ex.execute(pid) == "executing"

    def gone(path):
        raise OSError(errno.ENOTCONN, "Transport endpoint is not connected", path)

    # 掛載還沒回來時判斷，來源與目的地都「不存在」，會被誤判為需要人工處理
    monkeypatch.setattr(runner_mod, "disk_total_bytes", gone)
    reports = ex.recover()
    assert reports[0][1] is None and "掛載消失" in reports[0][0]
    assert plan_row(atlas, pid)[0] == "executing"
    assert op_states(atlas, pid) == [("move", "running")]

    monkeypatch.undo()
    ex.recover()
    assert plan_row(atlas, pid)[0] == "failed"
    assert (root / "inbox" / "a.txt").exists()


def test_share_that_came_back_unmounted_is_detected_before_executing(ws, monkeypatch):
    atlas, root, plan, configure = ws
    ex = configure()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    with atlas.sf() as s:  # 上次掃描時是網路檔案系統
        s.scalar(select(ScanRun).order_by(ScanRun.id.desc())).fs_network = True
        s.commit()
    monkeypatch.setattr(runner_mod, "is_network_path", lambda path: False)
    assert ex.execute(pid) == "failed"
    assert "沒有掛上" in plan_row(atlas, pid)[1]
    assert (root / "inbox" / "a.txt").exists()


# ---- undo 中斷線 ----------------------------------------------------------------


def test_undo_network_error_stops_and_recovery_keeps_the_step_undoable(ws, monkeypatch):
    atlas, root, plan, configure = ws
    ex = configure()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""},
                {"op": "move", "source": "keep.txt", "dest_dir": "inbox"}])
    assert ex.execute(pid) == "succeeded"
    _drop_share_on_move(monkeypatch)
    # 逆序還原：第 2 步斷線，不能當成 undo 失敗，第 1 步也不能接著還原
    assert ex.undo(pid) == "executing"
    assert op_states(atlas, pid) == [("move", "done"), ("move", "running")]
    assert "還原中斷線" in plan_row(atlas, pid)[1]

    monkeypatch.undo()
    ex.recover()
    # 檔案仍在執行後的位置：這一步回到 done，之後可以再 undo
    assert op_states(atlas, pid) == [("move", "done"), ("move", "done")]
    assert plan_row(atlas, pid)[0] == "succeeded"
    assert ex.undo(pid) == "undone"
    assert (root / "inbox" / "a.txt").exists() and (root / "keep.txt").exists()


def test_undo_that_finished_on_the_server_before_the_disconnect_is_recorded(ws, monkeypatch):
    atlas, root, plan, configure = ws
    ex = configure()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    assert ex.execute(pid) == "succeeded"
    _drop_share_on_move(monkeypatch, moved=True)
    assert ex.undo(pid) == "executing"

    monkeypatch.undo()
    ex.recover()
    assert op_states(atlas, pid) == [("move", "undone")]
    assert plan_row(atlas, pid)[0] == "undone"
    assert (root / "inbox" / "a.txt").exists()
    with atlas.sf() as s:  # 索引補記回原位，不必等下一次掃描
        assert s.get(Entry, s.scalar(select(PlanOp.entry_id).where(PlanOp.plan_id == pid))).rel_path == "inbox/a.txt"


def test_undo_of_a_replace_cut_in_half_puts_the_old_file_back(ws, monkeypatch):
    atlas, root, plan, configure = ws
    write_file(root / "a.txt", "old")
    os.utime(root / "a.txt", ns=(OLD_NS, OLD_NS))
    ex = configure(replaceable=[{"ext": ["txt"]}])
    atlas.scan()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])
    assert ex.execute(pid) == "succeeded"
    # 新檔已搬回 inbox，要把舊檔從隔離區放回時斷線
    _drop_share_on_move(monkeypatch, after_calls=1)
    assert ex.undo(pid) == "executing"
    assert not (root / "a.txt").exists()

    monkeypatch.undo()
    ex.recover()
    assert op_states(atlas, pid) == [("move", "undone")]
    assert (root / "a.txt").read_text() == "old" and (root / "inbox" / "a.txt").read_text() == "aaa"
    with atlas.sf() as s:
        assert s.scalar(select(QuarantineItem.restored_at).where(QuarantineItem.plan_id == pid)) is not None


def test_undo_of_a_remove_restored_before_the_disconnect_is_recorded(ws, monkeypatch):
    atlas, root, plan, configure = ws
    ex = configure()
    pid = plan([{"op": "remove", "source": "keep.txt"}])
    assert ex.execute(pid) == "succeeded"
    _drop_share_on_move(monkeypatch, moved=True)
    assert ex.undo(pid) == "executing"

    monkeypatch.undo()
    ex.recover()
    assert op_states(atlas, pid) == [("remove", "undone")]
    assert (root / "keep.txt").read_text() == "keep"
    with atlas.sf() as s:
        assert s.scalar(select(QuarantineItem.restored_at).where(QuarantineItem.plan_id == pid)) is not None
