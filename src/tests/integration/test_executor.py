"""Executor：唯一會改動被管理目錄的部件。驗證每種操作、失敗時停止、模式重新確認、互斥、undo、隔離區。"""

from __future__ import annotations

import os
import sys

import pytest
from sqlalchemy import select

from fileatlas.executor import quarantine
from fileatlas.executor.runner import Executor, ExecutorError, OpFailed
from fileatlas.services import plan_admin, webauth
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key, set_key_disabled
from fileatlas.services.masking import Masker
from fileatlas.store.models import Entry, EntryHistory, PlanOp, QuarantineItem, ScanRun
from tests.conftest import OLD_NS, write_file


@pytest.fixture
def ws(tmp_path, make_atlas):
    root = tmp_path / "ws"
    write_file(root / "inbox" / "a.txt", "aaa")
    write_file(root / "inbox" / "b.txt", "bbbb")
    write_file(root / "inbox" / "sub" / "c.txt", "c")
    write_file(root / "keep.txt", "keep")
    atlas = make_atlas(root, max_mode="full")
    atlas.scan()
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, key = create_key(s, "agent", None, "full", "clear", False)

    def plan(ops, approve=True):
        r = svc.invoke("propose_plan", key, "test", target="t", title="t", ops=ops)
        if approve and r["status"] == "pending_approval":
            with atlas.sf() as s:
                plan_admin.approve(s, r["plan_id"])
        return r["plan_id"]

    return atlas, root, plan, Executor(atlas.sf, atlas.settings)


def op_states(atlas, plan_id):
    with atlas.sf() as s:
        return [(o.op, o.status) for o in s.scalars(select(PlanOp).where(PlanOp.plan_id == plan_id).order_by(PlanOp.seq))]


# ---- 正常執行 -------------------------------------------------------------


def test_name_freed_by_an_earlier_step_can_be_approved_executed_and_undone(ws):
    """提出時允許沿用前面騰出的名稱，核准、執行與還原也要一致；否則 agent 提得出、使用者卻永遠核准不了。"""
    atlas, root, plan, ex = ws
    ids = {n: atlas.entry(f"inbox/{n}").id for n in ("a.txt", "b.txt", "sub")}
    pid = plan([
        {"op": "rename", "source": "inbox/a.txt", "name": "a-old.txt"},
        {"op": "rename", "source": "inbox/b.txt", "name": "a.txt"},
        {"op": "move", "source": "inbox/sub", "dest_dir": ""},
        {"op": "mkdir", "dest_dir": "inbox", "name": "sub"},
    ])
    assert ex.execute(pid) == "succeeded"
    assert (root / "inbox" / "a-old.txt").read_text() == "aaa" and (root / "inbox" / "a.txt").read_text() == "bbbb"
    assert atlas.entry("inbox/a.txt").id == ids["b.txt"] and atlas.entry("inbox/a-old.txt").id == ids["a.txt"]
    assert atlas.entry("sub").id == ids["sub"] and atlas.entry("inbox/sub").id != ids["sub"]
    # 名稱還被 b 佔用時，不能先單獨還原 a
    ex.undo(pid, op_seq=1)
    assert op_states(atlas, pid)[0] == ("rename", "done") and (root / "inbox" / "a.txt").read_text() == "bbbb"
    ex.undo(pid, op_seq=2)
    ex.undo(pid, op_seq=1)
    assert (root / "inbox" / "a.txt").read_text() == "aaa" and (root / "inbox" / "b.txt").read_text() == "bbbb"
    assert {n: atlas.entry(f"inbox/{n}").id for n in ("a.txt", "b.txt")} == {n: ids[n] for n in ("a.txt", "b.txt")}


def test_whole_plan_that_reuses_a_name_is_undone_in_reverse(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a-old.txt"},
                {"op": "rename", "source": "inbox/b.txt", "name": "A.txt"}])
    assert ex.execute(pid) == "succeeded"
    assert ex.undo(pid) == "undone"
    assert (root / "inbox" / "a.txt").read_text() == "aaa" and (root / "inbox" / "b.txt").read_text() == "bbbb"


def test_execute_all_operation_kinds_and_index_follows(ws):
    atlas, root, plan, ex = ws
    a_id, sub_id, c_id = (atlas.entry(p).id for p in ("inbox/a.txt", "inbox/sub", "inbox/sub/c.txt"))
    pid = plan([
        {"op": "mkdir", "dest_dir": "", "name": "done"},
        {"op": "move", "source": "inbox/sub", "dest_dir": "done"},
        {"op": "rename", "source": "inbox/a.txt", "name": "A-renamed.txt"},
        {"op": "remove", "source": "inbox/b.txt"},
    ])
    assert ex.execute(pid) == "succeeded"
    # 檔案系統
    assert (root / "done" / "sub" / "c.txt").read_text() == "c"
    assert (root / "inbox" / "A-renamed.txt").read_text() == "aaa"
    assert not (root / "inbox" / "b.txt").exists()
    assert (root / ".fileatlasdelete" / str(pid) / "inbox" / "b.txt").read_text() == "bbbb"
    # 索引直接更新：沿用原 id，子樹路徑一起改寫
    assert atlas.entry("done/sub").id == sub_id and atlas.entry("done/sub/c.txt").id == c_id
    assert atlas.entry("done/sub/c.txt").depth == 3
    assert atlas.entry("inbox/A-renamed.txt").id == a_id
    assert atlas.entry("inbox/b.txt") is None
    assert atlas.entry("done").subtree_files == 1  # 彙總已重算
    with atlas.sf() as s:
        hist = {(h.change_type, h.new_rel_path or h.old_rel_path) for h in s.scalars(
            select(EntryHistory).where(EntryHistory.plan_id == pid))}
        moved = s.scalar(select(EntryHistory).where(EntryHistory.plan_id == pid, EntryHistory.change_type == "moved",
                                                    EntryHistory.new_rel_path == "done/sub"))
    assert ("quarantined", "inbox/b.txt") in hist and ("added", "done") in hist
    assert moved.move_method == "executor"


def test_moving_a_folder_leaves_one_differing_only_in_case_alone(ws):
    # 區分大小寫的系統上 inbox 與 Inbox 是兩個資料夾；搬前者不能改到後者底下的索引
    atlas, root, plan, ex = ws
    other = atlas.entry("keep.txt").id
    with atlas.sf() as s:  # Windows 建不出這兩個資料夾，直接改索引
        s.get(Entry, other).rel_path = "Inbox/keep.txt"
        s.commit()
    assert ex.execute(plan([{"op": "rename", "source": "inbox", "name": "done"}])) == "succeeded"
    assert atlas.entry("done/a.txt") is not None
    with atlas.sf() as s:
        assert s.get(Entry, other).rel_path == "Inbox/keep.txt"


def test_web_changes_tell_renames_from_moves_and_name_the_plan(ws):
    atlas, _, plan, ex = ws
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "A2.txt"},
                {"op": "move", "source": "inbox/b.txt", "dest_dir": ""}])
    ex.execute(pid)
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        webauth.create_user(s, "v", "password-12345", None, "clear")
    token, _ = svc.web_login("v", "password-12345")
    r = svc.invoke("get_changes", token, "web", target="t", include_first_scan=False)
    assert {(i["path"], i["renamed"], i["plan_id"]) for i in r["items"]} == {("inbox/A2.txt", True, pid), ("b.txt", False, pid)}
    assert r["first_scan_hidden"] > 0 and "added" not in r["summary"]


def test_rescan_after_execution_finds_nothing_to_change(ws):
    # 索引直接改寫必須與實況一致：執行後立刻重掃，不應出現任何新增 / 刪除 / 搬移
    atlas, root, plan, ex = ws
    pid = plan([{"op": "mkdir", "dest_dir": "", "name": "x"},
                {"op": "move", "source": "inbox/sub", "dest_dir": "x"},
                {"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    ex.execute(pid)
    run = atlas.scan()
    assert (run.added, run.deleted, run.moved, run.modified) == (0, 0, 0, 0)


def test_case_only_rename(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "keep.txt", "name": "KEEP.txt"}])
    assert ex.execute(pid) == "succeeded"
    assert "KEEP.txt" in os.listdir(root)


# ---- 失敗與防護 -----------------------------------------------------------


def test_stops_at_first_failure_and_keeps_journal(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a2.txt"},
                {"op": "rename", "source": "inbox/b.txt", "name": "b2.txt"},
                {"op": "rename", "source": "keep.txt", "name": "k2.txt"}])
    write_file(root / "inbox" / "b.txt", "changed!", mtime_ns=OLD_NS + 10**9)  # 核准後使用者改了檔案
    assert ex.execute(pid) == "partially_done"
    assert op_states(atlas, pid) == [("rename", "done"), ("rename", "failed"), ("rename", "pending")]
    assert (root / "inbox" / "a2.txt").exists() and (root / "keep.txt").exists()


def test_destination_created_after_approval_is_never_overwritten(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "new.txt"}])
    write_file(root / "inbox" / "new.txt", "user's own file")
    assert ex.execute(pid) == "failed"
    assert (root / "inbox" / "new.txt").read_text() == "user's own file"
    assert (root / "inbox" / "a.txt").read_text() == "aaa"


def test_target_downgraded_after_approval_blocks_execution(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "keep.txt"}])
    atlas.reconfigure(max_mode="organize")  # 核准後使用者把上限調低
    ex = Executor(atlas.sf, atlas.settings)
    assert ex.execute(pid) == "failed"
    assert (root / "keep.txt").exists()


def test_only_approved_plans_execute(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "keep.txt"}], approve=False)
    with pytest.raises(ExecutorError, match="pending_approval"):
        ex.execute(pid)
    assert (root / "keep.txt").exists()


def test_plan_and_scan_are_mutually_exclusive(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "keep.txt", "name": "k.txt"}])
    with atlas.sf() as s:
        s.add(ScanRun(target_id=1, trigger="cron", status="running", started_at=__import__("datetime").datetime.now()))
        s.commit()
    with pytest.raises(ExecutorError, match="掃描"):
        ex.execute(pid)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 建立 symlink 需要額外權限")
def test_symlink_escape_is_refused(ws, tmp_path):
    atlas, root, plan, ex = ws
    outside = tmp_path / "outside"
    outside.mkdir()
    pid = plan([{"op": "move", "source": "keep.txt", "dest_dir": "inbox/sub"}])
    # 核准後把目的資料夾換成指向外部的連結：Executor 必須拒絕把檔案搬出去
    os.rename(root / "inbox" / "sub", tmp_path / "sub-moved")
    os.symlink(outside, root / "inbox" / "sub")
    assert ex.execute(pid) == "failed"
    assert (root / "keep.txt").exists() and not (outside / "keep.txt").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="junction 是 Windows 專有")
def test_junction_escape_is_refused_on_windows(ws, tmp_path):
    import subprocess

    atlas, root, plan, ex = ws
    outside = tmp_path / "outside"
    outside.mkdir()
    pid = plan([{"op": "move", "source": "keep.txt", "dest_dir": "inbox/sub"}])
    os.rename(root / "inbox" / "sub", tmp_path / "sub-moved")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "inbox" / "sub"), str(outside)],
                   check=True, capture_output=True)
    assert ex.execute(pid) == "failed"
    assert (root / "keep.txt").exists() and not (outside / "keep.txt").exists()


def test_remove_refuses_a_quarantine_dir_linked_outside(ws, tmp_path):
    # .fileatlasdelete 被換成指向外部的連結時，「移入隔離區」等於把檔案搬出被管理的目錄
    import subprocess

    atlas, root, plan, ex = ws
    outside = tmp_path / "outside"
    outside.mkdir()
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    link = root / ".fileatlasdelete"
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
    else:
        os.symlink(outside, link)
    assert ex.execute(pid) == "failed"
    assert (root / "inbox" / "a.txt").exists() and not list(outside.iterdir())  # 連空資料夾都不建立


# ---- undo 與隔離區 --------------------------------------------------------


def test_undo_restores_moves_and_quarantine_but_keeps_created_dirs(ws):
    atlas, root, plan, ex = ws
    a_id = atlas.entry("inbox/a.txt").id
    pid = plan([{"op": "mkdir", "dest_dir": "", "name": "tmp"},
                {"op": "move", "source": "inbox/a.txt", "dest_dir": "tmp"},
                {"op": "remove", "source": "inbox/b.txt"}])
    ex.execute(pid)
    assert ex.undo(pid) == "undone"
    assert (root / "inbox" / "a.txt").read_text() == "aaa"
    assert (root / "inbox" / "b.txt").read_text() == "bbbb"
    assert (root / "tmp").is_dir()  # 不刪資料夾：真正刪除只能透過 quarantine purge
    assert atlas.entry("inbox/a.txt").id == a_id  # 搬回去仍是同一個 entry
    assert atlas.entry("inbox/b.txt") is not None  # 從隔離區還原後重新掃描回到索引
    assert op_states(atlas, pid) == [("mkdir", "skipped"), ("move", "undone"), ("remove", "undone")]


def test_quarantine_restore_and_purge(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/b.txt"}, {"op": "remove", "source": "inbox/sub"}])
    ex.execute(pid)
    with atlas.sf() as s:
        items = {i.original_rel_path: i for i, _ in quarantine.list_items(s)}
    assert set(items) == {"inbox/b.txt", "inbox/sub"}
    quarantine.restore(atlas.sf, atlas.settings, items["inbox/b.txt"].id)
    assert (root / "inbox" / "b.txt").exists() and atlas.entry("inbox/b.txt") is not None
    qpath = root / ".fileatlasdelete" / str(pid) / "inbox" / "sub"
    assert (qpath / "c.txt").exists()
    with atlas.sf() as s:
        quarantine.purge(s, atlas.settings, s.get(QuarantineItem, items["inbox/sub"].id))
    assert not qpath.exists()
    with atlas.sf() as s:
        assert quarantine.list_items(s) == []  # 還原與清除後都不再列出
        with pytest.raises(OpFailed):
            quarantine.purge(s, atlas.settings, s.get(QuarantineItem, items["inbox/sub"].id))


def test_purge_refuses_paths_outside_quarantine(tmp_path):
    from fileatlas.executor.fsops import FsOpError, purge_path

    q = tmp_path / ".fileatlasdelete"
    q.mkdir()
    victim = tmp_path / "important.txt"
    victim.write_text("x")
    with pytest.raises(FsOpError):
        purge_path(str(q / ".." / "important.txt"), str(q), str(tmp_path))
    with pytest.raises(FsOpError):
        purge_path(str(q), str(q), str(tmp_path))  # 也不能整個隔離區一起刪
    assert victim.exists()


def test_a_plan_approved_before_the_key_was_disabled_still_runs(ws):
    """核准的是使用者，不是 key：停用 key 只擋新的連線（使用者 2026-12-25 同意）。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    with atlas.sf() as s:
        set_key_disabled(s, "agent", True)
    ex.execute(pid)
    assert (root / "kept.txt").exists()
