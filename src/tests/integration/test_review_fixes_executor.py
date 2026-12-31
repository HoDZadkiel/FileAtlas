"""程式碼審查發現的問題（Executor、隔離區、匯出腳本）：同時執行、中斷復原、原始檔名、連結、還原與清除。"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import unicodedata
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from typer.testing import CliRunner

from fileatlas.cli import app
from fileatlas.executor import fsops, quarantine
from fileatlas.executor import runner as runner_mod
from fileatlas.executor.export import export_script
from fileatlas.executor.paths import sensitive_on_disk
from fileatlas.executor.runner import Executor, ExecutorError, OpFailed
from fileatlas.services import plan_admin
from fileatlas.store.models import Entry, Plan, PlanOp, QuarantineItem, ScanRun, ScanTarget, utcnow
from fileatlas.surveyor.rules import Rules
from tests.conftest import OLD_NS, write_file
from tests.integration.test_executor import op_states, ws  # noqa: F401 — ws 是 fixture
from tests.integration.test_executor_m15 import pws  # noqa: F401 — fixture
from tests.integration.test_executor_safety import crash_at, make_stale, plan_status, replaceable, run_until_crash
from tests.integration.test_security_exec import error_of
from tests.integration.test_security_export import suggest  # noqa: F401 — fixture

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX 的檔名、連結與權限")
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="檔案系統要能原樣保存檔名")
SHELLS = [sh for sh in ("sh", "dash") if shutil.which(sh)]


def item_of(atlas, pid=None) -> QuarantineItem:
    with atlas.sf() as s:
        q = select(QuarantineItem).order_by(QuarantineItem.id)
        return s.scalars(q if pid is None else q.where(QuarantineItem.plan_id == pid)).first()


def purge(atlas, item_id: int) -> bool:
    with atlas.sf() as s:
        return quarantine.purge(s, atlas.settings, s.get(QuarantineItem, item_id))


def move_a(plan) -> int:
    return plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])


# ---- 持有權與心跳 ---------------------------------------------------------------


def test_heartbeat_continues_while_one_step_takes_long(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    monkeypatch.setattr(runner_mod, "HEARTBEAT_SECONDS", 0.05)
    pid = move_a(plan)
    real, seen = runner_mod._Context._check_source, []

    def slow(self, *args):  # noqa: ANN001, ANN002, ANN202
        make_stale(atlas, pid)
        for _ in range(100):
            with atlas.sf() as s:
                if runner_mod._aware(s.get(Plan, pid).heartbeat_at) > utcnow() - timedelta(minutes=1):
                    break
            runner_mod.threading.Event().wait(0.05)
        seen.append(Executor(atlas.sf, atlas.settings).recover())
        return real(self, *args)

    monkeypatch.setattr(runner_mod._Context, "_check_source", slow)
    assert ex.execute(pid) == "succeeded"
    assert "仍在執行中" in seen[0][0][0]


def test_process_that_lost_its_plan_touches_nothing(ws, monkeypatch):  # noqa: F811
    """電腦睡眠等原因讓心跳過期、別的行程已接手：原本的行程醒來後不能再搬檔案，也不能改寫結果。"""
    atlas, root, plan, ex = ws
    pid = move_a(plan)
    real = runner_mod._Context._check_source

    def taken_over(self, *args):  # noqa: ANN001, ANN002, ANN202
        make_stale(atlas, pid)
        (report, target), = Executor(atlas.sf, atlas.settings).recover()
        assert "尚未執行" in report and target == "t"
        return real(self, *args)

    monkeypatch.setattr(runner_mod._Context, "_check_source", taken_over)
    with pytest.raises(ExecutorError, match="接手"):
        ex.execute(pid)
    assert (root / "inbox" / "a.txt").exists() and not (root / "a.txt").exists()
    assert plan_status(atlas, pid) == "failed" and op_states(atlas, pid) == [("move", "failed")]


def test_permanent_remove_stops_when_the_plan_was_taken_over(pws, monkeypatch):  # noqa: F811
    atlas, root, propose, approve, ex = pws
    pid = propose([{"op": "remove", "source": "inbox/sub", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 2")
    real = runner_mod._Context._check_tree

    def taken_over(self, *args):  # noqa: ANN001, ANN002, ANN202
        make_stale(atlas, pid)
        Executor(atlas.sf, atlas.settings).recover()
        return real(self, *args)

    monkeypatch.setattr(runner_mod._Context, "_check_tree", taken_over)
    with pytest.raises(ExecutorError, match="接手"):
        ex.execute(pid)
    assert (root / "inbox" / "sub" / "c.txt").exists() and plan_status(atlas, pid) == "failed"


def test_two_recoveries_cannot_both_take_over(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = move_a(plan)
    crash_at(monkeypatch, fsops, "move")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    make_stale(atlas, pid)
    real, inner = runner_mod._Context.check_mounts, []

    def other_first(self):  # noqa: ANN001, ANN202
        real(self)
        if not inner:
            inner.append(None)
            inner.extend(Executor(atlas.sf, atlas.settings).recover())

    monkeypatch.setattr(runner_mod._Context, "check_mounts", other_first)
    (report, target), = ex.recover()
    assert target is None and "接手" in report
    assert inner[1][1] == "t" and plan_status(atlas, pid) == "failed"


@pytest.mark.parametrize("other", ["plan", "scan"])
def test_acquire_checks_again_after_locking_the_target(ws, monkeypatch, other):  # noqa: F811
    """檢查與寫入之間，另一份 Plan 或掃描可能已經開始：取得 target 的鎖之後才檢查。"""
    atlas, root, plan, ex = ws
    one, two = move_a(plan), plan([{"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    real, order = runner_mod.lock_target, []

    def lock(s, target_id):  # noqa: ANN001, ANN202
        if not order:
            order.append("lock")
            with atlas.sf() as other_s:
                if other == "plan":
                    Executor(atlas.sf, atlas.settings)._acquire(other_s, two, ("approved",))
                else:
                    other_s.add(ScanRun(target_id=target_id, trigger="manual", status="running", started_at=utcnow(),
                                        heartbeat_at=utcnow(), holder="x"))
                    other_s.commit()
        real(s, target_id)

    monkeypatch.setattr(runner_mod, "lock_target", lock)
    with pytest.raises(ExecutorError):
        ex.execute(one)
    assert order and plan_status(atlas, one) == "approved" and (root / "inbox" / "a.txt").exists()


# ---- 原始檔名 --------------------------------------------------------------------

RAW = [b"caf\xe9.txt", unicodedata.normalize("NFD", "café.txt").encode()]


@linux_only
@pytest.mark.parametrize("raw", RAW)
@pytest.mark.parametrize("op", ["rename", "remove", "move"])
@pytest.mark.parametrize("how", ["undo", "restore", "crash"])
def test_undo_brings_back_the_exact_file_name(ws, monkeypatch, raw, op, how):  # noqa: F811
    atlas, root, plan, ex = ws
    if how == "restore" and op != "remove":
        pytest.skip("只有 remove 能個別還原")
    folder = os.fsencode(root / "inbox")
    path = os.path.join(folder, raw)
    with open(path, "wb") as f:
        f.write(b"x")
    os.utime(path, ns=(OLD_NS, OLD_NS))
    atlas.scan()
    with atlas.sf() as s:
        e = s.scalar(select(Entry).where(Entry.name_raw.is_not(None)))
        rel, name_raw, ok = e.rel_path, e.name_raw, e.name_encoding_ok
    before = sorted(os.listdir(folder))
    pid = plan([{"op": op, "source": rel, **{"rename": {"name": "new.txt"}, "move": {"dest_dir": ""}}.get(op, {})}])
    assert ex.execute(pid) == "succeeded" and raw not in os.listdir(folder)
    if how == "undo":
        assert ex.undo(pid) == "undone"
    elif how == "restore":
        quarantine.restore(atlas.sf, atlas.settings, item_of(atlas).id)
    else:  # 檔案已放回、還沒記錄時中斷
        crash_at(monkeypatch, runner_mod, "record_op")
        with pytest.raises(BaseException) as err:
            ex.undo(pid)
        assert err.type.__name__ == "_Crash"
        monkeypatch.undo()
        make_stale(atlas, pid)
        (report, _), = ex.recover()
        assert "已還原" in report and plan_status(atlas, pid) == "undone"
        atlas.scan()
    assert sorted(os.listdir(folder)) == before
    e = atlas.entry(rel)
    assert (e.name_raw, e.name_encoding_ok) == (name_raw, ok)


# ---- 連結 -----------------------------------------------------------------------


@posix_only
@pytest.mark.parametrize("to", ["b.txt", "sub", "nowhere"])
def test_quarantined_symlink_can_be_purged_without_touching_its_target(ws, to):  # noqa: F811
    atlas, root, plan, ex = ws
    (root / "inbox" / "ln").symlink_to(to)
    atlas.scan()
    pid = plan([{"op": "remove", "source": "inbox/ln"}])
    assert ex.execute(pid) == "succeeded"
    item = item_of(atlas)
    q = root / item.quarantine_rel_path
    assert item.kind == "symlink" and q.is_symlink()
    assert purge(atlas, item.id) is True and not os.path.lexists(q)
    assert (root / "inbox" / "b.txt").exists() and (root / "inbox" / "sub" / "c.txt").exists()


@posix_only
def test_symlink_can_be_removed_permanently(pws):  # noqa: F811
    atlas, root, propose, approve, ex = pws
    (root / "inbox" / "ln").symlink_to("sub")
    atlas.scan()
    pid = propose([{"op": "remove", "source": "inbox/ln", "permanent": True}])["plan_id"]
    approve(pid, "DELETE 1")
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    assert not os.path.lexists(root / "inbox" / "ln") and (root / "inbox" / "sub" / "c.txt").exists()
    assert item_of(atlas).purged_at is not None


@posix_only
def test_file_put_in_place_of_a_quarantined_symlink_is_not_purged(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    (root / "inbox" / "ln").symlink_to("b.txt")
    atlas.scan()
    ex.execute(plan([{"op": "remove", "source": "inbox/ln"}]))
    item = item_of(atlas)
    q = root / item.quarantine_rel_path
    q.unlink()
    write_file(q, "別的檔案")
    with pytest.raises(OpFailed, match="類型"):
        purge(atlas, item.id)
    assert q.exists()


# ---- 只有大小寫不同的取代 --------------------------------------------------------


def test_replace_of_a_name_that_differs_in_case_can_run_and_be_undone(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    write_file(root / "dst" / "A.TXT", "old")
    replaceable(atlas, case_sensitive=False)
    atlas.scan()
    ex = Executor(atlas.sf, atlas.settings)
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "dst", "replace": True}])
    assert plan_status(atlas, pid) == "approved" and ex.execute(pid) == "succeeded", error_of(atlas, pid)
    assert os.listdir(root / "dst") == ["a.txt"] and (root / "dst" / "a.txt").read_text() == "aaa"
    assert item_of(atlas).original_rel_path == "dst/A.TXT"
    assert ex.undo(pid) == "undone"
    assert os.listdir(root / "dst") == ["A.TXT"] and (root / "inbox" / "a.txt").exists()


# ---- 讀不到的資料夾 -------------------------------------------------------------


def _unreadable(monkeypatch, name: str) -> None:
    """測試可能以 root 執行，chmod 擋不住：讓列出 name 資料夾失敗。"""
    real = os.scandir

    def scandir(path="."):  # noqa: ANN001, ANN202
        if isinstance(path, (str, os.PathLike)) and os.path.basename(os.fspath(path)) == name:
            raise PermissionError(13, "Permission denied", os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)


@pytest.mark.parametrize("op", [{"op": "move", "source": "inbox", "dest_dir": "box"}, {"op": "remove", "source": "inbox"}])
def test_folder_with_an_unreadable_part_is_not_moved(ws, monkeypatch, op):  # noqa: F811
    atlas, root, plan, ex = ws
    (root / "box").mkdir()
    atlas.scan()
    pid = plan([op])
    write_file(root / "inbox" / "sub" / "keys" / "id_rsa", "secret")
    _unreadable(monkeypatch, "keys")
    with pytest.raises(OSError):
        sensitive_on_disk(Rules(atlas.settings.targets[0], True), "inbox", str(root / "inbox"))
    assert ex.execute(pid) == "failed"
    assert "敏感檔" in error_of(atlas, pid) and "keys" not in error_of(atlas, pid)
    assert (root / "inbox" / "sub" / "keys" / "id_rsa").exists()


def test_export_refuses_a_folder_with_an_unreadable_part(suggest, monkeypatch):  # noqa: F811
    atlas, root, plan = suggest
    pid = plan([{"op": "move", "source": "box/sub", "dest_dir": "out"}])
    (root / "box" / "sub" / "keys").mkdir()
    _unreadable(monkeypatch, "keys")
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="讀不到"):
        export_script(s, pid, "sh")


# ---- 停用的 target、已還原或已清除的項目 ------------------------------------------


@pytest.mark.parametrize("how", ["undo", "restore"])
def test_restoring_on_a_disabled_target_reports_success(ws, how):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    ex.execute(pid)
    with atlas.sf() as s:
        s.execute(update(ScanTarget).values(enabled=False))
        s.commit()
    if how == "undo":
        assert ex.undo(pid) == "undone"
        with atlas.sf() as s:
            assert "停用" in s.get(Plan, pid).notes
    else:
        assert quarantine.restore(atlas.sf, atlas.settings, item_of(atlas).id) == "t"
    assert (root / "inbox" / "a.txt").exists()


@pytest.mark.parametrize("how", ["restored", "purged"])
def test_undo_continues_past_an_item_that_was_handled_separately(ws, how):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}, {"op": "remove", "source": "inbox/b.txt"}])
    ex.execute(pid)
    with atlas.sf() as s:
        b = s.scalar(select(QuarantineItem.id).where(QuarantineItem.original_rel_path == "inbox/b.txt"))
    if how == "restored":
        quarantine.restore(atlas.sf, atlas.settings, b)
    else:
        purge(atlas, b)
    assert ex.undo(pid) == "undone"
    assert (root / "inbox" / "a.txt").exists() and (root / "inbox" / "b.txt").exists() == (how == "restored")
    assert op_states(atlas, pid) == [("remove", "undone"), ("remove", "undone" if how == "restored" else "skipped")]
    with atlas.sf() as s:
        assert ("無法還原" in s.get(Plan, pid).notes) == (how == "purged")


def test_undo_when_everything_was_purged_is_refused(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    ex.execute(pid)
    purge(atlas, item_of(atlas).id)
    for seq in (None, 1):
        with pytest.raises(ExecutorError):
            ex.undo(pid, seq)
    assert plan_status(atlas, pid) == "succeeded"


@pytest.mark.parametrize("case", ["mkdir", "nothing_done", "purged"])
def test_refused_undo_does_not_release_the_plan_before_its_final_state(ws, monkeypatch, case):  # noqa: F811
    """分兩次寫狀態時，另一個行程會在中間取得這份 Plan，接著被第二次寫入蓋掉 executing。"""
    atlas, root, plan, ex = ws
    if case == "mkdir":
        pid = plan([{"op": "mkdir", "name": "new"}, {"op": "move", "source": "inbox/a.txt", "dest_dir": "new"}])
    elif case == "nothing_done":
        pid = move_a(plan)
        (root / "inbox" / "a.txt").unlink()
    else:
        pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    before = ex.execute(pid)
    if case == "purged":
        purge(atlas, item_of(atlas).id)
    real, seen = Executor._settle, []

    def settle(s, p):  # noqa: ANN001, ANN202
        seen.append(plan_status(atlas, pid))  # 其他行程此刻看到的狀態
        real(s, p)

    monkeypatch.setattr(Executor, "_settle", staticmethod(settle))
    with pytest.raises(ExecutorError, match="沒有"):
        ex.undo(pid, 1 if case == "mkdir" else None)
    assert seen == ["executing"] and plan_status(atlas, pid) == before


def test_refused_undo_does_not_overwrite_the_process_that_took_over(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    ex.execute(pid)
    purge(atlas, item_of(atlas).id)
    real, holders = runner_mod._Context.purged, []

    def taken_over(self, op):  # noqa: ANN001, ANN202
        if not holders:
            make_stale(atlas, pid)
            other = Executor(atlas.sf, atlas.settings)
            other.recover()
            with atlas.sf() as s:
                holders.append(other._acquire(s, pid, ("succeeded",)).holder)
        return real(self, op)

    monkeypatch.setattr(runner_mod._Context, "purged", taken_over)
    with pytest.raises(ExecutorError, match="接手"):
        ex.undo(pid)
    with atlas.sf() as s:
        p = s.get(Plan, pid)
        assert (p.status, p.holder) == ("executing", holders[0])


# ---- 中斷復原：只有大小寫不同的改名、內容 -----------------------------------------


@pytest.fixture
def case_insensitive(monkeypatch):
    """讓 lexists 像不分大小寫的磁碟：只要有大小寫不同的同名項目就算存在。"""
    def on() -> None:
        def lexists(path):  # noqa: ANN001, ANN202
            parent, name = os.path.split(os.fspath(path))
            try:
                return not name or name.lower() in (n.lower() for n in os.listdir(parent))
            except OSError:
                return False

        monkeypatch.setattr(os.path, "lexists", lexists)
    return on


@pytest.mark.parametrize(("on_disk", "op_status", "said"), [
    ("KEEP.txt", "done", "已完成"), ("keep.txt", "failed", "尚未執行"), ("KEEP.txt.fa-tmp", "failed", "改回原名"),
])
def test_interrupted_case_only_rename_is_recovered(ws, monkeypatch, case_insensitive, on_disk, op_status, said):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "keep.txt", "name": "KEEP.txt"}])
    crash_at(monkeypatch, fsops, "move")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    (root / "keep.txt").rename(root / on_disk)
    make_stale(atlas, pid)
    case_insensitive()
    (report, _), = ex.recover()
    assert said in report and op_states(atlas, pid) == [("rename", op_status)]
    names = [n for n in os.listdir(root) if n.lower().startswith("keep")]
    assert names == ["KEEP.txt" if op_status == "done" else "keep.txt"]
    assert atlas.entry(names[0]) is not None


@pytest.mark.parametrize(("on_disk", "op_status", "said"), [
    ("keep.txt", "undone", "已還原"), ("KEEP.txt", "done", "尚未還原"), ("keep.txt.fa-tmp", "done", "還原前的名稱"),
])
def test_interrupted_undo_of_a_case_only_rename_is_recovered(  # noqa: PLR0913
        ws, monkeypatch, case_insensitive, on_disk, op_status, said):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "keep.txt", "name": "KEEP.txt"}])
    assert ex.execute(pid) == "succeeded"
    crash_at(monkeypatch, fsops, "move")
    with pytest.raises(BaseException) as err:
        ex.undo(pid)
    assert err.type.__name__ == "_Crash"
    monkeypatch.undo()
    (root / "KEEP.txt").rename(root / on_disk)
    make_stale(atlas, pid)
    case_insensitive()
    (report, _), = ex.recover()
    assert said in report and op_states(atlas, pid) == [("rename", op_status)]
    names = [n for n in os.listdir(root) if n.lower().startswith("keep")]
    assert names == ["keep.txt" if op_status == "undone" else "KEEP.txt"]


def test_recovery_does_not_take_another_file_of_the_same_size(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    pid = move_a(plan)
    crash_at(monkeypatch, fsops, "move")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    (root / "inbox" / "a.txt").unlink()
    write_file(root / "a.txt", "xyz")  # 同大小、不同內容
    make_stale(atlas, pid)
    (report, _), = ex.recover()
    assert "人工確認" in report and op_states(atlas, pid) == [("move", "failed")]
    assert (root / "a.txt").read_text() == "xyz"


# ---- 隔離區 ---------------------------------------------------------------------


def _big_file(atlas, root) -> None:
    with open(root / "big.bin", "wb") as f:
        f.write(os.urandom(5 * 2**20))
    os.utime(root / "big.bin", ns=(OLD_NS, OLD_NS))
    atlas.reconfigure(max_mode="full", partial_hash_threshold_mib=1, partial_hash_chunk_mib=1)
    atlas.scan()


@pytest.mark.parametrize("how", ["restore", "undo", "purge"])
def test_changing_the_hash_chunk_does_not_lock_quarantined_files(ws, how):  # noqa: F811
    atlas, root, plan, _ = ws
    _big_file(atlas, root)
    assert atlas.entry("big.bin").hash_partial and atlas.entry("big.bin").hash_chunk == 2**20
    pid = plan([{"op": "remove", "source": "big.bin"}])
    atlas.reconfigure(max_mode="full", partial_hash_threshold_mib=1, partial_hash_chunk_mib=2)
    ex = Executor(atlas.sf, atlas.settings)
    assert ex.execute(pid) == "succeeded", error_of(atlas, pid)
    item = item_of(atlas)
    if how == "restore":
        quarantine.restore(atlas.sf, atlas.settings, item.id)
    elif how == "undo":
        assert ex.undo(pid) == "undone"
    else:
        assert purge(atlas, item.id)
    assert (root / "big.bin").exists() == (how != "purge")


def test_old_partial_item_without_chunk_says_what_to_do(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    _big_file(atlas, root)
    Executor(atlas.sf, atlas.settings).execute(plan([{"op": "remove", "source": "big.bin"}]))
    with atlas.sf() as s:
        s.execute(update(QuarantineItem).values(hash_chunk=None))
        s.commit()
    atlas.reconfigure(max_mode="full", partial_hash_threshold_mib=1, partial_hash_chunk_mib=2)
    with pytest.raises(OpFailed, match="partial_hash_chunk_mib"):
        purge(atlas, item_of(atlas).id)


def test_item_deleted_by_hand_can_be_closed(ws):  # noqa: F811
    atlas, root, plan, ex = ws
    ex.execute(plan([{"op": "remove", "source": "inbox/a.txt"}]))
    item = item_of(atlas)
    (root / item.quarantine_rel_path).unlink()
    assert purge(atlas, item.id) is False
    assert item_of(atlas).purged_at is not None


def test_item_that_cannot_be_read_is_not_closed(ws, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    ex.execute(plan([{"op": "remove", "source": "inbox/a.txt"}]))
    item, real = item_of(atlas), os.lstat

    def lstat(path, **kw):  # noqa: ANN001, ANN003, ANN202
        if str(path).endswith("a.txt"):
            raise PermissionError(13, "Permission denied")
        return real(path, **kw)

    monkeypatch.setattr(os, "lstat", lstat)
    with pytest.raises((OSError, OpFailed)):
        purge(atlas, item.id)
    assert item_of(atlas).purged_at is None


def test_target_missing_from_the_config_does_not_stop_the_batch(ws, tmp_path, monkeypatch):  # noqa: F811
    atlas, root, plan, ex = ws
    ex.execute(plan([{"op": "remove", "source": "inbox/a.txt"}]))
    item = item_of(atlas)
    with atlas.sf() as s:
        s.execute(update(QuarantineItem).values(expires_at=utcnow() - timedelta(days=1)))
        s.commit()
    settings = atlas.settings.model_copy(update={"targets": []})
    for act in (lambda s: quarantine.purge(s, settings, s.get(QuarantineItem, item.id)),
                lambda s: quarantine.restore(atlas.sf, settings, item.id)):
        with atlas.sf() as s, pytest.raises(OpFailed, match="加回設定"):
            act(s)
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets: []\n", encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)
    r = CliRunner().invoke(app, ["-c", str(cfg), "quarantine", "purge", "--expired"], input="1\n")
    assert r.exit_code != 0 and "加回設定" in r.output and not isinstance(r.exception, KeyError)


def test_read_only_files_are_retried_on_windows(tmp_path, monkeypatch):
    """Windows 不能刪除唯讀檔：清掉唯讀屬性再試一次；其他錯誤照樣拋出。"""
    f = tmp_path / "ro.txt"
    write_file(f, "x")
    f.chmod(0o444)
    denied = PermissionError(13, "Access is denied")
    with pytest.raises(PermissionError):
        monkeypatch.setattr(fsops.sys, "platform", "linux")
        fsops._retry_writable(os.unlink, str(f), denied)
    assert f.exists()
    monkeypatch.setattr(fsops.sys, "platform", "win32")
    fsops._retry_writable(os.unlink, str(f), denied)
    assert not f.exists()
    with pytest.raises(PermissionError):
        fsops._retry_writable(os.scandir, str(tmp_path), denied)


# ---- 匯出腳本 --------------------------------------------------------------------


def _export(atlas, pid, tmp_path, **kw):
    with atlas.sf() as s:
        data = export_script(s, pid, "sh", **kw)
    path = tmp_path / "plan.sh"
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("op", [
    {"op": "remove", "source": "data"}, {"op": "remove", "source": "data/atlas.yaml"},
    {"op": "move", "source": "data/atlas.yaml", "dest_dir": "out"},
])
def test_export_refuses_fileatlas_own_files(suggest, op):  # noqa: F811
    atlas, root, plan = suggest
    write_file(root / "data" / "atlas.yaml", "x")
    pid = plan([op])
    with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="FileAtlas 自己的檔案"):
        export_script(s, pid, "sh", own=[str(root / "data" / "atlas.yaml")])


def test_export_checks_the_database_even_without_a_list(tmp_path, make_atlas):
    from fileatlas.executor import export

    atlas = make_atlas(tmp_path)
    if atlas.engine.dialect.name != "sqlite":
        pytest.skip("只有 SQLite 的資料庫是檔案")
    atlas.scan()
    op = PlanOp(seq=1, op="remove", src_rel_path="atlas.db")
    with atlas.sf() as s:
        t = s.scalar(select(ScanTarget))
        assert export._own_problems(s, t, [op], export.own_files(s.get_bind().url))


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
def test_sh_script_keeps_the_quarantine_private(suggest, tmp_path, shell):  # noqa: F811
    atlas, root, plan = suggest
    path = _export(atlas, plan([{"op": "remove", "source": "inbox/a.txt"}]), tmp_path)
    r = subprocess.run([shell, "-c", f"umask 022; . {path.as_posix()}"], capture_output=True, check=False)
    assert r.returncode == 0, r.stderr
    d = root / ".fileatlasdelete"
    assert {stat.S_IMODE(p.stat().st_mode) for p in (d, d / "1", d / "1" / "inbox")} == {0o700}


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("to", ["b.txt", "nowhere", "../box"])
def test_sh_script_handles_symlinks(suggest, tmp_path, shell, to):  # noqa: F811
    atlas, root, plan = suggest
    for n in ("l1", "l2", "l3"):
        (root / "inbox" / n).symlink_to(to)
    pid = plan([{"op": "move", "source": "inbox/l1", "dest_dir": "out"},
                {"op": "rename", "source": "inbox/l2", "name": "l2-new"},
                {"op": "remove", "source": "inbox/l3"},
                {"op": "move", "source": "inbox/a.txt", "dest_dir": "out"}])
    r = subprocess.run([shell, _export(atlas, pid, tmp_path).as_posix()], capture_output=True, check=False)
    assert r.returncode == 0, r.stderr
    for p in (root / "out" / "l1", root / "inbox" / "l2-new", root / ".fileatlasdelete" / str(pid) / "inbox" / "l3"):
        assert os.readlink(p) == to
    assert (root / "out" / "a.txt").exists() and (root / "box" / "sub" / "b.txt").exists()


@posix_only
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("was", ["file", "symlink"])
def test_sh_script_stops_when_a_link_and_a_file_were_swapped(suggest, tmp_path, shell, was):  # noqa: F811
    atlas, root, plan = suggest
    p = root / "inbox" / "x"
    write_file(p, "x") if was == "file" else p.symlink_to("a.txt")
    path = _export(atlas, plan([{"op": "move", "source": "inbox/x", "dest_dir": "out"}]), tmp_path)
    p.unlink()
    p.symlink_to("a.txt") if was == "file" else write_file(p, "x")
    assert subprocess.run([shell, path.as_posix()], capture_output=True, check=False).returncode != 0
    assert not os.path.lexists(root / "out" / "x")


@posix_only
def test_ps1_script_uses_the_link_kind(suggest):  # noqa: F811
    atlas, root, plan = suggest
    (root / "inbox" / "ln").symlink_to("a.txt")
    pid = plan([{"op": "move", "source": "inbox/ln", "dest_dir": "out"}])
    with atlas.sf() as s:
        text = export_script(s, pid, "ps1", root="C:\\data").decode("utf-8-sig")
    steps = [ln for ln in text.splitlines() if ln.strip().startswith(("Assert-FaSource $", "Move-FaItem $"))]
    assert steps and all("'link'" in ln for ln in steps)
