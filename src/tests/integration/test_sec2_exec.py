"""Executor 只搬動核准過的那個項目：搬動之前記下參考值，搬完、放回、還原與中斷復原時都和它比對。

被管理的資料夾、目的地與隔離區都可能有別人在寫入，而能寫入其中一處的人不一定能寫入另一處。
另外，錯誤說明會回傳給提出 Plan 的 agent，不能寫出它看不到的項目；細節只給使用者。
"""

from __future__ import annotations

import errno
import io
import os
from pathlib import Path

import pytest
from sqlalchemy import select

from fileatlas.app import approvals
from fileatlas.executor import fsops, quarantine, seal
from fileatlas.executor import runner as runner_mod
from fileatlas.executor.runner import Executor, OpFailed
from fileatlas.extractors.base import ExtractOptions
from fileatlas.services import plan_admin
from fileatlas.services.atlas import AtlasService
from fileatlas.services.auth import create_key, set_key_disabled
from fileatlas.services.errors import NotFound
from fileatlas.services.masking import Masker
from fileatlas.store.models import ApiKey, Entry, Plan, PlanOp, QuarantineItem, ScanTarget
from fileatlas.store.tree import tree_digest
from fileatlas.worker import Worker
from tests.conftest import link_dir, write_file
from tests.integration.test_approvals import ask_before_run
from tests.integration.test_executor import op_states, ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_executor_m15 import pws  # noqa: F401 — fixture
from tests.integration.test_executor_safety import cli, crash_at, plan_status, replaceable, run_until_crash  # noqa: F401
from tests.integration.test_security_exec import error_of


def notes_of(atlas, pid) -> str:
    with atlas.sf() as s:
        return s.get(Plan, pid).notes or ""


def item_of(atlas) -> QuarantineItem:
    with atlas.sf() as s:
        return s.scalar(select(QuarantineItem).order_by(QuarantineItem.id.desc()))


def forget(atlas, **values) -> None:
    """改寫最後一筆隔離紀錄，例如變成升級前的樣子。"""
    with atlas.sf() as s:
        item = s.scalar(select(QuarantineItem).order_by(QuarantineItem.id.desc()))
        for k, v in values.items():
            setattr(item, k, v)
        s.commit()


def quarantined(root: Path, pid: int, rel: str) -> Path:
    return root / ".fileatlasdelete" / str(pid) / rel


def replace_link(link: Path, target: Path) -> None:
    link.rmdir() if os.name == "nt" else link.unlink()
    link_dir(link, target)


def after_first_move(monkeypatch, action) -> None:
    """第一次搬移剛完成時執行 action(目的地)：別人在這個空檔動了搬過去的東西。"""
    real, done = fsops.move, []

    def fake(src, dst, *args, **kwargs):
        real(src, dst, *args, **kwargs)
        if not done:
            done.append(True)
            action(Path(dst))

    monkeypatch.setattr(fsops, "move", fake)


@pytest.fixture
def places(tmp_path):
    for name in ("one", "two"):
        write_file(tmp_path / name / "x.txt", name)
    return tmp_path / "one", tmp_path / "two"


# ---- 還原隔離項目：和移入之前的內容比對 ------------------------------------------------


def test_file_changed_in_quarantine_is_not_restored_even_without_an_index_hash(ws):  # noqa: F811
    """索引沒有 hash（或只取樣一部分）時，大小相同不代表內容相同。使用者的確認也不能略過「已知不同」。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/b.txt"}])
    assert ex.execute(pid) == "succeeded"
    forget(atlas, hash=None)
    q = quarantined(root, pid, "inbox/b.txt")
    write_file(q, "BBBB")
    for accept in (False, True):
        with pytest.raises(OpFailed, match="內容與移入時不同"):
            quarantine.restore(atlas.sf, atlas.settings, item_of(atlas).id, accept)
    assert not (root / "inbox" / "b.txt").exists()
    write_file(q, "bbbb")
    quarantine.restore(atlas.sf, atlas.settings, item_of(atlas).id)
    assert (root / "inbox" / "b.txt").read_text() == "bbbb"


def test_items_from_older_versions_are_restored_after_the_user_confirms(cli):  # noqa: F811
    """沒有完整紀錄時無法判斷，但不能因此永遠拿不回來。"""
    atlas, root, plan, ex, run = cli
    ex.execute(plan([{"op": "remove", "source": "inbox/b.txt"}]))
    forget(atlas, seal=None)
    item_id = str(item_of(atlas).id)
    r = run("quarantine", "restore", item_id)
    assert r.exit_code == 1 and "--accept-unverified" in r.output and not (root / "inbox" / "b.txt").exists()
    r = run("quarantine", "restore", item_id, "--accept-unverified")
    assert r.exit_code == 0, r.output
    assert (root / "inbox" / "b.txt").read_text() == "bbbb"


def test_undo_of_unverifiable_items_needs_the_same_confirmation(cli):  # noqa: F811
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "remove", "source": "inbox/sub"}])
    ex.execute(pid)
    forget(atlas, seal=None)
    r = run("plan", "undo", str(pid), "--yes")
    assert r.exit_code == 1 and not (root / "inbox" / "sub").exists()
    r = run("plan", "undo", str(pid), "--yes", "--accept-unverified")
    assert r.exit_code == 0, r.output
    assert (root / "inbox" / "sub" / "c.txt").read_text() == "c"


def test_item_too_large_to_read_is_removed_but_its_restore_needs_confirmation(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    monkeypatch.setattr(seal, "HASH_BYTES", 2)
    ex.execute(plan([{"op": "remove", "source": "inbox/b.txt"}]))
    ex.execute(plan([{"op": "remove", "source": "inbox"}]))
    with atlas.sf() as s:
        ids = list(s.scalars(select(QuarantineItem.id).order_by(QuarantineItem.id.desc())))
    for item_id in ids:
        with pytest.raises(OpFailed, match="沒有移入時的完整內容紀錄"):
            quarantine.restore(atlas.sf, atlas.settings, item_id)
        quarantine.restore(atlas.sf, atlas.settings, item_id, accept_unverified=True)
    assert (root / "inbox" / "a.txt").exists() and (root / "inbox" / "b.txt").exists()


def test_folder_file_with_same_size_and_time_but_other_content_is_not_restored(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox"}])
    assert ex.execute(pid) == "succeeded"
    q = quarantined(root, pid, "inbox")
    write_file(q / "a.txt", "AAA")
    assert ex.undo(pid, accept_unverified=True) == "partially_done" and "內容與移入時不同" in error_of(atlas, pid)
    assert q.exists() and not (root / "inbox").exists()
    write_file(q / "a.txt", "aaa")
    assert ex.undo(pid) == "undone" and (root / "inbox" / "a.txt").read_text() == "aaa"


def test_system_files_added_in_quarantine_are_shown_before_restoring_the_folder(ws):  # noqa: F811
    """清除時可以略過它們，但還原會把它們一起放回原本的資料夾，使用者要先知道。"""
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox"}])
    ex.execute(pid)
    write_file(quarantined(root, pid, "inbox") / "sub" / "desktop.ini", "[x]")
    with pytest.raises(OpFailed, match="系統自動產生的項目") as exc:
        quarantine.restore(atlas.sf, atlas.settings, item_of(atlas).id)
    assert "sub/desktop.ini" in exc.value.detail and not (root / "inbox").exists()
    quarantine.restore(atlas.sf, atlas.settings, item_of(atlas).id, accept_unverified=True)
    assert (root / "inbox" / "a.txt").exists()


def test_link_that_points_elsewhere_is_not_restored(ws, places):  # noqa: F811
    atlas, root, plan, ex = ws
    one, two = places
    link_dir(root / "inbox" / "latest", one)
    atlas.scan()
    pid = plan([{"op": "remove", "source": "inbox/latest"}])
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    q = quarantined(root, pid, "inbox/latest")
    replace_link(q, two)
    assert ex.undo(pid) == "partially_done" and "指向的位置" in error_of(atlas, pid)
    assert not os.path.lexists(root / "inbox" / "latest")
    replace_link(q, one)
    assert ex.undo(pid) == "undone" and (root / "inbox" / "latest" / "x.txt").read_text() == "one"


# ---- 參考值在搬動之前就決定 ----------------------------------------------------------


def test_folder_changed_right_after_the_move_is_not_recorded_as_the_original(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/sub"}])
    after_first_move(monkeypatch, lambda dst: write_file(dst / "added.txt", "搬完才放進來的"))
    assert ex.execute(pid) == "failed" and "又有變動" in error_of(atlas, pid)
    assert (root / "inbox" / "sub" / "c.txt").exists() and item_of(atlas) is None


def test_folder_changed_before_recovery_is_not_recorded_as_the_original(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/sub"}])
    crash_at(monkeypatch, runner_mod._Context, "_record_quarantine")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    q = quarantined(root, pid, "inbox/sub")
    write_file(q / "c.txt", "C")
    ex.recover(pid, force=True)
    assert op_states(atlas, pid) == [("remove", "done")]
    with pytest.raises(OpFailed, match="內容與移入時不同"):
        quarantine.restore(atlas.sf, atlas.settings, item_of(atlas).id, accept_unverified=True)
    write_file(q / "c.txt", "c")
    quarantine.restore(atlas.sf, atlas.settings, item_of(atlas).id)
    assert (root / "inbox" / "sub" / "c.txt").read_text() == "c"


def test_moved_folder_that_is_not_the_original_is_not_recorded_by_recovery(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/sub", "dest_dir": ""}])
    crash_at(monkeypatch, runner_mod._Context, "_reindex_done")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    (root / "sub").rename(root / "sub-away")
    write_file(root / "sub" / "planted.txt")
    ex.recover(pid, force=True)
    assert op_states(atlas, pid) == [("move", "failed")] and "人工確認" in error_of(atlas, pid)
    assert atlas.entry("inbox/sub") is not None and atlas.entry("sub") is None


def test_failed_step_does_not_put_another_item_into_the_original_folder(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/sub"}])

    def swap(dst: Path) -> None:
        dst.rename(dst.with_name("away"))
        write_file(dst / "planted.txt", "別人的")

    after_first_move(monkeypatch, swap)
    assert ex.execute(pid) == "failed" and "需要人工確認" in error_of(atlas, pid)
    assert not (root / "inbox" / "sub").exists()


# ---- 清除失敗之後 --------------------------------------------------------------------


@pytest.fixture
def removed(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox"}])
    assert ex.execute(pid) == "succeeded"
    return atlas, quarantined(root, pid, "inbox")


def purge(atlas) -> None:
    with atlas.sf() as s:
        quarantine.purge(s, atlas.settings, s.scalar(select(QuarantineItem)))


def test_purge_that_never_started_keeps_the_recorded_contents(removed, monkeypatch):
    """比對時就失敗：什麼都沒刪，不能把目前的內容當成新的參考值。"""
    atlas, q = removed
    before = item_of(atlas).hash
    write_file(q / "added.txt", "別人放進來的")

    def unreadable(*_args):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(quarantine, "verify", unreadable)
    with pytest.raises(PermissionError):
        purge(atlas)
    monkeypatch.undo()
    assert item_of(atlas).hash == before
    with pytest.raises(OpFailed, match="內容與移入時不同"):
        purge(atlas)
    assert (q / "added.txt").exists()


def test_files_added_while_a_purge_was_failing_are_not_deleted_by_the_retry(removed, monkeypatch):
    atlas, q = removed

    def half(*_args):
        (q / "a.txt").unlink()
        write_file(q / "added.txt", "別人放進來的")
        raise PermissionError(13, "denied")

    monkeypatch.setattr(fsops, "purge_path", half)
    with pytest.raises(PermissionError):
        purge(atlas)
    monkeypatch.undo()
    with pytest.raises(OpFailed, match="內容與移入時不同"):
        purge(atlas)
    assert (q / "added.txt").exists()


# ---- 還原 move／rename ---------------------------------------------------------------


def test_undo_of_a_move_does_not_bring_back_another_file(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    ex.execute(pid)
    write_file(root / "a.txt", "other content")
    assert ex.undo(pid) == "partially_done" and "--accept-unverified" in error_of(atlas, pid)
    assert not (root / "inbox" / "a.txt").exists()
    # 也可能是使用者自己改的：確認過就能還原
    assert ex.undo(pid, accept_unverified=True) == "undone"
    assert (root / "inbox" / "a.txt").read_text() == "other content"


def test_undo_of_a_folder_move_compares_the_files_inside(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/sub", "dest_dir": ""}])
    ex.execute(pid)
    write_file(root / "sub" / "c.txt", "C")
    assert ex.undo(pid) == "partially_done" and not (root / "inbox" / "sub").exists()
    write_file(root / "sub" / "c.txt", "c")
    assert ex.undo(pid) == "undone" and (root / "inbox" / "sub" / "c.txt").exists()


def collide(monkeypatch, good: bytes, evil: bytes) -> None:
    """xxh3 不是密碼學雜湊，可以刻意做出 hash 相同的兩份內容：這裡讓 evil 的 xxh3 等於 good 的。"""
    real = runner_mod.content_hash
    xx = {d: real(io.BytesIO(d), len(d), ExtractOptions(), partial=False)[0] for d in (good, evil)}

    def fake(*args, **kwargs):
        h, sha, partial = real(*args, **kwargs)
        return xx[good] if h == xx[evil] else h, sha, partial

    monkeypatch.setattr(runner_mod, "content_hash", fake)


def swap(path: Path, content: bytes, in_place: bool) -> None:
    """換掉內容，大小與修改時間都和原本相同。"""
    st = path.stat()
    assert len(content) == st.st_size
    if not in_place:
        path.rename(path.with_name("old"))
    path.write_bytes(content)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    if not in_place:
        path.with_name("old").unlink()


@pytest.mark.parametrize("in_place", [True, False])
@pytest.mark.parametrize("op", [{"op": "move", "source": "inbox/a.txt", "dest_dir": ""},
                                {"op": "rename", "source": "inbox/a.txt", "name": "new.txt"},
                                {"op": "move", "source": "inbox/sub", "dest_dir": ""}])
def test_undo_notices_a_file_made_to_have_the_same_hash(ws, monkeypatch, op, in_place):  # noqa: F811
    atlas, root, plan, ex = ws
    source = root / op["source"]
    good = (source / "c.txt" if source.is_dir() else source).read_bytes()
    evil = b"#" * len(good)
    pid = plan([op])
    ex.execute(pid)
    moved = source.with_name(op["name"]) if "name" in op else root / source.name
    swap(moved / "c.txt" if moved.is_dir() else moved, evil, in_place)
    collide(monkeypatch, good, evil)
    assert ex.undo(pid) == "partially_done" and "--accept-unverified" in error_of(atlas, pid)
    assert not source.exists()


def test_undo_of_a_file_without_a_hash_in_the_index_compares_its_content(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    with atlas.sf() as s:  # 只列清單、還沒補讀內容時就是這樣
        s.scalar(select(Entry).where(Entry.rel_path == "inbox/a.txt")).hash_xx = None
        s.commit()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    ex.execute(pid)
    good = (root / "a.txt").read_bytes()
    swap(root / "a.txt", b"#" * len(good), in_place=True)
    assert ex.undo(pid) == "partially_done" and "--accept-unverified" in error_of(atlas, pid)
    swap(root / "a.txt", good, in_place=True)
    assert ex.undo(pid) == "undone" and (root / "inbox" / "a.txt").read_bytes() == good


@pytest.mark.parametrize("folder", [False, True])
def test_undo_of_a_large_file_asks_first(ws, folder):  # noqa: F811
    """大檔搬移時只讀三段，其他部分改過看不出來；大小與修改時間都可以改回原樣，所以還原要由使用者確認。"""
    atlas, root, plan, _ = ws
    atlas.reconfigure(max_mode="full", partial_hash_threshold_mib=1, partial_hash_chunk_mib=1)
    big = root / "inbox" / "sub" / "big.bin"
    big.write_bytes(bytes(8 * 1024**2))
    atlas.scan()
    ex = Executor(atlas.sf, atlas.settings)
    pid = plan([{"op": "move", "source": "inbox/sub" if folder else "inbox/sub/big.bin", "dest_dir": ""}])
    ex.execute(pid)
    moved = root / "sub" / "big.bin" if folder else root / "big.bin"
    st = moved.stat()
    with moved.open("r+b") as f:  # 頭、中、尾各 1 MiB 以外的位置
        f.seek(2 * 1024**2)
        f.write(b"#")
    os.utime(moved, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert ex.undo(pid) == "partially_done" and "無法確認有沒有被換過" in error_of(atlas, pid)
    assert not big.exists()
    assert ex.undo(pid, accept_unverified=True) == "undone" and big.exists()


def test_undo_of_a_move_recorded_by_an_older_version_asks_first(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}, {"op": "move", "source": "inbox/sub", "dest_dir": ""}])
    ex.execute(pid)
    with atlas.sf() as s:
        for op in s.scalars(select(PlanOp).where(PlanOp.plan_id == pid)):
            op.seal = {k: op.seal[k] for k in ("kind", "ino")}
        s.commit()
    assert ex.undo(pid) == "partially_done" and "無法確認有沒有被換過" in error_of(atlas, pid)
    assert ex.undo(pid, accept_unverified=True) == "undone"


@pytest.mark.parametrize("source", ["inbox/a.txt", "inbox/sub"])
def test_undo_never_brings_back_a_link_in_place_of_a_file_or_folder(ws, places, source):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": source, "dest_dir": ""}])
    ex.execute(pid)
    moved = root / Path(source).name
    moved.rename(root / "away")
    link_dir(moved, places[0])
    assert ex.undo(pid, accept_unverified=True) == "partially_done" and "類型已改變" in error_of(atlas, pid)
    assert not os.path.lexists(root / source)


# ---- 執行前再看一次磁碟 --------------------------------------------------------------


@pytest.mark.parametrize("op", [{"op": "move", "source": "inbox/sub", "dest_dir": ""},
                                {"op": "rename", "source": "inbox/sub", "name": "new"},
                                {"op": "remove", "source": "inbox/sub"}])
@pytest.mark.parametrize("change", [
    lambda d: write_file(d / "c.txt", "C"),  # 大小與時間相同，只有內容不同
    lambda d: write_file(d / "added.txt", "x"),
    lambda d: (d / "c.txt").unlink(),
])
def test_folder_that_no_longer_matches_the_index_is_not_touched(ws, op, change):  # noqa: F811
    """核准的是索引中的內容；掃描之後換掉或加進去的，沒有人看過。"""
    atlas, root, plan, ex = ws
    pid = plan([op])
    change(root / "inbox" / "sub")
    assert ex.execute(pid) == "failed" and "與索引不同" in error_of(atlas, pid)
    assert (root / "inbox" / "sub").exists()


def test_link_must_still_point_where_the_user_saw_it(cli, places):  # noqa: F811
    atlas, root, plan, ex, run = cli
    one, two = places
    link_dir(root / "inbox" / "latest", one)
    atlas.scan()
    op = [{"op": "move", "source": "inbox/latest", "dest_dir": ""}]
    pid = plan(op, approve=False)
    with atlas.sf() as s:
        assert str(one) in approvals.plan_detail(s, pid)["ops"][0]["source"]
    r = run("plan", "approve", str(pid), input="y\n")
    assert r.exit_code == 0 and "是連結" in r.output and f"{os.sep}one\n" in r.output, r.output  # 路徑太長會折行
    replace_link(root / "inbox" / "latest", two)
    assert ex.execute(pid) == "failed" and "連結" in error_of(atlas, pid)
    assert not os.path.lexists(root / "latest")
    atlas.scan()
    assert ex.execute(plan(op)) == "succeeded" and (root / "latest" / "x.txt").read_text() == "two"


@pytest.mark.parametrize("op", [{"op": "move", "source": "private/plan.txt", "dest_dir": "inbox"},
                                {"op": "rename", "source": "private", "name": "misc"}])
def test_items_excluded_after_the_last_scan_are_not_touched(ws, op):  # noqa: F811
    """排除規則一存檔就生效，不等下一次掃描把項目移出索引。"""
    atlas, root, plan, _ = ws
    write_file(root / "private" / "plan.txt", "p")
    atlas.scan()
    pid = plan([op])
    atlas.reconfigure(max_mode="full", exclude=["private"])
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "failed" and "排除規則" in error_of(atlas, pid)
    assert (root / "private" / "plan.txt").exists()


@pytest.mark.parametrize("op", [{"op": "move", "source": "keep.txt", "dest_dir": "inbox/sub"},
                                {"op": "mkdir", "dest_dir": "inbox/sub", "name": "new"}])
def test_folder_excluded_after_the_last_scan_is_not_a_destination(ws, op):  # noqa: F811
    """提出時和不存在的資料夾回答相同；提出之後才排除的，執行時拒絕。"""
    atlas, root, plan, _ = ws
    pid = plan([op])
    atlas.reconfigure(max_mode="full", exclude=["sub"])
    with pytest.raises(NotFound) as hidden:
        plan([op])
    with pytest.raises(NotFound) as missing:
        plan([{**op, "dest_dir": "inbox/none"}])
    assert str(hidden.value).replace("sub", "none") == str(missing.value)
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "failed" and "排除規則" in error_of(atlas, pid)
    assert (root / "keep.txt").exists() and not (root / "inbox" / "sub" / "new").exists()


def test_file_excluded_after_the_last_scan_is_not_replaced(ws):  # noqa: F811
    atlas, root, plan, _ = ws
    write_file(root / "private" / "a.txt", "old")
    atlas.scan()
    replaceable(atlas)
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "private", "replace": True}])
    replaceable(atlas, exclude=["private"])
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "failed"
    assert (root / "private" / "a.txt").read_text() == "old"


# ---- 索引項目的編號被別的 target 沿用 -------------------------------------------------


@pytest.fixture
def twin(ws):  # noqa: F811
    """另一個 target 有相同路徑的資料夾；回傳把第一步的 entry_id 換成它的函式。"""
    atlas, *_ = ws

    def point(pid: int, rel: str) -> None:
        with atlas.sf() as s:
            t = s.scalar(select(ScanTarget))
            other = ScanTarget(**{c.name: getattr(t, c.name) for c in ScanTarget.__table__.columns if c.name != "id"}
                               | {"name": "other"})
            s.add(other)
            s.flush()
            e = Entry(target_id=other.id, rel_path=rel, name=rel.rpartition("/")[2], kind="dir", depth=2, size=0, mtime_ns=0)
            s.add(e)
            s.flush()
            op = s.scalar(select(PlanOp).where(PlanOp.plan_id == pid))
            op.entry_id, op.expect_hash = e.id, tree_digest(s, e)
            s.commit()

    return point


def test_entry_of_another_target_is_not_a_valid_source(ws, twin):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/sub"}], approve=False)
    twin(pid, "inbox/sub")
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError):
        plan_admin.approve(s, pid)
    with atlas.sf() as s:
        p = s.get(Plan, pid)
        p.status, p.decided_at = "approved", p.created_at
        s.commit()
    assert ex.execute(pid) == "failed" and "來源已不在" in error_of(atlas, pid)
    assert (root / "inbox" / "sub" / "c.txt").exists()


def test_undo_does_not_use_an_entry_of_another_target(ws, twin):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/sub", "dest_dir": ""}])
    ex.execute(pid)
    twin(pid, "sub")
    assert ex.undo(pid, accept_unverified=True) == "partially_done"
    assert (root / "sub").exists() and not (root / "inbox" / "sub").exists()
    with atlas.sf() as s:
        other = s.scalar(select(ScanTarget.id).where(ScanTarget.name == "other"))
        assert s.scalar(select(Entry.rel_path).where(Entry.target_id == other)) == "sub"


# ---- 經過連結的位置（follow_symlinks） ----------------------------------------------


def scoped_plan(atlas, scope: list[str], ops: list[dict]) -> int:
    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, key = create_key(s, "scoped", None, "full", "clear", False, scope={"t": scope})
    pid = svc.invoke("propose_plan", key, "test", target="t", title="t", ops=ops)["plan_id"]
    with atlas.sf() as s:
        plan_admin.approve(s, pid)
    return pid


@pytest.mark.parametrize("taken", [False, True])
def test_link_does_not_lead_a_key_outside_its_folders(ws, taken):  # noqa: F811
    """白名單看的是路徑的文字；連結帶到的真正位置也要在名單內，而且回答不能透露那裡有沒有這個檔案。"""
    atlas, root, _, _ = ws
    write_file(root / "hr" / "people.txt", "p")
    write_file(root / "projects" / "x" / "note.txt", "n")
    if taken:
        write_file(root / "hr" / "note.txt", "taken")
    link_dir(root / "projects" / "x" / "out", root / "hr")
    atlas.reconfigure(max_mode="full", follow_symlinks=True)
    atlas.scan()
    pid = scoped_plan(atlas, ["projects/x"], [{"op": "move", "source": "projects/x/note.txt", "dest_dir": "projects/x/out"}])
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "failed" and "看不到的資料夾" in error_of(atlas, pid)
    assert (root / "projects" / "x" / "note.txt").exists()


def test_link_check_uses_the_indexed_spelling_of_the_folder_list(ws):  # noqa: F811
    """不分大小寫的 target：使用者輸入的大小寫可以和磁碟上不同。"""
    atlas, root, _, _ = ws
    write_file(root / "Projects" / "x" / "note.txt", "n")
    write_file(root / "Projects" / "x" / "real" / "r.txt", "r")
    link_dir(root / "Projects" / "x" / "out", root / "Projects" / "x" / "real")
    atlas.reconfigure(max_mode="full", follow_symlinks=True, case_sensitive=False)
    atlas.scan()
    pid = scoped_plan(atlas, ["projects/X"], [{"op": "move", "source": "Projects/x/note.txt", "dest_dir": "Projects/x/out"}])
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "succeeded", error_of(atlas, pid)


def test_link_inside_the_allowed_folders_still_works(ws):  # noqa: F811
    atlas, root, _, _ = ws
    write_file(root / "projects" / "x" / "note.txt", "n")
    write_file(root / "projects" / "x" / "real" / "r.txt", "r")
    link_dir(root / "projects" / "x" / "out", root / "projects" / "x" / "real")
    atlas.reconfigure(max_mode="full", follow_symlinks=True)
    atlas.scan()
    pid = scoped_plan(atlas, ["projects/x"], [{"op": "move", "source": "projects/x/note.txt", "dest_dir": "projects/x/out"}])
    ex = Executor(atlas.sf, atlas.settings)
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    assert (root / "projects" / "x" / "real" / "note.txt").exists() and ex.undo(pid) == "undone"


@pytest.mark.parametrize(("exclude", "expected"), [(["*/share/private"], "failed"), (["private"], "succeeded")])
def test_folder_with_followed_links_is_not_moved_when_rules_depend_on_the_position(ws, places, exclude, expected):  # noqa: F811
    """連結後面的項目會照經過連結的路徑比對排除規則；搬移可能讓被排除的項目變成可見。"""
    atlas, root, plan, _ = ws
    write_file(root / "store" / "private" / "secret.txt", "s")
    write_file(root / "store" / "open.txt", "o")
    link_dir(root / "inbox" / "share", root / "store")
    atlas.reconfigure(max_mode="full", follow_symlinks=True, exclude=exclude)
    atlas.scan()
    pid = plan([{"op": "rename", "source": "inbox", "name": "deep"}])
    assert Executor(atlas.sf, atlas.settings).execute(pid) == expected, error_of(atlas, pid)
    assert (root / "inbox").exists() == (expected == "failed")


# ---- 沒有人核准過的 Plan：執行前重新確認 --------------------------------------------


def approve(atlas, pid) -> None:
    with atlas.sf() as s:
        plan_admin.approve(s, pid)


@pytest.mark.parametrize("organize_only", [True, False])
def test_turning_the_question_back_on_applies_to_plans_already_queued(ws, organize_only):  # noqa: F811
    atlas, root, plan, _ = ws
    if organize_only:
        atlas.reconfigure(max_mode="full", auto_approve_organize=True)
    else:
        ask_before_run(atlas, False)
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}], approve=False)
    assert plan_status(atlas, pid) == "approved"
    atlas.reconfigure(max_mode="full")
    ex = Executor(atlas.sf, atlas.settings)
    assert ex.execute(pid) == "pending_approval" and (root / "inbox" / "a.txt").exists()
    assert "執行前先詢問" in notes_of(atlas, pid)
    approve(atlas, pid)
    assert ex.execute(pid) == "succeeded" and (root / "a.txt").exists()


def test_unattended_plan_of_a_disabled_key_waits_for_the_user(ws):  # noqa: F811
    atlas, root, plan, _ = ws
    atlas.reconfigure(max_mode="full", auto_approve_organize=True)
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}], approve=False)
    with atlas.sf() as s:
        set_key_disabled(s, s.scalar(select(ApiKey.name)), True)
        s.commit()
    Worker(atlas.sf, atlas.settings).tick()
    assert plan_status(atlas, pid) == "pending_approval" and (root / "inbox" / "a.txt").exists()


@pytest.mark.parametrize(("extra", "expected"), [(None, "succeeded"), ("Thumbs.db", "succeeded"),
                                                 ("node_modules/x.js", "pending_approval")])
def test_unattended_removal_of_files_outside_the_index_waits_for_the_user(ws, extra, expected):  # noqa: F811
    """移除上限只算索引中的檔案；其他檔案的數量只有核准畫面會說明。提出時就有的在提出時檢查，之後才出現的在執行前檢查。"""
    atlas, root, plan, _ = ws
    ask_before_run(atlas, False)
    pid = plan([{"op": "remove", "source": "inbox/sub"}], approve=False)
    assert plan_status(atlas, pid) == "approved"
    if extra:
        write_file(root / "inbox" / "sub" / extra, "x")
    ex = Executor(atlas.sf, atlas.settings)
    assert ex.execute(pid) == expected, error_of(atlas, pid)
    if expected == "pending_approval":
        assert (root / "inbox" / "sub").exists()
        approve(atlas, pid)
        assert ex.execute(pid) == "succeeded", error_of(atlas, pid)


# ---- 錯誤說明：agent 只看得到 Plan 指名的項目 ----------------------------------------


def test_sensitive_file_is_named_only_to_the_user(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "inbox/sub", "name": "new"}])
    write_file(root / "inbox" / "sub" / "acme-prod.key", "k")
    assert ex.execute(pid) == "failed"
    assert "敏感檔" in error_of(atlas, pid) and "acme" not in error_of(atlas, pid)
    assert "acme-prod.key" in notes_of(atlas, pid)


def test_refused_permanent_removal_does_not_name_hidden_items(pws):  # noqa: F811
    atlas, root, propose, approve_with, ex = pws
    write_file(root / "inbox" / "sub" / "node_modules" / "case-smith.js", "x")
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve_with(pid, "DELETE 2")
    assert ex.execute(pid) == "failed" and (root / "inbox" / "sub" / "c.txt").exists()
    assert "node_modules" not in error_of(atlas, pid) and "node_modules" in notes_of(atlas, pid)


def test_system_errors_do_not_name_hidden_items(pws, monkeypatch):  # noqa: F811
    """系統的錯誤訊息含完整路徑，可能是被排除的資料夾。"""
    atlas, root, propose, approve_with, ex = pws

    def unreadable(path, *_args):
        raise PermissionError(errno.EACCES, "denied", str(Path(path) / "case-smith"))

    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve_with(pid, "DELETE 2")
    monkeypatch.setattr(fsops, "purge_path", unreadable)
    assert ex.execute(pid) == "failed"
    assert "沒有權限" in error_of(atlas, pid) and "case-smith" not in error_of(atlas, pid)
    assert "case-smith" in notes_of(atlas, pid)


def test_disconnect_does_not_name_hidden_items(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/sub"}])

    def gone(src, *_args, **_kw):
        raise OSError(errno.ETIMEDOUT, "timed out", str(Path(src) / "case-smith"))

    monkeypatch.setattr(fsops, "move", gone)
    ex.execute(pid)
    assert plan_status(atlas, pid) == "executing"
    assert "共享斷線" in error_of(atlas, pid) and "case-smith" not in error_of(atlas, pid)
    assert "case-smith" in notes_of(atlas, pid)


def test_unlistable_folder_is_not_named(ws, monkeypatch):  # noqa: F811
    """被排除的子資料夾列不出來時，資料夾無法確認內容，也不能說出是哪一個。"""
    atlas, root, plan, ex = ws
    write_file(root / "inbox" / "sub" / "node_modules" / "x.js", "x")
    pid = plan([{"op": "remove", "source": "inbox/sub"}])
    real = os.scandir

    def scandir(path="."):
        if "node_modules" in os.fspath(path):
            raise PermissionError(errno.EACCES, "denied", os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert ex.execute(pid) == "failed"
    assert "讀不到" in error_of(atlas, pid) and "node_modules" not in error_of(atlas, pid)
    assert "node_modules" in notes_of(atlas, pid)


# ---- 搬移後資料夾的 inode 會變的檔案系統（mergerfs） ---------------------------------


@pytest.fixture
def new_folder_ids(monkeypatch):
    """每次搬移後，搬過去的資料夾與底下的資料夾都換成新的 inode；檔案不變。"""
    real = fsops.move

    def renew(folder: Path) -> None:
        for child in list(folder.iterdir()):
            if child.is_dir():
                renew(child)
        old = folder.with_name(folder.name + ".old")
        folder.rename(old)
        folder.mkdir()
        for child in list(old.iterdir()):
            child.rename(folder / child.name)
        old.rmdir()

    def fake(src, dst, *args, **kwargs):
        real(src, dst, *args, **kwargs)
        if os.path.isdir(dst):
            renew(Path(dst))

    monkeypatch.setattr(fsops, "move", fake)


def test_folders_whose_ids_change_when_moved_can_be_moved_and_undone(ws, new_folder_ids):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "inbox", "name": "moved"}])
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    assert ex.undo(pid) == "undone", error_of(atlas, pid)
    assert (root / "inbox" / "sub" / "c.txt").exists()


def test_folders_whose_ids_change_when_moved_are_put_back(ws, new_folder_ids, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox"}])

    def broken(*_args, **_kwargs):
        raise OpFailed("無法記錄")

    monkeypatch.setattr(runner_mod._Context, "_record_quarantine", broken)
    assert ex.execute(pid) == "failed" and "人工確認" not in error_of(atlas, pid)
    assert (root / "inbox" / "sub" / "c.txt").exists()


def test_folders_whose_ids_change_when_moved_are_recorded_by_recovery(ws, new_folder_ids, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/sub", "dest_dir": ""}])
    with monkeypatch.context() as m:
        crash_at(m, runner_mod._Context, "_reindex_done")
        run_until_crash(ex, pid)
    ex.recover(pid, force=True)
    assert op_states(atlas, pid) == [("move", "done")] and atlas.entry("sub") is not None


def test_folders_whose_ids_change_when_moved_can_be_deleted_permanently(pws, new_folder_ids):  # noqa: F811
    atlas, root, propose, approve_typed, ex = pws
    pid = propose([{"op": "remove", "source": "inbox", "permanent": True}])["plan_id"]
    approve_typed(pid, "DELETE 3")
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    assert not (root / "inbox").exists()
