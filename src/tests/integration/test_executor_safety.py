"""M7 安全強化：hash 驗證、中斷復原、目的地取代、移除門檻、purge 加強、單步 undo、CLI 稽核與 oplog。

中斷以 BaseException（_Crash）模擬：Executor 不會攔截它，DB 停在「這一步已標為 running、
檔案系統已改了一半」的狀態，等同行程在那一刻被終止。
"""

from __future__ import annotations

import shutil
import subprocess
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from typer.testing import CliRunner

from fileatlas.cli import app
from fileatlas.executor import fsops, quarantine
from fileatlas.executor import runner as runner_mod
from fileatlas.executor.export import export_script
from fileatlas.executor.runner import OpFailed
from fileatlas.services import plan_admin
from fileatlas.services.errors import BadRequest, Forbidden
from fileatlas.store.models import (
    AuditLog,
    Plan,
    PlanOp,
    QuarantineItem,
    ScanRun,
    utcnow,
)
from fileatlas.worker import Worker
from tests.conftest import write_file
from tests.integration.test_executor import op_states, ws  # noqa: F401 — ws 是 fixture


class _Crash(BaseException):
    """模擬行程被終止。"""


def crash_at(monkeypatch, obj, name: str, after_calls: int = 0) -> None:
    """讓 obj.name 在第 after_calls+1 次被呼叫時中斷（之前的呼叫照常執行）。"""
    real = getattr(obj, name)
    calls = {"n": 0}

    def fake(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] > after_calls:
            raise _Crash
        return real(*args, **kwargs)

    monkeypatch.setattr(obj, name, fake)


def run_until_crash(ex, pid) -> None:
    with pytest.raises(_Crash):
        ex.execute(pid)


def plan_status(atlas, pid) -> str:
    with atlas.sf() as s:
        return s.get(Plan, pid).status


def make_stale(atlas, pid) -> None:
    with atlas.sf() as s:
        s.execute(update(Plan).where(Plan.id == pid).values(heartbeat_at=utcnow() - timedelta(hours=1)))
        s.commit()


def replaceable(atlas, **kw) -> None:
    atlas.reconfigure(max_mode="full", replaceable=[{"ext": ["txt"]}], **kw)


# ---- hash 驗證（D28）------------------------------------------------------------


def test_executor_refuses_content_change_that_kept_size_and_mtime(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    write_file(root / "inbox" / "a.txt", "AAA")  # 同大小、還原 mtime：只有 hash 看得出來
    assert ex.execute(pid) == "failed"
    with atlas.sf() as s:
        assert "hash" in s.scalar(select(PlanOp.error).where(PlanOp.plan_id == pid))
    assert (root / "inbox" / "a.txt").exists() and not (root / "a.txt").exists()


def test_purge_refuses_quarantined_file_that_was_swapped(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/b.txt"}])
    ex.execute(pid)
    q = root / ".fileatlasdelete" / str(pid) / "inbox" / "b.txt"
    write_file(q, "BBBB")  # 隔離區中的檔案被換掉（同大小）
    with atlas.sf() as s:
        item = s.scalar(select(QuarantineItem))
        assert item.hash and item.reason == "remove"
        with pytest.raises(OpFailed, match="hash"):
            quarantine.purge(s, atlas.settings, item)
    assert q.exists()


# ---- 中斷復原（D26）-------------------------------------------------------------


def test_crash_after_move_is_recovered_as_done(ws, monkeypatch):
    atlas, root, plan, ex = ws
    a_id = atlas.entry("inbox/a.txt").id
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""},
                {"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    crash_at(monkeypatch, runner_mod._Context, "_reindex_move")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    assert plan_status(atlas, pid) == "executing" and (root / "a.txt").exists()
    assert ex.recover(pid) and plan_status(atlas, pid) == "executing"  # 心跳還新：不處理
    (report, target), = ex.recover(pid, force=True)
    assert target == "t" and "已完成" in report
    assert op_states(atlas, pid) == [("move", "done"), ("rename", "skipped")]
    assert plan_status(atlas, pid) == "partially_done"
    assert atlas.entry("a.txt").id == a_id  # 補記索引，沿用原 id
    assert atlas.scan().modified == 0 and atlas.entry("a.txt").id == a_id
    assert ex.undo(pid) == "undone" and (root / "inbox" / "a.txt").exists()


def test_crash_before_touching_files_is_recovered_as_not_run(ws, monkeypatch):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    crash_at(monkeypatch, fsops, "move")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    make_stale(atlas, pid)
    (report, _), = ex.recover()
    assert "尚未執行" in report and plan_status(atlas, pid) == "failed"
    assert (root / "inbox" / "a.txt").exists()
    other = plan([{"op": "rename", "source": "keep.txt", "name": "kept.txt"}])
    assert ex.execute(other) == "succeeded"  # 鎖已解除


def test_crash_after_remove_is_recovered_and_can_be_undone(ws, monkeypatch):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/b.txt"}])
    crash_at(monkeypatch, runner_mod._Context, "_record_quarantine")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    ex.recover(pid, force=True)
    assert plan_status(atlas, pid) == "succeeded" and atlas.entry("inbox/b.txt") is None
    with atlas.sf() as s:
        assert s.scalar(select(QuarantineItem.original_rel_path)) == "inbox/b.txt"
    ex.undo(pid)
    assert (root / "inbox" / "b.txt").read_text() == "bbbb"


def test_crash_after_mkdir_is_recovered(ws, monkeypatch):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "mkdir", "dest_dir": "", "name": "new"}])
    crash_at(monkeypatch, runner_mod._Context, "_add_dir_entry")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    ex.recover(pid, force=True)
    assert plan_status(atlas, pid) == "succeeded" and atlas.entry("new").kind == "dir"


def test_worker_recovers_stale_executions_and_rescans(ws, monkeypatch):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    crash_at(monkeypatch, runner_mod._Context, "_reindex_move")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    make_stale(atlas, pid)
    Worker(atlas.sf, atlas.settings).tick()
    assert plan_status(atlas, pid) == "succeeded"
    with atlas.sf() as s:
        assert s.scalar(select(ScanRun.status).where(ScanRun.trigger == "executor")) == "succeeded"


# ---- 目的地取代（D25）-----------------------------------------------------------


def test_existing_destination_is_never_overwritten_without_replace_and_rules(ws):
    atlas, root, plan, ex = ws
    write_file(root / "a.txt", "old")
    atlas.scan()
    with pytest.raises(BadRequest, match="replace"):
        plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    with pytest.raises(BadRequest, match="可取代規則"):
        plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])


def test_replace_moves_old_file_to_quarantine_and_undo_restores_both(ws):
    atlas, root, plan, ex = ws
    write_file(root / "a.txt", "old!")
    replaceable(atlas)
    atlas.scan()
    old_id = atlas.entry("a.txt").id
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])
    with atlas.sf() as s:
        assert s.get(Plan, pid).status == "approved"  # fixture 已人工核准（取代一律需要核准）
    assert ex.execute(pid) == "succeeded"
    assert (root / "a.txt").read_text() == "aaa"
    assert (root / ".fileatlasdelete" / str(pid) / "a.txt").read_text() == "old!"
    with atlas.sf() as s:
        item = s.scalar(select(QuarantineItem))
        assert (item.reason, item.entry_id, item.original_rel_path) == ("replace", old_id, "a.txt")
    assert ex.undo(pid) == "undone"
    assert (root / "inbox" / "a.txt").read_text() == "aaa" and (root / "a.txt").read_text() == "old!"


def test_replace_needs_full_mode_and_matching_file(ws, make_atlas):
    atlas, root, plan, ex = ws
    write_file(root / "a.txt", "old")
    write_file(root / "dir" / "x", "x")
    replaceable(atlas)
    atlas.scan()
    from fileatlas.services.atlas import AtlasService
    from fileatlas.services.auth import create_key
    from fileatlas.services.masking import Masker

    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, organize = create_key(s, "org", None, "organize", "clear", False)
    with pytest.raises(Forbidden, match="移除權限"):
        svc.invoke("propose_plan", organize, "test", target="t", title="t",
                   ops=[{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])
    with pytest.raises(BadRequest, match="只能以檔案取代檔案"):
        plan([{"op": "rename", "source": "inbox/b.txt", "name": "a.txt", "replace": True},
              {"op": "rename", "source": "keep.txt", "name": "dir", "replace": True}])


def test_identical_files_can_be_replaced_without_rules(ws):
    atlas, root, plan, ex = ws
    write_file(root / "a.txt", "aaa")  # 與 inbox/a.txt 內容相同
    atlas.reconfigure(max_mode="full", replace_identical=True)
    atlas.scan()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])
    assert ex.execute(pid) == "succeeded"
    write_file(root / "b.txt", "different")
    atlas.scan()
    with pytest.raises(BadRequest, match="可取代規則"):
        plan([{"op": "move", "source": "inbox/b.txt", "dest_dir": "", "replace": True}])


def test_replaced_file_changed_after_approval_stops_without_touching_anything(ws):
    atlas, root, plan, ex = ws
    write_file(root / "a.txt", "old!")
    replaceable(atlas)
    atlas.scan()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])
    write_file(root / "a.txt", "OLD!")  # 被取代的檔案在核准後被改了（同大小）
    assert ex.execute(pid) == "failed"
    assert (root / "a.txt").read_text() == "OLD!" and (root / "inbox" / "a.txt").exists()


def test_failed_move_after_displacement_puts_old_file_back(ws, monkeypatch):
    atlas, root, plan, ex = ws
    write_file(root / "a.txt", "old!")
    replaceable(atlas)
    atlas.scan()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])
    real = fsops.move
    calls = {"n": 0}

    def flaky(*args):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk error")
        real(*args)

    monkeypatch.setattr(fsops, "move", flaky)
    assert ex.execute(pid) == "failed"
    assert (root / "a.txt").read_text() == "old!" and (root / "inbox" / "a.txt").exists()


@pytest.mark.parametrize(("after_calls", "expect_status", "old_at_dst"), [
    (1, "failed", True),       # 舊檔已移入隔離區、新檔還沒搬入 → 放回舊檔
    (2, "succeeded", False),   # 兩次搬移都完成、還沒寫索引 → 視為完成
])
def test_crash_during_replace_is_recovered(ws, monkeypatch, after_calls, expect_status, old_at_dst):
    atlas, root, plan, ex = ws
    write_file(root / "a.txt", "old!")
    replaceable(atlas)
    atlas.scan()
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])
    if after_calls == 1:
        crash_at(monkeypatch, fsops, "move", after_calls=1)
    else:
        crash_at(monkeypatch, runner_mod._Context, "_record_quarantine")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    ex.recover(pid, force=True)
    assert plan_status(atlas, pid) == expect_status
    assert (root / "a.txt").read_text() == ("old!" if old_at_dst else "aaa")
    assert atlas.scan().modified == 0
    if expect_status == "succeeded":
        ex.undo(pid)
        assert (root / "a.txt").read_text() == "old!" and (root / "inbox" / "a.txt").read_text() == "aaa"


@pytest.mark.skipif(shutil.which("sh") is None, reason="需要 POSIX sh")
def test_exported_script_replaces_via_quarantine(ws, tmp_path):
    atlas, root, plan, ex = ws
    write_file(root / "a.txt", "old!")
    replaceable(atlas)
    atlas.scan()
    from fileatlas.services.atlas import AtlasService
    from fileatlas.services.auth import create_key
    from fileatlas.services.masking import Masker

    svc = AtlasService(atlas.sf, Masker(b"k" * 32))
    with atlas.sf() as s:
        _, observe = create_key(s, "obs", None, "observe", "clear", False)
    pid = svc.invoke("propose_plan", observe, "test", target="t", title="t",
                     ops=[{"op": "move", "source": "inbox/a.txt", "dest_dir": "", "replace": True}])["plan_id"]
    with atlas.sf() as s:
        script = tmp_path / "p.sh"
        script.write_bytes(export_script(s, pid, "sh"))
    r = subprocess.run(["sh", str(script)], capture_output=True, check=False)
    assert r.returncode == 0, r.stderr.decode()
    assert (root / "a.txt").read_text() == "aaa"
    assert (root / ".fileatlasdelete" / str(pid) / "a.txt").read_text() == "old!"


# ---- 移除門檻（D27）-------------------------------------------------------------


def test_removal_cap_counts_files_inside_folders(ws):
    atlas, root, plan, ex = ws
    atlas.reconfigure(max_mode="full", max_remove_per_plan=2)
    atlas.scan()
    plan([{"op": "remove", "source": "inbox/a.txt"}, {"op": "remove", "source": "inbox/sub"}], approve=False)
    with pytest.raises(BadRequest, match="超過上限 2"):
        plan([{"op": "remove", "source": "inbox/a.txt"}, {"op": "remove", "source": "inbox/b.txt"},
              {"op": "remove", "source": "inbox/sub"}])


def test_removal_summary_and_confirmation_threshold(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "remove", "source": "inbox/b.txt"}, {"op": "remove", "source": "inbox/sub"}], approve=False)
    with atlas.sf() as s:
        p, target, ops = plan_admin.get_plan(s, pid)
        summary = plan_admin.removal_summary(s, ops)
        assert (summary.files, summary.bytes) == (2, 5)
        assert summary.largest[0] == ("inbox/b.txt", 4)
        assert not plan_admin.needs_typed_confirmation(summary, atlas.settings.target("t"))
    atlas.reconfigure(max_mode="full", remove_confirm_files=1)
    assert plan_admin.needs_typed_confirmation(summary, atlas.settings.target("t"))
    atlas.reconfigure(max_mode="full", remove_confirm_bytes=4)
    assert plan_admin.needs_typed_confirmation(summary, atlas.settings.target("t"))


# ---- 單步 undo（D29）-----------------------------------------------------------


def test_undo_a_single_step(ws):
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a2.txt"},
                {"op": "rename", "source": "inbox/b.txt", "name": "b2.txt"}])
    ex.execute(pid)
    assert ex.undo(pid, op_seq=2) == "partially_done"
    assert (root / "inbox" / "b.txt").exists() and (root / "inbox" / "a2.txt").exists()
    assert op_states(atlas, pid) == [("rename", "done"), ("rename", "undone")]
    with pytest.raises(runner_mod.ExecutorError):
        ex.undo(pid, op_seq=2)  # 已還原過
    assert plan_status(atlas, pid) == "partially_done"  # 失敗時狀態不變、鎖已釋放
    assert ex.undo(pid, op_seq=1) == "undone"
    assert (root / "inbox" / "a.txt").exists()


# ---- CLI：稽核、輸入確認、oplog（D27～D29）----------------------------------------


@pytest.fixture
def cli(ws, tmp_path, monkeypatch):
    atlas, root, plan, ex = ws
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets:\n  - name: t\n    root: {root.as_posix()}\n"
                   f"    exclude: ['**/node_modules']\n    max_mode: full\n    remove_confirm_files: 1\n",
                   encoding="utf-8")
    monkeypatch.delenv("FILEATLAS_DATABASE_URL", raising=False)

    def run(*args, input=None):  # noqa: A002
        return CliRunner().invoke(app, ["-c", str(cfg), *args], input=input)

    return atlas, root, plan, ex, run


def audit_rows(atlas):
    with atlas.sf() as s:
        return [(a.interface, a.tool, a.status) for a in s.scalars(select(AuditLog).where(AuditLog.interface == "cli"))]


def test_large_removal_needs_typed_confirmation_even_with_yes(cli):
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}, {"op": "remove", "source": "inbox/b.txt"}], approve=False)
    r = run("plan", "approve", str(pid), "--yes", input="y\n")
    assert r.exit_code == 1 and "REMOVE 2" in r.output and plan_status(atlas, pid) == "pending_approval"
    r = run("plan", "approve", str(pid), input="REMOVE 2\n")
    assert r.exit_code == 0, r.output
    assert plan_status(atlas, pid) == "approved"
    assert audit_rows(atlas) == [("cli", "plan.approve", "error"), ("cli", "plan.approve", "ok")]


def test_approval_itself_enforces_the_typed_phrase_for_large_removals(ws):
    """只靠 CLI 詢問的話，之後任何直接呼叫 approve 的介面都會跳過這道確認。"""
    atlas, root, plan, ex = ws
    atlas.reconfigure(max_mode="full", remove_confirm_files=1)
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}, {"op": "remove", "source": "inbox/b.txt"}], approve=False)
    for wrong in (None, "REMOVE 1", "DELETE 2"):
        with atlas.sf() as s, pytest.raises(plan_admin.PlanStateError, match="REMOVE 2"):
            plan_admin.approve(s, pid, wrong)
        assert plan_status(atlas, pid) == "pending_approval"
    with atlas.sf() as s:
        assert plan_admin.approve(s, pid, "REMOVE 2").status == "approved"


def test_purge_requires_typing_the_item_count(cli):
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "remove", "source": "inbox/b.txt"}], approve=False)
    with atlas.sf() as s:
        plan_admin.approve(s, pid)
    ex.execute(pid)
    with atlas.sf() as s:
        item_id = s.scalar(select(QuarantineItem.id))
    assert run("quarantine", "purge", str(item_id), input="2\n").exit_code == 1
    assert (root / ".fileatlasdelete" / str(pid) / "inbox" / "b.txt").exists()
    assert run("quarantine", "purge", "--yes", str(item_id)).exit_code != 0  # 沒有 --yes 這個選項
    r = run("quarantine", "purge", str(item_id), input="1\n")
    assert r.exit_code == 0, r.output
    assert not (root / ".fileatlasdelete" / str(pid) / "inbox" / "b.txt").exists()
    assert [t for _, t, st in audit_rows(atlas) if st == "ok"] == ["quarantine.purge"]


def test_oplog_lists_executed_steps_and_single_undo_via_cli(cli):
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a2.txt"},
                {"op": "rename", "source": "inbox/b.txt", "name": "b2.txt"}])
    ex.execute(pid)
    r = run("oplog")
    assert r.exit_code == 0 and f"plan {pid} #2 rename" in r.output and "inbox/b.txt → inbox/b2.txt" in r.output
    r = run("plan", "undo", str(pid), "--op", "1", "--yes")
    assert r.exit_code == 0, r.output
    assert (root / "inbox" / "a.txt").exists() and (root / "inbox" / "b2.txt").exists()
    assert "[undone]" in run("oplog", "--plan", str(pid)).output
    assert ("cli", "plan.undo", "ok") in audit_rows(atlas)
    with atlas.sf() as s:
        params = s.scalar(select(AuditLog.params).where(AuditLog.tool == "plan.undo"))
    assert params == {"plan_id": pid, "op": 1, "yes": True, "accept_unverified": False}


def test_cli_audit_records_cancelled_actions(cli):
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a2.txt"}], approve=False)
    r = run("plan", "reject", str(pid))
    assert r.exit_code == 0
    pid2 = plan([{"op": "rename", "source": "keep.txt", "name": "k.txt"}], approve=False)
    run("plan", "approve", str(pid2), input="n\n")
    assert audit_rows(atlas) == [("cli", "plan.reject", "ok"), ("cli", "plan.approve", "cancelled")]


def test_worker_does_not_hijack_an_undo_in_progress(ws, monkeypatch):
    # 上次執行留下的舊心跳不能讓正在進行的 undo 被誤判為中斷
    atlas, root, plan, ex = ws
    pid = plan([{"op": "rename", "source": "inbox/a.txt", "name": "a2.txt"}])
    ex.execute(pid)
    make_stale(atlas, pid)

    def tick_during_revert(self, op):
        assert Worker(atlas.sf, atlas.settings)._executor.recover() == [
            (f"plan {pid}：仍在執行中（最後心跳 {_beat(atlas, pid):%H:%M:%S}），未處理", None)]
        return real(self, op)

    real = runner_mod._Context.revert
    monkeypatch.setattr(runner_mod._Context, "revert", tick_during_revert)
    assert ex.undo(pid) == "undone"


def _beat(atlas, pid):
    with atlas.sf() as s:
        return runner_mod._aware(s.get(Plan, pid).heartbeat_at)


def test_recover_command_prints_one_line_per_step(cli, monkeypatch):
    """每一步各一行才看得懂；檔名裡的換行不能冒充另一步的結果。"""
    atlas, root, plan, ex, run = cli
    pid = plan([{"op": "move", "source": "inbox/a.txt", "dest_dir": ""}])
    crash_at(monkeypatch, runner_mod._Context, "_reindex_move")
    run_until_crash(ex, pid)
    monkeypatch.undo()
    monkeypatch.setattr(runner_mod._Context, "recover_op", lambda self, op: ("done", "x\n  #2 remove：已完成"))
    out = run("plan", "recover", str(pid), "--force").output.splitlines()
    assert out[0] == f"plan {pid}（t）→ succeeded"
    assert out[1].startswith("  #1 move：x<U+000A>") and not any(line.startswith("  #2") for line in out)
