"""fileatlas plan watch：在終端機逐份核准（沒有桌面的主機）。只有看過計畫的人輸入 y 才會核准。"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from fileatlas import cli
from fileatlas.executor.runner import Executor
from fileatlas.services import plan_admin
from fileatlas.store.models import AuditLog, Plan
from tests.integration.test_approvals import FILES, approve_before_write, status, ws  # noqa: F401


@pytest.fixture
def watch(ws, monkeypatch):  # noqa: F811, ANN001, ANN201
    """執行 plan watch，處理完目前的計畫後等同按下 Ctrl+C。"""
    atlas, *_ = ws
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(cli, "_drop_typeahead", lambda: None)
    monkeypatch.setattr(cli, "_sessions", lambda _state: atlas.sf)

    def leave(_seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.time, "sleep", leave)

    def audit(_state, action, params, st, error, _t0):  # noqa: ANN001, ANN202
        with atlas.sf() as s:
            s.add(AuditLog(caller="me", interface="cli", tool=action, params=params, status=st, error=error, duration_ms=0))
            s.commit()

    monkeypatch.setattr(cli, "_write_audit", audit)
    return lambda text: CliRunner().invoke(cli.app, ["plan", "watch"], input=text)


def decisions(atlas) -> list[tuple]:  # noqa: ANN001
    with atlas.sf() as s:
        return [(a.tool, a.status, a.params["plan_id"]) for a in s.scalars(
            select(AuditLog).where(AuditLog.tool.in_(["plan.approve", "plan.reject"])).order_by(AuditLog.id))]


def test_y_approves_a_large_removal_after_showing_what_it_does(ws, watch):  # noqa: F811
    atlas, _, propose, *_ = ws
    pid = propose(rationale="根目錄的檔案重複。\n保留子資料夾的那份。")["plan_id"]
    r = watch("y\n")
    assert r.exit_code == 0, r.output
    shown = r.output[:r.output.index("執行 plan")]  # 都要在詢問之前就看得到
    for text in ("│ 根目錄的檔案重複。", "│ 保留子資料夾的那份。", "000.txt", f"會移入隔離區 {FILES} 個檔案"):
        assert text in shown
    assert status(atlas, pid) == "approved" and decisions(atlas) == [("plan.approve", "ok", pid)]
    assert Executor(atlas.sf, atlas.settings).execute(pid) == "succeeded"


def test_enter_is_not_an_answer_and_n_rejects(ws, watch):  # noqa: F811
    atlas, root, propose, *_ = ws
    pid = propose()["plan_id"]
    r = watch("\n\nok\nn\n")
    assert r.output.count("[y/n]") == 4
    assert status(atlas, pid) == "rejected" and (root / "000.txt").exists()
    assert decisions(atlas) == [("plan.reject", "ok", pid)]


def test_leaving_without_an_answer_keeps_the_plan_waiting(ws, watch):  # noqa: F811
    atlas, _, propose, *_ = ws
    pid = propose()["plan_id"]
    assert "已離開" in watch("").output
    assert status(atlas, pid) == "pending_approval" and decisions(atlas) == []


def test_permanent_deletion_still_needs_the_typed_phrase(ws, watch):  # noqa: F811
    """D42：每份含永久刪除的計畫都要輸入 DELETE <數量>，只輸入 y 不算。"""
    atlas, _, propose, *_ = ws
    pid = propose([{"op": "remove", "source": "000.txt", "permanent": True}])["plan_id"]
    watch("y\ny\n")
    assert status(atlas, pid) == "pending_approval"
    watch("y\nDELETE 1\n")
    assert status(atlas, pid) == "approved"


def test_a_plan_that_no_longer_matches_cannot_be_approved(ws, watch):  # noqa: F811
    atlas, root, propose, *_ = ws
    pid = propose()["plan_id"]
    (root / "000.txt").write_text("changed afterwards", encoding="utf-8")
    atlas.scan()
    r = watch("n\n")
    assert "不能執行" in r.output and "執行 plan" not in r.output
    assert status(atlas, pid) == "pending_approval"


def test_a_decision_made_elsewhere_is_not_overridden(ws, watch, monkeypatch):  # noqa: F811
    atlas, _, propose, *_ = ws
    first, second = propose()["plan_id"], propose()["plan_id"]

    def meanwhile(_question: str) -> bool:
        with atlas.sf() as s:
            if s.get(Plan, first).status == "pending_approval":
                plan_admin.approve(s, first, f"REMOVE {FILES}")
        return False

    monkeypatch.setattr(cli, "_ask_yn", meanwhile)
    r = watch("")
    assert "不能拒絕" in r.output and status(atlas, first) == "approved"
    assert status(atlas, second) == "rejected"  # 前一份出錯不影響下一份


def test_a_decision_made_while_rejecting_does_not_stop_the_watch(ws, watch, monkeypatch):  # noqa: F811
    """檢查狀態之後、寫入拒絕之前，在別處核准：說明原因，並繼續詢問下一份。"""
    atlas, _, propose, *_ = ws
    first, second = propose()["plan_id"], propose()["plan_id"]
    real = plan_admin.reject

    def meanwhile(s, plan_id, *args):  # noqa: ANN001, ANN002, ANN202
        if plan_id == first:
            approve_before_write(atlas, monkeypatch, first)
        return real(s, plan_id, *args)

    monkeypatch.setattr(plan_admin, "reject", meanwhile)
    r = watch("n\nn\n")
    assert r.exit_code == 0 and "不能拒絕" in r.output, r.output
    assert (status(atlas, first), status(atlas, second)) == ("approved", "rejected")
    assert decisions(atlas) == [("plan.reject", "error", first), ("plan.reject", "ok", second)]


def test_piped_input_is_refused(ws):  # noqa: F811
    atlas, _, propose, *_ = ws
    pid = propose()["plan_id"]
    r = CliRunner().invoke(cli.app, ["plan", "watch"], input="y\n")
    assert r.exit_code == 1 and "只能在終端機使用" in r.output
    assert status(atlas, pid) == "pending_approval"
