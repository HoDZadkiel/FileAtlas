"""Executor 面對「檢查之後環境改變」與「非預期錯誤」時的行為。

能寫入共享資料夾的人隨時可以把資料夾換成連結、修改隔離區裡的檔案；資料庫也可能在檔案搬完之後才拒絕寫入。
這些情況都不能讓 Executor 動到核准範圍以外的檔案、回報不實的結果，或讓整個 worker 停擺。
"""

from __future__ import annotations

import os
import stat
import sys
import unicodedata
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from fileatlas.executor import fsops, quarantine
from fileatlas.executor import runner as runner_mod
from fileatlas.executor.paths import folder_digest, walk
from fileatlas.executor.runner import Executor, OpFailed
from fileatlas.extractors.reader import ReadLimitExceeded
from fileatlas.store.models import PlanOp
from fileatlas.worker import Worker
from tests.conftest import OLD_NS, link_dir, write_file
from tests.integration.test_executor import op_states, ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_executor_m15 import pws  # noqa: F401 — fixture
from tests.integration.test_executor_safety import crash_at, make_stale, plan_status, replaceable, run_until_crash

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows 專有")
posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX 權限")


def swap(folder: Path, target: Path) -> None:
    """把資料夾換成指向別處的連結。"""
    folder.rename(folder.with_name(folder.name + "-away"))
    link_dir(folder, target)


def swap_before(monkeypatch, name: str, folder: Path, target: Path) -> None:
    """在呼叫 fsops.<name> 的前一刻才換上連結：事前的檢查都已經通過。"""
    real, done = getattr(fsops, name), []

    def fake(*args, **kwargs):
        if not done:
            done.append(True)
            swap(folder, target)
        return real(*args, **kwargs)

    monkeypatch.setattr(fsops, name, fake)


def error_of(atlas, pid) -> str:
    with atlas.sf() as s:
        return s.scalar(select(PlanOp.error).where(PlanOp.plan_id == pid, PlanOp.error.is_not(None)))


@pytest.fixture
def outside(tmp_path):
    d = tmp_path / "home"
    write_file(d / "a.txt", "aaa")  # 與 inbox/a.txt 完全相同：只比對檔案本身看不出換了地方
    write_file(d / "sub" / "c.txt", "c")
    return d


# ---- 路徑中的資料夾被換成連結 ----------------------------------------------------


def test_folder_swapped_for_a_link_to_another_folder_of_the_target_is_refused(ws):  # noqa: F811
    """連結仍在 target 內，但那是核准的人沒看過的另一個資料夾。"""
    atlas, root, plan, ex = ws
    write_file(root / "private" / "sub" / "secret.txt")
    into = plan([{"op": "move", "source": "keep.txt", "dest_dir": "inbox/sub"}])
    swap(root / "inbox" / "sub", root / "private")
    assert ex.execute(into) == "failed" and "連結" in error_of(atlas, into)
    assert (root / "keep.txt").exists() and not (root / "private" / "keep.txt").exists()

    (root / "inbox" / "sub").rmdir() if os.name == "nt" else (root / "inbox" / "sub").unlink()
    (root / "inbox" / "sub-away").rename(root / "inbox" / "sub")
    out_of = plan([{"op": "move", "source": "inbox/sub", "dest_dir": ""}])
    swap(root / "inbox", root / "private")
    assert ex.execute(out_of) == "failed"
    assert (root / "private" / "sub" / "secret.txt").exists() and not (root / "sub").exists()


@pytest.mark.parametrize(("op", "folder"), [
    ({"op": "move", "source": "keep.txt", "dest_dir": "inbox"}, "inbox"),
    ({"op": "move", "source": "inbox/a.txt", "dest_dir": ""}, "inbox"),
    ({"op": "remove", "source": "inbox/sub"}, "inbox"),
])
def test_link_that_appears_right_before_the_move_is_not_followed(ws, outside, monkeypatch, op, folder):  # noqa: F811
    atlas, root, plan, ex = ws
    before = sorted(p.relative_to(outside) for p in outside.rglob("*"))
    pid = plan([op])
    swap_before(monkeypatch, "move", root / folder, outside)
    assert ex.execute(pid) == "failed"
    assert sorted(p.relative_to(outside) for p in outside.rglob("*")) == before


def test_link_that_appears_right_before_mkdir_is_not_followed(ws, outside, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "mkdir", "dest_dir": "inbox", "name": "new"}])
    swap_before(monkeypatch, "make_dir", root / "inbox", outside)
    assert ex.execute(pid) == "failed"
    assert not (outside / "new").exists()


@windows_only
def test_folders_on_the_path_cannot_be_renamed_while_an_operation_runs(tmp_path, monkeypatch):
    """檢查與搬移之間沒有空檔：上層資料夾在這段期間換不掉。"""
    src = write_file(tmp_path / "a" / "b" / "f.txt")
    (tmp_path / "c").mkdir()
    real, tried = fsops.rename_noreplace, []

    def attack(s, d):
        for folder in ("a", "a/b", "c"):
            with pytest.raises(PermissionError):
                (tmp_path / folder).rename(tmp_path / "gone")
            tried.append(folder)
        real(s, d)

    monkeypatch.setattr(fsops, "rename_noreplace", attack)
    fsops.move(str(src), str(tmp_path / "c" / "f.txt"), str(tmp_path))
    assert len(tried) == 3 and (tmp_path / "c" / "f.txt").exists()
    (tmp_path / "a").rename(tmp_path / "gone")  # 結束後就放開


def test_replaced_file_is_not_taken_from_a_swapped_folder(ws, outside, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    write_file(root / "dest" / "a.txt", "aaa")
    replaceable(atlas)
    atlas.scan()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "dest", "replace": True}])
    real = runner_mod._Context._check_replaced

    def then_swap(self, op):
        out = real(self, op)
        swap(root / "dest", outside)
        return out

    monkeypatch.setattr(runner_mod._Context, "_check_replaced", then_swap)
    assert ex.execute(pid) == "failed"
    assert (outside / "a.txt").exists() and (root / "inbox" / "a.txt").exists()


@pytest.mark.parametrize("via", ["undo", "restore"])
def test_restoring_never_takes_files_through_a_swapped_quarantine(ws, outside, via):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    ex.execute(pid)
    write_file(outside / "inbox" / "a.txt", "aaa")
    swap(root / ".fileatlasdelete" / str(pid), outside)
    if via == "undo":
        ex.undo(pid)
        assert op_states(atlas, pid) == [("remove", "done")]
    else:
        with pytest.raises(OpFailed, match="連結"):
            quarantine.restore(atlas.sf, atlas.settings, 1)
    assert (outside / "inbox" / "a.txt").exists() and not (root / "inbox" / "a.txt").exists()


@pytest.mark.parametrize("attack", ["link", "content"])
def test_recovering_a_half_done_replace_checks_what_it_puts_back(ws, outside, monkeypatch, attack):  # noqa: F811
    """中斷後自動把舊檔放回原位：隔離區在這段期間可能被動過手腳，沒有人在場確認。"""
    atlas, root, plan, ex = ws
    write_file(root / "dest" / "a.txt", "old!")
    replaceable(atlas)
    atlas.scan()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "dest", "replace": True}])
    crash_at(monkeypatch, fsops, "move", after_calls=1)
    run_until_crash(ex, pid)
    monkeypatch.undo()
    q = root / ".fileatlasdelete" / str(pid)
    if attack == "link":
        (outside / "dest").mkdir()
        write_file(outside / "dest" / "a.txt", "old!")
        swap(q, outside)
    else:
        write_file(q / "dest" / "a.txt", "evil")
    ex.recover(pid, force=True)
    assert plan_status(atlas, pid) == "failed" and "人工確認" in error_of(atlas, pid)
    assert not (root / "dest" / "a.txt").exists()
    if attack == "link":
        assert (outside / "dest" / "a.txt").exists()


@windows_only
def test_link_below_a_very_long_path_is_seen(tmp_path, make_atlas):
    """超過 260 字元的部分要用和實際操作相同的路徑形式解析，否則連結看起來像一般資料夾。"""
    from fileatlas.executor.paths import is_within
    from fileatlas.platform.fs import to_os_path

    deep = tmp_path / "root" / ("x" * 100) / ("y" * 100)
    os.makedirs(to_os_path(str(deep)))
    (tmp_path / "out").mkdir()
    link_dir(tmp_path / "j", tmp_path / "out")
    os.rename(tmp_path / "j", to_os_path(str(deep / "link")))  # mklink 不支援長路徑：先建好再搬進去
    assert len(str(deep / "link")) > 260
    assert not is_within(str(tmp_path / "root"), str(deep / "link"))
    with pytest.raises(fsops.FsOpError, match="連結"):
        fsops.refuse_links(to_os_path(str(deep / "link" / "f")), to_os_path(str(tmp_path / "root")))


def test_links_the_scan_was_told_to_follow_still_work_until_they_change(tmp_path, make_atlas, ws):  # noqa: F811
    atlas, root, plan, _ = ws
    write_file(root / "real" / "x.txt", "x")
    write_file(root / "other" / "y.txt", "y")
    link_dir(root / "alias", root / "real")
    atlas.reconfigure(max_mode="full", follow_symlinks=True)
    atlas.scan()
    ex = Executor(atlas.sf, atlas.settings)
    alias = "alias" if atlas.entry("alias/x.txt") else "real"  # 同一個資料夾只會展開其中一個名稱
    pid = plan([{"op": "move", "source": "keep.txt", "dest_dir": "alias"}])
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    assert (root / "real" / "keep.txt").exists()
    assert ex.undo(pid) == "undone" and (root / "keep.txt").exists()

    pid = plan([{"op": "remove", "source": f"{alias}/x.txt"}])
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)

    pid = plan([{"op": "move", "source": "keep.txt", "dest_dir": "alias"}])
    (root / "alias").rmdir() if os.name == "nt" else (root / "alias").unlink()
    link_dir(root / "alias", root / "other")
    assert ex.execute(pid) == "failed"
    assert (root / "keep.txt").exists()


def test_root_that_is_itself_a_link_still_works(tmp_path, ws):  # noqa: F811
    atlas, root, plan, _ = ws
    link_dir(tmp_path / "shortcut", root)
    atlas.root = tmp_path / "shortcut"
    atlas.reconfigure(max_mode="full")
    atlas.scan()
    ex = Executor(atlas.sf, atlas.settings)
    pid = plan([{"op": "move", "source": "keep.txt", "dest_dir": "inbox"}, {"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    assert ex.undo(pid) == "undone"
    assert (root / "keep.txt").exists() and (root / "inbox" / "a.txt").exists()


# ---- 還原與永久移除：內容要和當初的一樣 ------------------------------------------


@pytest.mark.parametrize("source", ["inbox/a.txt", "inbox/sub"])
def test_content_changed_in_quarantine_is_not_put_back(ws, source):  # noqa: F811
    """能寫入隔離區的人不一定能寫入原位置；還原不能變成把別的內容送進去的途徑。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": source}])
    ex.execute(pid)
    q = root / ".fileatlasdelete" / str(pid) / source
    write_file(q if q.is_file() else q / "c.txt", "BAD", OLD_NS + 1)
    ex.undo(pid)
    assert op_states(atlas, pid) == [("remove", "done")] and "不同" in error_of(atlas, pid)
    assert q.exists() and not (root / source).exists()


def test_folder_changed_while_it_was_being_compared_is_not_deleted(pws, monkeypatch):  # noqa: F811
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 2")
    real = runner_mod._Context._check_tree

    def then_add(self, e, src):
        real(self, e, src)
        write_file(root / "inbox" / "sub" / "just-saved.txt", "沒有人核准刪除它")

    monkeypatch.setattr(runner_mod._Context, "_check_tree", then_add)
    assert ex.execute(pid) == "failed"
    assert (root / "inbox" / "sub" / "just-saved.txt").exists()  # 放回原位，沒有刪除
    assert op_states(atlas, pid) == [("remove", "failed")] and atlas.entry("inbox/sub") is not None


# ---- 錯誤只影響那一份 Plan ----------------------------------------------------------


def _reject(*_args, **_kwargs):
    raise IntegrityError("UPDATE entries", {"rel_path": "secret-name"}, Exception("unique"))


@pytest.mark.parametrize("replace", [False, True])
def test_file_goes_back_when_the_index_update_is_rejected(ws, monkeypatch, replace):  # noqa: F811
    atlas, root, plan, ex = ws
    ops = [{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}]
    if replace:
        write_file(root / "a.txt", "old!")
        replaceable(atlas)
        atlas.scan()
        ops[0]["replace"] = True
    pid = plan(ops)
    monkeypatch.setattr(runner_mod._Context, "_reindex_move", _reject)
    assert ex.execute(pid) == "failed"
    assert (root / "inbox" / "a.txt").read_text() == "aaa" and atlas.entry("inbox/a.txt") is not None
    assert (root / "a.txt").exists() == replace
    assert "secret-name" not in error_of(atlas, pid)  # SQL 的參數不寫進 agent 看得到的錯誤


def test_undo_goes_back_when_the_index_update_is_rejected(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    ex.execute(pid)
    with monkeypatch.context() as m:
        m.setattr(runner_mod._Context, "_reindex_move", _reject)
        ex.undo(pid)
    assert op_states(atlas, pid) == [("move", "done")] and (root / "a.txt").exists()
    assert ex.undo(pid) == "undone" and (root / "inbox" / "a.txt").exists()


def test_it_says_where_the_file_is_when_it_cannot_be_put_back(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    monkeypatch.setattr(runner_mod._Context, "_reindex_move", _reject)
    real, calls = fsops.move, []

    def once(*args):
        calls.append(args)
        if len(calls) > 1:
            raise PermissionError(13, "in use")
        real(*args)

    monkeypatch.setattr(fsops, "move", once)
    assert ex.execute(pid) == "failed"
    assert (root / "a.txt").exists()
    assert "無法放回原位" in error_of(atlas, pid) and "a.txt" in error_of(atlas, pid)


@pytest.mark.skipif(sys.platform == "darwin", reason="APFS 把兩種寫法視為同一個名稱")
def test_two_spellings_of_one_name_are_refused_before_the_file_moves(ws):  # noqa: F811
    """磁碟上可以同時有 NFC 與 NFD 的同一個名稱，索引只能有一筆。"""
    atlas, root, plan, ex = ws
    name = "é.txt"
    write_file(root / "inbox" / unicodedata.normalize("NFD", name), "nfd")
    atlas.scan()
    first = plan([{"op": "move", "source": f"inbox/{name}", "dest_dir": ""}])
    second = plan([{"op": "rename", "source": "keep.txt", "name": name}])  # 提出時還沒有衝突
    assert ex.execute(first) == "succeeded"
    assert ex.execute(second) == "failed" and "索引" in error_of(atlas, second)
    assert (root / "keep.txt").exists()


@pytest.mark.parametrize("exc", [ReadLimitExceeded("grew"), OpFailed("名稱 \udcff"), RuntimeError("bug")])
def test_any_error_fails_only_that_plan(ws, monkeypatch, exc):  # noqa: F811
    atlas, root, plan, ex = ws
    bad = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    good = plan([{"op": "move", "source": "inbox/b.txt", "dest_dir": ""}])
    real = runner_mod.content_hash if isinstance(exc, ReadLimitExceeded) else runner_mod._Context._check_source

    def fake(*args, **kwargs):
        if not fired:
            fired.append(True)
            raise exc
        return real(*args, **kwargs)

    fired: list[bool] = []
    if isinstance(exc, ReadLimitExceeded):
        monkeypatch.setattr(runner_mod, "content_hash", fake)
    else:
        monkeypatch.setattr(runner_mod._Context, "_check_source", fake)
    Worker(atlas.sf, atlas.settings).tick()
    assert plan_status(atlas, bad) == "failed" and error_of(atlas, bad)
    assert plan_status(atlas, good) == "succeeded"


@pytest.mark.parametrize("broken", ["recover_op", "check_mounts", "recover"])
def test_a_plan_that_cannot_be_recovered_does_not_stop_the_worker(ws, monkeypatch, broken):  # noqa: F811
    atlas, root, plan, ex = ws
    stuck = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    with monkeypatch.context() as m:
        crash_at(m, fsops, "move")
        run_until_crash(ex, stuck)
    make_stale(atlas, stuck)
    w = Worker(atlas.sf, atlas.settings)
    w.enqueue_scan("t")
    with monkeypatch.context() as m:
        m.setattr(Executor if broken == "recover" else runner_mod._Context, broken, _reject)
        assert w.tick()["scans"] >= 1
    if broken != "recover":
        assert plan_status(atlas, stuck) == "failed"  # 不會每次 tick 都再失敗一次，target 也不再被佔住
        after = plan([{"op": "move", "source": "inbox/b.txt", "dest_dir": ""}])
        w.tick()
        assert plan_status(atlas, after) == "succeeded"


def test_plan_that_raises_does_not_stop_later_plans(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    first = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    second = plan([{"op": "move", "source": "inbox/b.txt", "dest_dir": ""}])
    real = Executor.execute
    monkeypatch.setattr(Executor, "execute", lambda self, pid: _reject() if pid == first else real(self, pid))
    Worker(atlas.sf, atlas.settings).tick()
    assert plan_status(atlas, second) == "succeeded"


# ---- 不能操作的東西 ------------------------------------------------------------------


def test_parent_of_the_quarantine_cannot_be_moved(ws):  # noqa: F811
    """搬走隔離目錄的上層，等於讓所有隔離項目找不到，並重新進入索引。"""
    atlas, root, plan, _ = ws
    atlas.reconfigure(max_mode="full", quarantine_dir="_fileatlas/quarantine")
    ex = Executor(atlas.sf, atlas.settings)
    ex.execute(plan([{"op": "remove", "source": "inbox/a.txt"}]))
    atlas.scan()
    for config in ("_fileatlas/quarantine", ".fileatlasdelete"):  # 改過設定之後，舊的隔離項目一樣要保護
        atlas.reconfigure(max_mode="full", quarantine_dir=config)
        pid = plan([{"op": "rename", "source": "_fileatlas", "name": "archive"}])
        assert Executor(atlas.sf, atlas.settings).execute(pid) == "failed"
        assert "安全移除目錄" in error_of(atlas, pid)
    assert (root / "_fileatlas" / "quarantine").is_dir()


def test_own_files_cannot_be_moved(ws, monkeypatch):  # noqa: F811
    """掃描範圍包含 FileAtlas 自己的資料夾時，搬動設定檔等於讓 agent 改變自己的權限。"""
    from fileatlas.executor import paths

    atlas, root, plan, _ = ws
    write_file(root / "app" / "conf" / "fileatlas.yaml")
    atlas.scan()
    monkeypatch.setattr(paths, "config_dir", lambda: root / "app" / "conf")
    ex = Executor(atlas.sf, atlas.settings)
    for op in ({"op": "rename", "source": "app/conf/fileatlas.yaml", "name": "x.yaml"},
               {"op": "rename", "source": "app", "name": "app2"},
               {"op": "move", "source": "keep.txt", "dest_dir": "app/conf"}):
        pid = plan([op])
        assert ex.execute(pid) == "failed" and "FileAtlas 自己" in error_of(atlas, pid), op
    assert ex.execute(plan([{"op": "move", "source": "keep.txt", "dest_dir": "app"}])) == "succeeded"


# ---- 走訪資料夾與隔離區權限 --------------------------------------------------------


@windows_only
def test_walk_does_not_enter_junctions(tmp_path):
    """指回上層的 junction 會讓走訪停不下來；指向外面的會走出被管理的目錄。"""
    top = tmp_path / "f"
    write_file(top / "x.txt")
    link_dir(top / "loop1", top)
    link_dir(top / "loop2", top)
    write_file(tmp_path / "out" / "id_rsa")
    link_dir(top / "out", tmp_path / "out")
    assert [d for d, _, _ in walk(str(top))] == [str(top)]
    assert folder_digest(str(top)) == folder_digest(str(top))


@posix_only
def test_quarantine_folders_are_private(ws):  # noqa: F811
    """原本靠上層資料夾權限保護的檔案，移進隔離區後不能變成其他人讀得到。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/sub/c.txt"}])
    assert ex.execute(pid) == "succeeded"
    q = root / ".fileatlasdelete"
    for d in (q, q / str(pid), q / str(pid) / "inbox", q / str(pid) / "inbox" / "sub"):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
